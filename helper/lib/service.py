"""The background service: owns the agent driver and the thread, serves panels on a Unix socket."""
import asyncio
import json
import os
import re
import shutil
import socket
import struct
import tempfile
import time
import uuid

import acpsession
import added
import askcheck
import files
import held as heldmod
import chatscope
import openfile
import outpipe
import remote as remotelink
import scan as scanner
import setup
import tailscale
import transfer
from log import log
from paths import (MAX_LINE, MAX_TEXT, PROTO, private_dir, runtime_dir, socket_path, start_wait, state_dir)
from sanitize import ASK_MAX, clean, visible
from supervisor import Driver
from texts import t as words

CUT_OFF = "This was cut off"
REASONS = ("model_stopped", "model_loading", "model_none", "sign_in", "changed", "missing", "quiet")
TAIL = 200
MAX_ENTRIES = 2000        # kept in memory; older ones stay in the thread file
MAX_THREAD_FILE = 16 << 20
MAX_ASKS = 20             # waiting at once; a further one is refused, never approved
MAX_OLD = 256 << 20       # older conversations together; the oldest go first
CHANGED = ("{name} no longer matches what you accepted: its start command or program location changed, "
           "or, for a private script, its contents. If you changed it, detach and attach again.")


def unit_of(pid):
    """The systemd unit a process runs in, from its control group; None if unknown."""
    try:
        with open(f"/proc/{int(pid)}/cgroup") as f:
            line = f.readline().strip()
    except (OSError, ValueError):
        return None
    parts = [p for p in line.split(":", 2)[-1].split("/") if p.endswith((".service", ".scope"))]
    return parts[-1] if parts else None
PEER_OK = ("hello", "agents", "send", "answer", "stop",     # all a connection from another computer may do
           "upload", "chunk", "end", "fetch")         # files: see docs/contract.md, "Files between computers"
# What a peer is told. Local paths, setup details and file transfers stay on this machine.
PEER_SEES = ("state", "background", "accepted", "failed", "step", "delta", "message", "ask", "ask_closed",
             "agent", "snapshot")
MAX_SENDS = 4              # going at once
MAX_SENDS_WAITING = 20     # accepted at once; the rest of them wait their turn
SEND_TIMEOUT = 300
STALL_WAIT = 60            # a panel or peer that reads nothing for this long is dropped; it can connect again


def _size(p):
    try:
        return os.path.getsize(p)
    except (OSError, TypeError, ValueError):
        return 0


async def _last_words(proc, cap=4096):
    """Wait for a command to end and give the end of what it said, however much that was."""
    tail = b""
    while b := await proc.stderr.read(65536):
        tail = (tail + b)[-cap:]
    await proc.wait()
    return tail


class Service:
    def __init__(self):
        self.state_d = private_dir(state_dir())
        self.cfg = files.read_json(self.state_d / "agent.json") or None
        self.clients = set()
        self.driver = None
        self.caps = []
        self.model = None          # {name, local}, as the driver last reported it
        self.background = 0        # things the agent left running after its turn
        self.reason = None         # why the agent can't chat yet: model_stopped, model_loading, model_none
        self.detail = ""
        self.state = "ready" if self.cfg else "none"
        self.own_unit = unit_of(os.getpid())
        self.asks = {}
        self.sends = {}            # id -> task, user-started Taildrop sends
        self.send_n = 0
        self.pending = []          # sends waiting for the current turn to end
        self.seen_ids = set()      # ids of user messages already in the thread, also after a restart
        self.peer_ws = set()       # connections made by `connect --peer`
        self.remote = None         # a joined agent on another computer, if any
        self.inflight = None
        self.checks = {}           # row id -> task: ask checks running in the background
        self.entries, self.seq, self.seen = [], 0, 0
        self.by_key = {}
        self.disk = files.Disk(self._disk_changed)
        self.rewrite_at = MAX_THREAD_FILE
        self.turn_open = False
        self.thread_id = self._thread_id()
        self._load_thread()
        self.remote = remotelink.load(self) if not self.cfg else None
        self.quiet = set()         # transfer connections: they get their bytes and no broadcasts
        self.max_sends = MAX_SENDS
        self.send_turn = asyncio.Semaphore(MAX_SENDS)
        self.inbox = transfer.Inbox(self)
        self.held = heldmod.Held(self)

    # ---- thread log -------------------------------------------------
    def _thread_id(self, fresh=False):
        """Names this thread, so a copy on another computer can tell that it was started over."""
        p = self.state_d / "thread.id"
        tid = None if fresh else files.read_json(p)
        if not isinstance(tid, str) or not tid:
            tid = uuid.uuid4().hex[:16]
            if not self.disk.write(p, json.dumps(tid)):
                try:
                    os.unlink(p)        # the old name must not stand for the new thread after a restart
                except OSError:
                    pass
        return tid

    def _disk_changed(self):
        log("disk_full" if self.disk.full else "disk_ok")
        self.broadcast({"type": "disk", "full": self.disk.full})

    def _thread_path(self):
        return self.state_d / "thread.jsonl"

    def _load_thread(self):
        by_key, turn_open = {}, False
        lines = files.tail_lines(self._thread_path())
        for l in lines:
            try:
                r = json.loads(l)
            except ValueError:
                continue                # damaged line: drop it, keep the rest
            if not isinstance(r, dict):
                continue
            if r.get("e") == "turn":
                turn_open = bool(r.get("open"))
            elif r.get("e") == "seen":
                self.seen = r["n"] if type(r.get("n")) is int else self.seen
            elif r.get("e") == "entry":
                en = r.get("entry")
                if not isinstance(en, dict) or type(en.get("n")) is not int or not isinstance(en.get("type"), str):
                    continue
                by_key[(en.get("type"), en.get("id"))] = en
                if en.get("type") == "message" and en.get("from") == "user" and en.get("id"):
                    self.seen_ids.add(en["id"])     # the thread itself is the record of what was accepted
                self.seq = max(self.seq, en.get("n", 0))
        self.entries = sorted(by_key.values(), key=lambda e: e["n"])[-MAX_ENTRIES:]
        self.by_key = {(e.get("type"), e["id"]): e for e in self.entries if e.get("id")}
        for e in [e for e in self.entries if e["type"] == "step" and e.get("state") == "running"]:
            self._add({**e, "state": "failed"})     # nothing from before is still running
        if turn_open:
            self._note(CUT_OFF, "the service stopped during a turn")
            self._turn(False)

    def _put(self, e):
        p = self._thread_path()
        if not self.disk.append(p, json.dumps({"e": "entry", "entry": e})):
            return
        try:
            size = p.stat().st_size
        except OSError:
            return
        if size > self.rewrite_at:      # a flood must not fill the disk: keep only what is held in memory
            self.disk.replace(p, [json.dumps({"e": "entry", "entry": x}) for x in self.entries]
                              + [json.dumps({"e": "seen", "n": self.seen}), json.dumps({"e": "turn", "open": self.turn_open})])
            # Long messages can keep it large. Wait until it has doubled, or every message would rewrite it.
            self.rewrite_at = max(MAX_THREAD_FILE, 2 * p.stat().st_size)

    def _turn(self, open_):
        self.turn_open = open_
        self.disk.append(self._thread_path(), json.dumps({"e": "turn", "open": open_}))

    def _add(self, e):
        key = (e.get("type"), e.get("id"))
        old = self.by_key.get(key) if e.get("id") else None
        if old is not None:
            e["n"] = old["n"]
            try:
                self.entries[self.entries.index(old)] = e   # recent entries are near the end
            except ValueError:
                pass
            self.by_key[key] = e
            self._put(e)
            return e
        self.seq += 1
        e["n"] = self.seq
        self.entries.append(e)
        if e.get("id"):
            self.by_key[key] = e
        if len(self.entries) > MAX_ENTRIES + 200:
            for gone in self.entries[:-MAX_ENTRIES]:
                self.by_key.pop((gone.get("type"), gone.get("id")), None)
            del self.entries[:-MAX_ENTRIES]
        self._put(e)
        return e

    def _note(self, text, detail="", unread=False):
        e = {"type": "note", "id": f"n{time.time_ns()}", "text": text, "detail": detail, "at": time.time()}
        if unread:
            e["unread"] = True
        return self._add(e)

    def unread(self):
        return sum(1 for e in self.entries if (e["type"] == "message" or e.get("unread")) and e["n"] > self.seen)

    # ---- sending to panels -------------------------------------------
    def broadcast(self, obj):
        data = (json.dumps(obj) + "\n").encode()
        pdata = None
        for w in list(self.clients):
            try:
                if w in self.quiet:
                    continue
                if w in self.peer_ws:
                    if self.remote or obj.get("type") not in PEER_SEES:
                        continue            # a joined agent is never passed on to a third computer
                    if pdata is None:
                        pdata = (json.dumps(self.for_peer(obj)) + "\n").encode()
                    self._push(w, pdata)
                    continue
                self._push(w, data)
            except OSError:
                self.clients.discard(w)

    def _push(self, w, data):
        """Write to one panel or peer. One that has stopped reading is dropped, not buffered for without end;
        when it connects again it gets a fresh snapshot."""
        if not outpipe.put(w, data, int(transfer.env_num("AGENTCORNER_CLIENT_CAP", outpipe.CAP))):
            log("client_stalled")
            self.clients.discard(w)
            w.transport.abort()

    def for_peer(self, obj):
        """What another computer may see: no folders, file paths, setup details or notes' detail."""
        o = dict(obj)
        if isinstance(o.get("files"), list):
            # Rows are named by number: the other side asks for "row 2 of message m7", never for a path.
            o["files"] = [{"idx": i, "name": r.get("name"), "size": _size(r.get("path"))}
                          for i, r in enumerate(o["files"][:openfile.MAX_FILES]) if isinstance(r, dict)]
        if o.get("type") == "note":
            o["detail"] = ""
        if isinstance(o.get("agent"), dict) or o.get("type") == "agent":
            a = dict(o["agent"]) if isinstance(o.get("agent"), dict) else o
            for k in ("folder", "open", "broad", "profile"):
                a.pop(k, None)
            if o.get("type") != "agent":
                o["agent"] = a
        if isinstance(o.get("entries"), list):
            o["entries"] = [self.for_peer(e) for e in o["entries"]]
        o.pop("setup", None)
        o.pop("disk_full", None)
        return o

    def snapshot(self, after=None):
        if self.remote:
            return {**self.remote.snapshot(after), "disk_full": self.disk.full}
        es = [e for e in self.entries if after is None or e["n"] > after]
        return {"type": "snapshot", "thread": self.thread_id, "agent": self._agent_public(), "state": self.state,
                "reason": self.reason, "detail": self.detail,
                "background": self.background, "entries": outpipe.newest(es[-TAIL:]), "ask": list(self.asks.values()), "unread": self.unread(),
                "setup": getattr(self, "last_setup", None), "disk_full": self.disk.full}

    def _agent_public(self):
        c = self.cfg
        if not c:
            return None
        r = files.read_json(self.state_d / "agents" / c["kind"] / "resume.json", {})
        # The level comes from where the driver lives, looked up now. Never from the saved file or the agent.
        return {"kind": c["kind"], "name": c["name"], "folder": c["folder"], "level": setup.shown_level(c["kind"]),
                "check_reason": self._check_reason(c["kind"]), "broad": scanner.broad(c["folder"]), "model": self.model, "profile": c.get("profile"),
                # Only this agent's own chat: after a switch the saved one still belongs to the last choice.
                "open": r.get("open") if r.get("profile") == c.get("profile") else None}

    @staticmethod
    def _check_reason(kind):
        row = added.get(kind) if kind.startswith(setup.ADDED_PREFIX) else None
        return added.check_reason(row) if row else ""

    def idle(self):
        """Nothing is using the service: no panel or peer, no turn, nothing queued."""
        return not (self.clients or self.inflight or self.checks or self.pending or self.asks or self.sends
                    or (self.driver and self.state in ("working", "needs_you"))
                    or self.held.waiting() or (self.remote and self.remote.busy()))

    def err(self, code, text):
        return {"type": "error", "code": code, "text": text}

    # ---- driver side -------------------------------------------------
    async def ensure_driver(self):
        if self.driver and self.driver.alive:
            return True
        c = self.cfg
        argv = setup.driver_argv(c["kind"]) if c else None
        if not argv:
            return False
        self.hello = asyncio.Event()
        self.asking, self.why = False, ""
        self.model = None
        is_added = setup.level(c["kind"]) == "added"
        if is_added and c.get("fp") != setup.fingerprint(c["kind"]):
            # What the user accepted is not what is on disk now: nothing starts.
            self.why = CHANGED.format(name=c["name"])
            self.state, self.reason, self.detail = "setup", "changed", self.why
            self.broadcast({"type": "state", "state": "setup", "reason": "changed", "detail": self.why})
            return False
        d = Driver(argv, c["folder"], self.on_driver_msg, self.on_driver_exit)
        try:
            await d.start()
        except OSError:
            log("driver_start_failed", kind=c["kind"])
            return False
        self.driver = d
        adir = private_dir(self.state_d / "agents" / c["kind"])
        saved = files.read_json(adir / "resume.json", {})
        # A conversation belongs to the profile that had it: carried over, the agent goes on acting as the old one.
        same = saved.get("profile") == c.get("profile")
        hello = {"type": "hello", "proto": PROTO, "agent": c["name"], "work_dir": c["folder"],
                 "state_dir": str(adir), "resume": saved.get("token") if same else None}
        if c.get("profile"):
            hello["profile"] = c["profile"]
        if c["kind"].startswith(setup.ADDED_PREFIX):
            hello["command"] = added.command(added.get(c["kind"]))
        d.send(hello)
        try:
            await asyncio.wait_for(self.hello.wait(), start_wait() + 5)
        except asyncio.TimeoutError:
            await d.close()
            self.why = self.why or "The agent program did not start"
            return False
        if not self.asking and (not is_added or self.why):
            # A tested agent the driver could not confirm will ask first, or an added one that did not
            # start: nothing is sent to it. The driver may have said why in a `state` just before.
            await d.close()
            self.state = "setup"
            if not is_added:
                self.reason = None
            self.broadcast({"type": "state", "state": "setup", "reason": self.reason, "detail": self.why})
            return False
        return True

    async def on_driver_msg(self, m):
        t = m.get("type")
        if t == "hello":
            if m.get("proto") != PROTO:
                log("driver_proto_mismatch")
                self.driver.send({"type": "shutdown"})
                return
            self.caps = [str(x)[:20] for x in (m.get("capabilities") or [])][:20]
            # Only an explicit true counts: the driver says so after checking that the agent will ask.
            self.asking = m.get("asks") is True
            self.why = clean(m.get("reason"), 300) if not self.asking else ""
            md = m.get("model")
            if isinstance(md, dict):
                self.model = {"name": clean(md.get("name"), 120),
                              "local": md.get("local") if md.get("local") in (True, False) else "unknown"}
            self.hello.set()
        elif t == "state":
            s = m.get("state")
            if s not in ("ready", "working", "needs_you", "offline", "setup"):
                return
            self.state = s
            self.reason = m.get("reason") if m.get("reason") in REASONS else None
            self.detail = clean(m.get("detail"), 200)
            self.broadcast({"type": "state", "state": s, "reason": self.reason, "detail": self.detail})
            if s == "ready":
                if self.inflight:
                    self.inflight = None
                    self._turn(False)
                self._pump()
        elif t == "background":
            n = m.get("count")
            if type(n) is int and 0 <= n:
                self._background(min(n, 999))
        elif t == "accepted":
            self.broadcast({"type": "accepted", "id": str(m.get("id"))[:64]})
        elif t == "failed":
            mid = str(m.get("id"))[:64]
            if self.inflight and self.inflight["id"] == mid:
                if m.get("retry"):
                    self.pending.insert(0, self.inflight)
                else:
                    self._note("Not sent", clean(m.get("reason"), 300))
                self.inflight = None
                self._turn(False)
            self.broadcast({"type": "failed", "id": mid, "reason": clean(m.get("reason"), 300),
                            "retry": bool(m.get("retry"))})
        elif t == "step":
            e = self._add({"type": "step", "id": str(m.get("id"))[:64], "text": clean(m.get("text"), 500),
                           "state": m.get("state") if m.get("state") in ("running", "done", "failed", "denied") else "running"})
            self.broadcast(dict(e))
        elif t == "delta":
            self.broadcast({"type": "delta", "id": str(m.get("id"))[:64], "text": clean(m.get("text"))})
        elif t == "message":
            e = self._add({"type": "message", "id": str(m.get("id"))[:64], "from": "agent",
                           "text": clean(m.get("text")), "files": self._file_rows(m.get("text"), m.get("files")),
                           "at": m.get("at") if isinstance(m.get("at"), (int, float)) else time.time()})
            self.broadcast(dict(e))
            self.broadcast({"type": "unread", "count": self.unread()})
        elif t == "ask":
            self._ask(m)
        elif t == "ask_closed":
            aid = str(m.get("ask_id"))
            if self.asks.pop(aid, None):
                self.broadcast({"type": "ask_closed", "ask_id": aid, "reason": "closed"})
        elif t == "resume":
            adir = self.state_d / "agents" / self.cfg["kind"]      # made when the agent was started
            op = m.get("open")
            op = [str(x)[:300] for x in op][:20] if isinstance(op, list) else None
            self.disk.write(adir / "resume.json", json.dumps(
                {"token": str(m.get("token"))[:500], "open": op, "profile": self.cfg.get("profile")}))

    def _ask(self, m):
        kind = "permission" if m.get("kind") == "permission" else "question"
        aid = str(m.get("ask_id"))[:64]
        # The panel supplies the labels for a permission request; the agent only supplies what is asked.
        opts = ([{"id": "allow"}, {"id": "deny"}] + ([{"id": "allow_chat", "scope": m["chat"]}] if m.get("chat") in chatscope.SCOPES else [])
                if kind == "permission" else
                [{"id": str(o.get("id"))[:32], "label": clean(o.get("label"), 200)}
                 for o in (m.get("options") or []) if isinstance(o, dict)][:8])
        if kind == "permission":
            # The whole request is shown, with hidden characters spelled out, or it is refused.
            title, detail = visible(m.get("title"))[:300], visible(m.get("detail"))
            if len(detail) > ASK_MAX:
                self._refuse(aid, "Refused: the request was too long to show in full, so nothing was run.", title, "ask_too_long")
                return
        else:
            title, detail = clean(m.get("title"), 300), clean(m.get("detail"), 4000)
        if aid not in self.asks and len(self.asks) >= MAX_ASKS:
            self._refuse(aid, "Refused: too many requests were waiting, so this one was not run.", title, "ask_too_many")
            return
        a = {"type": "ask", "ask_id": aid, "kind": kind, "title": title,
             "detail": detail, "options": opts,
             "free_text": bool(m.get("free_text")), "answerable": m.get("answerable", True) is not False}
        self.asks[aid] = a
        self.state = "needs_you"
        self.broadcast(dict(a))

    def _refuse(self, aid, text, title, why):
        if self.driver:
            self.driver.send({"type": "answer", "ask_id": aid, "choice": "deny"})
        log(why, ask_id=aid)
        self.broadcast(dict(self._note(text, visible(title)[:200])))

    def _background(self, n):
        if n != self.background:
            self.background = n
            self.broadcast({"type": "background", "count": n})

    async def on_driver_exit(self, rc):
        log("driver_exit", rc=rc)
        # The agent's whole session has ended, so nothing it started is still running.
        self._background(0)
        for e in [e for e in self.entries if e["type"] == "step" and e.get("state") == "running"]:
            self.broadcast(dict(self._add({**e, "state": "failed"})))
        # Anything that was waiting for an answer is refused, never approved.
        for aid in list(self.asks):
            self.asks.pop(aid)
            self.broadcast({"type": "ask_closed", "ask_id": aid, "reason": "denied"})
        if self.inflight:
            e = self._note(CUT_OFF, f"the agent program stopped (code {rc})")
            self.broadcast(dict(e))
            self.inflight = None
            self._turn(False)
        if self.cfg and self.state != "none":
            self.state = "offline"
            self.broadcast({"type": "state", "state": "offline", "detail": "stopped"})
        self.driver = None

    def _pump(self):
        if self.inflight or not self.pending or not self.driver or not self.driver.alive:
            return
        m = self.pending.pop(0)
        self.inflight = m
        self._turn(True)
        self.driver.send({"type": "send", "id": m["id"], "text": m["text"], "files": m["files"]})

    # ---- panel side --------------------------------------------------
    def peer_err(self, t):
        log("peer_refused", type=str(t)[:30])
        return self.err("peer_refused", "Not available from another computer")

    async def handle(self, m, w):
        t = m.get("type")
        peer = w in self.peer_ws
        if peer:
            # Another computer gets this list and nothing else. Decided here, by how the connection was made.
            if t not in PEER_OK:
                return self.peer_err(t)
            if t == "hello":
                return self.peer_hello(m)
            if t == "agents":
                return self.peer_agents()
            if self.remote:
                return self.peer_err(t)
            if t == "upload":
                return await self.inbox.begin(w, m)
            if t == "chunk":
                return self.inbox.chunk(w, m)
            if t == "end":
                return await self.inbox.end(w)
            if t == "fetch":
                return await transfer.serve_file(self, w, m)
            m = {**m, "files": []}      # a peer may not name files on this machine
        if self.remote and not peer:
            if t == "hello" and m.get("proto") != PROTO:
                return self.err("proto", "Update the plugin: the panel and service versions differ")
            if t in ("hello", "send", "outbox_edit", "outbox_cancel", "answer", "stop", "seen", "link_retry", "get_copy"):
                return await self.remote.handle(m, t)
            if t == "detach" or t == "leave":
                return await self.leave()
            if t in ("attach", "new", "join"):
                return self.err("already_attached", words("link.leaveFirst", self.remote.meta["machine"]))
        if t == "hello":
            if m.get("proto") != PROTO:
                return self.err("proto", "Update the plugin: the panel and service versions differ")
            a = m.get("after")
            return self.snapshot(a if isinstance(a, int) else None)
        if t == "agents_there":
            return await self.agents_there(m)
        if t == "join":
            return await self.join(m)
        if t == "leave":
            return self.err("no_agent", "No agent attached")
        if t == "check_agent":
            return await self.check_agent(m)
        if t == "check":
            self.last_setup = await asyncio.to_thread(setup.check)
            return {"type": "setup", **self.last_setup}
        if t == "scan":
            f = m.get("folder")
            if not isinstance(f, str) or not os.path.isdir(f):
                return self.err("bad_folder", "That folder does not exist")
            return {"type": "scan", **await asyncio.to_thread(scanner.scan, f, m.get("kind") if isinstance(m.get("kind"), str) else None)}
        if t == "open":
            if not self.cfg or not isinstance(m.get("path"), str):
                return self.err("no_file", "That file is not available")
            how = await asyncio.to_thread(openfile.launch, m["path"], self.cfg["folder"])
            return {"type": "opened", "path": m["path"], "how": how} if how else self.err("no_file", "That file is not in the work folder")
        if t == "machines":
            return {"type": "machines", **await asyncio.to_thread(tailscale.devices)}
        if t == "send_file":
            return await self.send_file(m)
        if t == "held":
            return self.held.view()
        if t == "held_cancel":
            return self.held.cancel(str(m.get("id")))
        if t == "parse_command":
            return self.parse_command(m)
        if t == "add_agent":
            return await self.add_agent(m, w)
        if t == "remove_agent":
            return await self.remove_agent(m)
        if t == "attach":
            return await self.attach(m)
        if t == "detach":
            return await self.detach()
        if t == "send":
            return await self.send(m, peer)
        if t == "answer":
            return self.answer(m)
        if t == "stop":
            # Every open request is answered as cancelled (a refusal) before the turn is interrupted.
            for aid in list(self.asks):
                self.asks.pop(aid)
                if self.driver:
                    self.driver.send({"type": "answer", "ask_id": aid, "choice": "deny", "cancelled": True})
                self.broadcast({"type": "ask_closed", "ask_id": aid, "reason": "cancelled"})
            if self.driver:
                self.driver.send({"type": "stop"})
            return None
        if t == "new":
            return await self.new()
        if t == "seen":
            n = m.get("n")
            if isinstance(n, int) and n > self.seen:
                self.seen = n
                self.disk.append(self._thread_path(), json.dumps({"e": "seen", "n": n}))
                self.broadcast({"type": "unread", "count": self.unread()})
            return None
        return self.err("unsupported", "Not available in this version")

    # ---- Taildrop. Started only by a panel message, which the panel sends only on a click;
    # driver messages are never routed here (see on_driver_msg).
    async def send_file(self, m):
        path, dev, src = m.get("path"), m.get("device"), m.get("source")
        if not (isinstance(path, str) and os.path.isabs(path) and "\0" not in path and isinstance(dev, str)):
            return self.err("bad_send", "That file can't be sent")
        if len(self.sends) >= MAX_SENDS_WAITING:
            return self.err("busy", "Wait for the other files to finish")
        # The file is opened once. Every check is on that open file, and that same open file is what
        # tailscale reads, so a path swapped during the device lookup changes nothing.
        if src == "chat" and not self.cfg:
            return self.err("bad_send", "That file is not in the work folder")
        fd, real, why = openfile.open_checked(path, self.cfg["folder"] if src == "chat" else None)
        if why:
            return self.err("bad_send", why if why.startswith("That file") else f"Not sent: {why}")
        try:
            # The target comes from a fresh read of the user's own devices, never from the request.
            info = await asyncio.to_thread(tailscale.devices)
            target = next((d for d in info["devices"] if d["id"] == dev), None)
            name = openfile.safe_name(real)
            if target and not target["can_send"] and info["state"] == "running" and not target["online"]:
                # Taildrop won't hold it for a device that is off: keep a copy and send when it is back.
                f, fd = fd, None
                return await self.held.add(f, target["id"], target["name"], name)
            if not target or not target["can_send"]:
                return self.err("bad_send", "That device can't receive files now")
            self.start_drop(target["name"], name, fd, target["id"])
            fd = None
        finally:
            if fd is not None:
                os.close(fd)
        return None

    def start_drop(self, device, name, fd, ip, held=None):
        self.send_n += 1
        sid = self.send_n
        base = {"type": "send_state", "sid": sid, "device": clean(device, 60), "name": name}
        self.broadcast({**base, "state": "waiting", "reason": ""})
        self.sends[sid] = asyncio.create_task(self._drop(sid, base, fd, name, ip, held))

    def _still(self, fd):
        """A nameless private copy of the open file, ready to be read from the start."""
        with tempfile.TemporaryFile(dir=self.state_d) as out:
            for b in openfile.blocks(fd):
                out.write(b)
            out.flush()
            out.seek(0)
            return os.dup(out.fileno())

    async def _drop(self, sid, base, fd, name, ip, held=None):
        state, reason = "failed", "Couldn't send"
        try:
            async with self.send_turn:
                # It may have grown while it waited its turn, and could go on growing while tailscale reads it
                # to the end. So tailscale gets a copy that is finished, at most 100 MB, and has no name.
                try:
                    copy = await asyncio.to_thread(self._still, fd)
                except ValueError as e:
                    reason = str(e)[:1].upper() + str(e)[1:]
                    return
                except OSError:
                    reason = "No room to copy the file"
                    return
                os.close(fd)
                fd = copy
                exe = shutil.which("tailscale") or "tailscale"
                # "-" is standard input: the checked file itself. --name gives it its plain name.
                proc = await asyncio.create_subprocess_exec(exe, "file", "cp", f"--name={name}", "-", ip + ":",
                                                            stdin=fd, stdout=asyncio.subprocess.DEVNULL,
                                                            stderr=asyncio.subprocess.PIPE)
                try:
                    err = await asyncio.wait_for(_last_words(proc), SEND_TIMEOUT)
                    if proc.returncode == 0:
                        state, reason = "sent", ""
                    else:
                        reason = clean(err.decode("utf-8", "replace").strip().splitlines()[-1] if err.strip() else "", 120) or reason
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
                    reason = "Timed out"
        except OSError:
            reason = "Tailscale isn't available"
        finally:
            os.close(fd)
            self.sends.pop(sid, None)
            self.broadcast({**base, "state": state, "reason": reason})
            if held:
                self.held.finished(held, state, reason)

    async def attach(self, m):
        if self.cfg:
            return self.err("already_attached", "Detach first")
        kind, name, folder = m.get("kind"), m.get("name"), m.get("folder")
        if not setup.driver_path(kind) or kind in setup.NOT_AN_AGENT:
            return self.err("no_driver", "No such agent kind")
        if kind.startswith(setup.ADDED_PREFIX):
            # Checked again here, in case the saved list was edited to point at a tested agent.
            tested = added.tested_row(added.get(kind))
            if tested:
                return self.err("tested_agent", words("add.tested", tested))
        if m.get("trusted") is not True:
            return self.err("not_trusted", "Trust the folder before attaching")
        if not isinstance(folder, str) or not os.path.isdir(folder):
            return self.err("bad_folder", "That folder does not exist")
        lvl = setup.level(kind)
        fp = None
        if lvl == "added":
            # An untested agent attaches only after the warning was accepted. Nothing of it has run until now.
            if m.get("accept_untested") is not True:
                return self.err("not_accepted", "Accept the warning before attaching")
            fp = setup.fingerprint(kind)
        else:
            # A tested agent that can't be made to ask is refused, whatever else was sent.
            pr = await asyncio.to_thread(setup.probe, kind)
            if pr["asks"] is not True:
                return self.err("cannot_confirm_asks", pr["asks_note"] or "This agent can't be made to ask first")
        profile = m.get("profile")
        if profile is not None and (lvl == "added" or profile not in [p["id"] for p in pr.get("profiles", [])]):
            return self.err("no_profile", words("who.gone"))
        self.cfg = {"kind": kind, "name": str(name or kind)[:60], "folder": os.path.realpath(folder)}
        if profile:
            self.cfg["profile"] = profile
        saved = files.read_json(self.state_d / "agents" / kind / "resume.json", {})
        fresh = bool(saved.get("token") and saved.get("profile") != profile and self.entries)
        if fp:
            self.cfg["fp"] = fp
        self.state, self.reason, self.detail = "none", None, ""
        try:
            up = await self.ensure_driver()
        except OSError:                  # no room for the agent's own folder
            self.cfg = None
            return self.err("disk", words("disk.cant"))
        if not up:
            self.cfg = None
            why = self.why
            self.state = "none"
            return self.err("not_asking" if self.hello.is_set() and lvl == "tested" else "start_failed",
                            why or "The agent program did not start")
        self.disk.write(self.state_d / "agent.json", json.dumps(self.cfg))
        if self.state == "none":         # the driver may already have said it needs a model
            self.state = "ready"
        a = {"type": "agent", **self._agent_public()}
        self.broadcast(a)
        if fresh:
            self.broadcast(dict(self._note(words("who.fresh", self.cfg["name"]))))
        return None

    def _file_rows(self, text, names):
        """Only real files inside the work folder become rows; the way to open each is decided here."""
        if not self.cfg:
            return []
        folder, rows, seen = self.cfg["folder"], [], set()
        toks = [str(n) for n in (names or []) if isinstance(n, (str, int))]
        # Cheap and bounded: look only at the first words, and only at short ones that look like a file name.
        words = (text or "")[:6000].split()[:600]
        toks += [w.strip("`'\"()[],;:").rstrip(".") for w in words if len(w) <= 200][:200]
        toks = [t for t in toks if re.fullmatch(r"[\w./~+ -]{1,200}\.[A-Za-z0-9]{1,8}", t)][:30]
        for t in toks:
            p = openfile.inside(t if os.path.isabs(t) else os.path.join(folder, t), folder)
            how = openfile.plan(p, folder) if p and p not in seen else None
            if not how:
                continue
            seen.add(p)
            rows.append({"name": clean(os.path.basename(p), 120), "path": p,
                         "where": clean(os.path.basename(os.path.dirname(p)), 120),
                         "how": how[0]})
            if len(rows) >= openfile.MAX_FILES:
                break
        return rows

    # ---- adding, editing and removing agents ---------------------------
    def parse_command(self, m):
        try:
            parts, program = added.validate(m.get("command"))
        except added.Bad as e:
            return self.err(e.code, e.text)
        return {"type": "command", "parts": parts, "program": program}

    async def _publish_setup(self):
        self.last_setup = await asyncio.to_thread(setup.check)
        return {"type": "setup", **self.last_setup}

    def _thread_note(self, key, name, detail):
        self.broadcast(dict(self._note(words(key, name), detail, unread=True)))
        self.broadcast({"type": "unread", "count": self.unread()})

    async def add_agent(self, m, w):
        rows, why = added.load()
        if why:
            return self.err("added_ignored", added.problem_text(why))
        eid = m.get("id")
        old = None
        if eid is not None:
            old = next((r for r in rows if r["id"] == eid), None)
            if not old:
                return self.err("no_such_agent", words("add.unknown"))
            if self.cfg and self.cfg["kind"] == eid:
                return self.err("attached", words("add.attached", old["name"]))
        try:
            name = added.check_name(m.get("name"), rows, eid)
            parts, program = added.validate(m.get("command"))
        except added.Bad as e:
            return self.err(e.code, e.text)
        changed = old is None or old["argv"] != parts or old["program"] != program
        row = {"id": eid or added.new_id(rows), "name": name, "argv": parts, "program": program}
        if old and not changed and "check" in old:
            row["check"] = old["check"]            # a new name alone keeps what was seen
        if changed:
            # Starts the program once, in an empty folder, to see that it answers. A failure saves nothing.
            try:
                await added.check_start(name, added.command(row), start_wait())
            except acpsession.Failed as e:
                return {"type": "error", "code": "check_failed", "text": e.text, "reason": e.reason}
        new = [row if r["id"] == row["id"] else r for r in rows] if old else rows + [row]
        try:
            added.save(new)
        except OSError:
            return self.err("save_failed", words("add.saveFailed"))
        detail = added.pretty(parts)
        if old and changed:
            detail = added.pretty(old["argv"]) + "  ->  " + detail
        self._thread_note("add.noteEdited" if old else "add.noteAdded", name, detail)
        w.write((json.dumps({"type": "added", "id": row["id"]}) + "\n").encode())
        if added.check_of(row) is None:
            await self.cancel_check(row["id"])      # one against the old command is no use
            self.start_check(row["id"])
        return await self._publish_setup()

    # ---- the ask check ---------------------------------------------------
    def start_check(self, kind):
        """Runs the ask check in the background. The agent is usable meanwhile. False if one is running or
        checks are switched off (the test run does that for tests that count starts)."""
        if kind in self.checks or not askcheck.enabled():
            return False
        added.mark_running(kind, True)         # now, so the setup list sent next already says "checking"
        self.checks[kind] = asyncio.create_task(self._check_task(kind))
        return True

    async def _check_task(self, kind):
        try:
            row = added.get(kind)
            if row:
                fp = added.fingerprint(row)
                result, reason = await askcheck.run(row)
                await asyncio.to_thread(added.record, kind, fp, result, reason)
                log("ask_check", result=result)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("ask_check_failed", err=type(e).__name__)
        finally:
            added.mark_running(kind, False)
            self.checks.pop(kind, None)
            await self._announce_check(kind)

    async def _announce_check(self, kind):
        """Tell every panel: the list, and the attached agent's level if it is this one."""
        try:
            self.last_setup = await asyncio.to_thread(setup.check)
            self.broadcast({"type": "setup", **self.last_setup})
            if self.cfg and self.cfg["kind"] == kind:
                self.broadcast({"type": "agent", **self._agent_public()})
        except Exception as e:
            log("ask_check_announce_failed", err=type(e).__name__)

    async def check_agent(self, m):
        """Retry check: run it again for an added agent, whatever was saved."""
        row = added.get(m.get("id")) if isinstance(m.get("id"), str) else None
        if not row:
            return self.err("no_such_agent", words("add.unknown"))
        if not askcheck.enabled():
            return self.err("check_off", words("check.noStart"))
        self.start_check(row["id"])
        return await self._publish_setup()

    async def cancel_check(self, kind):
        task = self.checks.get(kind)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def stop_checks(self):
        tasks = list(self.checks.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def remove_agent(self, m):
        rows, why = added.load()
        if why:
            return self.err("added_ignored", added.problem_text(why))
        old = next((r for r in rows if r["id"] == m.get("id")), None)
        if not old:
            return self.err("no_such_agent", words("add.unknown"))
        if self.cfg and self.cfg["kind"] == old["id"]:
            return self.err("attached", words("add.attached", old["name"]))
        await self.cancel_check(old["id"])
        try:
            added.save([r for r in added.load()[0] if r["id"] != old["id"]])
        except OSError:
            return self.err("save_failed", words("add.saveFailed"))
        self.disk.forget(self.state_d / "agents" / old["id"])
        shutil.rmtree(self.state_d / "agents" / old["id"], ignore_errors=True)     # its saved session id
        self._thread_note("add.noteRemoved", old["name"], added.pretty(old["argv"]))
        return await self._publish_setup()

    async def detach(self):
        if self.driver:
            await self.driver.close()
        self.cfg, self.state, self.driver = None, "none", None
        self.disk.forget(self.state_d / "agent.json")
        try:
            os.unlink(self.state_d / "agent.json")
        except OSError:
            pass
        self.broadcast({"type": "agent", "kind": None})
        return None

    def peer_hello(self, m):
        if m.get("proto") != PROTO:
            return {**self.err("proto", "Update the plugin: the plugin versions differ"), "proto": PROTO}
        a = m.get("after")
        reset = m.get("thread") != self.thread_id or not isinstance(a, int)
        snap = self.snapshot(None if reset else a)
        if self.remote:
            snap = {**snap, "agent": None, "entries": [], "ask": []}      # never passed on
        snap = self.for_peer(snap)
        snap["entries"] = outpipe.newest(snap["entries"])
        return {**snap, "peer": True, "files": 1, "reset": reset, "thread": self.thread_id}

    def peer_agents(self):
        a = self._agent_public() if self.cfg and not self.remote else None
        rows = [{"kind": a["kind"], "name": a["name"], "level": a["level"], "check_reason": a["check_reason"]}] if a else []
        return {"type": "agents", "peer": True, "proto": PROTO, "agents": rows}

    async def agents_there(self, m):
        host = m.get("host")
        if not remotelink.host_ok(host):
            return self.err("bad_host", words("join.badHost"))
        code, ans = await remotelink.talk(host, {"type": "agents"})
        return self._probe_reply(host, m.get("machine"), code, ans)

    def _probe_reply(self, host, machine, code, ans):
        label = clean(str(machine or host), 60)
        if code == "ok" and isinstance(ans, dict) and ans.get("type") == "agents" and ans.get("peer") is True:
            rows = [{"kind": clean(str(r.get("kind")), 40), "name": clean(str(r.get("name")), 60),
                     "level": setup.clean_level(r.get("level")), "check_reason": clean(str(r.get("check_reason") or ""), 200)}
                    for r in (ans.get("agents") or [])[:20] if isinstance(r, dict) and isinstance(r.get("kind"), str)]
            return {"type": "agents_there", "host": host, "machine": label, "agents": rows,
                    "text": "" if rows else words("link.nothing", label)}
        if code == "ok":                       # an error answer, or one from an older plugin
            code = "proto_old"
            if isinstance(ans, dict) and ans.get("code") == "proto" and type(ans.get("proto")) is int and ans["proto"] > PROTO:
                code = "proto_new"
        return {"type": "agents_there", "host": host, "machine": label, "agents": [], "code": code,
                "text": words("link." + code, label)}

    async def join(self, m):
        if self.cfg or self.remote:
            return self.err("already_attached", "Detach first")
        host, kind = m.get("host"), m.get("kind")
        if not remotelink.host_ok(host) or not isinstance(kind, str):
            return self.err("bad_host", words("join.badHost"))
        code, ans = await remotelink.talk(host, {"type": "agents"})
        r = self._probe_reply(host, m.get("machine"), code, ans)
        row = next((a for a in r["agents"] if a["kind"] == kind), None)
        if not row:
            return {"type": "agents_there", **{k: v for k, v in r.items() if k != "type"},
                    "text": r.get("text") or words("link.nothing", r["machine"])}
        meta = {"host": host, "machine": r["machine"], "kind": row["kind"], "name": row["name"],
                "level": row["level"], "check_reason": row["check_reason"], "thread": None}
        try:
            files.write_private(self.state_d / "remote.json", json.dumps(meta))
            self.remote = remotelink.load(self)
        except OSError:
            (self.state_d / "remote.json").unlink(missing_ok=True)
            return self.err("disk", words("disk.cant"))
        self.remote.start()
        self.broadcast({"type": "agent", **self.remote.agent_view()})
        self.broadcast(self.remote.snapshot())
        return None

    async def leave(self):
        """Removes this computer's copy only. The agent and its thread on the other computer are left alone."""
        r, self.remote = self.remote, None
        if r:
            await r.close()
            r.leave()
        self.broadcast({"type": "agent", "kind": None})
        self.broadcast({"type": "outbox", "items": []})
        return None

    async def send(self, m, peer=False):
        mid, text = str(m.get("id") or "")[:64], clean(m.get("text"))
        if not mid or not text.strip():
            return self.err("bad_send", "Empty message")
        if not self.cfg:
            return self.err("no_agent", "No agent attached")
        if mid in self.seen_ids:
            return {"type": "sent", "id": mid} if peer else None     # a retry of something we already have
        fl, skipped = [], []
        if peer and m.get("uploads"):
            # Files from another computer are named by the ids this side gave them when they arrived.
            fl = self.inbox.resolve(m["uploads"])
            if fl is None:
                return self.err("upload_missing", "A file for this message is not here")
        self.seen_ids.add(mid)
        for f in [f for f in (m.get("files") or []) if isinstance(f, str)][:openfile.MAX_FILES]:
            dest, why = await asyncio.to_thread(openfile.to_inbox, f, self.cfg["folder"])
            (fl.append(dest) if dest else skipped.append(f"{openfile.safe_name(f)}: {why}"))
        if skipped:
            self.broadcast({"type": "error", "code": "file_refused", "text": "Not attached: " + "; ".join(skipped)})
        e = self._add({"type": "message", "id": mid, "from": "user", "text": text,
                       "files": self._file_rows("", fl), "at": time.time()})
        self.broadcast(dict(e))
        self.pending.append({"id": mid, "text": text, "files": fl})
        if not await self.ensure_driver():
            self.pending = [p for p in self.pending if p["id"] != mid]
            self.broadcast({"type": "failed", "id": mid, "reason": self.why or "The agent program did not start",
                            "retry": self.reason != "changed"})
            return {"type": "sent", "id": mid} if peer else None
        self._pump()
        return {"type": "sent", "id": mid} if peer else None

    def answer(self, m):
        aid = str(m.get("ask_id"))
        a = self.asks.get(aid)
        if not a:
            return self.err("stale_ask", "That request is no longer open")
        if not a["answerable"]:
            return self.err("not_answerable", "Answer this on another device")
        choice, text = m.get("choice"), m.get("text")
        ids = {o["id"] for o in a["options"]}
        if a["kind"] == "permission":
            if choice not in ids:
                choice = "deny"             # typed text, or anything unclear, denies
            if choice != "deny":
                text = None
        else:
            if choice is not None and str(choice) not in ids:
                return self.err("bad_choice", "Not one of the choices")
            if choice is None and not (a["free_text"] and isinstance(text, str) and text.strip()):
                return self.err("bad_choice", "Choose an option")
            choice = str(choice) if choice is not None else None
        del self.asks[aid]                  # first answer wins; repeats are refused above
        out = {"type": "answer", "ask_id": aid, "choice": choice}
        if isinstance(text, str):
            out["text"] = clean(text, 4000)
        if not (self.driver and self.driver.send(out)):
            pass                            # driver gone: it already counts as refused
        self.state = "working"
        self.broadcast({"type": "ask_closed", "ask_id": aid, "reason": "answered"})
        return None

    async def new(self):
        if self.driver:
            await self.driver.close()
        self.pending, self.inflight = [], None
        p = self._thread_path()
        self.disk.retry()
        self.disk.forget(p)
        self.rewrite_at = MAX_THREAD_FILE
        if p.exists():
            at = int(time.time())
            while (old := self.state_d / f"thread-{at}.jsonl").exists():
                at += 1
            os.replace(p, old)
            self._sweep_old()
        if self.cfg:
            rp = self.state_d / "agents" / self.cfg["kind"] / "resume.json"
            self.disk.forget(rp)
            try:
                os.unlink(rp)
            except OSError:
                pass
        self.entries, self.seq, self.seen = [], 0, 0
        self.by_key = {}
        self.thread_id = self._thread_id(fresh=True)
        self.state = "ready" if self.cfg else "none"
        self.broadcast({**self.snapshot(), "reset": True})
        return None

    def _sweep_old(self):
        """Older conversations are kept up to MAX_OLD together. The one just put away always stays."""
        rows = []
        for p in self.state_d.glob("thread-*.jsonl"):
            n = p.name[len("thread-"):-len(".jsonl")]
            if n.isdigit() and p.is_file() and not p.is_symlink():
                rows.append((int(n), _size(p), p))
        total = 0
        for i, (_, size, p) in enumerate(sorted(rows, reverse=True)):
            total += size
            if i and total > int(transfer.env_num("AGENTCORNER_OLD_CAP", MAX_OLD)):
                try:
                    p.unlink()
                except OSError:
                    pass

    # ---- socket ------------------------------------------------------
    async def client(self, r, w):
        sock = w.get_extra_info("socket")
        try:
            uid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[1]
        except OSError:
            uid = -1
        if uid != os.getuid():
            w.close()
            return
        if self.own_unit == "agentcorner.service":
            # Anything the service started lives in its unit. It may not use the panel's own socket.
            try:
                peer = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))[0]
            except OSError:
                peer = None
            # A peer whose process or unit can't be determined is refused too: we can't show it is not ours.
            pu = unit_of(peer) if peer is not None else None
            if pu is None or pu == self.own_unit:
                log("refused_inside_unit" if pu else "refused_unknown_peer")
                w.close()
                return
        self.clients.add(w)
        first = True
        try:
            while True:
                try:
                    line = await r.readline()
                except ValueError:
                    w.write(b'{"type":"error","code":"too_long","text":"Line too long"}\n')
                    continue
                if not line:
                    break
                try:
                    m = json.loads(line)
                    if first and isinstance(m, dict) and m.get("type") == "mode":
                        # Sent by `agentcorner connect --peer` itself, before it passes on a single byte from the
                        # other side. Later "mode" lines are not special: peers can't use them, panels get nothing.
                        first = False
                        if m.get("peer") is True:
                            self.peer_ws.add(w)
                        reply = {"type": "mode", "peer": m.get("peer") is True}
                    else:
                        first = False
                        reply = await self.handle(m, w) if isinstance(m, dict) else self.err("bad_json", "Not an object")
                except ValueError:
                    reply = self.err("bad_json", "Not JSON")
                except Exception as ex:          # never let one bad message kill the service
                    log("handler_error", err=type(ex).__name__)
                    reply = self.err("internal", "Something went wrong")
                if reply:
                    w.write((json.dumps(reply) + "\n").encode())
                try:
                    await asyncio.wait_for(w.drain(), transfer.env_num("AGENTCORNER_STALL_WAIT", STALL_WAIT))
                except asyncio.TimeoutError:
                    log("client_stalled")
                    w.transport.abort()
                    break
        except (ConnectionError, OSError):
            pass
        finally:
            self.clients.discard(w)
            self.peer_ws.discard(w)
            self.quiet.discard(w)
            self.inbox.drop(w)          # a cut upload leaves no partial file
            w.close()          # an open request stays open; nothing is answered on the panel's behalf


def idle_seconds():
    """How long the service waits with nothing to do before it exits. The test run shortens it."""
    try:
        return max(1.0, float(os.environ.get("AGENTCORNER_IDLE_SECONDS", "600")))
    except ValueError:
        return 600.0


async def serve():
    sv = Service()
    private_dir(runtime_dir())
    sp = str(socket_path())
    try:
        os.unlink(sp)
    except OSError:
        pass
    old = os.umask(0o177)
    server = await asyncio.start_unix_server(sv.client, path=sp, limit=MAX_LINE)
    os.umask(old)
    os.chmod(sp, 0o600)
    log("service_started")
    import signal
    stop = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(s, stop.set)
    if sv.remote:
        sv.remote.start()
    sv.held.start()
    limit, since = idle_seconds(), time.monotonic()
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), min(5, max(0.2, limit / 4)))
        except asyncio.TimeoutError:
            pass
        if sv.disk.full:
            sv.disk.retry()
        if not sv.idle():
            since = time.monotonic()
        elif time.monotonic() - since >= limit:
            log("service_idle_exit")
            break
    server.close()
    await sv.stop_checks()
    if sv.remote:
        await sv.remote.close()
    await sv.held.close()
    if sv.driver:
        await sv.driver.close()
    sv.disk.retry()
    try:
        os.unlink(sp)
    except OSError:
        pass
    log("service_stopped")
