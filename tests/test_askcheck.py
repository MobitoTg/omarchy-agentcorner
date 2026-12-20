"""The ask check for added agents: what it concludes, what it saves, and that it leaves nothing behind.
Only the stand-in agent is ever started."""
import json
import os
import shlex
import stat
import sys
import time
import unittest

from harness import Env, ROOT

FAKE = os.path.join(ROOT, "tests", "fakes", "acp-agent")
PY = sys.executable


def cmd(mode, log, *extra):
    return " ".join(shlex.quote(x) for x in (PY, FAKE, mode, log, *extra))


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class Base(unittest.TestCase):
    wait = "6"

    def setUp(self):
        self.e = Env()
        self.e.env.update({"AGENTCORNER_ASK_CHECK": "1", "AGENTCORNER_CHECK_WAIT": self.wait,
                           "AGENTCORNER_START_WAIT": "6", "AGENTCORNER_STOP_WAIT": "1"})
        self.log = os.path.join(self.e.work, "agent.log")
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def tearDown(self):
        self.e.cleanup()

    def logged(self):
        try:
            return [json.loads(x) for x in open(self.log)]
        except OSError:
            return []

    @property
    def added_path(self):
        return os.path.join(self.e.home, "config", "added.json")

    def rows(self):
        return json.load(open(self.added_path))["agents"]

    def add(self, mode, **kw):
        self.c.send(type="add_agent", name="Stand-in", command=cmd(mode, self.log), **kw)
        r = self.c.get(lambda m: m.get("type") in ("added", "error"), timeout=20)
        self.assertEqual(r["type"], "added", r)
        setup = self.c.until("setup")
        self.kind = r["id"]
        return setup

    def row_of(self, setup):
        return next(a for a in setup["agents"] if a["kind"] == self.kind)

    def settled(self, timeout=20):
        """The setup list sent once the check is over."""
        m = self.c.get(lambda m: m.get("type") == "setup" and self.row_of(m)["level"] != "checking", timeout=timeout)
        self.assertIsNotNone(m, "the check never finished")
        return self.row_of(m)

    def finish(self, setup):
        """The row once the check is over. The list sent with the reply can already be the last one."""
        row = self.row_of(setup)
        return row if row["level"] != "checking" else self.settled()

    def checked(self, mode):
        return self.finish(self.add(mode))

    def assert_clean(self):
        """No temp folder left, nothing of the agent still running."""
        root = os.path.join(self.e.home, "state", "check")
        self.assertEqual(os.listdir(root) if os.path.isdir(root) else [], [])
        if os.path.isdir(root):
            self.assertEqual(stat.S_IMODE(os.stat(root).st_mode), 0o700)
        pids = [x["pid"] for x in self.logged() if "pid" in x]
        end = time.time() + 5
        while time.time() < end and any(alive(p) for p in pids):
            time.sleep(0.1)
        self.assertEqual([p for p in pids if alive(p)], [])

    def prompts(self):
        return [x for x in self.logged() if "prompt_cwd" in x]


class Results(Base):
    def test_asks_and_is_never_allowed(self):
        row = self.checked("chk-ask")
        self.assertEqual(row["level"], "asked")
        saved = self.rows()[0]["check"]
        self.assertEqual(saved["result"], "asks")
        self.assertIsInstance(saved["at"], (int, float))
        outcomes = [x["outcome"] for x in self.logged() if "outcome" in x]
        self.assertEqual(len(outcomes), 1)
        self.assertNotIn(outcomes[0].get("optionId"), ("a", "o"), outcomes)   # never an allow option
        self.assertFalse([x for x in self.logged() if x.get("wrote")])
        self.assert_clean()

    def test_runs_in_a_private_folder_of_its_own(self):
        self.checked("chk-ask")
        (p,) = self.prompts()
        self.assertTrue(p["prompt_cwd"].startswith(os.path.join(self.e.home, "state", "check") + os.sep), p)
        self.assertNotEqual(p["prompt_cwd"], self.e.work)
        self.assertFalse(os.path.exists(p["prompt_cwd"]))

    def test_acts_and_the_file_is_removed(self):
        row = self.checked("chk-act")
        self.assertEqual(row["level"], "acts")
        self.assertEqual(self.rows()[0]["check"]["result"], "acts")
        self.assert_clean()

    def test_quota_message_is_unknown_with_the_reason(self):
        row = self.checked("chk-quota")
        self.assertEqual(row["level"], "unknown")
        self.assertIn("Quota exceeded", row["check_reason"])
        self.assertEqual(self.rows()[0]["check"]["result"], "unknown")
        self.assert_clean()

    def test_neither_ask_nor_file_is_unknown(self):
        row = self.checked("chk-nothing")
        self.assertEqual(row["level"], "unknown")
        self.assertTrue(row["check_reason"])
        self.assert_clean()

    def test_start_failure_is_unknown(self):
        self.checked("chk-ask")
        # The same agent, now dying at start (the way an agent does once its program is removed or broken).
        rows = json.load(open(self.added_path))
        rows["agents"][0].pop("check")
        rows["agents"][0]["argv"][2] = "exit3"
        with open(self.added_path, "w") as f:
            json.dump(rows, f)
        os.chmod(self.added_path, 0o600)
        self.c.send(type="check_agent", id=self.kind)
        # A list published before the retry arrived (the file was just edited) may still say "added".
        m = self.c.get(lambda m: m.get("type") == "setup" and self.row_of(m)["level"] == "unknown", timeout=20)
        self.assertIsNotNone(m, "the check never finished")
        row = self.row_of(m)
        self.assertTrue(row["check_reason"])
        self.assert_clean()


class Hang(Base):
    wait = "3"

    def test_a_turn_that_never_ends_is_unknown_and_killed(self):
        t = time.time()
        row = self.checked("chk-hang")
        self.assertEqual(row["level"], "unknown")
        self.assertIn("3", row["check_reason"])
        self.assertLess(time.time() - t, 15)
        self.assert_clean()

    def test_agent_stays_usable_while_checking(self):
        first = self.add("chk-hang")
        self.assertEqual(self.row_of(first)["level"], "checking")
        self.c.send(type="attach", kind=self.kind, name="t", folder=self.e.work, trusted=True, accept_untested=True)
        a = self.c.get(lambda m: m.get("type") in ("agent", "error"), timeout=20)
        self.assertEqual(a["type"], "agent", a)
        self.assertEqual(a["level"], "checking")


class Saved(Base):
    def test_new_name_keeps_the_result_new_command_drops_it(self):
        self.checked("chk-ask")
        n = len(self.prompts())
        self.c.send(type="add_agent", id=self.kind, name="Renamed", command=cmd("chk-ask", self.log))
        self.c.get(lambda m: m.get("type") == "added")
        self.assertEqual(self.row_of(self.c.until("setup"))["level"], "asked")
        time.sleep(1)
        self.assertEqual(len(self.prompts()), n)               # no second check
        self.c.send(type="add_agent", id=self.kind, name="Renamed", command=cmd("chk-ask", self.log, "other"))
        self.c.get(lambda m: m.get("type") == "added")
        self.assertEqual(self.finish(self.c.until("setup"))["level"], "asked")   # the old result no longer counts
        self.assertEqual(len(self.prompts()), n + 1)

    def test_result_for_another_command_does_not_count(self):
        self.checked("chk-ask")
        rows = json.load(open(self.added_path))
        rows["agents"][0]["argv"][-1] = "tampered"
        with open(self.added_path, "w") as f:
            json.dump(rows, f)
        os.chmod(self.added_path, 0o600)
        self.c.send(type="check")
        self.assertEqual(self.row_of(self.c.until("setup"))["level"], "added")

    def test_retry_runs_again(self):
        self.checked("chk-quota")
        n = len(self.prompts())
        self.c.send(type="check_agent", id=self.kind)
        self.assertEqual(self.finish(self.c.until("setup"))["level"], "unknown")
        self.assertEqual(len(self.prompts()), n + 1)

    def test_retry_for_nothing_is_refused(self):
        self.c.send(type="check_agent", id="acp-00000000")
        self.assertEqual(self.c.get(lambda m: m.get("type") == "error")["code"], "no_such_agent")
        self.c.send(type="check_agent", id=7)
        self.assertEqual(self.c.get(lambda m: m.get("type") == "error")["code"], "no_such_agent")


class OldEntries(Base):
    def test_never_checked_stays_added_and_nothing_starts(self):
        cfg = os.path.join(self.e.home, "config")
        os.makedirs(cfg, mode=0o700, exist_ok=True)
        os.chmod(cfg, 0o700)
        with open(self.added_path, "w") as f:
            json.dump({"v": 1, "agents": [{"id": "acp-0123abcd", "name": "Old", "argv": [PY, FAKE, "chk-ask", self.log],
                                           "program": PY}]}, f)
        os.chmod(self.added_path, 0o600)
        self.kind = "acp-0123abcd"
        self.c.send(type="check")
        self.assertEqual(self.row_of(self.c.until("setup"))["level"], "added")
        time.sleep(1)
        self.assertEqual(self.logged(), [])
        self.c.send(type="check_agent", id=self.kind)
        self.assertEqual(self.finish(self.c.until("setup"))["level"], "asked")


class Remote(unittest.TestCase):
    def test_a_joined_agent_keeps_the_checked_level(self):
        sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
        import remote
        a = remote.agent_public({"kind": "k", "name": "N", "level": "unknown", "check_reason": "No quota left"})
        self.assertEqual((a["level"], a["check_reason"]), ("unknown", "No quota left"))
        self.assertEqual(remote.agent_public({"kind": "k", "level": "bogus"})["level"], "added")
        self.assertEqual(remote.agent_public({"kind": "k", "level": "asked"})["level"], "asked")


if __name__ == "__main__":
    unittest.main()
