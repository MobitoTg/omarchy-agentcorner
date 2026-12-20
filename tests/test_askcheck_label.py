"""What the panel says about an added agent's ask check: four states, and a Retry button where it helps."""
import re
import shutil
import unittest

from test_polling import preview_log


def run(level, reason="", extra=""):
    steps = f"fakeagent:Demo|{level}|ready||{reason};wait:400;shown:untestedLabel;textof:untestedText;shown:retryCheck;{extra}quit"
    txt = preview_log(steps)
    shown = re.findall(r"PREVIEW_SHOWN (\w+) (\w+)", txt)
    return dict(shown), "".join(re.findall(r"PREVIEW_TEXT untestedText (.*)", txt)), txt


@unittest.skipUnless(shutil.which("quickshell"), "quickshell is not installed")
class Labels(unittest.TestCase):
    def test_asked_is_a_calm_line_without_retry(self):
        shown, text, _ = run("asked")
        self.assertEqual(text, "Asks before changing files (checked on this PC).")
        self.assertEqual(shown["retryCheck"], "false")

    def test_acts_warns(self):
        shown, text, _ = run("acts")
        self.assertEqual(shown["untestedLabel"], "true")
        self.assertEqual(text, "Acted without asking in a check. Use it only in folders you don't mind it changing.")
        self.assertEqual(shown["retryCheck"], "false")

    def test_unknown_gives_the_reason_and_retry(self):
        shown, text, txt = run("unknown", "Quota exceeded", "click:retryCheck;wait:300;")
        self.assertEqual(text, "Couldn't check yet: Quota exceeded.")
        self.assertEqual(shown["retryCheck"], "true")
        self.assertIn("PREVIEW_RETRY x", txt)            # the click asked the service to check again

    def test_checking(self):
        shown, text, _ = run("checking")
        self.assertEqual(text, "Checking that it asks first…")
        self.assertEqual(shown["retryCheck"], "false")

    def test_never_checked_keeps_the_old_label_and_offers_retry(self):
        shown, text, _ = run("added")
        self.assertEqual(text, "Not tested. May act without asking.")
        self.assertEqual(shown["retryCheck"], "true")

    def test_builtin_shows_nothing(self):
        shown, _, _ = run("tested")
        self.assertEqual(shown["untestedLabel"], "false")

    def test_a_joined_agent_has_no_retry(self):
        txt = preview_log("remote:desk|online;wait:300;raw:{\"type\":\"agent\",\"kind\":\"x\",\"name\":\"D\",\"folder\":\"\","
                          "\"level\":\"unknown\",\"remote\":{\"host\":\"desk\",\"machine\":\"desk\"}};wait:300;shown:untestedLabel;shown:retryCheck;quit")
        self.assertIn("PREVIEW_SHOWN untestedLabel true", txt)
        self.assertIn("PREVIEW_SHOWN retryCheck false", txt)

    def test_permission_card_drops_the_untested_line_only_for_asked(self):
        for level, want in (("asked", "false"), ("added", "true"), ("acts", "true"), ("unknown", "true")):
            txt = preview_log(f"fakeagent:Demo|{level}|ready;wait:300;ask:Write a.txt|x;wait:400;shown:untestedCardLine;quit")
            self.assertIn(f"PREVIEW_SHOWN untestedCardLine {want}", txt, level)


if __name__ == "__main__":
    unittest.main()
