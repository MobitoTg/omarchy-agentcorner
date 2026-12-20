"""The panel asks Tailscale for devices on a schedule: 15 s while Machines or Files shows, 30 s while something
waits, otherwise never. Drawn in the offscreen preview (needs quickshell), with the panel's own Timer."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def preview_log(script, path=None):
    log = tempfile.mktemp(prefix="lp-poll-")
    try:
        subprocess.run([os.path.join(HERE, "preview.sh"), script], env={**os.environ, "LP_LOG": log, "PATH": path or os.environ["PATH"]},
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        with open(log) as f:
            return f.read()
    finally:
        try:
            os.unlink(log)
        except OSError:
            pass


def poll(script):
    txt = preview_log(script)
    return [(m[0] == "true", int(m[1])) for m in re.findall(r"PREVIEW_POLL running=(\w+) ms=(\d+)", txt)]


@unittest.skipUnless(shutil.which("quickshell"), "quickshell is not installed")
class Polling(unittest.TestCase):
    def test_warnings_show_and_go(self):
        err = 'raw:{"type":"error","code":"internal","text":"Something went wrong"};wait:200;shown:errorBar;'
        txt = preview_log('attach;wait:2500;raw:{"type":"disk","full":true};wait:200;shown:diskBar;' + err +
                          'click:errorBarClose;wait:200;shown:errorBar;' + err + 'send:hi;wait:200;shown:errorBar;'
                          'raw:{"type":"disk","full":false};wait:200;shown:diskBar;quit')
        self.assertEqual(re.findall(r"PREVIEW_SHOWN (\w+) (\w+)", txt),
                         [("diskBar", "true"), ("errorBar", "true"), ("errorBar", "false"), ("errorBar", "true"),
                          ("errorBar", "false"), ("diskBar", "false")])

    def test_which_claude_is_asked_only_when_there_is_a_choice(self):
        back = "click:profile-claude;wait:200;chosenas;quit"
        txt = preview_log("wait:600;rows:own;wait:300;choose:claude;wait:300;click:continueButton;wait:300;shown:whoContinue;"
                          "chosenas;" + back)
        self.assertIn("PREVIEW_SHOWN whoContinue true", txt)
        self.assertEqual(re.findall(r"PREVIEW_AS (.*)", txt), ["zed Claude Code (zed)", "claude Claude Code"])
        txt = preview_log("wait:600;rows:list;wait:300;choose:claude;wait:300;click:continueButton;wait:300;shown:whoContinue;quit")
        self.assertIn("PREVIEW_SHOWN whoContinue false", txt)

    def test_chat_count_clears_when_chat_shows(self):
        # Replies that arrive while another tab shows are counted; opening Chat tells the service they were read.
        txt = preview_log("attach;wait:2500;tab:1;wait:300;send:hi;wait:2500;unread;tab:0;wait:800;unread;"
                          "send:again;wait:2500;unread;tab:1;wait:300;send:more;wait:2500;unread;quit")
        got = [int(n) for n in re.findall(r"PREVIEW_UNREAD (\d+)", txt)]
        self.assertEqual(len(got), 4, txt[-2000:])
        self.assertGreater(got[0], 0)
        self.assertEqual(got[1:3], [0, 0])
        self.assertGreater(got[3], 0)

    def test_schedule(self):
        got = poll("attach;wait:800;pollcheck;tab:1;wait:600;pollcheck;tab:2;wait:600;pollcheck;tab:0;wait:600;pollcheck;"
                   'held:{"total":5,"cap":100,"items":[{"id":"a","device":"phone","name":"x.txt","size":5,"at":1,"state":"held","reason":""}]};'
                   "wait:300;pollcheck;"
                   'held:{"total":5,"cap":100,"items":[{"id":"a","device":"phone","name":"x.txt","size":5,"at":1,"state":"not_sent","reason":""}]};'
                   "wait:300;pollcheck;quit")
        self.assertEqual(got, [(False, 30000),      # Chat, nothing waiting: never
                               (True, 15000),       # Files
                               (True, 15000),       # Machines
                               (False, 30000),      # back on Chat
                               (True, 30000),       # an item is held: slower
                               (False, 30000)])     # Not sent is not waiting

    def test_attach_button_shows_when_joined_to_another_computer(self):
        txt = preview_log("attach;wait:800;shown:attachButton;remote:desk-pc|online;wait:400;shown:attachButton;"
                          "remote:desk-pc|offline;wait:400;shown:attachButton;quit")
        self.assertEqual(re.findall(r"PREVIEW_SHOWN attachButton (\w+)", txt), ["true"] * 3)

    def test_panel_steps_aside_for_the_attach_chooser(self):
        # A click in the chooser counts as a click outside the popup, so the panel must know it is up.
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "omarchy-file-select")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\nsleep 2\necho /tmp/notes.txt\n")
            os.chmod(fake, 0o755)
            txt = preview_log("attach;wait:800;choosing;click:attachButton;wait:700;choosing;wait:2500;choosing;"
                              "shown:attachButton;quit", path=d + os.pathsep + os.environ["PATH"])
        self.assertEqual(re.findall(r"PREVIEW_CHOOSING (\w+)", txt), ["false", "true", "false"])
        self.assertEqual(re.findall(r"PREVIEW_SHOWN attachButton (\w+)", txt), ["true"])

    def test_enter_sends_picked_files_without_a_message(self):
        with tempfile.TemporaryDirectory() as d:
            fake, one, two = (os.path.join(d, n) for n in ("omarchy-file-select", "one.txt", "two.txt"))
            for p in (one, two):
                with open(p, "w") as f:
                    f.write("x")
            with open(fake, "w") as f:
                # the first time one file is picked, the second time two
                f.write(f"#!/bin/sh\necho {one}\n[ -e {d}/again ] && echo {two}\ntouch {d}/again\n")
            os.chmod(fake, 0o755)
            pick = "click:attachButton;wait:900;click:composer;key:enter;wait:1200;"
            txt = preview_log("attach;wait:800;click:composer;key:enter;wait:500;said;" + pick + pick + "key:enter;wait:500;said;quit",
                              path=d + os.pathsep + os.environ["PATH"])
        self.assertEqual(re.findall(r"PREVIEW_SAID user (.*)", txt),
                         ["Here is a file: one.txt", "Here are some files: one.txt, two.txt"], txt[-1500:])   # an empty box alone sends nothing
        self.assertEqual(re.findall(r"PREVIEW_SAID agent .* read (one.txt)?.*?(two.txt)?:[0-9a-f]{64}$", txt, re.M)[-1][1], "two.txt")

    def picks(self, d, *trips):
        """A stand-in chooser: each trip to it picks the given files."""
        fake = os.path.join(d, "omarchy-file-select")
        with open(fake, "w") as f:
            f.write(f'#!/bin/sh\nn=$(cat {d}/n 2>/dev/null || echo 0)\necho $((n+1)) > {d}/n\nprintf "%s\\n" "$@" > {d}/args\ncase $n in\n')
            for i, t in enumerate(trips):
                f.write(f"{i}) " + "; ".join(f"echo {d}/{n}" for n in t) + ";;\n")
                for n in t:
                    with open(os.path.join(d, n), "w") as x:
                        x.write("x")
            f.write("esac\n")
        os.chmod(fake, 0o755)
        return d + os.pathsep + os.environ["PATH"]

    def test_a_second_trip_to_the_chooser_adds_files(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.picks(d, ["a.txt"], ["b.txt", "a.txt"], ["c.txt"])
            clip = "click:attachButton;wait:700;"
            # unpickButton: the first one found is a.txt's
            txt = preview_log("attach;wait:800;" + clip * 3 + "click:unpickButton;wait:200;focus;key:enter;wait:1000;said;shown:tooMany;quit", path=path)
        self.assertEqual(re.findall(r"PREVIEW_SAID user (.*)", txt), ["Here are some files: b.txt, c.txt"], txt[-1500:])
        self.assertEqual(re.findall(r"PREVIEW_FOCUS (\w+)", txt), ["composer"])
        self.assertIn("PREVIEW_SHOWN tooMany false", txt)

    def test_more_files_than_a_message_carries_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.picks(d, [f"f{i}.txt" for i in range(9)])
            txt = preview_log("attach;wait:800;click:attachButton;wait:700;shown:tooMany;key:enter;wait:1000;said;shown:tooMany;quit", path=path)
        self.assertEqual(re.findall(r"PREVIEW_SHOWN tooMany (\w+)", txt), ["true", "false"], txt[-1500:])
        self.assertEqual(re.findall(r"PREVIEW_SAID user (.*)", txt), ["Here are some files: " + ", ".join(f"f{i}.txt" for i in range(8))])

    def test_files_tab_sends_several_to_the_agent_in_one_message(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.picks(d, ["a.txt", "b.txt"])
            txt = preview_log("attach;wait:800;tab:1;wait:400;click:sendToAgent;wait:1500;said;quit", path=path)
            with open(os.path.join(d, "args")) as f:
                self.assertIn("--multiple", f.read())
        self.assertEqual(re.findall(r"PREVIEW_SAID user (.*)", txt), ["Here are some files: a.txt, b.txt"], txt[-1500:])

    def test_sending_is_in_sight_however_many_files_there_are(self):
        txt = preview_log("attach;wait:800;manyfiles:17;tab:1;wait:600;inview:sendToAgent;quit")
        self.assertEqual(re.findall(r"PREVIEW_INVIEW sendToAgent (\w+)", txt), ["true"], txt[-1500:])

    def test_every_button_is_reached_and_pressed_with_the_keyboard(self):
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "omarchy-file-select")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\nsleep 2\n")
            os.chmod(fake, 0o755)
            # From the message box: attach is the next stop.
            walk = "".join("key:tab;wait:60;focus;" for _ in range(6))
            txt = preview_log("attach;wait:800;click:composer;" + walk + "quit", path=d + os.pathsep + os.environ["PATH"])
            names = re.findall(r"PREVIEW_FOCUS (\w+)", txt)
            for n in ("attachButton", "closeButton", "menuButton", "tab1", "tab2", "tab3"):
                self.assertIn(n, names, txt[-1500:])
            to_clip = "key:tab;wait:60;" * (names.index("attachButton") + 1)
            for key in ("enter", "space"):
                txt = preview_log("attach;wait:800;click:composer;" + to_clip + f"focus;choosing;key:{key};wait:500;choosing;quit",
                                  path=d + os.pathsep + os.environ["PATH"])
                self.assertEqual(re.findall(r"PREVIEW_FOCUS (\w+)", txt), ["attachButton"], txt[-1500:])
                self.assertEqual(re.findall(r"PREVIEW_CHOOSING (\w+)", txt), ["false", "true"], key)

    def test_get_a_copy_with_the_keyboard(self):
        txt = preview_log("attach;wait:800;filerows;wait:400;click:composer;key:backtab;wait:80;focus;key:backtab;wait:80;focus;"
                          "key:backtab;wait:80;focus;key:backtab;wait:80;focus;key:backtab;wait:80;focus;quit")
        names = re.findall(r"PREVIEW_FOCUS (\w+)", txt)
        self.assertIn("copyButton", names, txt[-1500:])
        back = "key:backtab;wait:80;" * (names.index("copyButton") + 1)
        txt = preview_log("attach;wait:800;filerows;wait:400;click:composer;" + back + "key:enter;wait:300;quit")
        self.assertEqual(len(re.findall(r"PREVIEW_COPY (.*)", txt)), 1, txt[-1500:])

    def test_get_a_copy_in_the_chat(self):
        one = '{"mid":"f2","idx":0,"name":"export-before-after.png","reason":"%s","state":"%s"}'
        txt = preview_log("attach;wait:800;filerows;wait:400;textof:copyLabel;click:copyButton;wait:300;"
                          "copystate:" + one % ("", "getting") + ";wait:200;textof:copyLabel;"
                          "copystate:" + one % ("", "done") + ";wait:200;textof:copyLabel;"
                          "copystate:" + one % ("No room", "failed") + ";wait:200;textof:copyLabel;textof:fileNote;quit")
        self.assertEqual(re.findall(r"PREVIEW_COPY (.*)", txt), ["f2:0"], txt[-1500:])
        self.assertEqual(re.findall(r"PREVIEW_TEXT copyLabel (.*)", txt), ["Get a copy", "Getting", "Saved in Downloads", "Get a copy"])
        self.assertIn("Couldn't get the file: No room", re.findall(r"PREVIEW_TEXT fileNote (.*)", txt))


if __name__ == "__main__":
    unittest.main()
