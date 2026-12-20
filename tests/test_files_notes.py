"""Two small lines in the panel: the iPhone note after a send, and how to get files from another computer."""
import json
import shutil
import unittest

from test_polling import preview_log


def machines(os_name):
    return json.dumps({"type": "machines", "state": "running", "self": {"name": "pc", "os": "linux"}, "devices": [
        {"id": "100.0.0.2", "name": "Phone", "os": os_name, "online": True, "since": None, "can_send": True, "reason": None}]})


def sent(state):
    return json.dumps({"type": "send_state", "sid": 1, "device": "Phone", "name": "a.txt", "state": state, "reason": ""})


def run(os_name, state="sent"):
    txt = preview_log(f"fakeagent:Demo|added|ready;tab:2;wait:500;raw:{sent(state)};wait:2500;raw:{machines(os_name)};shown:iosNote;quit")
    return txt


@unittest.skipUnless(shutil.which("quickshell"), "quickshell is not installed")
class Notes(unittest.TestCase):
    def test_note_after_a_send_to_an_iphone_or_ipad(self):
        for os_name in ("iOS", "iPadOS"):
            self.assertIn("PREVIEW_SHOWN iosNote true", run(os_name), os_name)

    def test_no_note_for_other_systems_or_before_it_arrived(self):
        self.assertIn("PREVIEW_SHOWN iosNote false", run("android"))
        self.assertIn("PREVIEW_SHOWN iosNote false", run("iOS", "waiting"))
        self.assertIn("PREVIEW_SHOWN iosNote false", run("iOS", "failed"))

    def test_files_tab_empty_state_says_how_to_get_files_from_another_computer(self):
        txt = preview_log("fakeagent:Demo|added|ready;tab:1;wait:500;shown:filesEmptyJoin;textof:filesEmptyJoin;quit")
        self.assertIn("PREVIEW_SHOWN filesEmptyJoin true", txt)
        self.assertIn("PREVIEW_TEXT filesEmptyJoin To get files from another computer, join its agent from Chat.", txt)


if __name__ == "__main__":
    unittest.main()
