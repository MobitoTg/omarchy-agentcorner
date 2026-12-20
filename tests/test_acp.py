"""The general ACP driver (T6-T11), against a stand-in agent. No real agent is started."""
import json
import os
import signal
import subprocess
import sys
import time
import unittest

from harness import Env, ROOT

FAKE = os.path.join(ROOT, "tests", "fakes", "acp-agent")
KIND = "acp-0123abcd"


def pid_alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class Base(unittest.TestCase):
    mode = "plain"
    prog = None  # (program, argv) override

    def setUp(self):
        self.e = Env()
        self.e.env.update({"AGENTCORNER_START_WAIT": "6", "AGENTCORNER_QUIET_WAIT": "2", "AGENTCORNER_STOP_WAIT": "1"})
        self.log = os.path.join(self.e.work, "agent.log")
        self.write_added(*self.command())
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def command(self):
        return sys.executable, ["agent", FAKE, self.mode, self.log]

    def write_added(self, program, args):
        cfg = os.path.join(self.e.home, "config")
        os.makedirs(cfg, mode=0o700, exist_ok=True)
        os.chmod(cfg, 0o700)
        p = os.path.join(cfg, "added.json")
        with open(p, "w") as f:
            json.dump({"v": 1, "agents": [{"id": KIND, "name": "Stand-in", "argv": args, "program": program}]}, f)
        os.chmod(p, 0o600)

    def tearDown(self):
        self.e.cleanup()

    def logged(self):
        try:
            return [json.loads(x) for x in open(self.log)]
        except OSError:
            return []

    def attach(self, accept=True, timeout=20):
        kw = {"accept_untested": True} if accept else {}
        self.pos = len(self.c.log)
        self.c.send(type="attach", kind=KIND, name="t", folder=self.e.work, trusted=True, **kw)
        return self.c.get(lambda m: m.get("type") in ("agent", "error"), timeout=timeout)

    def until(self, pred, timeout=15):
        """Like Client.get, but looks at what already arrived first (from the last match on)."""
        pos = getattr(self, "pos", 0)
        for i in range(pos, len(self.c.log)):
            if pred(self.c.log[i]):
                self.pos = i + 1
                return self.c.log[i]
        m = self.c.get(pred, timeout)
        self.pos = len(self.c.log)
        return m

    def ready_state(self, timeout=15):
        m = self.until(lambda m: m.get("type") == "state" and m.get("state") == "ready", timeout)
        self.assertIsNotNone(m, "never became ready")
        return m

    def say(self, text="go"):
        self.pos = len(self.c.log)
        self.c.send(type="send", id=f"u{time.time_ns()}", text=text, files=[])

    @property
    def afile(self):
        return os.path.join(self.e.work, "a.txt")

    def notes(self):
        return [m.get("text", "") for m in self.c.log if m.get("type") in ("note", "step")]

    def ready(self):
        r = self.attach()
        self.assertEqual(r["type"], "agent", r)
        self.ready_state()


class Never(Base):
    mode = "plain"

    def test_t6_never_asks_but_level_stays_added(self):
        r = self.attach(accept=False)
        self.assertEqual((r["type"], r.get("code")), ("error", "not_accepted"))
        self.assertEqual(self.logged(), [], "the agent started before the warning was accepted")
        r = self.attach()
        self.assertEqual((r["type"], r["level"]), ("agent", "added"))
        self.ready_state()
        self.say()
        self.ready_state()
        self.assertEqual(open(self.afile).read(), "hello")
        self.assertFalse([m for m in self.c.log if m.get("type") == "ask"])
        self.c.send(type="hello", proto=1)
        self.assertEqual(self.c.until("snapshot")["agent"]["level"], "added")
        init = next(x["initialize"] for x in self.logged() if "initialize" in x)
        self.assertEqual(init["protocolVersion"], 1)
        self.assertEqual(next(x["cwd"] for x in self.logged() if "cwd" in x), os.path.realpath(self.e.work))


class Asks(Base):
    mode = "ask"

    def turn(self, choice):
        self.say()
        a = self.until(lambda m: m.get("type") == "ask")
        self.c.send(type="answer", ask_id=a["ask_id"], choice=choice)
        self.ready_state()
        return a

    def test_t7_deny_allow_deny(self):
        self.ready()
        a = self.turn("deny")
        self.assertIn("Write a.txt", a["detail"] + a.get("title", ""))
        self.assertFalse(os.path.exists(self.afile))
        self.turn("allow")
        self.assertTrue(os.path.exists(self.afile))
        os.unlink(self.afile)
        self.turn("deny")
        self.assertFalse(os.path.exists(self.afile))
        self.c.send(type="hello", proto=1)
        self.assertEqual(self.c.until("snapshot")["agent"]["level"], "added")

    def test_t7_service_killed_with_request_open(self):
        self.ready()
        self.say()
        self.until(lambda m: m.get("type") == "ask")
        pid = next(x["pid"] for x in self.logged() if "pid" in x)
        self.e.kill()
        for _ in range(60):
            if not pid_alive(pid):
                break
            time.sleep(0.1)
        self.assertFalse(pid_alive(pid), "the agent outlived the service")
        self.assertFalse(os.path.exists(self.afile), "nothing was allowed, so nothing may be written")


class OnceOnly(Base):
    mode = "always-only"

    def test_t8_only_always_offered_is_denied(self):
        self.ready()
        self.say()
        self.ready_state()
        self.assertTrue(any("for good" in t for t in self.notes()), self.notes())
        self.assertFalse([m for m in self.c.log if m.get("type") == "ask"])
        self.assertFalse(os.path.exists(self.afile))
        self.assertIn("outcome", json.dumps(self.logged()))


class Details(Base):
    def run_mode(self, mode):
        self.mode = mode

    def go(self):
        self.ready()
        self.say()
        return self.until(lambda m: m.get("type") == "ask" or
                          (m.get("type") == "state" and m.get("state") == "ready"))


class Bare(Details):
    mode = "bare"

    def test_t9_bare_step_id_gets_details_merged(self):
        a = self.go()
        self.assertEqual(a["type"], "ask")
        self.assertIn("rm -rf build/ && make", a["detail"])
        self.assertIn("/w/Makefile", a["detail"])
        self.c.send(type="answer", ask_id=a["ask_id"], choice="deny")


class Unknown(Details):
    mode = "unknown"

    def test_t9_unknown_fields_are_shown(self):
        a = self.go()
        self.assertEqual(a["type"], "ask")
        for s in ("surprise", "deep", "echo hi", "extra"):
            self.assertIn(s, a["detail"])
        self.c.send(type="answer", ask_id=a["ask_id"], choice="deny")


class Huge(Details):
    mode = "huge"

    def test_t9_over_the_limit_is_denied(self):
        self.go()
        self.assertFalse([m for m in self.c.log if m.get("type") == "ask"])
        self.assertTrue(any("too long" in t for t in self.notes()), self.notes())
        self.assertFalse(os.path.exists(self.afile))


class Empty(Details):
    mode = "empty"

    def test_t9_no_details_is_denied(self):
        self.go()
        self.assertFalse([m for m in self.c.log if m.get("type") == "ask"])
        self.assertFalse(os.path.exists(self.afile))


class EditLong(Details):
    mode = "edit-long"

    def test_t9_file_body_is_counted_not_dumped(self):
        a = self.go()
        self.assertEqual(a["type"], "ask")
        self.assertIn("a.txt", a["detail"])
        self.assertIn("120 lines", a["detail"])
        self.assertLess(len(a["detail"]), 1500)
        self.c.send(type="answer", ask_id=a["ask_id"], choice="deny")


class NotAcp(unittest.TestCase):
    """T10: a program that is not an ACP agent gives its own reason, and nothing stays running."""

    def case(self, program, args, wait="3"):
        e = Env()
        e.env["AGENTCORNER_START_WAIT"] = wait
        try:
            cfg = os.path.join(e.home, "config")
            os.makedirs(cfg, mode=0o700)
            p = os.path.join(cfg, "added.json")
            with open(p, "w") as f:
                json.dump({"v": 1, "agents": [{"id": KIND, "name": "X", "argv": args, "program": program}]}, f)
            os.chmod(p, 0o600)
            e.start()
            c = e.client()
            c.send(type="hello", proto=1)
            c.until("snapshot")
            c.send(type="attach", kind=KIND, name="t", folder=e.work, trusted=True, accept_untested=True)
            r = c.get(lambda m: m.get("type") in ("agent", "error"), timeout=20)
            if not any(m.get("state") == "setup" for m in c.log):
                c.get(lambda m: m.get("state") == "setup", timeout=3)
            texts = [m.get("text") or m.get("detail") or m.get("reason") or "" for m in c.log]
            kids = e.children_of_service() if hasattr(e, "children_of_service") else []
            return r, " | ".join(texts), kids
        finally:
            e.cleanup()

    def test_t10_each_gives_its_own_text(self):
        py = sys.executable
        seen = {}
        for name, (prog, args) in {
            "true": ("/usr/bin/true", ["true"]),
            "cat": ("/usr/bin/cat", ["cat"]),
            "chatty": (py, ["x", FAKE, "chatty-exit"]),
            "v99": (py, ["x", FAKE, "version99"]),
            "noversion": (py, ["x", FAKE, "noversion"]),
            "hang": (py, ["x", FAKE, "hang"]),
            "exit3": (py, ["x", FAKE, "exit3"]),
            "missing": ("/nonexistent/prog", ["prog"]),
        }.items():
            r, text, _ = self.case(prog, args)
            self.assertEqual(r["type"], "error", (name, r))
            seen[name] = r.get("text", "") + " | " + text
        notacp = "didn't answer as an ACP agent"
        for k in ("true", "cat", "chatty", "noversion"):
            self.assertIn(notacp, seen[k], k)
        self.assertIn("version of ACP", seen["v99"])
        self.assertIn("didn't answer within 3 seconds", seen["hang"])
        self.assertIn("no config found", seen["exit3"])
        self.assertIn("isn't at /nonexistent/prog", seen["missing"])
        self.assertEqual(len({v.split(" | ")[0] for v in seen.values()}), 5, "texts not distinct")
        left = subprocess.run(["pgrep", "-f", f"^{py} {FAKE}"], capture_output=True, text=True).stdout.split()
        self.assertEqual(left, [], "stand-in agents left running")


class Failures(Base):
    def go(self, mode, pred, timeout=15):
        self.mode = mode
        self.write_added(*self.command())
        self.ready()
        self.say()
        m = self.until(pred, timeout)
        self.assertIsNotNone(m, (mode, self.c.log[-6:]))
        return m

    def kept_running(self):
        pid = next(x["pid"] for x in self.logged() if "pid" in x)
        return pid_alive(pid)

    def test_t11_sign_in_on_session(self):
        self.mode = "signin-session"
        self.write_added(*self.command())
        r = self.attach()
        self.assertEqual(r["type"], "error", r)
        self.assertIn("sign in", json.dumps(self.c.log))
        self.assertIn("never sees your sign-in", json.dumps(self.c.log))

    def test_t11_sign_in_on_message(self):
        self.go("signin-msg", lambda m: "sign in" in json.dumps(m) and m.get("type") in ("step", "note"))
        self.assertFalse(os.path.exists(self.afile))

    def test_t11_error_on_message_shows_its_text(self):
        self.go("error-msg", lambda m: "model overloaded" in json.dumps(m))

    def test_t11_dies_mid_turn(self):
        m = self.go("die", lambda m: "cut off" in json.dumps(m))
        self.assertIn("crashed: out of memory", json.dumps(self.c.log))
        pid = next(x["pid"] for x in self.logged() if "pid" in x)
        self.assertFalse(pid_alive(pid))
        self.say("again")  # the next message starts it again
        self.until(lambda m: "cut off" in json.dumps(m) and m is not None)

    def test_t11_ignores_stop(self):
        self.go("ignore-stop", lambda m: m.get("type") == "state" and m.get("state") == "working", 5)
        self.c.send(type="stop")
        self.until(lambda m: "didn't stop" in json.dumps(m), 10)
        pid = next(x["pid"] for x in self.logged() if "pid" in x)
        for _ in range(30):
            if not pid_alive(pid):
                break
            time.sleep(0.1)
        self.assertFalse(pid_alive(pid))

    def test_t11_silent_says_so(self):
        self.go("silent", lambda m: "Nothing from" in json.dumps(m), 10)
        self.assertTrue(self.kept_running(), "silence alone must not end the agent")

    def test_t11_driver_killed_leaves_no_agent_or_child(self):
        self.mode = "child"
        self.write_added(*self.command())
        self.ready()
        for _ in range(30):
            if any("child" in x for x in self.logged()):
                break
            time.sleep(0.1)
        log = self.logged()
        pid = next(x["pid"] for x in log if "pid" in x)
        kid = next(x["child"] for x in log if "child" in x)
        kids = [int(x) for x in open(f"/proc/{self.e.proc.pid}/task/{self.e.proc.pid}/children").read().split()]
        self.assertTrue(kids, "no driver found")
        for d in kids:
            os.kill(d, signal.SIGKILL)
        for _ in range(60):
            if not pid_alive(pid) and not pid_alive(kid):
                break
            time.sleep(0.1)
        self.assertFalse(pid_alive(pid), "the agent survived its driver")
        self.assertFalse(pid_alive(kid), "the agent's child survived")


class Flood(Base):
    """Many small valid lines from the agent must not grow memory without limit or freeze the panel."""
    mode = "flood"

    def test_a_flood_of_updates_is_bounded_and_the_service_stays_responsive(self):
        self.assertEqual(self.attach().get("type"), "agent")
        self.say()
        t0 = time.time()
        # the service must still answer a new panel while the flood is being read
        d = self.e.client()
        d.send(type="hello", proto=1)
        d.until("snapshot")
        self.assertLess(time.time() - t0, 5, "a new panel waited for the flood")
        self.c.get(lambda m: m.get("type") == "state" and m.get("state") == "ready", 120)
        self.assertLess(time.time() - t0, 60)
        rss = int([l for l in open(f"/proc/{self.e.proc.pid}/status") if l.startswith("VmRSS")][0].split()[1])
        self.assertLess(rss, 50 * 1024, "service memory grew with the flood: %d kB" % rss)
        c2 = self.e.client()
        c2.send(type="hello", proto=1)
        snap = c2.until("snapshot")
        self.assertLessEqual(len(snap["entries"]), 200)


class AllowForChat(Base):
    """"Allow for this chat": the panel remembers the kind of action and answers the once-only option itself."""
    mode = "multi"

    def asks_of(self):
        return [m for m in self.c.log if m.get("type") == "ask"]

    def first_turn(self):
        self.ready()
        self.say()
        a = self.until(lambda m: m.get("type") == "ask")
        self.assertIn("allow_chat", [o["id"] for o in a["options"]])
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow_chat")
        return a

    def answered(self):
        return {x["answered"]: x["option"] for x in self.logged() if "answered" in x}

    def test_second_edit_is_allowed_by_itself_a_command_still_asks(self):
        self.first_turn()
        b = self.until(lambda m: m.get("type") == "ask")          # the command: another kind
        self.assertIn("make", b["detail"] + b["title"])
        self.assertEqual(len(self.asks_of()), 2, "the second edit asked again")
        self.c.send(type="answer", ask_id=b["ask_id"], choice="deny")
        self.ready_state()
        # E2 got the once-only option "o" without a card, never "a" (always); the command was refused.
        self.assertEqual(self.answered(), {"E1": "o", "E2": "o", "X1": "r"})
        self.assertTrue([n for n in self.notes() if n.startswith("Allowed for this chat")], self.notes())

    def test_a_new_chat_asks_again(self):
        self.first_turn()
        b = self.until(lambda m: m.get("type") == "ask")
        self.c.send(type="answer", ask_id=b["ask_id"], choice="deny")
        self.ready_state()
        self.c.send(type="new")
        self.say()
        a = self.until(lambda m: m.get("type") == "ask")
        self.assertTrue(a["ask_id"].startswith("E1-"), "the first edit of the new chat must ask")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="deny")

    def test_plain_allow_remembers_nothing(self):
        self.ready()
        self.say()
        a = self.until(lambda m: m.get("type") == "ask")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow")
        b = self.until(lambda m: m.get("type") == "ask")
        self.assertTrue(b["ask_id"].startswith("E2-"))
        self.c.send(type="answer", ask_id=b["ask_id"], choice="deny")

    def test_a_choice_that_was_not_offered_denies(self):
        self.ready()
        self.say()
        a = self.until(lambda m: m.get("type") == "ask")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow_forever")
        b = self.until(lambda m: m.get("type") == "ask")
        self.assertEqual(self.logged()[-1].get("option"), "r")
        self.c.send(type="answer", ask_id=b["ask_id"], choice="deny")
