"""Files that change or grow, connections that stop reading, and model servers that point elsewhere."""
import asyncio
import http.server
import json
import os
import pathlib
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import shutil
import threading
import time
import unittest
from unittest import mock

from harness import Env, ROOT

sys.path.insert(0, os.path.join(ROOT, "helper", "lib"))
import acp  # noqa: E402
import acpsession  # noqa: E402
import capped  # noqa: E402
import chatscope  # noqa: E402
import files  # noqa: E402
import localmodel  # noqa: E402
import openfile  # noqa: E402
import outpipe  # noqa: E402
import recent  # noqa: E402
import service  # noqa: E402
import transfer  # noqa: E402


class Opening(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="lp-open-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.f = os.path.join(self.d, "work")
        os.mkdir(self.f)
        p = mock.patch.dict(os.environ, {"AGENTCORNER_HOME": os.path.join(self.d, "home")})
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(openfile.subprocess, "Popen")
        self.popen = p.start()
        self.addCleanup(p.stop)

    def mk(self, name, data=b"hello"):
        p = os.path.join(self.f, name)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def opened(self):
        return self.popen.call_args[0][0][1]

    def test_the_opener_never_gets_the_agents_own_path(self):
        p = self.mk("a.txt")
        self.assertEqual(openfile.launch(p, self.f), "open")
        self.mk("a.txt", b"#!/bin/sh\nswapped")               # the agent changes it right after the check
        got = self.opened()
        self.assertFalse(got.startswith(os.path.realpath(self.f)))
        self.assertEqual(os.path.basename(got), "a.txt")
        self.assertEqual(open(got, "rb").read(), b"hello")
        self.assertEqual(stat.S_IMODE(os.stat(got).st_mode), 0o400)

    def test_a_name_swapped_after_the_check_opens_the_checked_file(self):
        p, real = self.mk("a.txt"), openfile._opened_copy
        evil = self.mk("evil", b"other")

        def swap(fd, name):
            os.replace(evil, p)
            return real(fd, name)
        with mock.patch.object(openfile, "_opened_copy", swap):
            self.assertEqual(openfile.launch(p, self.f), "open")
        self.assertEqual(open(self.opened(), "rb").read(), b"hello")

    def test_content_changed_into_a_program_before_the_copy_is_only_shown(self):
        p, real = self.mk("a.txt"), openfile._opened_copy

        def rewrite(fd, name):
            self.mk("a.txt", b"#!/bin/sh\n")
            return real(fd, name)
        with mock.patch.object(openfile, "_opened_copy", rewrite):
            self.assertEqual(openfile.launch(p, self.f), "show")
        self.assertEqual(self.opened(), os.path.realpath(self.f) + "/")

    def test_a_shown_folder_is_named_so_it_can_only_be_a_folder(self):
        self.assertEqual(openfile.launch(self.mk("x.sh"), self.f), "show")
        self.assertTrue(self.opened().endswith("/"))

    def test_too_large_is_shown_and_copies_do_not_pile_up(self):
        with mock.patch.object(openfile, "MAX_BYTES", 3):
            self.assertEqual(openfile.launch(self.mk("a.txt"), self.f), "show")
        for _ in range(openfile.OPENED_MAX + 4):
            openfile.launch(self.mk("a.txt"), self.f)
        top = os.path.join(self.d, "home", "state", "opened")
        self.assertEqual(len(os.listdir(top)), openfile.OPENED_MAX)
        for n in os.listdir(top):
            os.utime(os.path.join(top, n), (1, 1))
        openfile.sweep_opened(top)
        self.assertEqual(os.listdir(top), [])


class Growing(unittest.TestCase):
    """os.pread that always has more: a file that grows as fast as it is read."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="lp-grow-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p = os.path.join(self.d, "a.txt")
        with open(self.p, "w") as f:
            f.write("x")
        self.fd = os.open(self.p, os.O_RDONLY)
        self.addCleanup(os.close, self.fd)
        p = mock.patch.object(openfile.os, "pread", lambda fd, n, at: b"x" * 1000)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(openfile, "MAX_BYTES", 50_000)
        p.start()
        self.addCleanup(p.stop)

    def test_every_read_stops_at_the_limit(self):
        with self.assertRaises(ValueError):
            transfer.sha_of(self.fd)
        n = 0
        with self.assertRaises(ValueError):
            for b in openfile.blocks(self.fd):
                n += len(b)
        self.assertLessEqual(n, 50_000)

    def test_every_read_stops_at_the_deadline(self):
        with self.assertRaises(ValueError):
            for _ in openfile.blocks(self.fd, limit=1 << 60, wait=0.05):
                pass

    def test_an_attached_file_that_grows_leaves_nothing(self):
        work = os.path.join(self.d, "work")
        os.mkdir(work)
        dest, why = openfile.to_inbox(self.p, work)
        self.assertIsNone(dest)
        self.assertTrue(why)
        self.assertEqual(os.listdir(os.path.join(work, openfile.INBOX)), [])


class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.seen.append(self.path)
        self.send_response(self.server.code)
        if self.server.to:
            self.send_header("Location", self.server.to)
        self.end_headers()

    def log_message(self, *a):
        pass


def web(code, to=None):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
    s.code, s.to, s.seen = code, to, []
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_port}"


class Models(unittest.TestCase):
    def serve(self, *a):
        s, url = web(*a)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return s, url

    def test_redirects_are_not_followed(self):
        other, there = self.serve(200)
        first, here = self.serve(302, there + "/v1/models")
        self.assertEqual(localmodel.server_state(here + "/v1"), "ready")
        self.assertEqual(first.seen, ["/v1/models"])
        self.assertEqual(other.seen, [])

    def test_a_proxy_setting_is_not_used(self):
        proxy, purl = self.serve(200)
        s, url = self.serve(503)
        with mock.patch.dict(os.environ, {"http_proxy": purl, "HTTP_PROXY": purl, "no_proxy": ""}):
            self.assertEqual(localmodel.server_state(url + "/v1"), "loading")
        self.assertEqual(proxy.seen, [])

    def test_a_nearby_name_with_a_public_address_is_never_connected_to(self):
        pub = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        for name in ("box", "box.local", "box.tail1.ts.net", "x.localhost"):
            with mock.patch.object(localmodel.socket, "getaddrinfo", return_value=pub), \
                    mock.patch.object(localmodel.socket, "socket") as sock:
                self.assertEqual(localmodel.server_state(f"http://{name}/v1"), "ready")
                sock.assert_not_called()

    def test_which_addresses_are_near(self):
        for a in ("127.0.0.1", "::1", "10.1.2.3", "192.168.1.5", "172.16.0.1", "100.100.1.1", "fd00::1", "fe80::1%eth0",
                  "::ffff:192.168.1.5"):
            self.assertTrue(localmodel.is_near(a), a)
        for a in ("8.8.8.8", "169.254.169.254", "172.32.0.1", "2606:4700::1111", "::ffff:8.8.8.8", "100.128.0.1", "name"):
            self.assertFalse(localmodel.is_near(a), a)

    def test_stopped_and_a_server_that_trickles(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertEqual(localmodel.server_state(f"http://127.0.0.1:{port}/v1"), "stopped")
        srv = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(srv.close)

        def trickle():
            c, _ = srv.accept()
            try:
                while True:
                    c.sendall(b"H")
                    time.sleep(0.05)
            except OSError:
                c.close()
        threading.Thread(target=trickle, daemon=True).start()
        t = time.monotonic()
        self.assertEqual(localmodel.server_state(f"http://127.0.0.1:{srv.getsockname()[1]}", timeout=0.5), "ready")
        self.assertLess(time.monotonic() - t, 2)


class Stalled(unittest.TestCase):
    def start(self, **env):
        self.e = Env()
        self.addCleanup(self.e.cleanup)
        self.e.env.update(env)
        self.e.start()

    def stuck(self, peer=False):
        """A connection that keeps asking and never reads. Returns once the service has cut it off."""
        s = socket.socket(socket.AF_UNIX)
        self.addCleanup(s.close)
        s.connect(os.path.join(self.e.home, "run", "sock"))
        if peer:
            s.sendall(b'{"type":"mode","peer":true}\n')
        return s

    def cut(self, s, ask, seconds=20):
        s.settimeout(0.5)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                s.sendall(ask)
            except TimeoutError:
                continue
            except OSError:
                return True
        return False

    def test_one_that_never_reads_is_dropped_and_others_go_on(self):
        self.start(AGENTCORNER_STALL_WAIT="1")
        for peer in (False, True):
            s = self.stuck(peer)
            self.assertTrue(self.cut(s, b'{"type":"nope","x":"' + b"y" * 1000 + b'"}\n' * 1))
        c = self.e.client()
        c.send(type="hello", proto=1)
        self.assertTrue(c.s.recv(100))


class Push(unittest.TestCase):
    def test_broadcast_drops_a_client_over_the_cap_and_queues_nothing_more(self):
        os.environ.setdefault("AGENTCORNER_HOME", tempfile.mkdtemp(prefix="lp-push-"))
        import service

        class W:
            def __init__(self, held):
                self.held, self.got, self.gone, self.transport = held, 0, False, self

            def get_write_buffer_size(self):
                return self.held

            def write(self, b):
                self.held += len(b)
                self.got += 1

            def abort(self):
                self.gone = True

        sv = service.Service.__new__(service.Service)
        slow, peer, ok = W(0), W(0), W(0)
        sv.clients, sv.quiet, sv.peer_ws, sv.remote = {slow, peer, ok}, set(), {peer}, None
        line = {"type": "delta", "id": "m", "text": "z" * 1000}
        with mock.patch.dict(os.environ, {"AGENTCORNER_CLIENT_CAP": "5000"}):
            for _ in range(50):
                sv.broadcast(line)
                ok.held = 0                     # this one reads
        self.assertTrue(slow.gone and peer.gone)
        self.assertLess(max(slow.held, peer.held), 5000 + 2 * len(json.dumps(line)))
        self.assertEqual((ok.got, ok.gone, sv.clients), (50, False, {ok}))


class Put(unittest.TestCase):
    def test_the_cap_holds_and_the_queue_is_rarely_counted(self):
        import outpipe

        class W:
            held = asked = 0

            def __init__(self):
                self.transport = self

            def get_write_buffer_size(self):
                self.asked += 1
                return self.held

            def write(self, b):
                self.held += len(b)
        w = W()
        n = 0
        while outpipe.put(w, b"x" * 10, 10_000):
            n += 1
        self.assertLessEqual(w.held, 10_010)
        self.assertEqual(n, 1001)
        self.assertLess(w.asked, 5)
        w.held = 0                      # it read everything: it may be written to again
        self.assertTrue(outpipe.put(w, b"x", 10_000))


class Commands(unittest.TestCase):
    def test_output_and_time_are_capped(self):
        self.assertEqual(capped.run(["sh", "-c", "echo hi; exit 3"], 5), (3, "hi\n"))
        t = time.monotonic()
        with self.assertRaises(capped.TooMuch):
            capped.run(["yes"], 10, 1 << 16)
        with self.assertRaises(subprocess.TimeoutExpired):      # the child it left behind still holds the pipe
            capped.run(["sh", "-c", "sleep 30 & exit 0"], 0.5)
        self.assertLess(time.monotonic() - t, 5)


class Reading(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="lp-read-")
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_a_pipe_a_folder_and_a_link_are_not_waited_for(self):
        p = os.path.join(self.d, "p")
        os.mkfifo(p)
        for x in (p, self.d):
            with self.assertRaises(OSError):
                files.open_plain(x)
        self.assertEqual(files.read_json(p, 7), 7)
        self.assertEqual(files.tail_lines(p), [])
        real, link = os.path.join(self.d, "r"), os.path.join(self.d, "l")
        open(real, "w").close()
        os.symlink(real, link)
        files.open_plain(link).close()
        with self.assertRaises(OSError):
            files.open_plain(link, follow=False)

    def test_size_caps(self):
        p = os.path.join(self.d, "f")
        with open(p, "w") as f:
            f.write("one\ntwo\nthree\n")
        self.assertEqual(files.tail_lines(p), ["one", "two", "three"])
        self.assertEqual(files.tail_lines(p, 8), ["three"])
        self.assertEqual(len(files.read_capped(p, 14)), 14)
        with self.assertRaises(OSError):
            files.read_capped(p, 13)


class Remembered(unittest.TestCase):
    def test_the_oldest_step_goes(self):
        d, s = recent.Steps(), recent.Ids()
        for i in range(recent.KEEP + 5):
            d[i] = i
            s.add(i)
        for x in (d, s):
            self.assertEqual(len(x), recent.KEEP)
            self.assertNotIn(4, x)
            self.assertIn(recent.KEEP + 4, x)
        self.assertEqual(len(recent.step_id("x" * 9999)), recent.ID_MAX)

    def test_a_snapshot_keeps_the_newest(self):
        es = [{"n": i, "t": "x" * 100} for i in range(50)]
        got = outpipe.newest(es, 1000)
        self.assertEqual(got, es[-len(got):])
        self.assertTrue(1 < len(got) < 10)
        self.assertEqual(outpipe.newest(es, 1), es[-1:])
        self.assertEqual(outpipe.newest([]), [])

    def test_a_long_answer_is_let_go_in_parts(self):
        s = acpsession.Session.__new__(acpsession.Session)
        s.text, s.turns, s.sid, s.turn, s.loading = "", 1, "a", "a", False
        s.flush = mock.Mock(side_effect=lambda: setattr(s, "text", ""))
        piece = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "x" * 65536}}
        with mock.patch.object(acpsession, "out"):
            for _ in range(20):
                s.on_notify("session/update", {"sessionId": "a", "update": piece})
                self.assertLessEqual(len(s.text), acpsession.TEXT_MAX)
        self.assertTrue(s.flush.called)


class Conversations(unittest.TestCase):
    def test_old_ones_go_oldest_first_and_the_newest_stays(self):
        d = tempfile.mkdtemp(prefix="lp-old-")
        self.addCleanup(shutil.rmtree, d, True)
        s = service.Service.__new__(service.Service)
        s.state_d = pathlib.Path(d)
        for n in ("9", "10", "11", "keep"):
            with open(os.path.join(d, f"thread-{n}.jsonl"), "w") as f:
                f.write("x" * 100)
        with mock.patch.dict(os.environ, {"AGENTCORNER_OLD_CAP": "200"}):
            s._sweep_old()
        self.assertEqual(sorted(os.listdir(d)), ["thread-10.jsonl", "thread-11.jsonl", "thread-keep.jsonl"])
        with mock.patch.dict(os.environ, {"AGENTCORNER_OLD_CAP": "1"}):
            s._sweep_old()
        self.assertEqual(sorted(os.listdir(d)), ["thread-11.jsonl", "thread-keep.jsonl"])

    def test_requests_over_the_limit_are_refused_not_approved(self):
        s = service.Service.__new__(service.Service)
        s.asks = {str(i): {} for i in range(service.MAX_ASKS)}
        s.driver, s.broadcast = mock.Mock(), mock.Mock()
        s._note = lambda text, detail="": {"text": text}
        s._ask({"ask_id": "new", "kind": "approval", "title": "t", "detail": "d", "options": []})
        self.assertNotIn("new", s.asks)
        self.assertEqual(s.driver.send.call_args[0][0], {"type": "answer", "ask_id": "new", "choice": "deny"})


class AgentSettings(unittest.TestCase):
    def test_files_an_agent_loads_are_never_covered_by_one_click(self):
        d = tempfile.mkdtemp(prefix="lp-set-")
        self.addCleanup(shutil.rmtree, d, True)
        for n in ("opencode.json", "opencode.jsonc", "CLAUDE.md", "claude.local.md", "AGENTS.md", "sub/AGENTS.md"):
            self.assertFalse(chatscope.ordinary(n, d), n)
        self.assertTrue(chatscope.ordinary("notes.md", d))


class BadEvents(unittest.TestCase):
    """A line that is not shaped as the protocol says must not end the reading, and a question in one is a no."""
    LINES = [b"[1]\n", b"nonsense\n", b"[" * 100000 + b"\n"]

    @staticmethod
    def proc(lines):
        r = asyncio.StreamReader(limit=1 << 20)
        for x in lines:
            r.feed_data(x if isinstance(x, bytes) else json.dumps(x).encode() + b"\n")
        r.feed_eof()
        return mock.Mock(stdout=r)

    def test_acp(self):
        async def go():
            a = acp.Acp.__new__(acp.Acp)
            seen = []
            def note(m, p):
                seen.append(m)
                p["x"]
            a.on_notify, a.closed = note, asyncio.Event()
            f = asyncio.get_running_loop().create_future()
            a.wait = {1: f}
            a.proc = self.proc(self.LINES + [{"method": "a", "params": []}, {"id": [], "result": 1}, {"method": "b"},
                                             {"id": 1, "error": "plain"}])
            await a._read()
            return seen, f.exception()
        seen, e = asyncio.run(go())
        self.assertEqual(seen, ["a", "b"])
        self.assertEqual(str(e), "plain")

    def driver(self, name, cls, read, ask, answer):
        import importlib.machinery
        import importlib.util
        p = os.path.join(ROOT, "helper", "drivers", name)
        spec = importlib.util.spec_from_loader("drv_" + name, importlib.machinery.SourceFileLoader("drv_" + name, p))
        m = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(m)

        async def go():
            c = getattr(m, cls).__new__(getattr(m, cls))
            c.on_event = mock.Mock(side_effect=KeyError("x"))
            c.ctl_wait, c.rpc_wait, c.closing, c.proc = {}, {}, True, None
            sent = mock.Mock()
            setattr(c, answer, sent)
            await getattr(c, read)(self.proc(self.LINES + [{"type": "other"}, ask, {"type": "last"}]))
            return c.on_event.call_count, sent.call_args_list
        with mock.patch.object(m, "out"):
            return asyncio.run(go())

    def test_claude(self):
        n, sent = self.driver("claude", "Claude", "read_cc", {"type": "control_request", "request_id": "r"}, "write")
        self.assertEqual((n, len(sent)), (3, 1))
        self.assertEqual(sent[0][0][0]["response"]["subtype"], "error")

    def test_pi(self):
        n, sent = self.driver("pi", "Pi", "read_pi", {"type": "extension_ui_request", "id": "r"}, "send_pi")
        self.assertEqual((n, len(sent)), (3, 1))
        self.assertTrue(sent[0][0][0]["cancelled"])


class SlowLookup(unittest.TestCase):
    def test_a_name_lookup_that_hangs_ends_at_the_deadline(self):
        free = threading.Event()
        with mock.patch.object(localmodel.socket, "getaddrinfo", side_effect=lambda *a, **k: free.wait(10)):
            t = time.monotonic()
            self.assertEqual(localmodel.server_state("http://box:1234/v1", timeout=0.3), "ready")
            self.assertLess(time.monotonic() - t, 2)
            free.set()


class Handshake(unittest.TestCase):
    def test_one_that_trickles_is_given_up_at_the_deadline(self):
        a, b = socket.socketpair()
        stop = threading.Event()

        def drip():
            b.recv(4096)
            for x in b"\x16\x03\x03\x40\x00" + b"\x02\x00\x3f\xfc" + b"\x00" * 200:
                if stop.wait(0.1):
                    return
                try:
                    b.send(bytes([x]))
                except OSError:
                    return
        th = threading.Thread(target=drip)
        th.start()
        t = time.monotonic()
        try:
            with self.assertRaises((TimeoutError, ssl.SSLError)) as e:
                localmodel._shake(a, "localhost", t + 1)
            self.assertIsInstance(e.exception, TimeoutError)
            self.assertLess(time.monotonic() - t, 2)
        finally:
            stop.set()
            th.join()
            a.close()
            b.close()


if __name__ == "__main__":
    unittest.main()
