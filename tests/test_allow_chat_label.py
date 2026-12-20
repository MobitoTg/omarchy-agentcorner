"""The permission card's third choice: shown only when the agent can remember it, and it answers allow_chat."""
import re
import shutil
import unittest

from test_polling import preview_log

CARD = ('{"type":"ask","ask_id":"a1","kind":"permission","title":"Write a.txt","detail":"x","answerable":true,'
        '"free_text":true,"options":[%s]}')


def run(opts, extra=""):
    raw = CARD % opts
    return preview_log(f"fakeagent:Demo|added|ready;wait:300;raw:{raw};wait:400;shown:allowChatButton;scrollend;wait:200;{extra}quit")


@unittest.skipUnless(shutil.which("quickshell"), "quickshell is not installed")
class AllowChat(unittest.TestCase):
    def test_offered_and_sends_allow_chat(self):
        txt = run('{"id":"allow"},{"id":"deny"},{"id":"allow_chat","scope":"commands"}', "click:allowChatButton;wait:300;")
        self.assertIn("PREVIEW_SHOWN allowChatButton true", txt)
        self.assertIn("PREVIEW_ANSWER a1 allow_chat", txt)

    def test_not_offered_when_the_agent_cannot_remember(self):
        txt = run('{"id":"allow"},{"id":"deny"}')
        self.assertIn("PREVIEW_SHOWN allowChatButton false", txt)

    def test_no_button_without_words_for_what_it_covers(self):
        for o in ('{"id":"allow_chat"}', '{"id":"allow_chat","scope":"everything"}'):
            self.assertIn("PREVIEW_SHOWN allowChatButton false", run('{"id":"allow"},{"id":"deny"},' + o))

    def test_allow_once_and_deny_still_answer_as_before(self):
        txt = run('{"id":"allow"},{"id":"deny"},{"id":"allow_chat","scope":"commands"}', "click:allowButton;wait:300;")
        self.assertEqual(re.findall(r"PREVIEW_ANSWER (\w+) (\w+)", txt), [("a1", "allow")])


if __name__ == "__main__":
    unittest.main()
