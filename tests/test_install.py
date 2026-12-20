"""Install, run, restart and uninstall from the built bundle, in a throwaway HOME.
Omarchy's own plugin commands run for real; only the four things that would reach the live session are
stood in for: `omarchy-shell` (the running shell), `omarchy-restart-shell`, `systemd-run` and `systemctl` (the shared user manager).
Needs `omarchy` on this machine; skipped otherwise."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from harness import ROOT, Client

FAKE = os.path.join(ROOT, "tests", "fakes", "acp-agent")
ID = "mbito.agentcorner"
STUBS = {
    "omarchy-shell": r'''#!/bin/bash
S=$STUB_STATE; touch $S/enabled
C=$HOME/.config/omarchy/shell.json
case "$2" in
  ping) echo ping >> $S/pings; [[ ! -e $S/dead ]] || exit 1 ;;
  rescanPlugins) [[ ! -e $S/rescan_fails ]] || exit 1 ;;
  listPlugins) omarchy-plugin-catalog | jq -c --rawfile en $S/enabled 'map(. + {enabled: (.id as $i | ($en | split("\n") | index($i)) != null)})' ;;
  enablePlugin)
    echo "$4" >> $S/places
    if [[ -e $S/enable_fails ]]; then rm $S/enable_fails; echo "not ready"; exit 0; fi
    echo "$3" >> $S/enabled; echo "{\"bar\":{\"layout\":{\"right\":[\"x\",{\"id\":\"$3\"}]}}}" > $C; echo ok ;;
  setPluginEnabled) grep -vx "$3" $S/enabled > $S/e2; mv $S/e2 $S/enabled; echo ok ;;
  *) echo "unexpected omarchy-shell $*" >> $S/unexpected ;;
esac
''',
    "omarchy-restart-shell": r'''#!/bin/bash
echo restart >> $STUB_STATE/restarts
[[ ! -e $STUB_STATE/locked ]] || { echo "Refusing to restart Omarchy shell while the session is locked." >&2; exit 1; }
[[ ! -e $STUB_STATE/forgets ]] || { rm $STUB_STATE/forgets; : > $STUB_STATE/enabled; }
''',
    # Runs the command in the background, like a transient unit would, and remembers its pid.
    "systemd-run": r'''#!/bin/bash
while [[ $1 == --* ]]; do shift; done
setsid "$@" </dev/null >/dev/null 2>&1 &
echo $! > $STUB_STATE/unit.pid
''',
    "systemctl": r'''#!/bin/bash
echo "$*" >> $STUB_STATE/systemctl.log
pid=$(cat $STUB_STATE/unit.pid 2>/dev/null) || exit 3
case "$2" in
  is-active) kill -0 "$pid" 2>/dev/null ;;
  stop) kill "$pid"; sleep 0.5 ;;
esac
''',
}


@unittest.skipUnless(shutil.which("omarchy-plugin-add"), "Omarchy is not installed")
class Install(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run([os.path.join(ROOT, "packaging", "build-bundle.sh")], check=True, capture_output=True)
        cls.bundle = os.path.join(ROOT, "dist", "agentcorner-0.1.0.tar.gz")

    def setUp(self):
        self.t = tempfile.mkdtemp(prefix="lp-inst-")
        self.addCleanup(shutil.rmtree, self.t, ignore_errors=True)
        t = self.t
        for d in ("home", "stubs", "state", "run", "work"):
            os.mkdir(os.path.join(t, d), 0o700)
        for n, body in STUBS.items():
            p = os.path.join(t, "stubs", n)
            open(p, "w").write(body)
            os.chmod(p, 0o755)
        subprocess.run(["tar", "xzf", self.bundle, "-C", t], check=True)
        self.b = os.path.join(t, "agentcorner-0.1.0")
        h = os.path.join(t, "home")
        self.env = {**os.environ, "HOME": h, "XDG_CONFIG_HOME": h + "/.config", "XDG_STATE_HOME": h + "/.local/state",
                    "XDG_DATA_HOME": h + "/.local/share", "XDG_CACHE_HOME": h + "/.cache",
                    "XDG_RUNTIME_DIR": t + "/run", "STUB_STATE": t + "/state", "AGENTCORNER_BAR_WAIT": "2",
                    "PATH": t + "/stubs:" + os.environ["PATH"]}
        self.env.pop("AGENTCORNER_HOME", None)
        self.plug = h + "/.config/omarchy/plugins/" + ID
        self.pids = []
        self.addCleanup(self.stop_service)

    def stop_service(self):
        try:
            os.kill(int(open(self.t + "/state/unit.pid").read()), 15)
        except (OSError, ValueError):
            pass

    def sh(self, script, *args, env=None):
        return subprocess.run([self.b + "/" + script, *args], env=env or self.env, capture_output=True, text=True,
                              timeout=60)

    def test_missing_requirement_is_named_and_nothing_changes(self):
        bare = self.t + "/bare"
        os.mkdir(bare)
        for n in ("bash", "dirname", "python3", "git", "omarchy"):
            os.symlink(shutil.which(n), f"{bare}/{n}")
        for n in ("omarchy-shell", "systemd-run"):
            os.symlink(f"{self.t}/stubs/{n}", f"{bare}/{n}")       # no jq on this PATH
        r = self.sh("install.sh", env={**self.env, "PATH": bare})
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("jq", r.stderr)
        self.assertFalse(os.path.exists(self.plug))

    def test_old_omarchy_is_named_and_nothing_changes(self):
        real = shutil.which("omarchy")
        for have, ok in (("4.5.2-1", False), ("4.6.0-3", False), ("4.6.1-1", True), ("4.10.0-1", True), ("dev (abc123)", True)):
            with self.subTest(have=have):
                d = tempfile.mkdtemp(dir=self.t)
                with open(d + "/omarchy", "w") as f:
                    f.write(f'#!/bin/bash\n[[ $1 == version ]] && {{ echo "{have}"; exit 0; }}\nexec {real} "$@"\n')
                os.chmod(d + "/omarchy", 0o755)
                r = self.sh("install.sh", "--no-enable", env={**self.env, "PATH": d + ":" + self.env["PATH"]})
                if ok:
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue(os.path.exists(self.plug))
                    self.assertEqual(self.sh("uninstall.sh").returncode, 0)
                else:
                    self.assertEqual(r.returncode, 1, r.stderr)
                    self.assertIn("Omarchy 4.6.1 or later", r.stderr)
                    self.assertFalse(os.path.exists(self.plug))

    def test_refuses_an_unrelated_plugin_with_the_same_folder(self):
        os.makedirs(self.plug)
        open(self.plug + "/manifest.json", "w").write(json.dumps({"id": "someone.else"}))
        r = self.sh("install.sh", "--update")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not Agent Corner", r.stderr)
        self.assertEqual(json.load(open(self.plug + "/manifest.json"))["id"], "someone.else")
        r = self.sh("uninstall.sh")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(os.path.isdir(self.plug))

    def flag(self, name):
        open(self.t + "/state/" + name, "w").close()

    def lines(self, name):
        try:
            return open(self.t + "/state/" + name).read().splitlines()
        except FileNotFoundError:
            return []

    def installed(self):
        r = self.sh("install.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.lines("restarts"), [])          # a first install leaves the bar running
        open(self.plug + "/old", "w").close()

    def test_update_restarts_the_bar_and_keeps_the_place(self):
        self.installed()
        r = self.sh("install.sh", "--update")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.plug + "/old"))
        self.assertEqual(self.lines("restarts"), ["restart"])
        self.assertEqual(json.loads(self.lines("places")[-1]), {"section": "right", "index": 1})
        self.assertIn("restarted the bar", r.stdout)
        self.assertEqual(self.lines("unexpected"), [])

    def test_turning_on_is_tried_again(self):
        self.flag("enable_fails")                              # the bar wasn't ready the first time
        r = self.sh("install.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(ID, self.lines("enabled"))
        self.flag("forgets")                                   # the bar comes back without the icon
        r = self.sh("install.sh", "--update")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(ID, self.lines("enabled"))
        self.assertEqual(json.loads(self.lines("places")[-1]), {"section": "right", "index": 1})

    def test_a_failed_rescan_does_not_stop_the_install(self):
        self.flag("rescan_fails")
        r = self.sh("install.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(ID, self.lines("enabled"))

    def test_update_while_locked_says_what_is_left(self):
        self.installed()
        self.flag("locked")
        r = self.sh("install.sh", "--update")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("One step left", r.stdout)
        self.assertNotIn("restarted the bar", r.stdout)
        self.assertIn(ID, self.lines("enabled"))

    def test_a_bar_that_does_not_answer_changes_nothing(self):
        self.installed()
        self.flag("dead")
        r = self.sh("install.sh", "--update")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Nothing was changed", r.stderr)
        self.assertEqual(self.lines("restarts"), ["restart"])  # tried once
        self.assertTrue(os.path.exists(self.plug + "/old"))

    def test_install_run_restart_uninstall(self):
        r = self.sh("install.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("added the plugin folder", r.stdout)
        self.assertTrue(os.path.isfile(self.plug + "/helper/agentcorner"))
        self.assertFalse(os.path.exists(self.plug + "/helper/drivers/fake"))
        self.assertIn(ID, open(self.t + "/state/enabled").read())
        self.assertFalse(os.path.exists(self.t + "/state/unexpected"))
        again = self.sh("install.sh")
        self.assertEqual(again.returncode, 1)
        self.assertIn("--update", again.stderr)

        # first open of the panel: `connect` starts the service (through the stand-in for systemd-run)
        conf = self.t + "/home/.config/agentcorner"
        os.makedirs(conf, 0o700)
        json.dump({"v": 1, "agents": [{"id": "acp-0123abcd", "name": "Stub", "argv": ["agent", FAKE, "plain"],
                                       "program": sys.executable}]}, open(conf + "/added.json", "w"))
        os.chmod(conf + "/added.json", 0o600)
        sock = self.t + "/run/agentcorner/sock"

        def open_panel():
            p = subprocess.Popen([sys.executable, self.plug + "/helper/agentcorner", "connect"], env=self.env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            p.stdin.write(b'{"type":"hello","proto":1}\n')
            p.stdin.flush()
            line = p.stdout.readline()
            p.terminate()
            p.wait()
            return json.loads(line)
        self.assertEqual(open_panel()["type"], "snapshot")
        pid1 = int(open(self.t + "/state/unit.pid").read())
        c = Client(sock)
        c.send(type="hello", proto=1)
        c.until("snapshot")
        c.send(type="attach", kind="acp-0123abcd", name="t", folder=self.t + "/work", trusted=True,
               accept_untested=True)
        self.assertEqual(c.get(lambda m: m.get("type") in ("agent", "error"), 20)["type"], "agent")
        c.send(type="send", id="u1", text="go", files=[])
        self.assertTrue(c.get(lambda m: m.get("type") == "state" and m.get("state") == "ready", 20))
        self.assertTrue(os.path.exists(self.t + "/work/a.txt"), "the stub agent did not write its file")
        c.close()

        os.kill(pid1, 15)                       # restart: the service goes away and comes back
        for _ in range(50):
            if not os.path.exists(sock):
                break
            time.sleep(0.1)
        self.assertEqual(open_panel()["type"], "snapshot")
        c = Client(sock)
        c.send(type="hello", proto=1)
        snap = c.until("snapshot")
        self.assertTrue(any(e.get("from") == "user" for e in snap["entries"]), "the conversation was lost")
        c.close()

        r = self.sh("uninstall.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("stopped the service", r.stdout)
        self.assertIn("/.config/agentcorner", r.stdout)
        self.assertIn("/.local/state/agentcorner", r.stdout)
        self.assertFalse(os.path.exists(self.plug))
        self.assertNotIn(ID, open(self.t + "/state/enabled").read())
        pid2 = int(open(self.t + "/state/unit.pid").read())
        self.assertFalse(os.path.exists(f"/proc/{pid2}"), "the service is still running")
        left = sorted(os.path.relpath(os.path.join(d, n), self.t + "/home") for d, ds, fs in os.walk(self.t + "/home")
                      for n in ds + fs if "agentcorner" in n.lower() or "agentcorner" in d.lower())
        self.assertTrue(all(p.startswith((".config/agentcorner", ".local/state/agentcorner")) for p in left), left)
        self.assertEqual([x for x in os.listdir(os.path.dirname(self.plug)) if "agentcorner" in x], [])

        r = self.sh("uninstall.sh", "--purge")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(conf))
        self.assertFalse(os.path.exists(self.t + "/home/.local/state/agentcorner"))


if __name__ == "__main__":
    unittest.main()
