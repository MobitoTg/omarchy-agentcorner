"""Adding, editing and removing agents (T12-T15). Only the stand-in agent is ever started."""
import json
import os
import shlex
import shutil
import stat
import sys
import tempfile
import time
import unittest

from harness import Env, ROOT

sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
import added  # noqa: E402

FAKE = os.path.join(ROOT, "tests", "fakes", "acp-agent")
PY = sys.executable


def cmd(mode, log, *extra):
    return " ".join(shlex.quote(x) for x in (PY, FAKE, mode, log, *extra))


class Parsing(unittest.TestCase):
    """T12, on the parser itself."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="lp-bin-")
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.prog = os.path.join(self.d, "prog")
        open(self.prog, "w").write("#!/bin/sh\n")
        os.chmod(self.prog, 0o755)
        os.environ["PATH_SAVED"] = os.environ["PATH"]
        os.environ["PATH"] = self.d + ":" + os.environ["PATH"]
        self.addCleanup(lambda: os.environ.__setitem__("PATH", os.environ.pop("PATH_SAVED")))

    def bad(self, text, code):
        with self.assertRaises(added.Bad, msg=text) as r:
            added.parse(text)
        self.assertEqual(r.exception.code, code, text)
        return r.exception.text

    def test_t12_good(self):
        parts, program = added.parse("prog --acp 'two words' \"and 'this'\"")
        self.assertEqual(parts, ["prog", "--acp", "two words", "and 'this'"])
        self.assertEqual(program, self.prog)
        parts, _ = added.parse(f"prog $(x) '*' $HOME *.txt `y` 'a|b' \"c;d\" e\;f")
        self.assertEqual(parts[1:], ["$(x)", "*", "$HOME", "*.txt", "`y`", "a|b", "c;d", "e;f"])
        self.assertEqual(added.parse(f"  {self.prog}   x  ")[0], [self.prog, "x"])

    def test_t12_refused(self):
        self.assertIn("more than one command", self.bad("prog | b", "shell"))
        for s in ("prog && b", "prog || b", "prog ; b", "prog & ", "prog > f", "prog < f", "prog;b", "prog>f"):
            self.bad(s, "shell")
        self.assertIn("quotes", self.bad("prog 'unclosed", "quote"))
        self.assertIn("Can't find a program called nope-zz", self.bad("nope-zz arg", "not_found"))
        self.bad("./prog", "relative")
        self.bad("bin/prog", "relative")
        self.bad("prog\x07 x", "control")
        self.bad("prog\nx", "control")
        self.bad("   ", "empty")
        self.bad("prog " + " ".join("a" * 1 for _ in range(32)), "too_many")
        self.bad("prog " + "a" * 2000, "too_long")
        self.assertIn("can't be run", self.bad(self.d, "cant_run"))
        plain = os.path.join(self.d, "plain")
        open(plain, "w").write("x")
        self.assertIn("can't be run", self.bad(plain, "cant_run"))

    def test_t12_limits_exactly(self):
        added.parse("prog " + " ".join("a" * 1 for _ in range(31)))      # 32 parts
        added.parse("prog " + "a" * (2000 - 5))                            # 2,000 characters

    def test_t12_tilde_expands_and_link_name_is_kept(self):
        home = tempfile.mkdtemp(prefix="lp-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        real = os.path.join(home, "real-tool")
        link = os.path.join(home, "tool")
        open(real, "w").write("#!/bin/sh\n")
        os.chmod(real, 0o755)
        os.symlink(real, link)
        old = os.environ.get("HOME")
        os.environ["HOME"] = home
        try:
            parts, program = added.parse("~/tool x")
        finally:
            os.environ["HOME"] = old
        self.assertEqual(program, link, "the link's name is kept, not its realpath")
        self.assertEqual(parts[0], "~/tool")

    def test_t12_env_checks_the_command_after_it(self):
        parts, program = added.parse("env A=1 B=2 prog x")
        self.assertEqual((parts[0], os.path.basename(program)), ("env", "env"))
        self.bad("env A=1 nope-zz", "not_found")


class Service(unittest.TestCase):
    def setUp(self):
        self.bin = tempfile.mkdtemp(prefix="lp-bin-")
        self.marker = os.path.join(self.bin, "ran")
        for n in ("opencode", "npx", "pi"):
            p = os.path.join(self.bin, n)
            open(p, "w").write(f"#!/bin/sh\necho \"$@\" >> {self.marker}\n")
            os.chmod(p, 0o755)
        os.symlink(os.path.join(self.bin, "opencode"), os.path.join(self.bin, "oc"))
        self.e = Env(path=self.bin + ":" + os.environ["PATH"])
        self.e.env.update({"AGENTCORNER_START_WAIT": "5", "AGENTCORNER_QUIET_WAIT": "30"})
        self.log = os.path.join(self.e.work, "agent.log")
        self.e.start()
        self.connect()

    def connect(self):
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def tearDown(self):
        self.e.cleanup()
        shutil.rmtree(self.bin, ignore_errors=True)

    def started_as_agent(self):
        # The doctor asks tested programs for their version; only an agent start passes acp or --acp.
        try:
            return any("acp" in x for x in open(self.marker))
        except OSError:
            return False

    def logged(self):
        try:
            return [json.loads(x) for x in open(self.log)]
        except OSError:
            return []

    def starts(self):
        return len([x for x in self.logged() if "pid" in x])

    def ask(self, **m):
        self.c.send(**m)
        return self.c.get(lambda r: r.get("type") in ("added", "error", "setup", "command"), timeout=20)

    def add(self, name="Stand-in", command=None, **kw):
        r = self.ask(type="add_agent", name=name, command=command or cmd("plain", self.log), **kw)
        if r["type"] == "added":
            self.c.until("setup")
        return r

    def rows(self):
        self.c.send(type="check")
        return {a["kind"]: a for a in self.c.until("setup")["agents"]}

    @property
    def path(self):
        return os.path.join(self.e.home, "config", "added.json")

    def test_t13_tested_programs_are_refused(self):
        for text, name in (("opencode acp", "OpenCode"),
                           (f"{self.bin}/opencode acp", "OpenCode"),
                           ("oc acp", "OpenCode"),
                           ("env X=1 opencode acp", "OpenCode"),
                           ("npx pi-acp", "Pi"),
                           ("npx -y @anthropic-ai/claude-code@2 --acp", "Claude Code")):
            for t in ("parse_command", "add_agent"):
                r = self.ask(type=t, name="x", command=text)
                self.assertEqual((r["type"], r.get("code")), ("error", "tested_agent"), (t, text, r))
                self.assertIn(name, r["text"])
        self.assertFalse(os.path.exists(self.path))
        self.assertFalse(self.started_as_agent(), "a tested program was started as an agent")

    def test_t13_a_saved_row_pointing_at_a_tested_agent_is_refused_at_attach(self):
        self.add()
        doc = json.load(open(self.path))
        doc["agents"][0].update(argv=["opencode", "acp"], program=os.path.join(self.bin, "opencode"))
        json.dump(doc, open(self.path, "w"))
        os.chmod(self.path, 0o600)
        kind = doc["agents"][0]["id"]
        self.c.send(type="attach", kind=kind, name="t", folder=self.e.work, trusted=True, accept_untested=True)
        r = self.c.until("error")
        self.assertEqual(r["code"], "tested_agent")
        self.assertFalse(self.started_as_agent())

    def test_t12_parse_command_runs_nothing_and_answers(self):
        r = self.ask(type="parse_command", command=cmd("plain", self.log))
        self.assertEqual(r["type"], "command")
        self.assertEqual(r["parts"][:2], [PY, FAKE])
        self.assertEqual(r["program"], PY)
        self.assertFalse(os.path.exists(self.log), "parse_command started the program")
        r = self.ask(type="parse_command", command="a | b")
        self.assertEqual((r["type"], r["code"]), ("error", "shell"))

    def test_t12_dollar_reaches_the_agent_as_typed(self):
        r = self.add(command=cmd("plain", self.log, "$(x)", "*"))
        self.assertEqual(r["type"], "added", r)
        kind = r["id"]
        self.c.send(type="attach", kind=kind, name="t", folder=self.e.work, trusted=True, accept_untested=True)
        self.c.until("agent")
        argvs = [x["argv"] for x in self.logged() if "argv" in x]
        self.assertEqual(argvs[-1], ["plain", self.log, "$(x)", "*"])

    def test_t14_add_edit_remove_restart(self):
        r = self.add()
        self.assertEqual(r["type"], "added", r)
        kind = r["id"]
        self.assertRegex(kind, r"^acp-[0-9a-f]{8}$")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.path)).st_mode), 0o700)
        self.assertEqual(self.starts(), 1, "the check starts it once")
        init = [x for x in self.logged() if "initialize" in x] + [x for x in self.logged() if "session_new" in x]
        self.assertEqual(len(init), 1, "the check sends initialize and nothing more")
        row = self.rows()[kind]
        self.assertEqual((row["source"], row["level"], row["label"]), ("acp", "added", "Stand-in"))
        self.assertEqual(row["command"][0], PY)
        # restart: still there
        self.e.stop()
        self.e.start()
        self.connect()
        self.assertIn(kind, self.rows())
        # a new name alone isn't checked again
        r = self.ask(type="add_agent", id=kind, name="Renamed", command=cmd("plain", self.log))
        self.assertEqual(r["type"], "added")
        self.c.until("setup")
        self.assertEqual(self.starts(), 1)
        self.assertEqual(self.rows()[kind]["label"], "Renamed")
        # a new command is
        r = self.ask(type="add_agent", id=kind, name="Renamed", command=cmd("plain", self.log, "more"))
        self.assertEqual(r["type"], "added")
        self.c.until("setup")
        self.assertEqual(self.starts(), 2)
        # every change leaves an unread line in the thread
        notes = [m for m in self.c.log if m.get("type") == "note" and m.get("unread")]
        self.assertGreaterEqual(len(notes), 2)
        self.c.send(type="hello", proto=1)
        self.assertGreaterEqual(self.c.until("snapshot")["unread"], 3)
        # attached: neither edit nor remove
        self.c.send(type="attach", kind=kind, name="t", folder=self.e.work, trusted=True, accept_untested=True)
        self.c.until("agent")
        for m in ({"type": "remove_agent", "id": kind},
                  {"type": "add_agent", "id": kind, "name": "X", "command": cmd("plain", self.log)}):
            r = self.ask(**m)
            self.assertEqual((r["type"], r["code"]), ("error", "attached"), m)
        self.assertEqual(len(json.load(open(self.path))["agents"]), 1)
        self.assertTrue(os.path.isdir(os.path.join(self.e.home, "state", "agents", kind)))
        self.c.send(type="detach")
        self.c.until("agent", kind=None)
        r = self.ask(type="remove_agent", id=kind)
        self.assertEqual(r["type"], "setup")
        self.assertNotIn(kind, {a["kind"] for a in r["agents"]})
        self.assertEqual(json.load(open(self.path))["agents"], [])
        self.assertFalse(os.path.exists(os.path.join(self.e.home, "state", "agents", kind)), "saved session kept")
        r = self.ask(type="remove_agent", id=kind)
        self.assertEqual(r["code"], "no_such_agent")

    def test_t14_a_failed_check_saves_nothing(self):
        for mode in ("chatty-exit", "exit3", "version99", "hang"):
            r = self.ask(type="add_agent", name="Bad", command=cmd(mode, self.log))
            self.assertEqual((r["type"], r["code"]), ("error", "check_failed"), mode)
            self.assertTrue(r["text"])
            self.assertFalse(os.path.exists(self.path), mode)
        # an edit that fails leaves the old row as it was
        r = self.add()
        kind = r["id"]
        before = open(self.path).read()
        r = self.ask(type="add_agent", id=kind, name="Stand-in", command=cmd("exit3", self.log))
        self.assertEqual(r["code"], "check_failed")
        self.assertEqual(open(self.path).read(), before)

    def test_t14_names(self):
        self.assertEqual(self.add()["type"], "added")
        for name in ("", "  ", "x" * 41, "bad\x07name"):
            r = self.ask(type="add_agent", name=name, command=cmd("plain", self.log))
            self.assertEqual((r["type"], r["code"]), ("error", "bad_name"), name)
        r = self.ask(type="add_agent", name="stand-IN", command=cmd("plain", self.log))
        self.assertEqual(r["code"], "duplicate_name")
        self.assertEqual(self.add(name="y" * 40, command=cmd("plain", self.log, "2"))["type"], "added")

    def test_t15_damaged_unsafe_or_linked_file_is_ignored(self):
        kind = self.add()["id"]
        good = open(self.path).read()
        other = os.path.join(self.e.work, "other.json")
        open(other, "w").write(good)
        os.chmod(other, 0o600)

        def damage(how):
            if os.path.lexists(self.path):
                os.unlink(self.path)
            if how == "damaged":
                open(self.path, "w").write("{not json")
                os.chmod(self.path, 0o600)
            elif how == "writable":
                open(self.path, "w").write(good)
                os.chmod(self.path, 0o666)
            elif how == "link":
                os.symlink(other, self.path)
            elif how == "folder":
                open(self.path, "w").write(good)
                os.chmod(self.path, 0o600)
                os.chmod(os.path.dirname(self.path), 0o777)

        for how in ("damaged", "writable", "link", "folder"):
            damage(how)
            try:
                self.c.send(type="check")
                s = self.c.until("setup")
                self.assertNotIn(kind, {a["kind"] for a in s["agents"]}, how)
                self.assertTrue(s["added_problem"]["text"], how)
                self.c.send(type="attach", kind=kind, name="t", folder=self.e.work, trusted=True, accept_untested=True)
                self.assertEqual(self.c.until("error")["code"], "no_driver", how)
                r = self.ask(type="add_agent", name="New", command=cmd("plain", self.log, how))
                self.assertEqual(r["code"], "added_ignored", how)
                # a tested agent is unaffected
                self.c.send(type="attach", kind="fake", name="t", folder=self.e.work, trusted=True)
                self.assertEqual(self.c.until("agent")["kind"], "fake", how)
                self.c.send(type="detach")
                self.c.until("agent", kind=None)
            finally:
                os.chmod(os.path.dirname(self.path), 0o700)
        os.unlink(self.path)
        open(self.path, "w").write(good)
        os.chmod(self.path, 0o600)
        self.assertIn(kind, self.rows(), "a repaired file works again")


if __name__ == "__main__":
    unittest.main()
