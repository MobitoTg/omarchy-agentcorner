"""Milestone 3: files between two computers over the real ssh link, and the peer's refusals."""
import base64
import hashlib
import json
import os
import select
import subprocess
import sys
import time
import unittest

import harness
from harness import BIN
from test_remote import Two, PeerRefusals, Fake


def mkfile(d, name, size, seed=1):
    p = os.path.join(d, name)
    data = hashlib.sha256(str(seed).encode()).digest() * (size // 32 + 1)
    open(p, "wb").write(data[:size])
    return p, hashlib.sha256(data[:size]).hexdigest()


def inbox(env):
    d = os.path.join(env.work, ".agentcorner-inbox")
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def downloads(env):
    d = os.path.join(env.home, "downloads")
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def ispart(n):
    return n.startswith(".part") or (n.startswith(".agentcorner-") and n.endswith(".part"))


def parts(env):
    return [n for n in inbox(env) + downloads(env) if ispart(n)]


class Up(Two):
    def test_b_to_a_checksum_and_agent_reads_it(self):
        self.join()
        p, h = mkfile(self.b.work, "data.bin", 300_000)
        mid = f"u{time.time_ns()}"
        self.cb.send(type="send", id=mid, text="here is the data", files=[p])
        m = self.wait_text(self.cb, f"You said: here is the data | read data.bin:{h}", timeout=20)
        self.assertIsNotNone(m)
        self.assertEqual(inbox(self.a), ["data.bin"])
        self.assertEqual(hashlib.sha256(open(os.path.join(self.a.work, ".agentcorner-inbox", "data.bin"), "rb").read()).hexdigest(), h)
        self.assertEqual(parts(self.a), [])
        self.assertEqual(self.users(self.a).count("here is the data"), 1)

    def test_same_name_twice_gets_new_name(self):
        self.join()
        p, h = mkfile(self.b.work, "d.txt", 1000)
        for t in ("one", "two"):
            self.cb.send(type="send", id=f"u{time.time_ns()}", text=t, files=[p])
            self.assertIsNotNone(self.wait_text(self.cb, f"You said: {t} | read d.txt:{h}" if t == "one" else f"You said: {t} | read d 2.txt:{h}", timeout=20))
        self.assertEqual(inbox(self.a), ["d 2.txt", "d.txt"])

    def test_refused_names_never_leave_b(self):
        self.join()
        p = os.path.join(self.b.work, ".env")
        open(p, "w").write("K=1")
        self.cb.send(type="send", id="s1", text="secret", files=[p])
        e = self.cb.until("error")
        self.assertEqual(e["code"], "file_refused")
        self.assertIn("secret", e["text"])
        # like a local send: the refused file is left out, the text still goes, and nothing lands in the inbox
        self.assertIsNotNone(self.wait_text(self.cb, "You said: secret"))
        self.assertEqual(inbox(self.a), [])

    def test_edit_after_send_does_not_change_it(self):
        self.join()
        self.a.kill()
        self.cb.until("link", state="offline")
        p, h = mkfile(self.b.work, "held.bin", 50_000, seed=7)
        mid = f"u{time.time_ns()}"
        self.cb.send(type="send", id=mid, text="later", files=[p])
        self.cb.until("outbox")
        held = os.path.join(self.b.home, "state", "remote", "held", mid)
        self.assertTrue(os.path.isdir(held), os.listdir(os.path.join(self.b.home, "state", "remote")))
        open(p, "wb").write(b"changed")
        self.a.start()
        m = self.wait_text(self.cb, f"You said: later | read held.bin:{h}", timeout=40)
        self.assertIsNotNone(m)
        time.sleep(0.5)
        self.assertEqual(self.users(self.a).count("later"), 1)
        self.assertFalse(os.path.exists(held))

    def test_offline_files_and_texts_arrive_in_order_once(self):
        self.join()
        self.a.kill()
        self.cb.until("link", state="offline")
        p1, h1 = mkfile(self.b.work, "one.bin", 20_000, 1)
        p2, h2 = mkfile(self.b.work, "two.bin", 20_000, 2)
        self.cb.send(type="send", id="o1", text="first", files=[p1])
        self.cb.send(type="send", id="o2", text="second", files=[p2])
        self.cb.until("outbox")
        self.a.start()
        self.assertIsNotNone(self.wait_text(self.cb, f"You said: second | read two.bin:{h2}", timeout=40))
        self.assertEqual(self.users(self.a), ["first", "second"])
        self.assertEqual(inbox(self.a), ["one.bin", "two.bin"])

    def test_unsend_removes_held_copy(self):
        self.join()
        self.a.kill()
        self.cb.until("link", state="offline")
        p, _ = mkfile(self.b.work, "gone.bin", 10_000)
        self.cb.send(type="send", id="g1", text="oops", files=[p])
        self.cb.until("outbox")
        held = os.path.join(self.b.home, "state", "remote", "held", "g1")
        self.assertTrue(os.path.isdir(held))
        self.cb.send(type="outbox_cancel", id="g1")
        time.sleep(0.7)
        self.assertFalse(os.path.exists(held))
        self.a.start()
        time.sleep(4)
        self.assertEqual(self.users(self.a), [])
        self.assertEqual(inbox(self.a), [])

    def test_outbox_cap(self):
        self.b.env["AGENTCORNER_HELD_CAP"] = "100000"
        self.b.kill()
        self.b.start()
        self.join()
        self.a.kill()
        self.cb.until("link", state="offline")
        p, _ = mkfile(self.b.work, "big.bin", 70_000)
        self.cb.send(type="send", id="c1", text="a", files=[p])
        self.cb.until("outbox")
        self.cb.send(type="send", id="c2", text="b", files=[p])
        e = self.cb.until("error")
        self.assertEqual(e["code"], "file_refused")
        self.assertIn("big.bin", e["text"])
        self.assertEqual(len(os.listdir(os.path.join(self.b.home, "state", "remote", "held"))), 1)

    def test_link_cut_mid_upload_leaves_nothing_and_retry_is_once(self):
        self.join()
        p, h = mkfile(self.b.work, "huge.bin", 40_000_000)
        mid = "cut1"
        self.cb.send(type="send", id=mid, text="cutme", files=[p])
        end = time.time() + 15
        while time.time() < end and not any(ispart(n) for n in inbox(self.a)):
            time.sleep(0.02)
        self.a.kill()
        self.assertEqual(self.users(self.a).count("cutme"), 0)
        self.a.start()
        self.assertIsNotNone(self.wait_text(self.cb, f"You said: cutme | read huge.bin:{h}", timeout=60))
        time.sleep(0.5)
        self.assertEqual(self.users(self.a).count("cutme"), 1)
        self.assertEqual(inbox(self.a), ["huge.bin"])
        self.assertEqual(parts(self.a), [])


class Down(Two):
    def row_message(self):
        """Ask the fake agent for files; returns (message id, row index of report.txt)."""
        self.join()
        self.say(self.cb, "please makefile")
        m = self.wait_text(self.cb, "I made report.txt and run.sh.", timeout=15)
        self.assertIsNotNone(m)
        return m

    def test_get_copy_saves_checked_never_overwrites(self):
        m = self.row_message()
        rows = [f for f in (m.get("files") or [])]
        self.assertTrue(rows, m)
        i = next(i for i, f in enumerate(rows) if f["name"] == "report.txt")
        h = hashlib.sha256(open(os.path.join(self.a.work, "report.txt"), "rb").read()).hexdigest()
        for want in ("report.txt", "report 2.txt"):
            self.cb.send(type="get_copy", mid=m["id"], idx=i)
            st = self.cb.until("copy_state", state="done")
            self.assertEqual(st["name"], want)
        self.assertEqual(downloads(self.b), ["report 2.txt", "report.txt"])
        for n in downloads(self.b):
            self.assertEqual(hashlib.sha256(open(os.path.join(self.b.home, "downloads", n), "rb").read()).hexdigest(), h)
        self.assertEqual(parts(self.b), [])

    def test_changed_file_is_refused(self):
        m = self.row_message()
        i = next(i for i, f in enumerate(m["files"]) if f["name"] == "report.txt")
        os.unlink(os.path.join(self.a.work, "report.txt"))
        self.cb.send(type="get_copy", mid=m["id"], idx=i)
        st = self.cb.until("copy_state", state="failed")
        self.assertTrue(st.get("reason"))
        self.assertEqual(downloads(self.b), [])

    def test_link_cut_mid_download(self):
        self.join()
        big, h = mkfile(self.a.work, "bigfile.bin", 60_000_000)
        self.say(self.cb, "look at bigfile.bin")
        m = self.wait_text(self.cb, "You said: look at bigfile.bin", timeout=15)
        self.assertTrue(m and m.get("files"), m)
        i = next(i for i, f in enumerate(m["files"]) if f["name"] == "bigfile.bin")
        self.cb.send(type="get_copy", mid=m["id"], idx=i)
        d = os.path.join(self.b.home, "downloads")
        end = time.time() + 15
        while time.time() < end and not any(ispart(n) for n in (os.listdir(d) if os.path.isdir(d) else [])):
            time.sleep(0.005)
        self.assertTrue(any(ispart(n) for n in downloads(self.b)), "download finished before the cut")
        self.a.kill()
        st = self.cb.get(lambda m: m.get("type") == "copy_state" and m.get("state") == "failed", 40)
        self.assertTrue(st)
        self.assertEqual(downloads(self.b), [])


class Old(unittest.TestCase):
    """A has the M2 plugin: its snapshot has no files flag and it would refuse the new calls."""
    setUp, mode, join = Fake.setUp, Fake.mode, Fake.join     # the stand-in ssh, without Fake's own tests

    def test_file_message_is_refused_with_clear_words_and_text_not_sent(self):
        self.mode("drop")
        self.join()
        self.c.until("link", state="online")
        p, _ = mkfile(self.b.work, "f.bin", 1000)
        self.c.send(type="send", id="old1", text="with file", files=[p])
        e = self.c.until("error")
        self.assertEqual(e["code"], "proto_old")
        self.assertIn("Update", e["text"])
        time.sleep(1)
        seen = open(os.path.join(self.d, "seen")).read()
        self.assertNotIn("with file", seen)
        self.assertEqual(os.listdir(os.path.join(self.b.home, "state", "remote", "held")) if os.path.isdir(os.path.join(self.b.home, "state", "remote", "held")) else [], [])

    def test_plain_text_still_goes(self):
        self.mode("drop")
        self.join()
        self.c.until("link", state="online")
        self.c.send(type="send", id="old2", text="just text", files=[])
        time.sleep(1)
        self.assertIn("just text", open(os.path.join(self.d, "seen")).read())


class Refusals(PeerRefusals):
    def up(self, p, name="x.bin", size=10, sha="0" * 64, uid="a1"):
        return self.ask(p, type="upload", uid=uid, name=name, size=size, sha256=sha)

    def test_new_calls_are_the_only_additions(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        for m in (dict(type="held"), dict(type="held_cancel", id="x"), dict(type="get_copy", mid="a", idx=0),
                  dict(type="send_file", dev="x", path="/etc/passwd"), dict(type="open", idx=0)):
            out = self.ask(p, **m)
            self.assertTrue(out and out[-1].get("code") in ("peer_refused", "bad_type"), (m, out))

    def test_upload_hash_mismatch(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        data = b"hello world"
        out = self.up(p, size=len(data), sha="1" * 64)
        self.assertEqual(out[-1]["type"], "upload_ready", out)
        p.stdin.write((json.dumps(dict(type="chunk", d=base64.b64encode(data).decode())) + "\n").encode())
        p.stdin.flush()
        out = self.ask(p, type="end")
        self.assertEqual(out[-1].get("code"), "bad_checksum", out)
        self.assertEqual(inbox(self.a), [])

    def test_oversize_stream_stops_at_claimed_size(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        data = b"x" * 100
        out = self.up(p, size=10, sha=hashlib.sha256(b"x" * 10).hexdigest())
        self.assertEqual(out[-1]["type"], "upload_ready", out)
        out = self.ask(p, type="chunk", d=base64.b64encode(data).decode())
        self.assertTrue(out and out[-1]["type"] == "error", out)
        self.assertEqual(parts(self.a), [])
        self.assertEqual(inbox(self.a), [])

    def test_good_upload_is_checked_and_placed(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        data = b"hello world"
        out = self.up(p, name="hi.txt", size=len(data), sha=hashlib.sha256(data).hexdigest())
        self.assertEqual(out[-1]["type"], "upload_ready", out)
        self.ask(p, type="chunk", d=base64.b64encode(data).decode())
        out = self.ask(p, type="end")
        self.assertEqual(out[-1]["type"], "upload_ok", out)
        self.assertEqual(open(os.path.join(self.a.work, ".agentcorner-inbox", "hi.txt"), "rb").read(), data)

    def test_bad_names_and_paths(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        ok = hashlib.sha256(b"abc").hexdigest()
        for n in (".env", "id_rsa", "x.pem", ".env.local"):
            out = self.up(p, name=n, size=3, sha=ok)
            self.assertNotEqual(out[-1]["type"], "upload_ready", (n, out))
        for n in ("../../escape.txt", "/etc/cron.d/x", "a/b/c.txt", "..\\..\\w.txt"):
            out = self.up(p, name=n, size=3, sha=ok, uid="p" + str(abs(hash(n))))
            if out[-1]["type"] == "upload_ready":
                self.ask(p, type="chunk", d=base64.b64encode(b"abc").decode())
                self.ask(p, type="end")
        self.assertFalse(os.path.exists(os.path.join(self.a.work, "escape.txt")))
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.a.work), "escape.txt")))
        self.assertFalse(os.path.exists("/etc/cron.d/x"))
        for n in inbox(self.a):
            self.assertNotIn("/", n)

    def test_bad_sizes(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        ok = hashlib.sha256(b"").hexdigest()
        for s in (-1, 100 * 1024 * 1024 + 1, "x", None, 1.5):
            out = self.up(p, size=s, sha=ok)
            self.assertNotEqual(out[-1]["type"], "upload_ready", (s, out))
        out = self.up(p, size=3, sha="zz")
        self.assertNotEqual(out[-1]["type"], "upload_ready", out)

    def test_chunk_without_upload(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        out = self.ask(p, type="chunk", d="AAAA")
        self.assertEqual(out[-1].get("code"), "no_upload", out)

    def test_dropped_peer_midway_leaves_no_part(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        out = self.up(p, size=100, sha="2" * 64)
        self.assertEqual(out[-1]["type"], "upload_ready", out)
        self.ask(p, type="chunk", d=base64.b64encode(b"x" * 50).decode())
        p.kill()
        p.wait()
        time.sleep(1)
        self.assertEqual(parts(self.a), [])

    def test_fetch_of_non_row_refused(self):
        self.join()
        self.say(self.cb, "please makefile")
        self.wait_text(self.cb, "I made report.txt and run.sh.", timeout=15)
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        for m in (dict(type="fetch", mid="nope", idx=0), dict(type="fetch", mid="x", idx=-1),
                  dict(type="fetch", mid="x", idx="../../etc/passwd"), dict(type="fetch", mid=None, idx=None),
                  dict(type="fetch", path="/etc/passwd"), dict(type="fetch", mid="x", idx=0, path="/etc/passwd")):
            out = self.ask(p, **m)
            self.assertTrue(out and out[-1]["type"] == "error", (m, out))
            self.assertFalse(any(x["type"] == "file" for x in out), (m, out))

    def test_snapshot_rows_have_no_paths(self):
        self.join()
        self.say(self.cb, "please makefile")
        self.wait_text(self.cb, "I made report.txt and run.sh.", timeout=15)
        p = self.raw_peer()
        out = self.ask(p, type="hello", proto=1)
        s = json.dumps(out)
        self.assertNotIn(self.a.work, s)
        self.assertIn('"files": 1', s.replace('"files":1', '"files": 1'))



def b64(b):
    return base64.b64encode(b).decode()


class Retry(Two):
    """Answers that may pass are retried with the message kept; ones that never change mark it Not sent."""

    def outbox_file(self):
        p = os.path.join(self.b.home, "state", "remote", "outbox.json")
        return json.load(open(p)) if os.path.exists(p) else []

    def test_passing_refusal_is_retried_and_message_kept(self):
        self.join()
        self.a.kill()
        now = time.time()
        # A's inbox holds as many unused uploads as it will take, so every upload gets inbox_full for now.
        table = {f"old{i}.0": {"dest": "/nonexistent", "size": 1, "sha": "0" * 64, "t": now} for i in range(40)}
        os.makedirs(os.path.join(self.a.home, "state"), exist_ok=True)
        json.dump(table, open(os.path.join(self.a.home, "state", "uploads.json"), "w"))
        self.a.env["AGENTCORNER_UPLOAD_KEEP"] = "4"         # ... which expire in 4 seconds
        self.a.start()
        p, h = mkfile(self.b.work, "r.bin", 5000, 3)
        self.cb.send(type="send", id="rt1", text="keep me", files=[p])
        time.sleep(2.5)
        o = [o for o in self.outbox_file() if o["id"] == "rt1"]
        self.assertTrue(o and not o[0].get("failed"), o)       # still waiting, not given up
        self.assertEqual(self.users(self.a), [])
        self.assertIsNotNone(self.wait_text(self.cb, f"You said: keep me | read r.bin:{h}", timeout=40))
        time.sleep(0.5)
        self.assertEqual(self.users(self.a).count("keep me"), 1)

    def test_permanent_refusal_is_not_sent_and_does_not_block(self):
        self.join()
        self.a.kill()
        self.cb.until("link", state="offline")
        p, _ = mkfile(self.b.work, "lost.bin", 4000, 5)
        self.cb.send(type="send", id="pf1", text="first", files=[p])
        self.cb.until("outbox")
        os.unlink(os.path.join(self.b.home, "state", "remote", "held", "pf1", "0"))      # the saved copy goes missing
        self.cb.send(type="send", id="pf2", text="second")
        self.a.start()
        self.assertIsNotNone(self.wait_text(self.cb, "You said: second", timeout=40))
        self.assertEqual(self.users(self.a), ["second"])
        self.cb.send(type="hello", proto=1)
        ob = self.cb.until("snapshot")
        it = [i for i in ob["outbox"] if i["id"] == "pf1"][0]
        self.assertEqual(it["state"], "failed")
        self.assertTrue(it["reason"])
        self.assertEqual([o["id"] for o in self.outbox_file()], ["pf1"])         # kept, and saved as failed
        self.assertTrue(self.outbox_file()[0].get("failed"))
        time.sleep(7)                                                              # never retried
        self.assertEqual(self.users(self.a), ["second"])
        self.cb.send(type="outbox_cancel", id="pf1")                               # it can still be unsent
        time.sleep(0.7)
        self.assertEqual(self.outbox_file(), [])
        self.assertFalse(os.path.exists(os.path.join(self.b.home, "state", "remote", "held", "pf1")))

    def test_orphan_held_folder_is_cleared_at_start(self):
        self.join()
        d = os.path.join(self.b.home, "state", "remote", "held", "nobody")
        os.makedirs(d)
        open(os.path.join(d, "0"), "w").write("x")
        self.b.kill()
        self.b.start()
        self.assertFalse(os.path.exists(d))


class Lifetimes(PeerRefusals):
    """Uploads on A: unused ones expire, quiet ones are dropped."""

    def up(self, p, name="x.bin", data=b"abc", uid="a1"):
        return self.ask(p, type="upload", uid=uid, name=name, size=len(data), sha256=hashlib.sha256(data).hexdigest())

    def put(self, name, data, uid):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        self.assertEqual(self.up(p, name, data, uid)[-1]["type"], "upload_ready")
        self.ask(p, type="chunk", d=b64(data))
        self.assertEqual(self.ask(p, type="end")[-1]["type"], "upload_ok")
        p.kill()

    def restart(self, **env):
        self.a.kill()
        self.a.env.update(env)
        self.a.start()

    def trigger(self):
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        self.up(p, "zz.bin", b"z", "zz1")
        p.kill()

    def test_unused_upload_expires_but_a_replaced_file_stays(self):
        self.restart(AGENTCORNER_UPLOAD_KEEP="2")
        self.put("a.txt", b"mine", "k1.0")
        self.put("b.txt", b"mine too", "k2.0")
        box = os.path.join(self.a.work, ".agentcorner-inbox")
        os.unlink(os.path.join(box, "b.txt"))                     # someone put their own file under that name
        open(os.path.join(box, "b.txt"), "w").write("theirs")
        time.sleep(3)
        self.trigger()
        self.assertFalse(os.path.exists(os.path.join(box, "a.txt")))
        self.assertEqual(open(os.path.join(box, "b.txt")).read(), "theirs")

    def test_a_quiet_upload_frees_its_slot(self):
        self.restart(AGENTCORNER_UPLOAD_IDLE="6")
        held = []
        for i in range(4):
            p = self.raw_peer()
            self.ask(p, type="hello", proto=1)
            self.assertEqual(self.up(p, uid=f"q{i}")[-1]["type"], "upload_ready")
            held.append(p)
        p = self.raw_peer()
        self.ask(p, type="hello", proto=1)
        self.assertEqual(self.up(p, uid="q9")[-1].get("code"), "busy")
        time.sleep(7)
        self.assertEqual(self.up(p, uid="q9")[-1]["type"], "upload_ready")
        self.assertEqual(len(parts(self.a)), 1)           # only the live one; the quiet four left nothing


class Writes(unittest.TestCase):
    def test_write_all_finishes_short_writes_and_fails_on_none(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "helper", "lib"))
        import transfer
        real, got = os.write, []
        os.write = lambda fd, b: (got.append(bytes(b[:3])), len(b[:3]))[1]
        try:
            transfer.write_all(1, b"abcdefgh")
            self.assertEqual(b"".join(got), b"abcdefgh")
            os.write = lambda fd, b: 0
            with self.assertRaises(OSError):
                transfer.write_all(1, b"abc")
        finally:
            os.write = real


class Trickle(unittest.TestCase):
    def test_a_copy_that_trickles_in_is_ended(self):
        import asyncio
        import tempfile
        import transfer
        prog = ("import json,sys,time\n"
                "sys.stdin.readline()\n"
                "print(json.dumps({'type':'file','name':'a.bin','size':10**6,'sha256':'0'*64}),flush=True)\n"
                "while True:\n time.sleep(.1); print(json.dumps({'type':'chunk','d':'YQ=='}),flush=True)\n")
        os.environ["AGENTCORNER_COPY_TOTAL"] = "1"
        try:
            with tempfile.TemporaryDirectory(prefix="lp-trickle-") as d:
                t = time.monotonic()
                r = asyncio.run(transfer.download([sys.executable, "-c", prog], "m", 0, d))
                self.assertEqual(r[0], "net")
                self.assertLess(time.monotonic() - t, 15)
                self.assertEqual(os.listdir(d), [])
        finally:
            del os.environ["AGENTCORNER_COPY_TOTAL"]


class NoLinks(unittest.TestCase):
    def test_place_without_hard_links_never_overwrites_and_leaves_no_part(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "helper", "lib"))
        import openfile, tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        real = os.link
        os.link = lambda *a, **k: (_ for _ in ()).throw(PermissionError(1, "no links here"))
        try:
            open(os.path.join(d, "x.txt"), "w").write("old")
            for body, want in (("one", "x 2.txt"), ("two", "x 3.txt")):
                part = os.path.join(d, ".part-1")
                open(part, "w").write(body)
                self.assertEqual(os.path.basename(openfile.place(part, d, "x.txt")), want)
            self.assertEqual(open(os.path.join(d, "x.txt")).read(), "old")
            self.assertEqual(open(os.path.join(d, "x 3.txt")).read(), "two")
            self.assertEqual(sorted(os.listdir(d)), ["x 2.txt", "x 3.txt", "x.txt"])
            self.assertEqual(oct(os.stat(os.path.join(d, "x 2.txt")).st_mode & 0o777), "0o600")
        finally:
            os.link = real


class _Concurrent:       # the test is added to Down below, so the others in it are not run twice
    def test_two_copies_at_once_do_not_collide(self):
        m1 = self.row_message()
        self.say(self.cb, "please makefile again")
        m2 = self.wait_text(self.cb, "I made report.txt and run.sh.", timeout=15)      # its own message id
        self.assertIsNotNone(m2)
        ids = {m1["id"], m2["id"]}
        self.assertEqual(len(ids), 2, ids)
        h = hashlib.sha256(open(os.path.join(self.a.work, "report.txt"), "rb").read()).hexdigest()
        for m in (m1, m2):
            self.cb.send(type="get_copy", mid=m["id"], idx=next(i for i, f in enumerate(m["files"]) if f["name"] == "report.txt"))
        for _ in range(2):
            self.assertTrue(self.cb.get(lambda m: m.get("type") == "copy_state" and m.get("state") == "done", 20))
        self.assertEqual(downloads(self.b), ["report 2.txt", "report.txt"])
        for n in downloads(self.b):
            self.assertEqual(hashlib.sha256(open(os.path.join(self.b.home, "downloads", n), "rb").read()).hexdigest(), h)
        self.assertEqual(parts(self.b), [])


Down.test_two_copies_at_once_do_not_collide = _Concurrent.test_two_copies_at_once_do_not_collide


if __name__ == "__main__":
    unittest.main()
