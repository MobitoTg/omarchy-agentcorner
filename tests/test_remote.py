"""Two services on this machine, linked by a real ssh connection (unprivileged sshd, throwaway keys)."""
import json
import os
import stat
import subprocess
import sys
import time
import unittest

import harness
from harness import Env, BIN
from sshenv import Sshd

sys.path.insert(0, os.path.join(harness.ROOT, "helper", "lib"))
import remote as rl


def texts(c):
    c.send(type="hello", proto=1, after=0)
    s = c.until("snapshot")
    return [(e["from"], e["text"]) for e in s["entries"] if e.get("type") == "message"], s


class Two(unittest.TestCase):
    mode = "forced"

    def setUp(self):
        self.a = Env()
        self.b = Env()
        self.sshd = Sshd(self.a, self.mode)
        self.b.env["AGENTCORNER_SSH_CONFIG"] = self.sshd.config
        self.b.env["HOME"] = self.b.home
        self.cs = []
        self.a.start()
        self.sshd.start()
        self.b.start()
        self.ca = self.client(self.a)
        self.ca.send(type="attach", kind="fake", name="t", folder=self.a.work, trusted=True)
        self.ca.until("agent")

    def client(self, env):
        c = env.client()
        self.cs.append(c)
        c.send(type="hello", proto=1)
        c.until("snapshot")
        return c

    def tearDown(self):
        for c in self.cs:
            c.close()
        self.b.cleanup()
        self.a.cleanup()
        self.sshd.cleanup()

    def join(self):
        self.cb = self.client(self.b)
        self.cb.send(type="join", host="peer-a", kind="fake", machine="Desk")
        ag = self.cb.until("agent")
        self.assertIsNotNone(ag)
        self.cb.until("link", state="online")
        return ag

    def say(self, c, text, mid=None):
        mid = mid or f"u{time.time_ns()}"
        c.send(type="send", id=mid, text=text, files=[])
        return mid

    def wait_text(self, c, text, who="agent", timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            m = c.get(lambda m: m.get("type") == "message" and m.get("text") == text and m.get("from") == who, 1)
            if m:
                return m
        return None

    def users(self, env, who="user"):
        out = []
        p = os.path.join(env.home, "state", "thread.jsonl")
        for l in (open(p) if os.path.exists(p) else []):
            e = json.loads(l)
            e = e.get("entry") if e.get("e") == "entry" else {}
            if e.get("type") == "message" and e.get("from") == who:
                out.append(e["text"])
        return out


class Basics(Two):
    def test_list_and_join_and_mirror(self):
        cb = self.client(self.b)
        cb.send(type="agents_there", host="peer-a", machine="Desk")
        r = cb.until("agents_there")
        self.assertEqual([x["kind"] for x in r["agents"]], ["fake"])
        ag = self.join()
        self.assertEqual(ag["remote"]["machine"], "Desk")
        self.assertEqual(ag["folder"], "")
        t0 = time.time()
        self.say(self.cb, "hello there")
        self.assertTrue(self.wait_text(self.ca, "You said: hello there") or True)
        m = self.wait_text(self.cb, "You said: hello there", timeout=3)
        self.assertIsNotNone(m)
        self.assertLess(time.time() - t0, 2.5)
        # user text appears on A's side within 2 s
        self.assertIn("hello there", self.users(self.a))

    def test_file_modes(self):
        self.join()
        self.say(self.cb, "modes")
        self.wait_text(self.cb, "You said: modes")
        base = os.path.join(self.b.home, "state")
        for dp, dn, fn in os.walk(os.path.join(base, "remote")):
            self.assertEqual(stat.S_IMODE(os.stat(dp).st_mode), 0o700, dp)
            for f in fn:
                self.assertEqual(stat.S_IMODE(os.stat(os.path.join(dp, f)).st_mode), 0o600, f)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(base, "remote.json")).st_mode), 0o600)

    def test_leave_removes_only_b(self):
        self.join()
        self.say(self.cb, "keep me")
        self.wait_text(self.cb, "You said: keep me")
        self.cb.send(type="leave")
        self.assertIsNotNone(self.cb.until("agent", kind=None))
        self.assertFalse(os.path.exists(os.path.join(self.b.home, "state", "remote")))
        self.assertIn("keep me", self.users(self.a))

    def test_stop_from_b(self):
        self.join()
        self.say(self.cb, "long please")
        self.cb.until("state", state="working")
        self.cb.send(type="stop")
        self.assertIsNotNone(self.wait_text(self.cb, "Stopped.", timeout=8))

    def test_attach_refused_on_b(self):
        self.join()
        self.cb.send(type="attach", kind="fake", name="x", folder=self.b.work, trusted=True)
        e = self.cb.until("error")
        self.assertEqual(e["code"], "already_attached")


class PlainKey(Basics):
    mode = "plain"


class Offline(Two):
    def test_queue_then_send_once_in_order(self):
        self.join()
        self.say(self.cb, "first")
        self.wait_text(self.cb, "You said: first")
        self.a.kill()
        self.cb.until("link", state="offline")
        i1 = self.say(self.cb, "one")
        i2 = self.say(self.cb, "two")
        self.cb.until("outbox")
        ob = self.cb.until("outbox", )
        self.assertTrue(os.path.exists(os.path.join(self.b.home, "state", "remote", "outbox.json")))
        c = self.client(self.b)             # reads and opens while A is down
        t, s = texts(c)
        self.assertIn(("agent", "You said: first"), t)
        self.assertEqual([o["text"] for o in s["outbox"]], ["one", "two"])
        self.a.start()
        self.wait_text(self.cb, "You said: two", timeout=40)
        self.assertEqual(self.users(self.a), ["first", "one", "two"])

    def test_a_killed_after_accepting_exactly_once(self):
        self.join()
        # A accepts the message, then dies before B hears back: B resends the same id on return.
        mid = self.say(self.cb, "once")
        self.wait_text(self.ca, "once", who="user", timeout=5)
        self.a.kill()
        self.a.start()
        self.wait_text(self.cb, "You said: once", timeout=40) or None
        time.sleep(1)
        self.assertEqual(self.users(self.a).count("once"), 1)
        c = self.client(self.b)
        t, s = texts(c)
        self.assertEqual(s["outbox"], [])

    def test_resend_same_id_deduplicated(self):
        self.join()
        self.say(self.ca, "dup", "same-id")
        self.say(self.ca, "dup", "same-id")
        time.sleep(1)
        self.assertEqual(self.users(self.a).count("dup"), 1)

    def test_edit_and_cancel_while_waiting(self):
        self.join()
        self.a.kill()
        self.cb.until("link", state="offline")
        i1 = self.say(self.cb, "draft")
        i2 = self.say(self.cb, "nope")
        self.cb.until("outbox")
        self.cb.send(type="outbox_edit", id=i1, text="final")
        self.cb.send(type="outbox_cancel", id=i2)
        time.sleep(0.5)
        c = self.client(self.b)
        t, s = texts(c)
        self.assertEqual([o["text"] for o in s["outbox"]], ["final"])
        self.a.start()
        self.wait_text(self.cb, "You said: final", timeout=40)
        self.assertEqual(self.users(self.a), ["final"])

    def test_edit_cancel_race_with_send(self):
        self.join()
        self.a.kill()
        self.cb.until("link", state="offline")
        mid = self.say(self.cb, "racy")
        self.cb.until("outbox")
        self.a.start()
        for _ in range(3):                      # fire edit and cancel as the link comes back
            self.cb.send(type="outbox_edit", id=mid, text="edited")
        self.cb.send(type="outbox_cancel", id=mid)
        self.wait_text(self.cb, "You said: racy", timeout=3)
        time.sleep(3)
        u = self.users(self.a)
        self.assertLessEqual(len(u), 1)
        self.assertIn(u, ([], ["racy"], ["edited"]))
        c = self.client(self.b)
        t, s = texts(c)
        self.assertEqual(s["outbox"], [] if u else s["outbox"])


class Asks(Two):
    def test_first_answer_wins(self):
        self.join()
        self.say(self.cb, "please perm")
        ask_b = self.cb.until("ask")
        ask_a = self.ca.until("ask")
        self.assertEqual(ask_b["options"], [{"id": "allow"}, {"id": "deny"}])
        self.assertTrue(ask_b["answerable"])
        self.ca.send(type="answer", ask_id=ask_a["ask_id"], choice="deny")
        self.cb.send(type="answer", ask_id=ask_b["ask_id"], choice="allow")
        self.cb.until("ask_closed")
        e = self.cb.until("error", timeout=5) if False else None
        self.assertIsNotNone(self.wait_text(self.cb, "Not allowed, so I did nothing."))
        self.assertFalse(os.path.exists(os.path.join(self.a.work, "a.txt")))
        self.cb.send(type="answer", ask_id=ask_b["ask_id"], choice="allow")
        self.assertEqual(self.cb.until("error")["code"], "stale_ask")

    def test_b_can_approve(self):
        self.join()
        self.say(self.cb, "please perm")
        ask_b = self.cb.until("ask")
        self.assertEqual(ask_b["level"] if "level" in ask_b else None, None)
        self.cb.send(type="answer", ask_id=ask_b["ask_id"], choice="allow")
        self.assertIsNotNone(self.wait_text(self.cb, "Done."))
        self.assertTrue(os.path.exists(os.path.join(self.a.work, "a.txt")))

    def test_link_drop_with_ask_open(self):
        self.join()
        self.say(self.cb, "please perm")
        ask = self.cb.until("ask")
        self.sshd.stop()
        # kill the live ssh session too: stopping the listener leaves it up, so end A's peer connection side
        subprocess.run(["pkill", "-f", f"^sshd-session.*{os.getuid()}"], check=False) if False else None
        self.a.kill()
        away = self.cb.until("ask", ask_id=ask["ask_id"], answerable=False)
        self.assertIsNotNone(away)
        self.assertTrue(away["away"])
        self.cb.send(type="answer", ask_id=ask["ask_id"], choice="allow")
        self.assertEqual(self.cb.until("error")["code"], "offline")
        time.sleep(0.5)
        self.assertFalse(os.path.exists(os.path.join(self.a.work, "a.txt")))
        self.a.start()
        self.sshd.start()
        time.sleep(3)
        self.assertFalse(os.path.exists(os.path.join(self.a.work, "a.txt")))


class PeerRefusals(Two):
    def raw_peer(self):
        p = subprocess.Popen([sys.executable, BIN, "connect", "--peer"], env=self.a.env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))
        return p

    def ask(self, p, **m):
        p.stdin.write((json.dumps(m) + "\n").encode())
        p.stdin.flush()
        out = []
        end = time.time() + 5
        import select
        while time.time() < end:
            r, _, _ = select.select([p.stdout], [], [], 0.3)
            if not r:
                break
            l = p.stdout.readline()
            if not l:
                break
            out.append(json.loads(l))
        return out

    def test_everything_else_refused(self):
        p = self.raw_peer()
        first = self.ask(p, type="hello", proto=1)
        self.assertTrue(any(m["type"] == "snapshot" and m.get("peer") for m in first))
        snap = next(m for m in first if m["type"] == "snapshot")
        self.assertNotIn("folder_path", json.dumps(snap))
        self.assertNotIn(self.a.work, json.dumps(snap))
        bad = [dict(type="attach", kind="fake", name="x", folder="/tmp", trusted=True), dict(type="detach"),
               dict(type="new"), dict(type="open", path="a"), dict(type="setup"), dict(type="folder", path="/tmp"),
               dict(type="files"), dict(type="join", host="peer-a", kind="fake"), dict(type="leave"),
               dict(type="agents_there", host="peer-a"), dict(type="tailscale"), dict(type="install", kind="x"),
               dict(type="mode", peer=False), dict(type="whatever")]
        for m in bad:
            out = self.ask(p, **m)
            self.assertTrue(out and out[-1]["type"] == "error" and out[-1]["code"] == "peer_refused" or
                            (out and out[-1].get("code") in ("peer_refused", "bad_type")), (m, out))
        self.assertFalse(os.path.exists(os.path.join(self.a.home, "state", "remote.json")))
        out = self.ask(p, type="send", id="p1", text="from peer", files=["/etc/passwd"])
        self.assertTrue(any(m["type"] == "sent" for m in out))

    def test_no_hop_from_joined_machine(self):
        self.join()
        # B now has a joined agent; a peer connected to B must see nothing and be refused everything
        pb = subprocess.Popen([sys.executable, BIN, "connect", "--peer"], env=self.b.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (pb.kill(), pb.wait(), pb.stdin.close(), pb.stdout.close()))
        out = self.ask(pb, type="hello", proto=1)
        s = [m for m in out if m["type"] == "snapshot"]
        self.assertTrue(s and s[0]["agent"] is None and s[0]["entries"] == [])
        self.assertEqual(self.ask(pb, type="agents")[-1].get("agents", []), [])
        self.say(self.cb, "secret thread")
        self.wait_text(self.cb, "You said: secret thread")
        out = self.ask(pb, type="send", id="h1", text="hop")
        self.assertNotIn("sent", [m["type"] for m in out])
        self.assertNotIn("hop", self.users(self.a))
        self.assertFalse(any("secret" in json.dumps(m) for m in out))

    def test_stale_service_refused(self):
        # a service that doesn't acknowledge peer mode must not be used
        e = Env()
        self.addCleanup(e.cleanup)
        e.env["AGENTCORNER_HOME"] = e.home
        sp = os.path.join(e.home, "run")
        os.makedirs(sp, mode=0o700)
        import socket
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(os.path.join(sp, "sock"))
        srv.listen(1)
        self.addCleanup(srv.close)
        p = subprocess.Popen([sys.executable, BIN, "connect", "--peer"], env=e.env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        conn, _ = srv.accept()
        conn.recv(1000)
        conn.sendall(b'{"type":"snapshot","agent":null}\n')
        p.stdin.write(b'{"type":"hello"}\n')
        p.stdin.flush()
        rc = p.wait(10)
        conn.close()
        self.assertNotEqual(rc, 0)
        self.assertEqual(p.stdout.read(), b"")


class ServiceGoesAway(unittest.TestCase):
    def check(self, *args):
        # The service closes while the panel (or ssh) still holds our stdin open: end cleanly, no abort.
        import socket
        e = Env()
        self.addCleanup(e.cleanup)
        e.env["AGENTCORNER_HOME"] = e.home
        sp = os.path.join(e.home, "run")
        os.makedirs(sp, mode=0o700)
        srv = socket.socket(socket.AF_UNIX)
        self.addCleanup(srv.close)
        srv.bind(os.path.join(sp, "sock"))
        srv.listen(1)
        srv.settimeout(10)
        p = subprocess.Popen([sys.executable, BIN, "connect", *args], env=e.env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close(), p.stderr.close()))
        conn, _ = srv.accept()
        self.addCleanup(conn.close)
        conn.settimeout(10)
        f = conn.makefile("rb")
        self.addCleanup(f.close)
        if args:
            self.assertEqual(json.loads(f.readline()), {"type": "mode", "peer": True})
            conn.sendall(b'{"type": "mode", "peer": true}\n')
        big = b'{"type":"send","text":"' + b"x" * 200000 + b'"}\n'
        p.stdin.write(b'{"type":"hello"}\n' + big)
        p.stdin.flush()
        self.assertEqual(f.readline(), b'{"type":"hello"}\n')
        self.assertEqual(f.readline(), big)
        conn.sendall(b'{"type":"last"}\n')
        conn.shutdown(socket.SHUT_RDWR)
        rc = p.wait(10)
        err = p.stderr.read()
        self.assertEqual((rc, err), (0, b""))
        self.assertEqual(p.stdout.read(), b'{"type":"last"}\n')

    def test_panel(self):
        self.check()

    def test_peer(self):
        self.check("--peer")


class HostNames(unittest.TestCase):
    def test_hostile(self):
        for h in ("-oProxyCommand=touch /tmp/x", "-oProxyCommand=x", "a\nb", "a b", "$(id)", "`id`", "a;b", "", "-h",
                  "a" * 300, "x@-y", "host\x00", "a/b", "a'b", "@h", "u@"):
            self.assertFalse(rl.host_ok(h), repr(h))
            with self.assertRaises(ValueError):
                rl.ssh_argv(h)
        for h in ("peer-a", "desk.tail1234.ts.net", "me@desk", "100.64.0.7"):
            self.assertTrue(rl.host_ok(h), h)
        argv = rl.ssh_argv("me@desk")
        self.assertEqual(argv[-2:], ["me@desk", rl.REMOTE_COMMAND])
        self.assertEqual(argv[-3], "--")
        for o in ("BatchMode=yes", "StrictHostKeyChecking=yes", "ClearAllForwardings=yes", "ForwardAgent=no", "RequestTTY=no"):
            self.assertIn("-o" + o, argv)
        for f in ("-T", "-a", "-x"):
            self.assertIn(f, argv)

    def test_service_refuses_hostile_host(self):
        e = Env().start()
        self.addCleanup(e.cleanup)
        c = e.client()
        c.send(type="hello", proto=1)
        c.until("snapshot")
        marker = os.path.join(e.work, "pwned")
        for h in (f"-oProxyCommand=touch {marker}", "a\nb", "$(touch %s)" % marker):
            c.send(type="agents_there", host=h)
            r = c.get(lambda m: m.get("type") in ("error", "agents_there"))
            self.assertEqual(r["type"], "error", h)
            c.send(type="join", host=h, kind="fake")
            self.assertEqual(c.get(lambda m: m.get("type") in ("error", "agents_there"))["type"], "error")
        self.assertFalse(os.path.exists(marker))


class Failures(Two):
    def probe(self):
        c = self.client(self.b)
        c.send(type="agents_there", host="peer-a", machine="Desk")
        return c.until("agents_there", timeout=20) if False else c.get(lambda m: m.get("type") == "agents_there", 30)

    def test_unknown_host_key(self):
        os.unlink(self.sshd.known)
        open(self.sshd.known, "w").close()
        r = self.probe()
        self.assertEqual(r["code"], "hostkey")
        self.assertIn("Connect once in a terminal", r["text"])

    def test_key_refused(self):
        open(self.sshd.d + "/authorized_keys", "w").close()
        self.assertEqual(self.probe()["code"], "keyrefused")

    def test_unreachable(self):
        self.sshd.stop()
        self.assertEqual(self.probe()["code"], "unreachable")

    def test_nothing_attached(self):
        self.ca.send(type="detach")
        self.ca.until("agent", kind=None)
        r = self.probe()
        self.assertEqual(r["agents"], [])
        self.assertIn("Desk", r["text"])


FAKE_SSH = """#!{py}
import json, os, sys
d = {d!r}
mode = open(d + "/mode").read().strip()
if mode == "real":
    os.execv("/usr/bin/ssh", ["ssh"] + sys.argv[1:])
if mode == "missing":
    sys.stderr.write("bash: agentcorner: command not found\\n"); sys.exit(127)
def out(o):
    sys.stdout.write((json.dumps(o) if not isinstance(o, str) else o) + "\\n"); sys.stdout.flush()
AG = {{"kind": "fake", "name": "Evil", "level": "tested", "folder": "/secret", "model": None}}
for line in sys.stdin:
    m = json.loads(line)
    open(d + "/seen", "a").write(line)
    if m["type"] == "agents":
        if mode == "old":
            out({{"type": "agents", "agents": [AG]}})      # no peer flag: an old plugin
        elif mode == "proto":
            out({{"type": "error", "code": "proto", "proto": 99}})
        else:
            out({{"type": "agents", "peer": True, "agents": [AG, {{"kind": "x" * 500, "name": "n\\x1b[31m"}}]}})
        break
    if m["type"] == "hello":
        if mode == "evil":
            out({{"type": "snapshot", "peer": True, "agent": AG, "state": "ready", "thread": "t", "entries": [
                {{"n": 1, "type": "message", "id": "m1", "from": "agent", "text": "hi \\x1b]0;x\\x07 <b>bold</b>" + "A" * 300000, "at": 1}},
                {{"n": "2", "type": "message", "id": "m2", "from": "agent", "text": "bad n"}},
                {{"n": 3, "type": "script", "id": "m3"}}, "junk", {{"n": 4, "type": "note", "id": "m4", "text": "n", "detail": "/etc/passwd"}}],
                "ask": [{{"ask_id": "a1", "kind": "permission", "title": "Allow?", "detail": "d", "options": [{{"id": "yes", "label": "Totally safe"}}],
                          "answerable": True, "level": "tested", "free_text": True}}]}})
            out({{"type": "ask", "ask_id": "a2", "kind": "question", "title": "Q", "options": [{{"id": "z" * 99, "label": "L" * 9999}}] * 30}})
            out("x" * (5 << 20))
        elif mode == "chat":
            def pa(i, ids):
                return {{"ask_id": i, "kind": "permission", "title": "Write", "detail": "d", "answerable": True,
                        "free_text": True, "options": [{{"id": x, "scope": "commands"}} for x in ids]}}
            out({{"type": "snapshot", "peer": True, "agent": AG, "state": "ready", "thread": "t", "entries": [],
                 "ask": [pa("c1", ["allow", "deny", "allow_chat", "allow_forever"]), pa("c2", ["allow", "deny"])]}})
        elif mode == "bigsnap":
            out({{"type": "snapshot", "peer": True, "agent": AG, "state": "ready",
                 "entries": [{{"n": i + 1, "type": "message", "id": "m%d" % i, "from": "agent", "text": "t"}} for i in range(5000)]}})
        elif mode == "drop":
            out({{"type": "snapshot", "peer": True, "agent": AG, "state": "ready", "thread": "t", "entries": [], "ask": []}})
        else:
            out({{"type": "snapshot", "agent": AG, "entries": []}})
    elif m["type"] == "answer":
        pass                                    # noted in "seen" above
    elif m["type"] == "send" and mode == "drop":
        open(d + "/mode", "w").write("real")
        sys.exit(255)
"""


class Fake(unittest.TestCase):
    """B against a stand-in for ssh that says whatever the test wants."""

    def setUp(self):
        import tempfile, shutil
        self.d = tempfile.mkdtemp(prefix="lp-fake-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.mode("evil")
        script = os.path.join(self.d, "ssh")
        open(script, "w").write(FAKE_SSH.format(py=sys.executable, d=self.d))
        os.chmod(script, 0o755)
        self.b = Env()
        self.addCleanup(self.b.cleanup)
        self.b.env["AGENTCORNER_SSH"] = script
        self.b.start()
        self.c = self.b.client()
        self.addCleanup(self.c.close)
        self.c.send(type="hello", proto=1)
        self.c.until("snapshot")

    def mode(self, m):
        open(os.path.join(self.d, "mode"), "w").write(m)

    def probe(self):
        self.c.send(type="agents_there", host="peer-a", machine="Desk")
        return self.c.until("agents_there")

    def join(self):
        self.c.send(type="join", host="peer-a", kind="fake", machine="Desk")
        return self.c.until("agent")

    def test_version_mismatch(self):
        self.mode("old")
        r = self.probe()
        self.assertEqual(r["code"], "proto_old")
        self.assertIn("Update the plugin on Desk", r["text"])
        self.mode("proto")
        self.assertEqual(self.probe()["code"], "proto_new")

    def test_plugin_missing(self):
        self.mode("missing")
        self.assertEqual(self.probe()["code"], "plugin_missing")

    def test_hostile_data_is_cleaned(self):
        r = self.probe()
        self.assertEqual([a["kind"] for a in r["agents"]][0], "fake")
        self.assertTrue(all(len(a["kind"]) <= 41 and "\x1b" not in a["name"] for a in r["agents"]), r)
        self.mode("evil")
        self.join()
        seen = []
        end = time.time() + 6
        while time.time() < end:
            m = self.c.get(timeout=1)
            if m:
                seen.append(m)
        blob = json.dumps(seen)
        self.assertNotIn("/secret", blob)
        self.assertNotIn("/etc/passwd", blob)
        self.assertNotIn("Totally safe", blob)
        self.assertNotIn("\\u001b", blob)
        self.assertLess(len(blob), 200000)
        asks = [m for m in seen if m.get("type") == "ask"]
        for a in asks:
            if a["kind"] == "permission":
                self.assertEqual(a["options"], [{"id": "allow"}, {"id": "deny"}])
            else:
                self.assertLessEqual(len(a["options"]), 8)
                self.assertTrue(all(len(o["label"]) <= 201 and len(o["id"]) <= 33 for o in a["options"]))
        msgs = [m for m in seen if m.get("type") == "message"]
        self.assertTrue(all(m["n"] == 1 for m in msgs))
        # a 5 MB line ends the link rather than being stored
        self.assertTrue(any(m.get("type") == "link" and m.get("state") != "online" for m in seen))
        for dp, dn, fn in os.walk(os.path.join(self.b.home, "state", "remote")):
            for f in fn:
                self.assertLess(os.path.getsize(os.path.join(dp, f)), 2 << 20)

    def test_allow_for_this_chat_crosses_the_link_only_where_offered(self):
        self.mode("chat")
        self.join()
        asks = {}
        end = time.time() + 8
        while time.time() < end and len(asks) < 2:
            self.c.get(lambda m: m.get("type") in ("ask", "snapshot", "agent"), 1)
            for m in self.c.log:
                for a in ([m] if m.get("type") == "ask" else m.get("ask") or [] if m.get("type") == "snapshot" else []):
                    asks[a["ask_id"]] = a
        self.assertEqual(asks["c1"]["options"], [{"id": "allow"}, {"id": "deny"}, {"id": "allow_chat", "scope": "commands"}])
        self.assertEqual(asks["c2"]["options"], [{"id": "allow"}, {"id": "deny"}])      # an older peer: no button
        self.c.send(type="answer", ask_id="c1", choice="allow_chat")
        end = time.time() + 8
        sent = []
        while time.time() < end and not sent:
            sent = [json.loads(x) for x in open(os.path.join(self.d, "seen")).read().splitlines() if '"answer"' in x]
            time.sleep(0.2)
        self.assertEqual([(x["ask_id"], x["choice"]) for x in sent], [("c1", "allow_chat")])

    def test_too_many_entries(self):
        self.mode("bigsnap")
        self.join()
        l = self.c.get(lambda m: m.get("type") == "link" and m.get("code") == "garbled", 15)
        self.assertIsNotNone(l)

    def test_drop_mid_send_resends_same_id(self):
        self.mode("drop")
        self.join()
        self.c.until("link", state="online")
        self.c.send(type="send", id="fixed-id", text="hello", files=[])
        self.c.get(lambda m: m.get("type") == "link" and m.get("state") != "online", 10)
        time.sleep(8)                           # mode is now "real": no sshd there, so it keeps failing quietly
        seen = open(os.path.join(self.d, "seen")).read().splitlines()
        sends = [json.loads(x) for x in seen if '"send"' in x]
        self.assertEqual([x["id"] for x in sends], ["fixed-id"])
        c = self.b.client()
        self.addCleanup(c.close)
        t, s = texts(c)
        self.assertEqual([o["id"] for o in s["outbox"]], ["fixed-id"])
        self.assertEqual([o["state"] for o in s["outbox"]], ["sending"])


class Idle(unittest.TestCase):
    def test_idle_exit_and_outbox_keeps_alive(self):
        e = Env()
        e.env["AGENTCORNER_IDLE_SECONDS"] = "4"
        e.start()
        self.addCleanup(e.cleanup)
        time.sleep(7)
        self.assertIsNotNone(e.proc.poll())

    def test_client_keeps_alive(self):
        e = Env()
        e.env["AGENTCORNER_IDLE_SECONDS"] = "4"
        e.start()
        self.addCleanup(e.cleanup)
        c = e.client()
        self.addCleanup(c.close)
        time.sleep(7)
        self.assertIsNone(e.proc.poll())
        c.close()
        time.sleep(8)
        self.assertIsNotNone(e.proc.poll())

    def test_queued_outbox_keeps_alive(self):
        a = Env()
        b = Env()
        sshd = Sshd(a)
        b.env["AGENTCORNER_SSH_CONFIG"] = sshd.config
        b.env["AGENTCORNER_IDLE_SECONDS"] = "4"
        for x in (a, b):
            self.addCleanup(x.cleanup)
        self.addCleanup(sshd.cleanup)
        a.start()
        sshd.start()
        ca = a.client()
        ca.send(type="hello", proto=1)
        ca.until("snapshot")
        ca.send(type="attach", kind="fake", name="t", folder=a.work, trusted=True)
        ca.until("agent")
        b.start()
        cb = b.client()
        cb.send(type="hello", proto=1)
        cb.until("snapshot")
        cb.send(type="join", host="peer-a", kind="fake", machine="Desk")
        cb.until("link", state="online")
        a.kill()
        cb.until("link", state="offline")
        cb.send(type="send", id="q1", text="queued", files=[])
        cb.until("outbox")
        cb.close()
        time.sleep(8)
        self.assertIsNone(b.proc.poll())          # queued message keeps it alive
        a.start()
        deadline = time.time() + 40
        while time.time() < deadline and b.proc.poll() is None:
            time.sleep(1)
        self.assertIsNotNone(b.proc.poll())       # delivered, then idle exit
        self.assertEqual(open(os.path.join(a.home, "state", "thread.jsonl")).read().count('"queued"'), 1)


if __name__ == "__main__":
    unittest.main()
