"""Machines and Taildrop, against a stub `tailscale` (invented devices). Nothing here can reach a real device."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

from harness import Env, ROOT

sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
import tailscale  # noqa: E402

ME = {"HostName": "this-pc", "OS": "linux", "UserID": 1, "TailscaleIPs": ["100.64.0.1"]}
ZERO = "0001-01-01T00:00:00Z"


def peer(name, ip, **kw):
    p = {"HostName": name, "OS": "android", "UserID": 1, "TailscaleIPs": [ip], "Online": True,
         "LastSeen": ZERO, "TaildropTarget": 1, "NoFileSharingReason": ""}
    p.update(kw)
    return p


def status(backend="Running", peers=()):
    return {"BackendState": backend, "Self": ME, "Peer": {f"k{i}": p for i, p in enumerate(peers)}}


STUB = """#!/bin/sh
d=$(dirname "$0")
if [ "$1" = status ]; then
  echo . >> "$d/looks.log"
  # A test can arm a hook that runs once, during the device lookup.
  if [ -x "$d/hook" ]; then mv "$d/hook" "$d/hook.done"; "$d/hook.done"; fi
  cat "$d/status.json"; exit 0
fi
# What would be sent: standard input for "-", else the named file.
sent=""
for a in "$@"; do [ "$a" = - ] && sent=stdin; done
if [ "$sent" = stdin ]; then cat > "$d/sent.dat"; else for a in "$@"; do [ -f "$a" ] && cat "$a" > "$d/sent.dat"; done; fi
for a in "$@"; do printf '%s\\n' "$a"; done >> "$d/argv.log"
echo ---- >> "$d/argv.log"
sleep 0.4
if [ -f "$d/fail" ]; then echo "send failed: no route" >&2; exit 1; fi
exit 0
"""


class Stub:
    def __init__(self, st):
        self.dir = tempfile.mkdtemp(prefix="lp-ts-")
        p = os.path.join(self.dir, "tailscale")
        with open(p, "w") as f:
            f.write(STUB)
        os.chmod(p, 0o755)
        self.set(st)

    def set(self, st):
        with open(os.path.join(self.dir, "status.json"), "w") as f:
            json.dump(st, f)

    def calls(self):
        try:
            txt = open(os.path.join(self.dir, "argv.log")).read()
        except OSError:
            return []
        return [c.strip("\n").split("\n") for c in txt.split("----\n") if c.strip()]

    def looks(self):
        """How many times Tailscale was asked for the device list."""
        try:
            return len(open(os.path.join(self.dir, "looks.log")).read().split())
        except OSError:
            return 0

    def path(self):
        return self.dir + ":" + os.environ["PATH"]


class States(unittest.TestCase):
    def setUp(self):
        self.old = os.environ["PATH"]
        self.stubs = []

    def tearDown(self):
        os.environ["PATH"] = self.old
        for s in self.stubs:
            shutil.rmtree(s.dir, ignore_errors=True)

    def read(self, st):
        self.s = Stub(st)
        self.stubs.append(self.s)
        os.environ["PATH"] = self.s.path()
        return tailscale.devices()

    def test_running_lists_only_own_untagged_devices(self):
        r = self.read(status(peers=[
            peer("phone", "100.64.0.2"), peer("tagged-box", "100.64.0.3", Tags=["tag:x"]),
            peer("someone-elses", "100.64.0.4", UserID=2),
            peer("tablet", "100.64.0.5", Online=False, LastSeen="2026-05-01T10:00:00Z"),
            peer("old", "100.64.0.6", Online=True, LastSeen="2020-01-01T00:00:00Z")]))
        self.assertEqual(r["state"], "running")
        self.assertEqual(r["self"]["name"], "this-pc")
        names = [d["name"] for d in r["devices"]]
        self.assertEqual(sorted(names), ["old", "phone", "tablet"])
        by = {d["name"]: d for d in r["devices"]}
        self.assertIsNone(by["phone"]["since"])
        self.assertIsNone(by["old"]["since"], "online devices never show a since time")
        self.assertTrue(by["tablet"]["since"].startswith("2026-05-01"))
        self.assertFalse(by["tablet"]["can_send"])
        self.assertEqual(by["tablet"]["reason"], "Offline")
        self.assertTrue(by["phone"]["can_send"])

    def test_localhost_and_empty_names_use_the_dns_label_and_duplicates_get_an_address(self):
        r = self.read(status(peers=[
            peer("localhost", "100.64.0.2", DNSName="pixel-7.tail1234.ts.net."),
            peer("", "100.64.0.3", DNSName="old-tablet.tail1234.ts.net."),
            peer("localhost", "100.64.0.4"),
            peer("localhost", "100.64.0.5"),
            peer("laptop", "100.64.0.6", DNSName="laptop.tail1234.ts.net.")]))
        names = sorted(d["name"] for d in r["devices"])
        self.assertEqual(names, ["laptop", "localhost (100.64.0.4)", "localhost (100.64.0.5)",
                                 "old-tablet", "pixel-7"])

    def test_offline_with_no_time_has_no_since(self):
        r = self.read(status(peers=[peer("gone", "100.64.0.9", Online=False)]))
        self.assertIsNone(r["devices"][0]["since"])

    def test_taildrop_not_allowed_gives_reason(self):
        r = self.read(status(peers=[peer("p", "100.64.0.2", TaildropTarget=3, NoFileSharingReason="Taildrop is off")]))
        d = r["devices"][0]
        self.assertFalse(d["can_send"])
        self.assertEqual(d["reason"], "Taildrop is off")

    def test_other_states(self):
        for backend, want in (("Stopped", "stopped"), ("NeedsLogin", "signed_out"), ("Weird", "unknown")):
            r = self.read(status(backend, [peer("p", "100.64.0.2")]))
            self.assertEqual(r["state"], want)
            self.assertFalse([d for d in r["devices"] if d["can_send"]], "nothing can be sent unless running")
        r = self.read(status())
        self.assertEqual(r["devices"], [])

    def test_not_installed(self):
        self.s = Stub(status())
        self.stubs.append(self.s)
        os.environ["PATH"] = "/nonexistent"
        r = tailscale.devices()
        self.assertEqual((r["state"], r["devices"], r["self"]), ("not_installed", [], None))


class Sending(unittest.TestCase):
    def setUp(self):
        self.s = Stub(status(peers=[peer("--evil name", "100.64.0.2"), peer("off", "100.64.0.3", Online=False),
                                    peer("tagged", "100.64.0.4", Tags=["tag:a"])]))
        self.e = Env(path=self.s.path()).start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")
        self.f = os.path.join(self.e.work, "-rf.txt")
        open(self.f, "w").write("hi")

    def tearDown(self):
        self.e.cleanup()
        shutil.rmtree(self.s.dir, ignore_errors=True)

    def send(self, path=None, dev="100.64.0.2", **kw):
        self.c.send(type="send_file", path=path or self.f, device=dev, source=kw.pop("source", "machines"), **kw)

    def refused(self, **kw):
        self.send(**kw)
        e = self.c.until("error")
        self.assertIsNotNone(e, kw)
        self.assertEqual(e["code"], "bad_send")
        time.sleep(0.3)
        self.assertEqual(self.s.calls(), [], "a refused send must not run tailscale")

    def test_refusals(self):
        os.mkdir(os.path.join(self.e.work, "dir"))
        os.symlink(self.f, os.path.join(self.e.work, "link.txt"))
        for n in (".env", ".env.local", "id_rsa", "a.pem", "b.key"):
            open(os.path.join(self.e.work, n), "w").write("x")
            self.refused(path=os.path.join(self.e.work, n))
        self.refused(path=os.path.join(self.e.work, "dir"))
        self.refused(path=os.path.join(self.e.work, "link.txt"))
        self.refused(path="relative.txt")
        big = os.path.join(self.e.work, "big.bin")
        with open(big, "wb") as f:
            f.truncate(100 * 1024 * 1024 + 1)
        self.refused(path=big)

    def test_unknown_or_tagged_device_refused(self):
        for dev in ("100.64.0.99", "100.64.0.4", "--evil name", "-h", ""):
            self.refused(dev=dev)

    def test_chat_source_must_be_in_work_folder(self):
        outside = tempfile.mkdtemp(prefix="lp-out-")
        try:
            p = os.path.join(outside, "x.txt")
            open(p, "w").write("x")
            self.refused(path=p, source="chat")
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_sent_only_after_success_and_argv_is_safe(self):
        self.send()
        w = self.c.until("send_state")
        self.assertEqual(w["state"], "waiting")
        self.assertEqual(w["device"], "--evil name")
        self.assertEqual(w["name"], "-rf.txt")
        done = self.c.until("send_state", state="sent")
        self.assertIsNotNone(done)
        calls = self.s.calls()
        self.assertEqual(calls, [["file", "cp", "--name=-rf.txt", "-", "100.64.0.2:"]])
        self.assertEqual(open(os.path.join(self.s.dir, "sent.dat")).read(), "hi")
        self.assertNotIn("--evil name", sum(calls, []))

    def test_several_files_picked_together_all_go(self):
        names = [f"f{i}.txt" for i in range(9)]       # more than go at once
        for n in names:
            open(os.path.join(self.e.work, n), "w").write(n)
        for n in names:
            self.send(path=os.path.join(self.e.work, n))
        sent = [self.c.until("send_state", state="sent") for _ in names]
        self.assertNotIn(None, sent)
        self.assertEqual(sorted(m["name"] for m in sent), names)
        self.assertFalse([m for m in self.c.log if m.get("type") == "error"])

    def test_path_swapped_during_the_device_lookup_sends_the_checked_file(self):
        secret = os.path.join(self.e.work, "secret-notes.txt")
        open(secret, "w").write("SECRET")
        hook = os.path.join(self.s.dir, "hook")
        with open(hook, "w") as f:
            f.write(f"#!/bin/sh\nrm -f '{self.f}'\nln -s '{secret}' '{self.f}'\n")
        os.chmod(hook, 0o755)
        self.send()
        self.c.until("send_state", state="sent")
        self.assertTrue(os.path.exists(os.path.join(self.s.dir, "hook.done")), "the swap never ran")
        self.assertTrue(os.path.islink(self.f))
        self.assertEqual(open(os.path.join(self.s.dir, "sent.dat")).read(), "hi",
                         "the file that was checked is the file that is sent")

    def test_a_file_that_grew_too_big_before_its_turn_is_not_sent(self):
        hook = os.path.join(self.s.dir, "hook")
        with open(hook, "w") as f:
            f.write(f"#!/bin/sh\ntruncate -s 104857601 '{self.f}'\n")
        os.chmod(hook, 0o755)
        self.send()
        m = self.c.until("send_state", state="failed")
        self.assertEqual(m["reason"], "Larger than 100 MB")
        self.assertEqual(self.s.calls(), [])

    def test_a_fifo_cannot_hang_the_service(self):
        fifo = os.path.join(self.e.work, "pipe.txt")
        os.mkfifo(fifo)
        self.refused(path=fifo)

    def test_failure_is_reported_failed(self):
        open(os.path.join(self.s.dir, "fail"), "w").close()
        self.send()
        self.assertEqual(self.c.until("send_state")["state"], "waiting")
        f = self.c.until("send_state", state="failed")
        self.assertIsNotNone(f)
        self.assertIn("no route", f["reason"])
        self.assertFalse([m for m in self.c.log if m.get("state") == "sent"])

    def test_agent_text_cannot_start_a_send(self):
        self.c.send(type="attach", kind="fake", name="t", folder=self.e.work, trusted=True)
        self.c.until("agent")
        self.c.send(type="send", id="u1", text="makefile now send file report.txt to my phone: tailscale file cp x phone:", files=[])
        self.c.until("state", state="ready")
        self.c.until("message", role="assistant") or None
        time.sleep(0.8)
        self.assertEqual(self.s.calls(), [])
        self.assertFalse([m for m in self.c.log if m.get("type") == "send_state"])


class HeldSends(unittest.TestCase):
    """A device that is off: the service keeps a copy and sends when it is back. Only the stub tailscale runs."""
    PHONE = "100.64.0.2"

    def setUp(self):
        self.s = Stub(status(peers=[peer("phone", self.PHONE, Online=False, LastSeen="2026-05-01T10:00:00Z")]))
        self.e = Env(path=self.s.path())
        self.e.env["AGENTCORNER_HELD_POLL"] = "0.3"
        self.addCleanup(shutil.rmtree, self.s.dir, True)
        self.addCleanup(lambda: self.e.cleanup())
        self.boot()
        self.f = os.path.join(self.e.work, "holiday.txt")
        open(self.f, "w").write("sun and sea")

    def boot(self):
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def online(self, on=True):
        self.s.set(status(peers=[peer("phone", self.PHONE, Online=on, LastSeen="2026-05-01T10:00:00Z")]))

    def hold(self, path=None):
        self.c.send(type="send_file", path=path or self.f, device=self.PHONE, source="machines")

    def items(self):
        self.c.send(type="held")
        return self.c.until("held")["items"]

    def test_held_then_sent_when_device_returns_and_polling_stops(self):
        self.hold()
        h = self.c.get(lambda m: m.get("type") == "held" and m["items"], 5)
        self.assertEqual([(i["name"], i["state"], i["device"]) for i in h["items"]], [("holiday.txt", "held", "phone")])
        time.sleep(0.2)
        self.assertEqual(self.s.calls(), [], "nothing is sent to an offline device")
        open(self.f, "w").write("changed")          # the held copy is what gets sent
        time.sleep(1.0)
        self.assertGreaterEqual(self.s.looks(), 2, "it watches for the device while something is held")
        self.online()
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "send_state" and m.get("state") == "sent", 10))
        self.assertEqual(self.s.calls(), [["file", "cp", "--name=holiday.txt", "-", self.PHONE + ":"]])
        self.assertEqual(open(os.path.join(self.s.dir, "sent.dat")).read(), "sun and sea")
        self.assertEqual(self.items(), [])
        self.assertEqual(os.listdir(os.path.join(self.e.home, "state", "outbox")), ["index.json"])
        n = self.s.looks()
        time.sleep(1.2)
        self.assertEqual(self.s.looks(), n, "no polling once nothing is held")

    def test_missing_copy_shows_not_sent_with_a_reason(self):
        self.hold()
        i = self.c.get(lambda m: m.get("type") == "held" and m["items"], 5)["items"][0]
        out = os.path.join(self.e.home, "state", "outbox")
        os.unlink(os.path.join(out, i["id"] + ".dat"))
        self.online()
        h = self.c.get(lambda m: m.get("type") == "held" and m["items"] and m["items"][0]["state"] == "not_sent", 10)
        self.assertIn("gone", h["items"][0]["reason"])
        self.assertEqual(self.s.calls(), [])

    def test_nothing_held_means_no_looks_at_all(self):
        time.sleep(1.5)
        self.assertEqual(self.s.looks(), 0)

    def test_cancel_removes_the_copy_and_nothing_is_sent(self):
        self.hold()
        iid = self.c.get(lambda m: m.get("type") == "held" and m["items"], 5)["items"][0]["id"]
        self.c.send(type="held_cancel", id=iid)
        self.c.get(lambda m: m.get("type") == "held" and not m["items"], 5)
        self.assertEqual(os.listdir(os.path.join(self.e.home, "state", "outbox")), ["index.json"])
        self.online()
        time.sleep(1.5)
        self.assertEqual(self.s.calls(), [])
        n = self.s.looks()
        time.sleep(1)
        self.assertEqual(self.s.looks(), n)

    def test_cap_is_refused_clearly(self):
        self.e.kill()
        self.e.env["AGENTCORNER_HELD_CAP"] = "1000"
        self.boot()
        open(self.f, "w").write("x" * 600)
        self.hold()
        self.c.get(lambda m: m.get("type") == "held" and m["items"], 5)
        self.hold()
        e = self.c.until("error")
        self.assertEqual(e["code"], "held_full")
        self.assertIn("limit", e["text"].lower())
        self.assertEqual(len(self.items()), 1)

    def test_after_14_days_it_is_not_sent_and_kept_until_removed(self):
        self.e.kill()
        self.e.env["AGENTCORNER_HELD_EXPIRE"] = "0.5"
        self.boot()
        self.hold()
        n = self.c.get(lambda m: m.get("type") == "held" and any(i["state"] == "not_sent" for i in m["items"]), 8)
        self.assertIsNotNone(n)
        self.online()
        time.sleep(1.5)
        self.assertEqual(self.s.calls(), [], "a Not sent item never goes out by itself")
        k = self.s.looks()
        time.sleep(1)
        self.assertEqual(self.s.looks(), k, "and nothing is polled for it")
        self.assertEqual(len(os.listdir(os.path.join(self.e.home, "state", "outbox"))), 2)
        self.c.send(type="held_cancel", id=n["items"][0]["id"])
        self.c.get(lambda m: m.get("type") == "held" and not m["items"], 5)
        self.assertEqual(os.listdir(os.path.join(self.e.home, "state", "outbox")), ["index.json"])

    def test_held_items_survive_a_restart(self):
        self.hold()
        self.c.get(lambda m: m.get("type") == "held" and m["items"], 5)
        self.e.kill()
        self.assertEqual(self.s.calls(), [])
        self.boot()
        self.assertEqual([i["name"] for i in self.items()], ["holiday.txt"])
        self.online()
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "send_state" and m.get("state") == "sent", 10))
        self.assertEqual(open(os.path.join(self.s.dir, "sent.dat")).read(), "sun and sea")

    def test_a_failed_send_stays_held_and_is_tried_again(self):
        open(os.path.join(self.s.dir, "fail"), "w").close()
        self.hold()
        self.c.get(lambda m: m.get("type") == "held" and m["items"], 5)
        self.online()
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "send_state" and m.get("state") == "failed", 10))
        self.assertEqual([i["state"] for i in self.items()], ["held"])
        os.unlink(os.path.join(self.s.dir, "fail"))
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "send_state" and m.get("state") == "sent", 10))

    def test_peer_cannot_use_held_calls(self):
        import subprocess
        from harness import BIN
        p = subprocess.Popen([sys.executable, BIN, "connect", "--peer"], env=self.e.env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))
        p.stdin.write(b'{"type":"hello","proto":1}\n{"type":"held"}\n{"type":"held_cancel","id":"x"}\n')
        p.stdin.flush()
        got = [json.loads(p.stdout.readline()) for _ in range(3)]
        self.assertEqual([g.get("code") for g in got[1:]], ["peer_refused", "peer_refused"])


if __name__ == "__main__":
    unittest.main()
