import json
import os
import stat
import time
import unittest

from harness import Env


class Base(unittest.TestCase):
    def setUp(self):
        self.e = Env().start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def tearDown(self):
        self.e.cleanup()

    def attach(self, c=None, kind="fake"):
        c = c or self.c
        c.send(type="attach", kind=kind, name="t", folder=self.e.work, trusted=True)
        return c.until("agent")

    def say(self, text, mid=None, c=None):
        c = c or self.c
        c.send(type="send", id=mid or f"u{time.time_ns()}", text=text, files=[])

    @property
    def afile(self):
        return os.path.join(self.e.work, "a.txt")

    def driver_pids(self):
        pid = self.e.proc.pid
        try:
            with open(f"/proc/{pid}/task/{pid}/children") as f:
                return [int(x) for x in f.read().split()]
        except OSError:
            return []


class Permission(Base):
    def ask(self):
        self.attach()
        self.say("please perm")
        return self.c.until("ask")

    def test_allow_creates_file(self):
        a = self.ask()
        self.assertEqual(a["kind"], "permission")
        self.assertEqual(a["options"], [{"id": "allow"}, {"id": "deny"}])
        self.assertFalse(os.path.exists(self.afile))
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow")
        self.c.until("state", state="ready")
        self.assertEqual(open(self.afile).read(), "hello")

    def test_deny_and_text_deny(self):
        for ans in ({"choice": "deny"}, {"text": "not now"}, {"choice": "banana"}):
            a = self.ask() if not os.path.exists(os.path.join(self.e.home, "state", "agent.json")) else None
            if a is None:
                self.say("perm again")
                a = self.c.until("ask")
            self.c.send(type="answer", ask_id=a["ask_id"], **ans)
            self.c.until("state", state="ready")
            self.assertFalse(os.path.exists(self.afile), ans)

    def test_no_answer_nothing_runs(self):
        self.ask()
        time.sleep(2)
        self.assertFalse(os.path.exists(self.afile))

    def test_panel_closes_request_stays_then_answer_works(self):
        a = self.ask()
        self.c.close()
        time.sleep(1)
        self.assertFalse(os.path.exists(self.afile))
        c2 = self.e.client()
        c2.send(type="hello", proto=1)
        snap = c2.until("snapshot")
        self.assertEqual([x["ask_id"] for x in snap["ask"]], [a["ask_id"]])
        c2.send(type="answer", ask_id=a["ask_id"], choice="deny")
        c2.until("state", state="ready")
        self.assertFalse(os.path.exists(self.afile))

    def test_late_repeated_and_simultaneous_answers(self):
        a = self.ask()
        c2 = self.e.client()
        c2.send(type="hello", proto=1)
        c2.until("snapshot")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="deny")
        c2.send(type="answer", ask_id=a["ask_id"], choice="allow")
        e = c2.until("error")
        self.assertEqual(e["code"], "stale_ask")
        self.c.until("state", state="ready")
        self.assertFalse(os.path.exists(self.afile))
        self.c.send(type="answer", ask_id="nope", choice="allow")
        self.assertEqual(self.c.until("error")["code"], "stale_ask")

    def test_service_killed_nothing_runs_and_cut_off(self):
        self.ask()
        pids = self.driver_pids()
        self.assertTrue(pids)
        self.e.kill()
        time.sleep(1.5)
        self.assertFalse(os.path.exists(self.afile))
        for p in pids:
            self.assertFalse(os.path.exists(f"/proc/{p}") and "fake" in open(f"/proc/{p}/cmdline").read(), "driver left behind")
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        s = c.until("snapshot")
        self.assertEqual(s["ask"], [])
        self.assertTrue(any(en.get("text") == "This was cut off" for en in s["entries"]))
        self.assertFalse(os.path.exists(self.afile))

    def test_driver_killed_denies_and_cut_off(self):
        a = self.ask()
        for p in self.driver_pids():
            os.kill(p, 9)
        closed = self.c.until("ask_closed")
        self.assertEqual(closed["reason"], "denied")
        note = self.c.get(lambda m: m.get("text") == "This was cut off")
        self.assertIsNotNone(note)
        self.assertFalse(os.path.exists(self.afile))
        # an answer arriving late is refused, and the next message restarts the driver
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow")
        self.assertEqual(self.c.until("error")["code"], "stale_ask")
        self.say("hello again")
        self.assertIn("You said", self.c.until("message", **{"from": "agent"})["text"])
        self.assertFalse(os.path.exists(self.afile))

    def test_untrusted_attach_never_starts_driver(self):
        marker = os.path.join(self.e.work, "started")
        d = os.path.join(self.e.home, "config", "drivers")
        os.makedirs(d, mode=0o700)
        os.chmod(os.path.dirname(d), 0o700)
        p = os.path.join(d, "marker")
        with open(p, "w") as f:
            f.write(f"#!/bin/sh\ntouch {marker}\n")
        os.chmod(p, 0o700)
        for trusted in (False, None, "yes"):
            self.c.send(type="attach", kind="marker", name="x", folder=self.e.work, trusted=trusted)
            self.assertEqual(self.c.until("error")["code"], "not_trusted")
        time.sleep(0.5)
        self.assertFalse(os.path.exists(marker))
        os.chmod(p, 0o770)       # group-writable driver is refused outright
        self.c.send(type="attach", kind="marker", name="x", folder=self.e.work, trusted=True)
        self.assertEqual(self.c.until("error")["code"], "no_driver")
        self.assertFalse(os.path.exists(marker))


class CheckAgain(Base):
    def test_detach_and_attach_again_works(self):
        # The panel's "Check again" on a setup-needed agent is these two messages.
        a = self.attach()
        self.c.send(type="detach")
        self.c.send(type="attach", kind=a["kind"], name=a["name"], folder=a["folder"], trusted=True,
                    accept_untested=True)
        r = self.c.get(lambda m: m.get("type") == "error" or (m.get("type") == "agent" and m.get("folder")))
        self.assertEqual(r["type"], "agent", r)
        self.assertEqual((r["kind"], r["name"], r["folder"]), (a["kind"], a["name"], a["folder"]))
        self.say("hello")
        self.assertTrue(self.c.until("message"))


class Chat(Base):
    def test_question_answer_two(self):
        self.attach()
        self.say("question please")
        a = self.c.until("ask")
        self.assertEqual(a["kind"], "question")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="9")
        self.assertEqual(self.c.until("error")["code"], "bad_choice")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="2")
        m = self.c.until("message", **{"from": "agent"})
        self.assertEqual(m["text"], "You chose 2.")

    def test_stop_within_two_seconds_then_continue(self):
        self.attach()
        self.say("long reply")
        self.c.until("delta")
        t = time.time()
        self.c.send(type="stop")
        self.c.until("state", state="ready")
        self.assertLess(time.time() - t, 2)
        self.say("and now?")
        m = self.c.get(lambda m: m.get("type") == "message" and "You said" in m.get("text", ""))
        self.assertIn("and now?", m["text"])

    def test_text_is_cleaned_and_capped(self):
        self.attach()
        self.say("html")
        m = self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent")
        self.assertIn("<b>bold</b>", m["text"])        # kept as text; the panel shows it plain
        self.assertNotIn("\u202e", m["text"])
        self.say("x" * 100000)
        m = self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "user")
        self.assertLessEqual(len(m["text"].encode()), 64 * 1024 + 3)

    def test_retry_with_same_id_is_harmless_and_queued_sends_wait(self):
        self.attach()
        self.say("long one", mid="a1")
        self.say("long one", mid="a1")
        self.c.until("delta")
        self.say("second", mid="a2")           # waits for the turn to end
        self.c.send(type="stop")
        self.c.get(lambda m: m.get("type") == "message" and "You said: second" in m.get("text", ""))
        users = [m for m in self.c.log if m.get("type") == "message" and m.get("from") == "user"]
        self.assertEqual([u["id"] for u in users], ["a1", "a2"])

    def test_unread_and_seen(self):
        self.attach()
        self.say("hi")
        self.c.get(lambda m: m.get("type") == "unread" and m["count"] == 1)
        self.c.send(type="seen", n=99)
        self.c.get(lambda m: m.get("type") == "unread" and m["count"] == 0)

    def test_new_conversation_and_resume_token(self):
        self.attach()
        self.say("hi")
        self.c.until("message", **{"from": "agent"})
        self.c.until("state", state="ready")
        self.c.send(type="new")
        s = self.c.until("snapshot")
        self.assertEqual(s["entries"], [])


class Robust(Base):
    def test_modes(self):
        self.attach()
        self.say("hi")
        self.c.until("message", **{"from": "agent"})
        self.c.until("state", state="ready")
        mode = lambda *p: stat.S_IMODE(os.stat(os.path.join(self.e.home, *p)).st_mode)
        self.assertEqual(mode("run", "sock"), 0o600)
        self.assertEqual(mode("run"), 0o700)
        self.assertEqual(mode("state"), 0o700)
        self.assertEqual(mode("state", "thread.jsonl"), 0o600)
        self.assertEqual(mode("state", "agent.json"), 0o600)

    def test_bad_input_does_not_kill_service(self):
        self.c.raw(b"not json\n[1]\n")
        self.assertEqual(self.c.until("error")["code"], "bad_json")
        self.assertEqual(self.c.until("error")["code"], "bad_json")
        self.c.raw(b"x" * (1024 * 1024 + 10) + b"\n")
        self.assertEqual(self.c.until("error")["code"], "too_long")
        self.c.send(type="hello", proto=7)
        self.assertEqual(self.c.until("error")["code"], "proto")
        self.c.send(type="wake")
        self.assertEqual(self.c.until("error")["code"], "unsupported")
        self.assertIsNone(self.e.proc.poll())

    def test_damaged_log_line_dropped(self):
        self.attach()
        self.say("hi")
        self.c.until("message", **{"from": "agent"})
        self.c.until("state", state="ready")
        self.e.stop()
        with open(os.path.join(self.e.home, "state", "thread.jsonl"), "a") as f:
            f.write('{"e": "entry", "entry": {"n"\n')
        self.e.start()
        c = self.e.client()
        c.send(type="hello", proto=1)
        s = c.until("snapshot")
        self.assertTrue(any(en.get("text") == "hi" for en in s["entries"]))

    def test_log_holds_no_message_text(self):
        self.attach()
        self.say("sekrit-words")
        self.c.until("message", **{"from": "agent"})
        self.c.until("state", state="ready")
        self.e.stop()
        with open(os.path.join(self.e.home, "state", "service.log")) as f:
            self.assertNotIn("sekrit", f.read())


if __name__ == "__main__":
    unittest.main()
