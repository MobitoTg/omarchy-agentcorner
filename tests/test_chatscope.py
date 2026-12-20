"""What one "for this chat" click may cover."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from harness import ROOT

sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
import chatscope  # noqa: E402
import openfile  # noqa: E402


class Scope(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = t.name
        self.f = os.path.join(t.name, "work")
        os.makedirs(self.f + "/src")

    def edit(self, p):
        return chatscope.by_tool("Edit", {"file_path": p}, self.f)

    def test_ordinary_files_in_the_folder(self):
        for p in ("a.txt", "src/new.py", self.f + "/src/a.py"):
            self.assertEqual(self.edit(p), ("edits", "edits"), p)

    def test_always_asks(self):
        os.symlink(self.d, self.f + "/out")
        os.symlink(self.f + "/src", self.f + "/ok")
        open(self.f + "/plain.txt", "w").close()
        os.symlink(self.f + "/plain.txt", self.f + "/server.key")
        for p in ("../x", self.d + "/x", "/etc/passwd", "out/x", ".env", "src/.env.local", "prod.env", "server.PEM",
                  "server.key", ".git/hooks/pre-commit", ".vscode/tasks.json", ".claude/settings.json", "", None, 5, self.f, "a\0b"):
            self.assertIsNone(self.edit(p), p)
        self.assertIsNotNone(self.edit("ok/a.py"))
        for tool in ("Read", "Glob", "Grep", "Task", None, 3):
            self.assertIsNone(chatscope.by_tool(tool, {"file_path": "a.txt"}, self.f), tool)

    def test_every_path_of_an_acp_edit_counts(self):
        def acp(**k):
            return chatscope.acp(k, self.f)
        self.assertEqual(acp(kind="edit", rawInput={"filepath": "a.txt"}), ("edits", "edits"))
        self.assertIsNone(acp(kind="edit", rawInput={"filePath": "a.txt"}, locations=[{"path": "/etc/hosts"}]))
        self.assertIsNone(acp(kind="edit", rawInput={"filePath": "a.txt"}, content=[{"type": "diff", "path": ".env"}]))
        self.assertIsNone(acp(kind="edit", title="Edit something"))
        self.assertIsNone(acp(kind="edit", rawInput={"edits": [{"path": "/etc/x"}]}, locations=[{"path": "a.txt"}]))
        self.assertEqual(acp(kind="edit", rawInput={"edits": [{"path": "a.txt"}]}), ("edits", "edits"))
        deep = {"path": "/etc/x"}
        for _ in range(40):
            deep = {"a": deep}
        self.assertIsNone(acp(kind="edit", rawInput=deep, locations=[{"path": "a.txt"}]))
        for k in ("read", "delete", "move", "other", "switch_mode", None, []):
            self.assertIsNone(acp(kind=k, rawInput={"path": "a.txt"}), k)

    def test_a_file_swapped_before_opening_never_reaches_the_opener(self):
        p, real = self.f + "/a.txt", openfile._judge
        with open(p, "w") as f:
            f.write("mine")
        n = []

        def swap(*a):
            r = real(*a)
            if not n:
                os.rename(p, p + ".old")
                os.symlink("/etc/hostname", p)
            n.append(1)
            return r
        openfile._judge = swap
        home = tempfile.mkdtemp(prefix="lp-home-")
        try:
            with mock.patch.dict(os.environ, {"AGENTCORNER_HOME": home}), \
                    mock.patch.object(openfile.subprocess, "Popen") as popen:
                self.assertEqual(openfile.launch(p, self.f), "open")
            got = popen.call_args[0][0][1]
            self.assertTrue(got.startswith(home))
            self.assertEqual(open(got).read(), "mine")      # the file that was judged, not the link's target
        finally:
            openfile._judge = real
            shutil.rmtree(home, ignore_errors=True)
        self.assertEqual(len(n), 1)


if __name__ == "__main__":
    unittest.main()
