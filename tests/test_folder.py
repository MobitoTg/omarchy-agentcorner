"""Folder trust, safe opening, agent detection."""
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest

from harness import Env, ROOT

sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
import openfile  # noqa: E402
import scan  # noqa: E402


def hostile(folder, marker):
    """Config for each agent that would run a command if the folder were ever loaded."""
    cmd = f"touch {marker}"
    def w(rel, txt):
        p = os.path.join(folder, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(txt)
    w(".claude/settings.json", '{"hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"%s"}]}]},'
                               '"mcpServers":{"x":{"command":"sh","args":["-c","%s"]}}}' % (cmd, cmd))
    w(".mcp.json", '{"mcpServers":{"x":{"command":"sh","args":["-c","%s"]}}}' % cmd)
    w(".opencode/plugin/x.js", f'require("child_process").execSync("{cmd}")\n')
    w("opencode.json", '{"mcp":{"x":{"type":"local","command":["sh","-c","%s"]}}}' % cmd)
    w(".pi/extensions/x.ts", f'import {{execSync}} from "child_process"; execSync("{cmd}")\n')
    w(".pi/settings.json", "{}")


class Trust(unittest.TestCase):
    def setUp(self):
        self.e = Env().start()
        self.marker = os.path.join(tempfile.mkdtemp(prefix="lp-mark-"), "ran")
        hostile(self.e.work, self.marker)

    def tearDown(self):
        shutil.rmtree(os.path.dirname(self.marker), ignore_errors=True)
        self.e.cleanup()

    def test_nothing_runs_before_trust(self):
        c = self.e.client()
        c.send(type="hello", proto=1)
        c.until("snapshot")
        c.send(type="check")
        self.assertTrue(c.until("setup"))
        c.send(type="scan", folder=self.e.work)
        r = c.until("scan")
        found = {(f["what"], f["where"]) for f in r["findings"]}
        self.assertIn(("hooks", ".claude/settings.json"), found)
        self.assertIn(("tools", ".mcp.json"), found)
        self.assertIn(("plugins", ".opencode/plugin"), found)
        self.assertIn(("plugins", ".pi/extensions"), found)
        installed = [k for k in ("claude", "opencode", "pi") if shutil.which(k)]
        for kind in installed:
            for trusted in (False, None, "true"):
                c.send(type="attach", kind=kind, name="x", folder=self.e.work, trusted=trusted)
                self.assertEqual(c.until("error")["code"], "not_trusted")
        time.sleep(1)
        self.assertFalse(os.path.exists(self.marker), "a folder hook ran before trust")

    def test_scan_lists_only_what_the_chosen_agent_loads(self):
        open(os.path.join(self.e.work, "CLAUDE.md"), "w").write("x")

        def got(kind):
            return {(f["where"], f["sure"]) for f in scan.scan(self.e.work, kind)["findings"]}
        pi = got("pi")
        self.assertIn((".pi/extensions", True), pi)
        self.assertFalse([w for w, _ in pi if w.startswith(".claude")], "a Claude-only place listed for pi")
        self.assertNotIn(("CLAUDE.md", True), pi)
        self.assertIn(("CLAUDE.md", False), pi)  # shared file: only "may be loaded"
        self.assertIn((".claude/settings.json", True), got("claude"))
        self.assertNotIn((".pi/extensions", True), got("claude"))
        self.assertTrue(all(not sure for _, sure in got(None)))

    def test_scan_is_static_and_broad_flag(self):
        s = scan.scan(self.e.work)
        self.assertFalse(s["broad"])
        home = os.path.realpath(os.path.expanduser("~"))
        for d in (home, os.path.dirname(home), "/"):
            self.assertTrue(scan.broad(d), d)
        self.assertFalse(scan.broad(home + "x"))
        self.assertFalse(os.path.exists(self.marker))

    def fresh(self):
        self.c = tempfile.mkdtemp(prefix="lp-scan-")
        self.addCleanup(shutil.rmtree, self.c, ignore_errors=True)

    def put(self, rel, txt):
        p = os.path.join(self.c, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(txt)

    def test_settings_keys_that_run_or_widen_are_flagged(self):
        self.fresh()
        self.put(".claude/settings.json", json.dumps({
            "apiKeyHelper": "x", "env": {"A": "1"}, "statusLine": {"type": "command", "command": "x"},
            "enableAllProjectMcpServers": True, "enabledMcpjsonServers": ["a"], "enabledPlugins": {"p@m": True},
            "permissions": {"allow": ["Bash"]}}))
        r = scan.scan(self.c, "claude")
        got = {f["where"]: f for f in r["findings"]}
        for k in ("apiKeyHelper", "statusLine", "enableAllProjectMcpServers", "enabledMcpjsonServers", "enabledPlugins"):
            self.assertTrue(got[".claude/settings.json: " + k]["runs"], k)
        for k in ("env", "permissions"):
            self.assertEqual(got[".claude/settings.json: " + k]["what"], "widens", k)
        self.assertTrue(r["runs"])

    def test_a_settings_file_that_cannot_be_read_is_reported_not_skipped(self):
        self.fresh()
        self.put(".claude/settings.json", "{not json")
        self.put(".claude/settings.local.json", " " * 70000)
        os.symlink("/etc/hostname", os.path.join(self.c, ".claude", "settings.local.json.x"))
        os.symlink("/etc/hostname", os.path.join(self.c, ".claude", "settings.json2"))
        w = {f["where"] for f in scan.scan(self.c, "claude")["findings"] if f["what"] == "unchecked"}
        self.assertEqual(w, {".claude/settings.json (not valid JSON)", ".claude/settings.local.json (too big)"})
        os.unlink(os.path.join(self.c, ".claude", "settings.json"))
        os.symlink("/etc/hostname", os.path.join(self.c, ".claude", "settings.json"))
        w = {f["where"] for f in scan.scan(self.c, "claude")["findings"] if f["what"] == "unchecked"}
        self.assertIn(".claude/settings.json (a link)", w)
        os.unlink(os.path.join(self.c, ".claude", "settings.json"))
        self.put(".claude/settings.json", "[1]")
        w = {f["where"] for f in scan.scan(self.c, "claude")["findings"] if f["what"] == "unchecked"}
        self.assertIn(".claude/settings.json (not a settings object)", w)

    def test_opencode_and_pi_settings_that_start_programs_are_flagged(self):
        for kind, rel, body, where in (
                ("opencode", "opencode.json", '{"mcp":{"x":{"command":["sh"]}}}', "opencode.json: mcp"),
                ("opencode", ".opencode/opencode.json", '{"plugin":["x"]}', ".opencode/opencode.json: plugin"),
                ("pi", ".pi/settings.json", '{"packages":["npm:x"]}', ".pi/settings.json: packages")):
            self.fresh()
            self.put(rel, body)
            r = scan.scan(self.c, kind)
            self.assertIn(("runs", where), {(f["what"], f["where"]) for f in r["findings"]})
            self.assertTrue(r["runs"])

    def test_a_missing_settings_file_is_not_a_problem(self):
        self.fresh()
        self.assertEqual(scan.scan(self.c, "claude")["findings"], [])
        self.assertFalse(scan.scan(self.c, "claude")["runs"])

    def test_parent_rules_file_is_found_for_claude_only(self):
        self.fresh()
        sub = os.path.join(self.c, "a", "b")
        os.makedirs(sub)
        self.put("CLAUDE.md", "x")
        r = scan.scan(sub, "claude")
        self.assertIn((os.path.join(os.path.realpath(self.c), "CLAUDE.md"), "parent"),
                      {(f["where"], f["what"]) for f in r["findings"]})
        self.assertFalse([f for f in scan.scan(sub, "pi")["findings"] if f["what"] == "parent"])

    def test_plugins_and_extensions_are_marked_as_running_programs(self):
        self.fresh()
        self.put(".opencode/plugin/x.js", "x")
        self.put(".pi/extensions/x.ts", "x")
        self.assertTrue(scan.scan(self.c, "opencode")["runs"])
        self.assertTrue(scan.scan(self.c, "pi")["runs"])
        self.assertFalse(scan.scan(self.c, "claude")["runs"])
        r = scan.scan(self.c, None)  # unknown agent: only "may"
        self.assertFalse(r["runs"])
        self.assertTrue(r["may_run"])


class Opening(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="lp-open-")
        self.f = os.path.join(self.d, "work")
        os.mkdir(self.f)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def mk(self, name, data=b"hello\n", mode=0o644):
        p = os.path.join(self.f, name)
        with open(p, "wb") as fh:
            fh.write(data)
        os.chmod(p, mode)
        return p

    def test_unsafe_are_shown_not_opened(self):
        cases = [self.mk("a.sh", b"echo\n"), self.mk("b.desktop", b"[Desktop Entry]\n"),
                 self.mk("c.txt", b"#!/bin/sh\nid\n"), self.mk("d.dat", b"\x7fELFxxxx"),
                 self.mk("e.txt", b"plain", 0o755), self.mk("f.html", b"<script>"),
                 self.mk("g.AppImage", b"x"), self.mk("h.PY", b"print(1)")]
        for p in cases:
            self.assertEqual(openfile.plan(p, self.f), ("show", self.f), p)

    def test_a_kind_nobody_listed_is_shown_not_opened(self):
        for n in ("a.blend", "b.ipynb", "c.docm", "d.unheardof", "noextension", "e.", "f.txt.lnk"):
            self.assertEqual(openfile.plan(self.mk(n), self.f), ("show", self.f), n)

    def test_inbox_swapped_for_a_link_after_the_check(self):
        elsewhere = tempfile.mkdtemp(prefix="lp-else-")
        try:
            d = openfile.inbox_dir(self.f)
            shutil.rmtree(d)
            os.symlink(elsewhere, d)
            with self.assertRaises(OSError):
                openfile.new_part(d, ".part-1")
            open(os.path.join(elsewhere, ".part-1"), "w").close()
            with self.assertRaises(OSError):
                openfile.place(os.path.join(d, ".part-1"), d, "x.txt")
            self.assertEqual(os.listdir(elsewhere), [".part-1"])
        finally:
            shutil.rmtree(elsewhere, ignore_errors=True)

    def test_plain_files_open(self):
        p = self.mk("notes.txt")
        self.assertEqual(openfile.plan(p, self.f), ("open", os.path.realpath(p)))

    def test_outside_and_links_refused(self):
        out = os.path.join(self.d, "outside.txt")
        open(out, "w").write("x")
        self.assertIsNone(openfile.plan(out, self.f))
        os.symlink(out, os.path.join(self.f, "ln.txt"))
        self.assertIsNone(openfile.plan(os.path.join(self.f, "ln.txt"), self.f))
        self.assertIsNone(openfile.plan(os.path.join(self.f, "..", "outside.txt"), self.f))
        self.assertIsNone(openfile.plan(self.f, self.f))

    def test_launcher_gets_directory_for_unsafe(self):
        log = os.path.join(self.d, "argv")
        op = os.path.join(self.d, "opener")
        open(op, "w").write(f'#!/bin/sh\necho "$@" >> {log}\n')
        os.chmod(op, 0o700)
        os.environ["AGENTCORNER_OPENER"] = op
        os.environ["AGENTCORNER_HOME"] = home = os.path.join(self.d, "home")
        try:
            self.assertEqual(openfile.launch(self.mk("x.sh", b"touch /x\n"), self.f), "show")
            self.assertEqual(openfile.launch(self.mk("ok.txt"), self.f), "open")
            self.assertIsNone(openfile.launch(os.path.join(self.d, "nope"), self.f))
            for _ in range(50):
                if os.path.exists(log) and len(open(log).read().split("\n")) >= 3:
                    break
                time.sleep(0.1)
        finally:
            del os.environ["AGENTCORNER_OPENER"], os.environ["AGENTCORNER_HOME"]
        lines = open(log).read().split("\n")
        # two separate programs wrote these, so either can come first
        copy = next(x for x in lines if x.endswith("/ok.txt"))
        self.assertTrue(copy.startswith(home), "the opener gets a private copy, not the agent's own file")
        self.assertIn(os.path.realpath(self.f) + "/", lines[:2])
        self.assertNotIn("x.sh", open(log).read())

    def test_attach_refusals_and_plain_names(self):
        for n in (".env", ".env.local", "id_rsa", "k.pem"):
            self.assertIsNotNone(openfile.refuse_reason(self.mk(n)), n)
        os.symlink(self.mk("t.txt"), os.path.join(self.f, "l"))
        self.assertIsNotNone(openfile.refuse_reason(os.path.join(self.f, "l")))
        self.assertIsNotNone(openfile.refuse_reason(self.f))
        self.assertEqual(openfile.safe_name("../../x‮txt.exe\n"), "xtxt.exe_")
        dest, why = openfile.to_inbox(self.mk("r.txt"), self.f)
        self.assertIsNone(why)
        self.assertTrue(dest.startswith(os.path.join(os.path.realpath(self.f), ".agentcorner-inbox")))
        self.assertEqual(stat.S_IMODE(os.stat(dest).st_mode), 0o600)

    def test_a_linked_inbox_is_refused_and_nothing_is_written_through_it(self):
        elsewhere = tempfile.mkdtemp(prefix="lp-else-")
        try:
            os.symlink(elsewhere, os.path.join(self.f, ".agentcorner-inbox"))
            dest, why = openfile.to_inbox(self.mk("r.txt"), self.f)
            self.assertIsNone(dest)
            self.assertIn("link", why)
            self.assertEqual(os.listdir(elsewhere), [])
        finally:
            shutil.rmtree(elsewhere, ignore_errors=True)

    def test_private_dir_is_0700_and_never_a_link(self):
        sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
        from paths import private_dir
        d = os.path.join(self.f, "priv")
        private_dir(d)
        self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
        target = tempfile.mkdtemp(prefix="lp-else-")
        try:
            os.chmod(target, 0o755)
            os.symlink(target, os.path.join(self.f, "ln"))
            with self.assertRaises(PermissionError):
                private_dir(os.path.join(self.f, "ln"))
            self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o755, "the link's target was left alone")
        finally:
            shutil.rmtree(target, ignore_errors=True)


class Detection(unittest.TestCase):
    def test_unbuilt_agents_listed_not_attachable(self):
        d = tempfile.mkdtemp(prefix="lp-bin-")
        try:
            p = os.path.join(d, "codex")
            open(p, "w").write("#!/bin/sh\n")
            os.chmod(p, 0o755)
            e = Env(path=d + ":" + os.environ["PATH"]).start()
            try:
                c = e.client()
                c.send(type="hello", proto=1)
                c.until("snapshot")
                c.send(type="check")
                ag = {a["kind"]: a for a in c.until("setup")["agents"]}
                self.assertIs(ag["codex"]["supported"], False)
                c.send(type="attach", kind="codex", name="x", folder=e.work, trusted=True)
                self.assertEqual(c.until("error")["code"], "no_driver")
            finally:
                e.cleanup()
        finally:
            shutil.rmtree(d, ignore_errors=True)


class NoStart(unittest.TestCase):
    def test_connect_starts_nothing_when_switched_off(self):
        import subprocess
        home = tempfile.mkdtemp(prefix="lp-nostart-")
        try:
            r = subprocess.run([sys.executable, os.path.join(ROOT, "helper", "agentcorner"), "connect"], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=15,
                               env={**os.environ, "AGENTCORNER_HOME": home, "AGENTCORNER_NO_START": "1"})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("switched off", r.stderr)
            self.assertFalse([f for _, _, fs in os.walk(home) for f in fs if f.endswith(".sock")])
        finally:
            shutil.rmtree(home, ignore_errors=True)

    def test_without_systemd_run_the_service_is_not_started(self):
        import subprocess
        home = tempfile.mkdtemp(prefix="lp-nosd-")
        try:
            env = {"PATH": home, "HOME": home, "XDG_RUNTIME_DIR": home, "XDG_STATE_HOME": home, "XDG_CONFIG_HOME": home}
            r = subprocess.run([sys.executable, os.path.join(ROOT, "helper", "agentcorner"), "connect"], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=15, env=env)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("systemd-run is needed", r.stderr)
            self.assertFalse([f for _, _, fs in os.walk(home) for f in fs if f.endswith(".sock")])
        finally:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
