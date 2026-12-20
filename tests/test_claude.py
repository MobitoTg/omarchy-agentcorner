"""The Claude Code driver against a stand-in `claude` that speaks the recorded stream-json shapes."""
import importlib.machinery
import importlib.util
import json
import os
import time
import unittest

from test_agents import Agent, NamesFiles, HERE

ROOT = os.path.dirname(HERE)
DRIVER = os.path.join(ROOT, "helper", "drivers", "claude")


def load():
    l = importlib.machinery.SourceFileLoader("lp_claude", DRIVER)
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("lp_claude", l))
    l.exec_module(m)
    return m


class ClaudeTests(NamesFiles, Agent):
    kind = "claude"

    def setUp(self):
        super().setUp()
        self.e.env["FAKE_CLAUDE_STATE"] = self.e.home
        self.argv = os.path.join(self.e.home, "cargv.log")
        self.e.env["FAKE_CLAUDE_ARGV"] = self.argv

    def test_allow_creates_file_after_asking(self):
        self.start()
        a = self.ready("please perm")
        self.assertEqual(a["model"]["local"], False)
        ask = self.c.until("ask")
        self.assertEqual(ask["options"], [{"id": "allow"}, {"id": "deny"}, {"id": "allow_chat", "scope": "edits"}])
        self.assertIn("a.txt", ask["detail"])
        self.assertIn("Writes 1 lines, 5 characters", ask["detail"])
        self.assertFalse(os.path.exists(self.afile))
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="allow")
        self.c.until("state", state="ready")
        self.assertEqual(open(self.afile).read(), "hello")

    def test_deny_and_typed_text_run_nothing(self):
        self.start()
        self.ready("please perm")
        ask = self.c.until("ask")
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="deny")
        self.c.until("state", state="ready")
        self.assertFalse(os.path.exists(self.afile))
        self.assertIn("denied", json.dumps(self.c.log))
        self.say("please perm again")
        ask = self.c.until("ask")
        self.c.send(type="answer", ask_id=ask["ask_id"], text="sure go ahead")
        self.c.until("state", state="ready")
        self.assertFalse(os.path.exists(self.afile))

    def test_stop_answers_open_ask_as_cancelled(self):
        self.start()
        self.ready("please perm")
        ask = self.c.until("ask")
        t = time.time()
        self.c.send(type="stop")
        self.c.until("ask_closed", ask_id=ask["ask_id"])
        self.c.until("state", state="ready")
        self.assertLess(time.time() - t, 3)
        self.assertFalse(os.path.exists(self.afile))

    def step_log(self, ident=None):
        return [(m["id"], m["state"], m["text"]) for m in self.c.log if m.get("type") == "step" and (ident is None or m["id"] == ident)]

    def said(self):
        return [m["text"] for m in self.c.log if m.get("type") == "message" and m.get("from") == "agent"]

    def test_allow_for_this_chat_answers_the_same_tool_itself_and_sends_no_update(self):
        self.start()
        self.ready("please memo")
        a = self.c.until("ask")
        self.assertTrue(a.get("title"))
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow_chat")
        w = self.c.until("ask")                                   # the Write: another tool, so it asks
        self.assertIn("a.txt", w["detail"])
        self.c.send(type="answer", ask_id=w["ask_id"], choice="deny")
        self.c.until("state", state="ready")
        said = " ".join(self.said())
        # The second Bash got an allow with no permission update in it, and was shown as a step.
        self.assertIn("Bash=allow keys=['behavior', 'updatedInput']", said)
        self.assertNotIn("updatedPermissions", said)
        self.assertEqual(said.count("Bash=allow"), 2)
        self.assertEqual(len([m for m in self.c.log if m.get("type") == "ask"]), 2)
        self.assertTrue([x for x in self.step_log() if x[2].startswith("Allowed for this chat")], self.step_log())

    def test_a_new_chat_asks_again(self):
        self.start()
        self.ready("please memo")
        a = self.c.until("ask")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow_chat")
        w = self.c.until("ask")
        self.c.send(type="answer", ask_id=w["ask_id"], choice="deny")
        self.c.until("state", state="ready")
        self.c.send(type="new")
        self.say("please memo")
        b = self.c.get(lambda m: m.get("type") == "ask" and m["ask_id"] != a["ask_id"], timeout=15)
        self.assertIsNotNone(b, "the first command of the new chat did not ask")
        self.assertIn("one", b["detail"])
        self.c.send(type="answer", ask_id=b["ask_id"], choice="deny")

    def test_plain_allow_remembers_nothing(self):
        self.start()
        self.ready("please memo")
        a = self.c.until("ask")
        self.c.send(type="answer", ask_id=a["ask_id"], choice="allow")
        b = self.c.until("ask")
        self.assertIn("two", b["detail"])
        self.c.send(type="answer", ask_id=b["ask_id"], choice="deny")

    def test_card_refused_by_claude_reads_not_allowed_never_failed(self):
        # Claude withdraws the card itself, then reports the tool as interrupted.
        self.start()
        self.ready("please withdraw")
        self.c.until("ask_closed")
        self.c.until("state", state="ready")
        states = [st for _, st, _ in self.step_log()]
        self.assertIn("denied", states)
        self.assertNotIn("failed", states)
        self.assertEqual(self.step_log()[-1][1:], ("denied", "Run sleep 60"))

    def test_stop_while_an_allowed_command_runs_reads_stopped_never_failed(self):
        self.start()
        self.ready("please sleep")
        ask = self.c.until("ask")
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="allow")
        self.c.until("step", state="running")
        self.c.send(type="stop")
        self.c.until("state", state="ready")
        states = [st for _, st, _ in self.step_log()]
        self.assertNotIn("failed", states, self.step_log())
        self.assertEqual(self.step_log()[-1][1:], ("done", "Stopped: sleep 60"))

    def test_a_command_that_really_fails_still_reads_failed(self):
        d = load()
        sent = []
        c = d.Claude.__new__(d.Claude)
        c.known, c.denied, c.tasks, c.bg, c.ended = {"t": ("Run x", "Ran x")}, set(), {}, set(), set()
        c.step = lambda sid, text, state: sent.append((state, text))
        c.on_user({"content": [{"type": "tool_result", "tool_use_id": "t", "is_error": True, "content": "exit 1"}]})
        self.assertEqual(sent, [("failed", "Run x")])

    def test_stop_long_reply_then_continue(self):
        self.start()
        self.ready("long one")
        self.c.until("delta")
        self.c.send(type="stop")
        self.c.until("state", state="ready")
        self.say("next")
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "message" and "You said: next" in m.get("text", "")))

    def steps(self):
        rows = {}
        for m in self.c.log:
            if m.get("type") == "step":
                rows[m["id"]] = (m["text"], m["state"])
        return sorted(rows.values())

    def test_background_work_can_be_stopped_after_the_turn(self):
        self.start()
        self.ready("two background")
        self.c.until("background", count=2)
        self.c.until("state", state="ready")
        self.assertEqual(self.steps(), [("Run sleep 60", "running")] * 2)
        d = self.e.client()             # a panel opened now still offers Stop
        d.send(type="hello", proto=1)
        self.assertEqual(d.until("snapshot")["background"], 2)
        d.close()
        self.say("next")                # and it does not block a new message
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "message" and "You said: next" in m.get("text", "")))
        self.c.send(type="stop")
        self.c.until("background", count=0)
        self.assertEqual(self.steps(), [("Stopped: sleep 60", "done")] * 2)

    def test_background_work_that_ends_is_done_and_claudes_own_turn_shows(self):
        self.start()
        self.ready("short background")
        self.c.until("background", count=1)
        self.c.until("state", state="ready")
        self.c.until("background", count=0)
        self.assertEqual(self.steps(), [("Ran sleep 60", "done")])
        self.c.until("state", state="working")
        self.say("hello")               # sent during that turn: it waits, then goes
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "message" and "command ended" in m.get("text", "")))
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "message" and "You said: hello" in m.get("text", "")))
        self.c.until("state", state="ready")

    def test_background_row_settles_when_the_agent_goes_away(self):
        self.start()
        self.ready("background")
        self.c.until("background", count=1)
        self.c.until("state", state="ready")
        self.c.close()
        self.e.stop()
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        s = self.c.until("snapshot")
        self.assertEqual(s["background"], 0)
        self.assertNotIn("running", [x.get("state") for x in s["entries"]])

    def test_resume_keeps_the_conversation(self):
        self.start()
        self.ready("first")
        self.c.get(lambda m: m.get("type") == "message" and "first" in m.get("text", ""))
        time.sleep(0.5)
        res = json.load(open(os.path.join(self.e.home, "state", "agents", "claude", "resume.json")))
        self.assertEqual(res["open"][:2], ["claude", "--resume"])
        self.c.close()
        self.e.stop()
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")
        self.say("second")
        m = self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent"
                       and "second" in m.get("text", ""), timeout=15)
        self.assertIn("(earlier 1)", m["text"])

    def test_question_choice_goes_back_as_the_answer(self):
        self.start()
        self.ready("a question")
        ask = self.c.until("ask")
        self.assertEqual(ask["kind"], "question")
        self.assertEqual([o["label"] for o in ask["options"]], ["Red", "Green"])
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="2")
        self.assertIsNotNone(self.c.get(lambda m: m.get("type") == "message" and "You chose Green." in m.get("text", "")))

    def test_long_command_arrives_whole_and_huge_is_refused(self):
        self.start()
        self.ready("please perm wide")
        a = self.c.until("ask")
        self.assertTrue(a["detail"].endswith("END-OF-COMMAND"))
        self.assertGreater(len(a["detail"]), 3000)
        self.c.send(type="answer", ask_id=a["ask_id"], choice="deny")
        self.c.until("state", state="ready")
        self.say("please perm huge")
        self.c.get(lambda m: m.get("type") == "note" and "too long" in m.get("text", ""), timeout=20)
        self.assertEqual(len([m for m in self.c.log if m.get("type") == "ask"]), 1)

    def refused(self, why):
        self.start()
        a = self.attach()
        self.assertEqual(a["type"], "error", a)
        self.assertIn(a["code"], ("not_asking", "cannot_confirm_asks"))
        self.say("please perm")
        time.sleep(1)
        self.assertFalse(os.path.exists(self.afile))
        self.assertFalse([m for m in self.c.log if m.get("type") == "ask"])

    def test_bypass_mode_in_a_settings_file_refuses(self):
        p = os.path.join(self.e.home, "temp-settings.json")
        with open(p, "w") as f:
            json.dump({"permissions": {"defaultMode": "bypassPermissions"}}, f)
        self.e.env["FAKE_CLAUDE_SETTINGS"] = p
        self.refused("settings")

    def test_missing_ask_rules_refuses(self):
        self.e.env["FAKE_CLAUDE_NO_ASK"] = "1"
        self.refused("rules")

    def test_a_mode_that_is_not_the_asking_one_refuses(self):
        self.e.env["FAKE_CLAUDE_MODE"] = "acceptEdits"
        self.refused("mode")

    def test_command_line_never_skips_prompts(self):
        self.start()
        self.ready("hi")
        self.c.until("state", state="ready")
        argv = json.loads(open(self.argv).read().splitlines()[0])
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "manual")
        self.assertFalse([x for x in argv if "skip" in x or "bypass" in x.lower()])
        rules = json.loads(argv[argv.index("--settings") + 1])["permissions"]["ask"]
        for r in ("Bash", "Edit", "Write", "WebFetch", "mcp__*", "Read(**/.env)"):
            self.assertIn(r, rules)

    # ---- which Claude: plain, or one of the user's own agents

    def own(self, *names, usual=None):
        for n in names:
            d = os.path.join(self.e.home, ".claude", "agents")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, n + ".md"), "w") as f:
                f.write(f"---\nname: {n}\ndescription: x\n---\nname: body\n")
        self.e.env["FAKE_CLAUDE_AGENTS"] = ",".join(("claude", "Explore") + names)
        self.e.env.pop("CLAUDE_CONFIG_DIR", None)
        if usual:
            self.e.env["FAKE_CLAUDE_USUAL"] = usual

    def pick(self, profile):
        self.c.send(type="attach", kind="claude", name="t", folder=self.e.work, trusted=True, profile=profile)
        return self.c.get(lambda m: m.get("type") in ("agent", "error"), timeout=30)

    def last(self):
        return json.loads(open(self.argv).read().splitlines()[-1])

    def offered(self):
        self.c.send(type="check")
        rows = self.c.until("setup")["agents"]
        return [a for a in rows if a["kind"] == "claude"][0]["profiles"]

    def test_no_choice_without_own_agents(self):
        self.start()
        self.assertEqual(self.offered(), [])
        self.ready("hi")
        self.c.until("state", state="ready")
        self.assertNotIn("--agent", self.last())

    def test_offers_plain_and_own_with_the_usual_marked(self):
        self.own("ada", "zed", usual="zed")
        self.start()
        self.assertEqual(self.offered(), [{"id": "claude", "plain": True, "usual": False},
                                          {"id": "zed", "plain": False, "usual": True},
                                          {"id": "ada", "plain": False, "usual": False}])

    def test_plain_is_started_by_name_and_still_asks(self):
        self.own("ada", usual="ada")
        self.start()
        self.assertEqual(self.pick("claude")["profile"], "claude")
        self.say("please perm")
        ask = self.c.until("ask")
        self.assertFalse(os.path.exists(self.afile))
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="deny")
        self.c.until("state", state="ready")
        self.assertFalse(os.path.exists(self.afile))
        argv = self.last()
        self.assertEqual(argv[argv.index("--agent") + 1], "claude")

    def test_unknown_choice_is_refused(self):
        self.own("ada")
        self.start()
        for bad in ("nobody", "Explore", "--x", 5, ""):
            a = self.pick(bad)
            self.assertEqual((a["type"], a.get("code")), ("error", "no_profile"), bad)

    def test_same_choice_resumes_and_another_starts_fresh(self):
        self.own("ada", "zed")
        self.start()

        def go(p):
            self.assertEqual(self.pick(p)["type"], "agent")
            self.say("hi")
            self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent")
            self.c.until("state", state="ready")
            argv = self.last()
            self.c.send(type="detach")
            time.sleep(1)
            return argv[argv.index("--agent") + 1], "--resume" in argv

        def notes():
            return len([m for m in self.c.log if m.get("type") == "note" and "new conversation" in m["text"]])
        self.assertEqual(go("ada"), ("ada", False))
        self.assertEqual(notes(), 0)
        self.assertEqual(go("ada"), ("ada", True))
        self.assertEqual(notes(), 0)
        self.assertEqual(go("claude"), ("claude", False))
        self.assertEqual(notes(), 1)

    def test_saved_chat_is_not_offered_after_a_switch(self):
        self.own("ada", "zed")
        self.start()
        self.assertEqual(self.pick("ada")["type"], "agent")
        self.say("hi")
        self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent")
        self.c.until("state", state="ready")
        self.c.send(type="detach")
        time.sleep(1)

        def saved(p):
            self.c.send(type="attach", kind="claude", name="t", folder=self.e.work, trusted=True, profile=p)
            return self.c.get(lambda m: m.get("type") == "agent" and m.get("profile") == p, timeout=30)["open"]
        self.assertTrue(saved("ada"))
        self.c.send(type="detach")
        time.sleep(1)
        self.assertIsNone(saved("zed"))

    def test_agent_deleted_later_is_not_swapped_for_another(self):
        self.own("ada")
        self.start()
        self.assertEqual(self.pick("ada")["type"], "agent")
        self.c.close()
        self.e.stop()
        self.e.env["FAKE_CLAUDE_AGENTS"] = "claude"
        self.start()
        self.say("hi")
        got = self.c.get(lambda m: "no agent called ada" in json.dumps(m) or (m.get("type") == "message" and m.get("from") == "agent"), timeout=30)
        self.assertIn("no agent called ada", json.dumps(got))


class Judge(unittest.TestCase):
    def test_only_the_asking_setup_passes(self):
        m = load()
        init = {"current_permission_mode": "default"}
        good = {"effective": {"permissions": {"ask": m.ASK_RULES + ["Bash(ls)"]}}}
        self.assertTrue(m.judge(init, good)[0])
        for bad_init, bad_st in (
                ({"current_permission_mode": "bypassPermissions"}, good),
                ({"current_permission_mode": "acceptEdits"}, good),
                (init, {"effective": {"permissions": {"ask": m.ASK_RULES, "defaultMode": "bypassPermissions"}}}),
                (init, {"effective": {"permissions": {"ask": m.ASK_RULES, "defaultMode": "dontAsk"}}}),
                (init, {"effective": {"permissions": {"ask": ["Bash"]}}}),
                (init, {"effective": {}}),
                (init, None), (None, good), ({}, {})):
            self.assertFalse(m.judge(bad_init, bad_st)[0], (bad_init, bad_st))

    def replay(self, name):
        m = load()
        seen = []
        m.out = lambda **o: seen.append(o)
        d = m.Claude()
        with open(os.path.join(HERE, "fixtures", "claude", name + ".jsonl")) as f:
            for line in f:
                d.on_event(json.loads(line))
        return seen

    def test_recorded_permission_stream(self):
        seen = self.replay("perm_allow")
        ask = [o for o in seen if o["type"] == "ask"][0]
        self.assertEqual(ask["kind"], "permission")
        self.assertEqual(ask["detail"], "/work/a.txt\nWrites 1 lines, 5 characters")
        self.assertTrue([o for o in seen if o["type"] == "step" and o["state"] == "running"])
        self.assertTrue([o for o in seen if o["type"] == "step" and o["state"] == "done"])
        self.assertIn("a.txt", [o for o in seen if o["type"] == "message"][-1]["text"])
        self.assertEqual(seen[-1], {"type": "state", "state": "ready", "detail": ""})
        self.assertTrue([o for o in seen if o["type"] == "resume" and o["open"][:2] == ["claude", "--resume"]])

    def test_recorded_question_and_stop_streams(self):
        ask = [o for o in self.replay("ask_answer") if o["type"] == "ask"][0]
        self.assertEqual(ask["kind"], "question")
        self.assertEqual([o["label"] for o in ask["options"]], ["Red", "Green", "Blue"])
        seen = self.replay("stop")
        self.assertFalse([o for o in seen if o["type"] == "message" and "stopped" in o["text"]])

    def test_no_switch_to_skip_prompts_exists(self):
        src = open(DRIVER).read()
        for word in ("--dangerously", "bypassPermissions\"", "--allow-dangerously"):
            self.assertNotIn(word, src.replace("Your Claude Code settings skip", ""))


if __name__ == "__main__":
    unittest.main()
