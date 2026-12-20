"""Pi and OpenCode drivers and the contract rules around them, against stand-in binaries."""
import http.server
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unittest

import harness
from harness import Env

HERE = os.path.dirname(os.path.abspath(__file__))
FAKES = os.path.join(HERE, "fakes")


class Models(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"data":[]}')

    def log_message(self, *a):
        pass


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Agent(unittest.TestCase):
    kind = ""

    def setUp(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Models)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/v1"
        self.e = Env(path=FAKES + ":" + os.environ["PATH"])
        self.c = None
        self.e.env["AGENTCORNER_GATE_WAIT"] = "2"
        self.argv = os.path.join(self.e.home, "argv.log")
        self.e.env["FAKE_PI_ARGV"] = self.argv
        self.pi = os.path.join(self.e.home, ".pi", "agent")
        self.e.env["PI_CODING_AGENT_DIR"] = self.pi
        self.e.env["FAKE_OC_MODEL"] = "loc/m1"
        self.config_model(self.url)

    def tearDown(self):
        if self.c:
            self.c.close()
        self.e.cleanup()
        self.srv.shutdown()
        self.srv.server_close()

    def config_model(self, url):
        write(os.path.join(self.pi, "models.json"), json.dumps(
            {"providers": {"loc": {"baseUrl": url, "api": "openai-completions", "models": [{"id": "m1"}]}}}))
        write(os.path.join(self.pi, "settings.json"), json.dumps({"defaultProvider": "loc", "defaultModel": "m1"}))
        write(os.path.join(self.e.home, ".config", "opencode", "opencode.json"), json.dumps(
            {"providers": {"loc": {"name": "Loc", "package": "@ai-sdk/openai-compatible",
                                   "settings": {"baseURL": url}, "models": {"m1": {}}}},
             "model": "loc/m1"}))

    def start(self):
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def attach(self):
        self.c.send(type="attach", kind=self.kind, name="t", folder=self.e.work, trusted=True)
        return self.c.get(lambda m: m.get("type") in ("agent", "error"), timeout=30)

    def say(self, text):
        self.c.send(type="send", id=f"u{time.time_ns()}", text=text, files=[])

    def ready(self, text="hi"):
        a = self.attach()
        self.assertEqual(a["type"], "agent", a)
        self.say(text)
        return a

    @property
    def afile(self):
        return os.path.join(self.e.work, "a.txt")


class NamesFiles:
    """Every agent must hear which files came with a message, not go looking in the inbox."""

    def test_agent_is_told_which_file(self):
        self.start()
        self.ready("hello")
        self.c.until("state", state="ready")
        d = os.path.join(self.e.home, "pick")
        for n in ("old.txt", "new one.txt"):
            write(os.path.join(d, n), n)
        for mid, n, other in (("f1", "old.txt", "new one.txt"), ("f2", "new one.txt", "old.txt")):
            self.c.send(type="send", id=mid, text="what is this", files=[os.path.join(d, n)])
            m = self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent" and "what is this" in m["text"])
            self.assertIsNotNone(m)
            self.assertIn(os.path.join(self.e.work, ".agentcorner-inbox", n), m["text"])
            self.assertNotIn(other, m["text"])
            self.c.until("state", state="ready")
        mine = [m for m in self.c.log if m.get("type") == "message" and m.get("from") == "user"]
        self.assertEqual([m["text"] for m in mine[-2:]], ["what is this"] * 2)    # the thread keeps his own words


class Common(NamesFiles):
    """Behaviour both agents must show."""

    def test_asks_and_allow_creates_file(self):
        self.start()
        a = self.ready("please perm")
        self.assertEqual(a["model"]["local"], True)
        ask = self.c.until("ask")
        self.assertIn(ask["options"], ([{"id": "allow"}, {"id": "deny"}], [{"id": "allow"}, {"id": "deny"}, {"id": "allow_chat", "scope": "edits"}]))
        self.assertFalse(os.path.exists(self.afile))
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="allow")
        self.c.until("state", state="ready")
        self.assertEqual(open(self.afile).read(), "hello")

    def test_deny_runs_nothing_then_ready(self):
        self.start()
        self.ready("please perm")
        ask = self.c.until("ask")
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="deny")
        self.c.until("state", state="ready")
        self.assertFalse(os.path.exists(self.afile))
        seen = json.dumps(self.c.log)
        self.assertIn("denied", seen)

    def test_typed_text_is_deny(self):
        self.start()
        self.ready("please perm")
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
        self.assertIsNotNone(self.c.until("ask_closed", ask_id=ask["ask_id"]))
        self.c.until("state", state="ready")
        self.assertLess(time.time() - t, 3)
        self.assertFalse(os.path.exists(self.afile))

    def test_stop_long_reply_then_continue(self):
        self.start()
        self.ready("long one")
        self.c.until("delta")
        t = time.time()
        self.c.send(type="stop")
        self.c.until("state", state="ready")
        self.assertLess(time.time() - t, 2)
        self.say("next")
        m = self.c.get(lambda m: m.get("type") == "message" and "You said" in m.get("text", ""))
        self.assertIsNotNone(m)

    def test_resume_keeps_the_conversation(self):
        self.start()
        self.ready("first")
        self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent" and "first" in m.get("text", ""))
        time.sleep(0.5)
        res = json.load(open(os.path.join(self.e.home, "state", "agents", self.kind, "resume.json")))
        self.assertTrue(res["token"])
        self.assertEqual(res["open"][0], self.kind)
        self.c.send(type="stop")
        self.c.close()
        self.e.stop()
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")
        self.say("second")
        m = self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent"
                       and "second" in m.get("text", ""), timeout=15)
        self.assertIsNotNone(m)
        if self.kind == "pi":
            self.assertIn("(earlier 1)", m["text"])      # the old conversation was reopened

    def test_model_stopped(self):
        self.config_model("http://127.0.0.1:9/v1")      # nothing listens there
        self.start()
        self.attach()
        self.say("please perm")
        st = self.c.get(lambda m: m.get("type") == "state" and m.get("reason"))
        self.assertIsNotNone(st, self.c.log[-6:])
        self.assertEqual(st["reason"], "model_stopped")
        time.sleep(0.5)
        self.assertFalse(os.path.exists(self.afile))


class PiTests(Common, Agent):
    kind = "pi"

    def test_reads_are_one_step(self):
        self.start()
        self.ready("read things")
        self.c.until("state", state="ready")
        steps = {m.get("id") for m in self.c.log if m.get("type") == "step"}
        self.assertLessEqual(len(steps), 2, self.c.log)

    def test_gate_file_missing_refuses_attach(self):
        copy = tempfile.mkdtemp(prefix="lp-copy-")
        try:
            shutil.copytree(os.path.join(os.path.dirname(HERE), "helper"), os.path.join(copy, "helper"),
                            ignore=shutil.ignore_patterns("__pycache__"))
            os.remove(os.path.join(copy, "helper", "drivers", "pi-gate.ts"))
            old, harness.BIN = harness.BIN, os.path.join(copy, "helper", "agentcorner")
            try:
                self.start()
            finally:
                harness.BIN = old
            a = self.attach()
            self.assertEqual(a["type"], "error", a)
            self.assertEqual(a["code"], "cannot_confirm_asks")
            self.say("please perm")
            time.sleep(1)
            self.assertFalse(os.path.exists(self.afile))
        finally:
            shutil.rmtree(copy, ignore_errors=True)

    def test_gate_not_announced_means_no_attach(self):
        self.e.env["FAKE_PI_NO_GATE_LINE"] = "1"
        self.start()
        a = self.attach()
        self.assertEqual(a["type"], "error", a)
        self.assertIn(a["code"], ("not_asking", "cannot_confirm_asks"))
        self.assertFalse(os.path.exists(self.afile))

    def test_gate_is_always_on_the_command_line(self):
        self.start()
        self.ready("hi")
        self.c.until("state", state="ready")
        argv = json.loads(open(self.argv).read().splitlines()[0])
        self.assertIn("--no-approve", argv)
        self.assertTrue(any(x.endswith("pi-gate.ts") for x in argv))

    def test_omarchy_overlay_loads_next_to_the_gate(self):
        os.remove(os.path.join(self.pi, "settings.json"))
        overlay = os.path.join(self.e.home, "overlay.ts")
        write(overlay, "// overlay")
        self.e.env.update(FAKE_OM="ready", FAKE_OM_OVERLAY=overlay)
        self.start()
        a = self.ready("hi")
        self.assertEqual(a["model"]["local"], True)
        self.c.until("state", state="ready")
        argv = json.loads(open(self.argv).read().splitlines()[0])
        exts = [argv[i + 1] for i, x in enumerate(argv) if x == "-e"]
        self.assertEqual([os.path.basename(x) for x in exts], ["pi-gate.ts", "overlay.ts"])
        self.assertIn("--provider", argv)
        self.assertIn("--model", argv)

    def _no_model(self, state):
        os.remove(os.path.join(self.pi, "settings.json"))
        self.e.env["FAKE_OM"] = state
        self.start()
        self.attach()
        self.say("please perm")
        st = self.c.get(lambda m: m.get("type") == "state" and m.get("reason"))
        self.assertIsNotNone(st, self.c.log[-6:])
        time.sleep(0.5)
        self.assertFalse(os.path.exists(self.afile))
        return st["reason"]

    def test_none_set_up(self):
        self.assertEqual(self._no_model("none"), "model_none")

    def test_model_chosen_later_works_without_attaching_again(self):
        cfg = os.path.join(self.pi, "settings.json")
        old = open(cfg).read()
        os.remove(cfg)
        self.e.env["FAKE_OM"] = "none"
        self.start()
        self.attach()
        self.say("hi")
        self.assertIn("/model", self.c.until("failed")["reason"])
        write(cfg, old)
        self.say("hi again")
        m = self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent")
        self.assertIsNotNone(m, self.c.log[-6:])
        self.assertIn("hi again", m["text"])

    def test_omarchy_model_stopped(self):
        self.assertEqual(self._no_model("stopped"), "model_stopped")

    def test_omarchy_model_loading(self):
        self.assertEqual(self._no_model("loading"), "model_loading")


class OpenCodeTests(Common, Agent):
    kind = "opencode"

    def test_profile_missing_refuses_attach(self):
        self.e.env["FAKE_OC_NO_MODE"] = "1"
        self.start()
        a = self.attach()
        self.assertEqual(a["type"], "error", a)
        self.assertFalse(os.path.exists(self.afile))

    def test_profile_with_later_allow_rule_is_refused(self):
        self.e.env["FAKE_OC_TAIL_ALLOW"] = "1"
        self.start()
        self.assertEqual(self.attach()["type"], "error")

    def test_loose_folder_config_does_not_weaken_it(self):
        self.e.env["FAKE_OC_FOLDER_ALLOW"] = "1"
        self.start()
        self.assertEqual(self.attach()["type"], "agent")

    def test_mode_that_will_not_switch_is_refused(self):
        self.e.env["FAKE_OC_MODE_STUCK"] = "1"
        self.start()
        self.assertEqual(self.attach()["type"], "error")

    def test_never_picks_always(self):
        log = os.path.join(self.e.home, "oc.log")
        self.e.env["FAKE_OC_LOG"] = log
        self.start()
        self.ready("please perm")
        ask = self.c.until("ask")
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="allow")
        self.c.until("state", state="ready")
        self.assertEqual(json.loads(open(log).readline())["outcome"]["optionId"], "o1")

    def test_no_once_option_means_deny(self):
        self.e.env["FAKE_OC_NO_ONCE"] = "1"
        self.start()
        self.ready("please perm")
        ask = self.c.until("ask")
        self.c.send(type="answer", ask_id=ask["ask_id"], choice="allow")
        self.c.until("state", state="ready")
        self.assertFalse(os.path.exists(self.afile))

    def test_hosted_default_is_not_used_silently(self):
        os.remove(os.path.join(self.e.home, ".config", "opencode", "opencode.json"))
        self.start()
        self.attach()
        self.say("please perm")
        st = self.c.get(lambda m: m.get("type") == "state" and m.get("reason"))
        self.assertEqual(st["reason"], "model_none")

    def _choose_later(self):
        cfg = os.path.join(self.e.home, ".config", "opencode", "opencode.json")
        old = open(cfg).read()
        os.remove(cfg)
        self.start()
        self.attach()
        self.say("hi")
        f = self.c.until("failed")
        self.assertIn("opencode.json", f["reason"])
        write(cfg, old)
        self.say("hi again")

    def test_model_chosen_later_works_without_attaching_again(self):
        self._choose_later()
        m = self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent")
        self.assertIsNotNone(m, self.c.log[-6:])
        self.assertIn("hi again", m["text"])

    def test_model_change_that_drops_the_approval_profile_is_refused(self):
        self.e.env["FAKE_OC_MODEL_DROPS_MODE"] = "1"
        self._choose_later()
        self.assertIsNotNone(self.c.until("failed"))


class Contract(unittest.TestCase):
    def test_no_switch_turns_approvals_off(self):
        root = os.path.join(os.path.dirname(HERE), "helper")
        bad = re.compile(r"approve[-_]?all|yolo|dangerously|skip[-_]?permission|bypass|auto[-_]?approve", re.I)
        for d, _, files in os.walk(root):
            if "__pycache__" in d:
                continue
            for f in files:
                for n, line in enumerate(open(os.path.join(d, f), errors="replace"), 1):
                    if bad.search(line):
                        self.fail(f"{f}:{n}: {line.strip()}")


if __name__ == "__main__":
    unittest.main()
