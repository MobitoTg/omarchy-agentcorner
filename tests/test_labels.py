"""A request's title says what will really happen: a command is never labelled as a file write."""
import importlib.machinery
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
DRV = os.path.join(os.path.dirname(HERE), "helper", "drivers")


def load(name):
    l = importlib.machinery.SourceFileLoader("lp_" + name, os.path.join(DRV, name))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("lp_" + name, l))
    l.exec_module(m)
    return m


class Labels(unittest.TestCase):
    def test_claude_command_is_run(self):
        m = load("claude")
        for tool, inp, word in (("Bash", {"command": "rm -rf x"}, "Run"),
                                ("Write", {"file_path": "/a/b.txt"}, "Write"),
                                ("Edit", {"file_path": "/a/b.txt"}, "Edit")):
            self.assertTrue(m.describe(tool, inp)[0].startswith(word), tool)

    def test_pi_command_is_run(self):
        m = load("pi")
        self.assertTrue(m.describe("bash", {"command": "ls"})[0].startswith("Run"))
        self.assertTrue(m.describe("write", {"path": "a.txt"})[0].startswith("Change"))

    def test_fake_command_is_not_write(self):
        # The fake driver is a script that reads stdin when run, so take just the function.
        import ast
        src = open(os.path.join(DRV, "fake")).read()
        fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "ask_title")
        ns = {}
        exec(compile(ast.Module([fn], []), "fake", "exec"), ns)
        m = type("M", (), ns)
        for t in ("perm long", "perm huge", "perm hidden"):
            self.assertEqual(m.ask_title(t), "Run a command")
        self.assertEqual(m.ask_title("perm"), "Write a.txt")


if __name__ == "__main__":
    unittest.main()
