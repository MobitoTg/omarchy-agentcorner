"""What a person sees before saying yes: all of it, or the request is refused."""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from harness import Env
from test_agents import Agent, FAKES, write
from test_service import Base

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
import secretnames  # noqa: E402

GATE = os.path.join(ROOT, "helper", "drivers", "pi-gate.ts")


class ServiceLimit(Base):
    def test_long_command_arrives_whole(self):
        self.attach()
        self.say("perm long")
        a = self.c.until("ask")
        self.assertTrue(a["detail"].endswith("END-OF-COMMAND"))
        self.assertGreater(len(a["detail"]), 3000)

    def test_too_long_is_refused_never_shortened(self):
        self.attach()
        self.say("perm huge")
        # The "ready" already in the log is from attaching; wait for the note itself, then for the turn's end.
        self.c.until("note")
        self.c.get(lambda m: m.get("type") == "state" and m.get("state") == "ready", timeout=3)
        self.assertFalse([m for m in self.c.log if m.get("type") == "ask"])
        notes = [e for e in self.c.log if e.get("type") == "note"]
        self.assertTrue(notes and "too long" in notes[0]["text"], self.c.log)
        self.assertFalse(os.path.exists(self.afile))

    def test_hidden_characters_are_spelled_out(self):
        self.attach()
        self.say("perm hidden")
        a = self.c.until("ask")
        for code in ("<U+202E>", "<U+200B>", "<U+0007>"):
            self.assertIn(code, a["detail"])
        self.assertNotIn("‮", a["detail"])


class DriverLimit:
    def _long(self, word):
        self.start()
        self.ready("please perm " + word)

    def test_long_command_arrives_whole(self):
        self._long("wide")
        a = self.c.until("ask")
        self.assertTrue(a["detail"].endswith("END-OF-COMMAND"), a["detail"][-40:])
        self.assertGreater(len(a["detail"]), 3000)

    def test_too_long_command_is_refused(self):
        self._long("huge")
        self.c.get(lambda m: m.get("type") == "note", timeout=20)
        self.assertFalse([m for m in self.c.log if m.get("type") == "ask"])
        self.assertFalse(os.path.exists(self.afile))


class PiLimit(DriverLimit, Agent):
    kind = "pi"


class OpenCodeLimit(DriverLimit, Agent):
    kind = "opencode"


@unittest.skipUnless(shutil.which("node"), "node is needed to run the gate")
class PiGateReads(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="lp-gate-")
        self.w = os.path.join(self.d, "work")
        self.o = os.path.join(self.d, "outside")
        for p in ("work/sub", "work/.ssh", "outside"):
            os.makedirs(os.path.join(self.d, p))
        for p in ("work/sub/ok.txt", "work/.env", "work/.env.local", "work/.ssh/id_rsa", "work/key.pem",
                  "outside/s.txt"):
            write(os.path.join(self.d, p), "decoy")
        os.symlink(self.o, os.path.join(self.w, "link"))
        os.symlink(os.path.join(self.o, "s.txt"), os.path.join(self.w, "sub", "tolink.txt"))

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_gate(self, calls):
        js = """
        import gate from %r;
        const h = {}; gate({ on: (n, f) => (h[n] = f) });
        const ctx = { cwd: %r, hasUI: true, ui: { notify() {}, confirm: async (t, m) => { ctx.asked = m; return false; } } };
        const res = [];
        for (const [tool, input] of %s) { ctx.asked = null; const r = await h.tool_call({toolName: tool, toolCallId: "T", input}, ctx); res.push(ctx.asked); }
        console.log(JSON.stringify(res));
        """ % (GATE, self.w, json.dumps(calls))
        r = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True, timeout=30,
                           env=os.environ)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_reads(self):
        free = [["read", {"path": "sub/ok.txt"}], ["ls", {}], ["ls", {"path": "sub"}], ["find", {"pattern": "x"}],
                ["grep", {"pattern": "x", "path": "nope/missing"}], ["read", {"path": "@sub/ok.txt"}]]
        for call, asked in zip(free, self.run_gate(free)):
            self.assertIsNone(asked, call)
        ask = [["read", {"path": os.path.join(self.o, "s.txt")}], ["read", {"path": "link/s.txt"}],
               ["read", {"path": "../outside/s.txt"}], ["read", {"path": "sub/tolink.txt"}],
               ["ls", {"path": "/"}], ["read", {"path": "~/x"}], ["find", {"pattern": "x", "path": ".."}],
               ["read", {"path": ".env"}], ["read", {"path": ".env.local"}], ["read", {"path": ".ssh/id_rsa"}],
               ["read", {"path": "key.pem"}], ["read", {"path": ".ssh/not-yet-there"}],
               ["read", {"path": "a/../../outside/s.txt"}]]
        for call, asked in zip(ask, self.run_gate(ask)):
            self.assertTrue(asked, call)

    def test_every_listed_secret_asks(self):
        calls = [["read", {"path": os.path.join(self.w, s.lstrip("/"))}] for s in secretnames.SAMPLES]
        for call, asked in zip(calls, self.run_gate(calls)):
            self.assertTrue(asked and "outside" not in asked.lower(), (call, asked))

    def test_write_shows_full_path_and_size(self):
        got = self.run_gate([["write", {"path": "new.txt", "content": "a\nb\nc\n"}]])[0]
        self.assertEqual(got, os.path.realpath(os.path.join(self.w, "new.txt")) + "\nWrites 3 lines, 6 characters")

    def test_other_fields_are_shown(self):
        got = self.run_gate([["bash", {"command": "ls", "timeout": 600, "background": True}]])[0]
        self.assertEqual(got.splitlines(), ["ls", "timeout: 600", "background: true"])

    def test_long_command_is_not_cut(self):
        cmd = "echo " + "x" * 3500 + " && END-OF-COMMAND"
        self.assertEqual(self.run_gate([["bash", {"command": cmd}]])[0], cmd)


def load_oc():
    return load_driver("opencode")


def load_driver(name):
    loader = importlib.machinery.SourceFileLoader("lp_" + name, os.path.join(ROOT, "helper", "drivers", name))
    spec = importlib.util.spec_from_loader("lp_" + name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class ClaudeSecrets(unittest.TestCase):
    def test_every_listed_secret_has_an_ask_rule(self):
        rules = load_driver("claude").ASK_RULES
        for f in secretnames.FILES:
            self.assertIn(f"Read(**/{f})", rules)
        for d in secretnames.DIRS:
            self.assertIn(f"Read(**/{d}/**)", rules)


class OpenCodeSecrets(unittest.TestCase):
    def test_every_listed_secret_asks(self):
        oc = load_oc()
        perms = [{"action": "*", "resource": "*", "effect": "allow"}] + oc.PROFILE["permissions"]
        for r in secretnames.SAMPLES:
            self.assertEqual(oc.effect(perms, "read", r), "ask", r)

    def test_profile_asks_for_secret_files(self):
        oc = load_oc()
        perms = [{"action": "*", "resource": "*", "effect": "allow"}] + oc.PROFILE["permissions"]
        for r in (".env", "a/.env.local", "/home/u/.ssh/id_rsa", "k.pem", ".gnupg/x"):
            self.assertEqual(oc.effect(perms, "read", r), "ask", r)
        for r in ("src/main.py", "notes.txt"):
            self.assertEqual(oc.effect(perms, "read", r), "allow", r)

    def test_a_profile_that_lets_secrets_through_is_refused(self):
        oc = load_oc()
        loose = [p for p in oc.PROFILE["permissions"] if p["effect"] != "ask" or p["resource"] == "*"]
        agents = json.dumps([{"name": "agentcorner", "mode": "primary", "permissions": loose}])
        self.assertIn("secret", oc.profile_problem(agents))


if __name__ == "__main__":
    unittest.main()
