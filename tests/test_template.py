"""T16: the route 3 template (docs/driver-template) wrapping a small test command."""
import os
import re
import sys
import time
import unittest

from harness import Env, ROOT

TEMPLATE = os.path.join(ROOT, "docs", "driver-template")

# The "agent": colour codes round the text, and one text that leaves a child running.
PROGRAM = """#!{py}
import os, subprocess, sys, time
text = sys.argv[1]
if text == "linger":
    child = subprocess.Popen(["sleep", "300"])
    open({pids!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
    print("started", flush=True)
    time.sleep(300)
if text == "orphan":
    # exits at once but leaves a child holding the output open
    child = subprocess.Popen(["sleep", "300"])
    open({pids!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
    print("started", flush=True)
    sys.exit(0)
if text == "stubborn":
    # dies on SIGTERM; its child ignores it
    child = subprocess.Popen([sys.executable, "-c",
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(300)"])
    open({pids!r}, "w").write(f"{{os.getpid()}} {{child.pid}}")
    print("started", flush=True)
    time.sleep(300)
if text == "stdin":
    print("stdin says", repr(sys.stdin.read()))
else:
    print("\\x1b[1;31mred\\x1b[0m \\x1b]0;title\\x07" + text, "args=%d" % (len(sys.argv) - 1), flush=True)
    print("\\x1b[32mgreen\\x1b[0m", file=sys.stderr)
"""


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    with open(f"/proc/{pid}/stat") as f:
        return f.read().rsplit(")", 1)[1].split()[0] != "Z"


class Template(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.pids = os.path.join(self.e.work, "pids")
        prog = os.path.join(self.e.work, "agent.py")
        with open(prog, "w") as f:
            f.write(PROGRAM.format(py=sys.executable, pids=self.pids))
        os.chmod(prog, 0o700)
        src = open(TEMPLATE).read()
        line = re.search(r"^COMMAND = .*$", src, re.M)
        self.assertTrue(line, "the template has no COMMAND line")
        d = os.path.join(self.e.home, "config", "drivers")
        os.makedirs(d, mode=0o700)
        os.chmod(os.path.dirname(d), 0o700)
        self.script = os.path.join(d, "wrapped")
        with open(self.script, "w") as f:
            f.write(src.replace(line.group(0), f"COMMAND = [{prog!r}]"))
        os.chmod(self.script, 0o700)
        self.e.start()
        self.c = self.e.client()
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def tearDown(self):
        for p in self.leftovers():
            try:
                os.kill(p, 9)
            except ProcessLookupError:
                pass
        self.e.cleanup()

    def leftovers(self):
        try:
            with open(self.pids) as f:
                return [int(x) for x in f.read().split()]
        except (OSError, ValueError):
            return []

    def attach(self):
        self.c.send(type="attach", kind="wrapped", name="Wrapped", folder=self.e.work, trusted=True,
                    accept_untested=True)
        r = self.c.get(lambda m: m.get("type") in ("agent", "error"), timeout=20)
        self.assertEqual(r["type"], "agent", r)
        return r

    def say(self, text):
        self.c.send(type="send", id=f"u{time.time_ns()}", text=text, files=[])

    def reply(self, timeout=20):
        return self.c.get(lambda m: m.get("type") == "message" and m.get("from") == "agent", timeout)

    def test_t16_message_in_plain_reply_out_and_label(self):
        self.assertEqual(os.stat(TEMPLATE).st_mode & 0o111, 0, "the template must not be executable")
        self.assertEqual(self.attach()["level"], "added")      # the label is drawn from this level
        self.c.send(type="hello", proto=1)
        self.assertEqual(self.c.until("snapshot")["agent"]["level"], "added")
        # One argument, no shell: $HOME and ; reach the command as typed.
        self.say("a $HOME; echo hi 'x'")
        m = self.reply()
        self.assertIsNotNone(m, self.c.log[-5:])
        self.assertEqual(m["text"].splitlines()[0], "red a $HOME; echo hi 'x' args=1")
        self.assertIn("green", m["text"])                       # errors come back too
        self.assertNotIn("\x1b", m["text"])
        self.assertNotIn("\x07", m["text"])
        self.assertTrue(self.c.until("state", state="ready"))
        # Input is closed: a command that reads it gets nothing and doesn't hang.
        self.say("stdin")
        self.assertEqual(self.reply()["text"], "stdin says ''")

    def test_t16_stop_leaves_no_process(self):
        self.attach()
        self.say("linger")
        self.assertTrue(self.c.until("state", state="working"))
        for _ in range(100):
            if len(self.leftovers()) == 2:
                break
            time.sleep(0.1)
        parent, child = self.leftovers()
        self.assertTrue(alive(parent) and alive(child))
        self.c.send(type="stop")
        m = self.reply()
        self.assertIsNotNone(m, self.c.log[-5:])
        self.assertIn("[stopped]", m["text"])
        self.assertTrue(self.c.until("state", state="ready"))
        for _ in range(50):
            if not alive(parent) and not alive(child):
                break
            time.sleep(0.1)
        self.assertFalse(alive(parent), "the command is still running after Stop")
        self.assertFalse(alive(child), "something the command started is still running after Stop")

    def stop_case(self, text):
        self.attach()
        self.say(text)
        self.assertTrue(self.c.until("state", state="working"))
        for _ in range(100):
            if len(self.leftovers()) == 2:
                break
            time.sleep(0.1)
        parent, child = self.leftovers()
        time.sleep(0.5)         # for "stubborn", let the child install its handler
        self.c.send(type="stop")
        m = self.reply(timeout=8)
        self.assertIsNotNone(m, "no reply within 8 s of Stop: " + str(self.c.log[-4:]))
        self.assertTrue(self.c.until("state", state="ready"))
        for _ in range(50):
            if not alive(parent) and not alive(child):
                break
            time.sleep(0.1)
        self.assertFalse(alive(child), "something the command started is still running after Stop")
        self.assertFalse(alive(parent))

    def test_t16_stop_after_the_command_exited_but_left_a_child(self):
        self.stop_case("orphan")

    def test_t16_stop_kills_a_child_that_ignores_sigterm(self):
        self.stop_case("stubborn")

    def test_t16_missing_program_says_so(self):
        with open(self.script) as f:
            src = f.read()
        with open(self.script, "w") as f:
            f.write(re.sub(r"^COMMAND = .*$", 'COMMAND = ["/nonexistent/agent"]', src, flags=re.M))
        os.chmod(self.script, 0o700)
        self.attach()
        self.say("hi")
        m = self.c.get(lambda m: m.get("type") == "failed", 20)
        self.assertIsNotNone(m, self.c.log[-5:])
        self.assertIn("/nonexistent/agent", m["reason"])
        self.assertTrue(self.c.until("state", state="ready"))


if __name__ == "__main__":
    unittest.main()
