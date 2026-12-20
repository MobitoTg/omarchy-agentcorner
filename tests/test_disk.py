"""A disk that is full, files that are damaged, and chats that are very long.
The full disk is a file size limit put on the running service: every write then fails, as it does with no room."""
import asyncio
import json
import os
import resource
import sys
import tempfile
import time
import unittest

import harness
from harness import Env
from test_remote import Two
from test_service import Base

sys.path.insert(0, os.path.join(harness.ROOT, "helper", "lib"))
import files
import supervisor


def fill(env, full=True):
    _, hard = resource.prlimit(env.proc.pid, resource.RLIMIT_FSIZE)
    resource.prlimit(env.proc.pid, resource.RLIMIT_FSIZE, (0 if full else hard, hard))


def thread(env):
    return os.path.join(env.home, "state", "thread.jsonl")


def stored(env):
    with open(thread(env)) as f:
        rows = [json.loads(x) for x in f]
    return [r["entry"]["text"] for r in rows if r.get("e") == "entry" and r["entry"].get("type") == "message"]


class Full(Base):
    def test_chat_goes_on_and_is_saved_when_there_is_room(self):
        self.attach()
        self.say("one")
        self.c.until("message", text="You said: one")
        self.c.until("state", state="ready")
        fill(self.e)
        for t in ("two", "three"):
            self.say(t, t)
            self.assertIsNotNone(self.c.until("message", text="You said: " + t))
            self.c.until("state", state="ready")
        self.assertEqual([m["full"] for m in self.c.log if m["type"] == "disk"], [True])
        self.assertNotIn("error", [m["type"] for m in self.c.log])
        late = self.e.client()
        late.send(type="hello", proto=1)
        self.assertIs(late.until("snapshot")["disk_full"], True)
        late.close()
        self.assertNotIn("two", stored(self.e))
        fill(self.e, False)
        self.say("four", "four")
        self.c.until("message", text="You said: four")
        self.assertIn(False, [m["full"] for m in self.c.log if m["type"] == "disk"])
        self.c.until("state", state="ready")
        want = [x for t in ("one", "two", "three", "four") for x in (t, "You said: " + t)]
        self.assertEqual(stored(self.e), want)
        self.e.stop()
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        s = c.until("snapshot")
        self.assertEqual([x["text"] for x in s["entries"] if x["type"] == "message"], want)
        self.assertIs(s["disk_full"], False)
        c.close()

    def test_saved_without_a_new_message_or_at_stop(self):
        self.attach()
        fill(self.e)
        self.say("kept")
        self.c.until("message", text="You said: kept")
        fill(self.e, False)
        self.e.stop()
        self.assertIn("kept", stored(self.e))

    def test_attach_says_so(self):
        fill(self.e)
        self.c.send(type="attach", kind="fake", name="t", folder=self.e.work, trusted=True)
        m = self.c.get(lambda m: m["type"] == "error" or m["type"] == "agent" and m.get("kind"))
        self.assertIsNotNone(m)         # attached with the save pending, or a plain reason; never silence
        if m["type"] == "error":
            self.assertEqual(m["code"], "disk")

    def test_detach_is_not_undone_by_a_late_save(self):
        fill(self.e)
        self.attach()
        self.c.send(type="detach")
        self.c.until("agent", kind=None)
        fill(self.e, False)
        self.e.stop()
        self.assertFalse(os.path.exists(os.path.join(self.e.home, "state", "agent.json")))


class FullJoined(Two):
    def test_joined_computer_keeps_chatting_and_sends_once(self):
        self.join()
        fill(self.b)
        self.say(self.cb, "from b")
        self.assertIsNotNone(self.wait_text(self.cb, "You said: from b"))
        self.assertTrue(any(m["type"] == "disk" and m["full"] for m in self.cb.log))
        fill(self.b, False)
        self.say(self.cb, "again")
        self.assertIsNotNone(self.wait_text(self.cb, "You said: again"))
        self.b.stop()
        self.b.start()
        c = self.client(self.b)
        self.say(c, "last")
        self.assertIsNotNone(self.wait_text(c, "You said: last"))
        self.assertEqual(self.users(self.a), ["from b", "again", "last"])

    def test_full_there_is_not_said_here(self):
        self.join()
        fill(self.a)
        self.say(self.cb, "hi")
        self.assertIsNotNone(self.wait_text(self.cb, "You said: hi"))
        self.assertFalse([m for m in self.cb.log if m["type"] == "disk"])


class Long(Two):
    def seed(self, n, size):
        """A long chat written straight into the file of computer A."""
        self.a.stop()
        with open(thread(self.a), "a") as f:
            for i in range(n):
                f.write(json.dumps({"e": "entry", "entry": {"n": i + 1, "type": "message", "id": f"s{i}", "from": "user",
                                                           "text": f"{i} " + "x" * size, "ts": 1700000000 + i, "files": []}}) + "\n")
        self.a.start()
        self.ca = self.client(self.a)

    def test_ten_thousand_messages(self):
        self.seed(10000, 300)
        t = time.time()
        self.say(self.ca, "still quick")
        self.assertIsNotNone(self.wait_text(self.ca, "You said: still quick"))
        self.assertLess(time.time() - t, 5)
        self.join()
        self.say(self.cb, "and from here")
        self.assertIsNotNone(self.wait_text(self.cb, "You said: and from here"))

    def test_big_messages_still_reach_the_other_computer(self):
        self.seed(400, 20000)           # 8 MB: far more than fits in one line between two computers
        self.join()
        self.say(self.cb, "through")
        self.assertIsNotNone(self.wait_text(self.cb, "You said: through"))


class Damaged(Base):
    def test_thread_file_that_is_not_text(self):
        self.attach()
        self.say("hi")
        self.c.until("message", text="You said: hi")
        self.c.until("state", state="ready")
        self.e.stop()
        with open(thread(self.e), "ab") as f:
            f.write(b'\xff\xfe\x00rubbish\n[1]\n"x"\nnull\n{"e":"entry"}\n{"e":"entry","entry":7}\n{"e":"entry","entry":{"n":"x"}}\n{"e":"ent')
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        self.assertIn("hi", [x.get("text") for x in c.until("snapshot")["entries"]])
        self.say("after", c=c)          # the last line was cut off: this one must not be joined to it
        self.assertIsNotNone(c.until("message", text="You said: after"))
        c.close()
        self.e.stop()
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        self.assertIn("after", [x.get("text") for x in c.until("snapshot")["entries"]])
        c.close()


class Writes(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="lp-disk-")
        self.addCleanup(d.cleanup)
        self.d = d.name
        self.p = os.path.join(self.d, "log")
        self.told = []
        self.disk = files.Disk(lambda: self.told.append(self.disk.full))
        self.room = 10 ** 9
        real = os.write

        def write(fd, b):
            if self.room <= 0:
                raise OSError(28, "No space left on device")
            n = real(fd, b[:self.room])
            self.room -= n
            return n
        os.write = write
        self.addCleanup(setattr, os, "write", real)

    def read(self, p=None):
        with open(p or self.p) as f:
            return f.read()

    def test_half_a_line_is_taken_back(self):
        self.disk.append(self.p, "first")
        self.room = 3
        self.assertFalse(self.disk.append(self.p, "second"))
        self.assertEqual(self.read(), "first\n")
        self.room = 10 ** 9
        self.disk.append(self.p, "third")
        self.assertEqual(self.read(), "first\nsecond\nthird\n")
        self.assertEqual(self.told, [True, False])

    def test_small_file_keeps_its_old_text_and_leaves_no_rubbish(self):
        self.disk.write(self.p, "old")
        self.room = 2
        self.assertFalse(self.disk.write(self.p, "newer"))
        self.assertEqual(self.read(), "old")
        self.assertEqual(os.listdir(self.d), ["log"])
        self.room = 10 ** 9
        self.disk.retry()
        self.assertEqual(self.read(), "newer")

    def test_forget(self):
        self.room = 0
        self.disk.write(os.path.join(self.d, "sub", "x"), "a")
        self.disk.append(self.p, "b")
        self.disk.forget(os.path.join(self.d, "sub"))
        self.assertTrue(self.disk.full)
        self.disk.forget(self.p)
        self.assertEqual(self.told, [True, False])

    def test_what_waits_has_a_limit(self):
        self.room = 0
        for i in range(files.LATE_LINES + 1500):
            self.disk.append(self.p, str(i))
        q = self.disk.logs[self.p]
        self.assertLessEqual(len(q), files.LATE_LINES)
        self.assertEqual(q[-1], str(files.LATE_LINES + 1499))


class BadDriverMessage(unittest.TestCase):
    def test_one_failure_does_not_end_the_chat(self):
        got, ended = [], []

        async def on_msg(m):
            if m["n"] == 1:
                raise KeyError("x")
            got.append(m["n"])

        async def on_exit(rc):
            ended.append(rc)

        async def go():
            os.environ["AGENTCORNER_HOME"] = home
            d = supervisor.Driver([sys.executable, "-c", "for i in range(3): print('{\"n\": %d}' % i)"], "/", on_msg, on_exit)
            await d.start()
            await d.task
        with tempfile.TemporaryDirectory() as home:
            old = os.environ.get("AGENTCORNER_HOME")
            try:
                asyncio.run(go())
            finally:
                os.environ.pop("AGENTCORNER_HOME") if old is None else os.environ.update(AGENTCORNER_HOME=old)
        self.assertEqual((got, ended), ([0, 2], [0]))


if __name__ == "__main__":
    unittest.main()
