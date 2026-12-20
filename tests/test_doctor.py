import json
import os
import shutil
import tempfile
import unittest

from harness import Env, ROOT


def shim(d, name, body):
    p = os.path.join(d, name)
    with open(p, "w") as f:
        f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(p, 0o755)


class Doctor(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.shims = tempfile.mkdtemp(prefix="lp-shims-")
        # Only the shims are on PATH. The driver is run by absolute python path.
        self.e.env["PATH"] = self.shims

    def tearDown(self):
        self.e.cleanup()
        shutil.rmtree(self.shims, ignore_errors=True)

    def test_nothing_installed(self):
        r = self.e.run("doctor")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, "")
        self.assertIn("installed no", r.stdout)
        self.assertIn("Tailscale\n  installed no, state not_installed", r.stdout)
        self.assertIn("fake: installed yes", r.stdout)

    def claude(self, version="2.1.346", logged_in="true"):
        shim(self.shims, "claude",
             f'case "$1" in --version) echo "{version} (Claude Code)";; auth) echo \'{{"loggedIn": {logged_in}, "email": "x@example.com"}}\';; esac')

    def ts(self, backend, peers="{}"):
        shim(self.shims, "tailscale", f"echo '{json.dumps({'BackendState': backend})[:-1]}, \"Peer\": {peers}}}'")

    def test_agent_states(self):
        self.claude()
        out = self.e.run("doctor").stdout
        self.assertIn("claude: installed yes, signed in yes, version 2.1.346, supported yes", out)
        self.claude(logged_in="false")
        self.assertIn("signed in no", self.e.run("doctor").stdout)
        self.claude(version="2.0.1")
        out = self.e.run("doctor").stdout
        self.assertIn("supported no (needs 2.1.346 or newer)", out)
        self.assertNotIn("example.com", out)

    def test_tailscale_states(self):
        for backend, peers, want in [("Running", '{"a": {"Online": true}, "b": {"Online": false}}', "state running, other devices online 1"),
                                     ("Running", "{}", "state running, other devices online 0"),
                                     ("Stopped", "{}", "state stopped"),
                                     ("NeedsLogin", "{}", "state signed_out")]:
            self.ts(backend, peers)
            self.assertIn(want, self.e.run("doctor").stdout, backend)

    def test_unknown_signin_when_probe_breaks(self):
        shim(self.shims, "claude", "echo garbage; exit 1")
        out = self.e.run("doctor").stdout
        self.assertIn("claude: installed yes, signed in unknown, version unknown", out)

    def test_shared_code_names_no_agent(self):
        bad = []
        for sub in ("helper/lib", "helper"):
            d = os.path.join(ROOT, sub)
            for n in os.listdir(d):
                p = os.path.join(d, n)
                if os.path.isfile(p):
                    with open(p) as f:
                        if "claude" in f.read().lower():
                            bad.append(p)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
