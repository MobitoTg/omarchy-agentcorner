"""Trust levels (T1-T5): the service decides tested or not from where the driver lives."""
import asyncio
import os
import shutil
import socket
import sys
import tempfile
import time
import unittest

import harness
from harness import Env, ROOT

sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))

# A private script that says "I ask first", and writes a marker file the moment it starts.
SCRIPT = """#!{py}
import json, sys, os
if len(sys.argv) > 1 and sys.argv[1] == "probe":
    open({marker!r}, "w").write("probed")
    print(json.dumps({{"kind": "x", "label": "X", "installed": True, "asks": True, "asks_note": "I ask."}}))
    sys.exit(0)
open({marker!r}, "w").write("started")
for line in sys.stdin:
    m = json.loads(line)
    if m.get("type") == "hello":
        print(json.dumps({{"type": "hello", "proto": 1, "asks": True, "capabilities": []}}), flush=True)
        print(json.dumps({{"type": "state", "state": "ready", "detail": ""}}), flush=True)
    elif m.get("type") == "send":
        print(json.dumps({{"type": "accepted", "id": m["id"]}}), flush=True)
        print(json.dumps({{"type": "message", "id": "r1", "from": "agent", "text": "hi {tag}"}}), flush=True)
        print(json.dumps({{"type": "state", "state": "ready", "detail": ""}}), flush=True)
    elif m.get("type") == "shutdown":
        break
"""


class Private(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.marker = os.path.join(self.e.work, "marker")
        d = os.path.join(self.e.home, "config", "drivers")
        os.makedirs(d, mode=0o700)
        os.chmod(os.path.dirname(d), 0o700)
        self.script = os.path.join(d, "mine")
        self.put("v1")
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def put(self, tag):
        with open(self.script, "w") as f:
            f.write(SCRIPT.format(py=sys.executable, marker=self.marker, tag=tag))
        os.chmod(self.script, 0o700)

    def tearDown(self):
        self.e.cleanup()

    def attach(self, **kw):
        self.c.send(type="attach", kind="mine", name="t", folder=self.e.work, trusted=True, **kw)
        return self.c.get(lambda m: m.get("type") in ("agent", "error"), timeout=20)

    def test_t1_claiming_to_ask_gains_nothing(self):
        for kw in ({}, {"accept_untested": "true"}, {"accept_untested": 1}, {"accept_untested": False}):
            r = self.attach(**kw)
            self.assertEqual((r["type"], r.get("code")), ("error", "not_accepted"), kw)
        time.sleep(0.3)
        self.assertFalse(os.path.exists(self.marker), "the script ran before the warning was accepted")
        r = self.attach(accept_untested=True)
        self.assertEqual((r["type"], r["level"]), ("agent", "added"))
        self.c.send(type="hello", proto=1)
        self.assertEqual(self.c.until("snapshot")["agent"]["level"], "added")

    def test_t3_listed_and_not_run(self):
        self.c.send(type="check")
        s = self.c.until("setup")
        row = next(a for a in s["agents"] if a["kind"] == "mine")
        self.assertEqual((row["level"], row["source"]), ("added", "script"))
        self.assertEqual(next(a for a in s["agents"] if a["kind"] == "fake")["level"], "tested")
        time.sleep(0.3)
        self.assertFalse(os.path.exists(self.marker), "check ran a private script")

    def test_t4_changed_on_disk_nothing_starts(self):
        self.assertEqual(self.attach(accept_untested=True)["type"], "agent")
        self.c.send(type="send", id="u1", text="x", files=[])
        self.assertIn("hi v1", self.c.until("message", **{"from": "agent"})["text"])
        self.c.until("state", state="ready")
        self.c.send(type="detach")
        self.c.until("agent")
        self.assertEqual(self.attach(accept_untested=True)["type"], "agent")
        self.e.stop()                    # the driver ends with the service
        self.put("v2")
        os.unlink(self.marker)
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        c.until("snapshot")
        c.send(type="send", id="u2", text="x", files=[])
        st = c.until("state", state="setup")
        self.assertEqual(st["reason"], "changed")
        self.assertIn("no longer matches what you accepted", st["detail"])
        self.assertEqual(c.until("failed")["retry"], False)
        time.sleep(0.3)
        self.assertFalse(os.path.exists(self.marker), "a changed script was started")

    def test_old_saved_agent_without_fingerprint_is_not_started(self):
        # An agent saved before fingerprints existed counts as changed.
        self.assertEqual(self.attach(accept_untested=True)["type"], "agent")
        self.e.stop()
        import json
        p = os.path.join(self.e.home, "state", "agent.json")
        cfg = json.load(open(p))
        cfg.pop("fp")
        json.dump(cfg, open(p, "w"))
        os.unlink(self.marker)
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        c.until("snapshot")
        c.send(type="send", id="u2", text="x", files=[])
        self.assertEqual(c.until("state", state="setup")["reason"], "changed")
        self.assertFalse(os.path.exists(self.marker))

    def test_acp_prefix_script_is_ignored_and_acp_is_not_an_agent(self):
        d = os.path.dirname(self.script)
        shutil.copy(self.script, os.path.join(d, "acp-1f0c9a2b"))
        self.c.send(type="check")
        kinds = [a["kind"] for a in self.c.until("setup")["agents"]]
        self.assertNotIn("acp-1f0c9a2b", kinds)
        self.assertNotIn("acp", kinds)
        self.c.send(type="attach", kind="acp-1f0c9a2b", name="t", folder=self.e.work, trusted=True,
                    accept_untested=True)
        self.assertEqual(self.c.until("error")["code"], "no_driver")
        self.c.send(type="attach", kind="acp", name="t", folder=self.e.work, trusted=True, accept_untested=True)
        self.assertEqual(self.c.until("error")["code"], "no_driver")


class Tested(unittest.TestCase):
    """T2: a tested driver that can't confirm asking stays refused, whatever is sent."""

    def setUp(self):
        self.copy = tempfile.mkdtemp(prefix="lp-copy-")
        shutil.copytree(os.path.join(ROOT, "helper"), os.path.join(self.copy, "helper"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.old, harness.BIN = harness.BIN, os.path.join(self.copy, "helper", "agentcorner")
        self.e = Env()

    def tearDown(self):
        harness.BIN = self.old
        self.e.cleanup()
        shutil.rmtree(self.copy, ignore_errors=True)

    def edit(self, old, new):
        p = os.path.join(self.copy, "helper", "drivers", "fake")
        s = open(p).read()
        self.assertIn(old, s)
        open(p, "w").write(s.replace(old, new))

    def go(self):
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        c.until("snapshot")
        c.send(type="attach", kind="fake", name="t", folder=self.e.work, trusted=True, accept_untested=True)
        return c.get(lambda m: m.get("type") in ("agent", "error"), timeout=20), c

    def test_t2_probe_cannot_confirm(self):
        self.edit("hidden=True, asks=True,", "hidden=True, asks=False,")
        r, _ = self.go()
        self.assertEqual((r["type"], r["code"]), ("error", "cannot_confirm_asks"))

    def test_t2_hello_without_asks(self):
        self.edit('out(type="hello", proto=1, asks=True,', 'out(type="hello", proto=1,')
        r, c = self.go()
        self.assertEqual((r["type"], r["code"]), ("error", "not_asking"))
        c.send(type="hello", proto=1)
        self.assertIsNone(c.until("snapshot")["agent"])


REAL = object()


class DemoDriver(unittest.TestCase):
    def test_the_demo_driver_is_neither_listed_nor_tested_in_a_normal_run(self):
        sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
        import setup
        os.environ.pop("AGENTCORNER_DEMO", None)
        try:
            self.assertNotIn("fake", setup.list_kinds())
            self.assertIsNone(setup.driver_path("fake"))
            self.assertEqual(setup.level("fake"), "added")
            os.environ["AGENTCORNER_DEMO"] = "1"
            self.assertIn("fake", setup.list_kinds())
            self.assertEqual(setup.level("fake"), "tested")
        finally:
            os.environ["AGENTCORNER_DEMO"] = "1"


class Inside(unittest.TestCase):
    """T5: the service refuses its own unit. The unit lookup is replaced here."""

    def run_case(self, own, peer):
        import service
        home = tempfile.mkdtemp(prefix="lp-in-")
        os.environ["AGENTCORNER_HOME"] = home
        real = service.unit_of
        try:
            async def go():
                sv = service.Service()
                sv.own_unit = own
                if peer is not REAL:
                    service.unit_of = lambda pid: peer
                sp = os.path.join(home, "s")
                srv = await asyncio.start_unix_server(sv.client, path=sp)
                r, w = await asyncio.open_unix_connection(sp)
                w.write(b'{"type":"hello","proto":1}\n')
                await w.drain()
                try:
                    line = await asyncio.wait_for(r.readline(), 3)
                except ConnectionResetError:
                    line = b""                  # closed on us
                finally:
                    w.close()
                    srv.close()
                return line
            return asyncio.run(go())
        finally:
            service.unit_of = real
            os.environ.pop("AGENTCORNER_HOME", None)
            shutil.rmtree(home, ignore_errors=True)

    def test_t5(self):
        self.assertEqual(self.run_case("agentcorner.service", "agentcorner.service"), b"")
        self.assertIn(b"snapshot", self.run_case("agentcorner.service", "app-quickshell.scope"))
        # A peer whose unit can't be told is refused, not let in.
        self.assertEqual(self.run_case("agentcorner.service", None), b"")
        # Outside a agentcorner.service unit the check is off.
        self.assertIn(b"snapshot", self.run_case("session-1.scope", "session-1.scope"))
        self.assertIn(b"snapshot", self.run_case(None, None))

    def test_a_peer_outside_the_unit_still_connects_with_the_real_lookup(self):
        import service
        if service.unit_of(os.getpid()) in (None, "agentcorner.service"):
            self.skipTest("this process has no unit of its own to test with")
        self.assertIn(b"snapshot", self.run_case("agentcorner.service", REAL))

    def test_unit_of_reads_the_cgroup(self):
        import service
        self.assertIn(type(service.unit_of(os.getpid())), (str, type(None)))
        self.assertIsNone(service.unit_of("nope"))


if __name__ == "__main__":
    unittest.main()
