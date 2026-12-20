"""The other side of a joined agent: this computer holds a read copy of a thread that lives on
another computer, an outbox of messages waiting to go there, and one ssh link to it.

Everything that arrives over the link is untrusted. It is rebuilt field by field, cleaned and
size-limited here; nothing from it is used as a command, a path or a label."""
import asyncio
import hashlib
import json
import math
import os
import random
import re
import shutil
import socket
import time

import files
import chatscope
import openfile
import setup
import transfer
from log import log
from paths import MAX_LINE, PROTO, downloads_dir, private_dir
from sanitize import ASK_MAX, clean, visible
from texts import t as words

HOST = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]{0,31}@)?[A-Za-z0-9](?:[A-Za-z0-9.-]{0,61}[A-Za-z0-9])?")
REMOTE_COMMAND = "agentcorner connect --peer"
BACKOFF = (5, 10, 20, 40, 80, 160, 300)
TAIL = 200
MAX_COPY = 2000                 # entries kept in memory
MAX_COPY_FILE = 16 << 20
MAX_SNAPSHOT = 500              # entries accepted in one snapshot
MAX_OUTBOX = 50
STATES = ("ready", "working", "needs_you", "offline", "setup")
REASONS = ("model_stopped", "model_loading", "model_none", "sign_in", "changed", "missing", "quiet")
STEP_STATES = ("running", "done", "failed", "denied")
UPLOAD_RETRY = (2, 5, 10, 20)
# Answers from the other computer that may pass by themselves: try again with the backoff. Anything
# else about a file (refused name, too big, held copy gone) will never change, so the message stays
# in the outbox marked "Not sent" until the user removes it.
PASSING = {"busy", "bad_checksum", "inbox_failed", "inbox_full", "no_agent", "no_upload"}
MAX_HELD = int(os.environ.get("AGENTCORNER_HELD_CAP") or 5 << 30)   # the files waiting in the outbox, in total
MAX_COPIES = 2
ANSWER_ERRORS = ("stale_ask", "not_answerable", "bad_choice")


def host_ok(h):
    return isinstance(h, str) and HOST.fullmatch(h) is not None


def ssh_argv(host):
    """The whole command line, as a list. The host is data after `--`, never an option, and the one
    remote command is fixed text."""
    if not host_ok(host):
        raise ValueError("bad host")
    exe = os.environ.get("AGENTCORNER_SSH") or shutil.which("ssh") or "ssh"
    argv = [exe]
    if os.environ.get("AGENTCORNER_SSH_CONFIG"):        # tests only: keeps them off the real ssh setup
        argv += ["-F", os.environ["AGENTCORNER_SSH_CONFIG"]]
    # Options given here win over anything in a config file.
    argv += ["-T", "-a", "-x", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
             "-oClearAllForwardings=yes", "-oForwardAgent=no", "-oForwardX11=no", "-oRequestTTY=no",
             "-oPermitLocalCommand=no", "-oControlMaster=no", "-oControlPath=none", "-oLogLevel=ERROR",
             "-oServerAliveInterval=15", "-oServerAliveCountMax=3", "-oConnectTimeout=10",
             "--", host, REMOTE_COMMAND]
    return argv


def has_keys():
    if os.environ.get("AGENTCORNER_SSH_CONFIG"):    # a private config names its own keys
        return True
    d = os.path.expanduser("~/.ssh")
    try:
        return any(n.startswith("id_") and not n.endswith(".pub") for n in os.listdir(d)) or bool(os.environ.get("SSH_AUTH_SOCK"))
    except OSError:
        return bool(os.environ.get("SSH_AUTH_SOCK"))


def classify(rc, err):
    """Why a link ended, from ssh's own message. Only fixed patterns are looked at; the text is never shown."""
    e = (err or "").lower()
    if "host key verification failed" in e or "host identification has changed" in e:
        return "hostkey"
    if "permission denied" in e:
        return "keyrefused" if has_keys() else "ssh_unset"
    if "could not resolve" in e or "connection refused" in e or "timed out" in e or "no route" in e \
            or "unreachable" in e or "connection reset" in e or "closed by remote" in e or rc == 255:
        return "unreachable"
    if rc in (126, 127, 2) or "not found" in e or "no such file" in e:
        return "plugin_missing"
    return "unreachable"


def num(x):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and 0 <= x < 4e9 else 0.0


def clean_entry(e):
    """One thread entry from the other computer, rebuilt from known fields only."""
    if not isinstance(e, dict):
        return None
    n, kind, i = e.get("n"), e.get("type"), e.get("id")
    if type(n) is not int or not 0 < n < 2 ** 31 or kind not in ("message", "step", "note") \
            or not isinstance(i, str) or not i:
        return None
    out = {"n": n, "type": kind, "id": clean(i, 64)}
    if kind == "message":
        if e.get("from") not in ("agent", "user"):
            return None
        rows = []
        for r in (e.get("files") if isinstance(e.get("files"), list) else [])[:openfile.MAX_FILES]:
            # No path ever comes from the other computer: a row is a name and a number to ask for it by.
            if isinstance(r, dict) and type(r.get("idx")) is int and 0 <= r["idx"] < openfile.MAX_FILES:
                rows.append({"name": clean(r.get("name"), 120) or "file", "path": "", "where": "", "how": "copy",
                             "idx": r["idx"], "size": int(num(r.get("size")))})
        out.update({"from": e["from"], "text": clean(e.get("text")), "files": rows, "at": num(e.get("at"))})
    elif kind == "step":
        out.update({"text": clean(e.get("text"), 500),
                    "state": e["state"] if e.get("state") in STEP_STATES else "running"})
    else:
        out.update({"text": clean(e.get("text"), 300), "detail": "", "at": num(e.get("at"))})
    return out


def clean_ask(m):
    if not isinstance(m, dict) or not isinstance(m.get("ask_id"), str) or not m["ask_id"]:
        return None
    perm = m.get("kind") == "permission"
    a = {"type": "ask", "ask_id": clean(m["ask_id"], 64), "kind": "permission" if perm else "question",
         "free_text": m.get("free_text") is True, "answerable": m.get("answerable", True) is not False}
    if perm:
        a["title"], a["detail"] = visible(m.get("title"))[:300], visible(m.get("detail"))
        a["options"] = [{"id": "allow"}, {"id": "deny"}]          # the panel's own labels, never the agent's
        scope = next((o.get("scope") for o in m.get("options") or []
                      if isinstance(o, dict) and o.get("id") == "allow_chat"), None)
        if scope in chatscope.SCOPES:                              # without it the button couldn't say what it covers
            a["options"].append({"id": "allow_chat", "scope": scope})
        if len(a["detail"]) > ASK_MAX:                             # can't be shown in full: not answerable here
            a["detail"], a["answerable"] = "", False
    else:
        a["title"], a["detail"] = clean(m.get("title"), 300), clean(m.get("detail"), 4000)
        a["options"] = [{"id": clean(str(o.get("id")), 32), "label": clean(o.get("label"), 200)}
                        for o in (m.get("options") or []) if isinstance(o, dict)][:8] \
            if isinstance(m.get("options"), list) else []
    return a


def agent_public(m):
    """The agent's name and level as the other computer's service set them."""
    if not isinstance(m, dict) or not isinstance(m.get("kind"), str):
        return None
    md = m.get("model")
    return {"kind": clean(m["kind"], 40), "name": clean(m.get("name"), 60) or "Agent",
            "level": setup.clean_level(m.get("level")), "check_reason": clean(str(m.get("check_reason") or ""), 200),
            "model": {"name": clean(md.get("name"), 120), "local": md.get("local") if md.get("local") in (True, False) else "unknown"}
            if isinstance(md, dict) else None}


async def talk(host, first, timeout=25):
    """One short ssh session: send one line, read one answer. For the Join screen."""
    argv = ssh_argv(host)
    try:
        p = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.PIPE, limit=MAX_LINE)
    except OSError:
        return "ssh_unset", None
    try:
        p.stdin.write((json.dumps(first) + "\n").encode())
        answer, err = None, b""

        async def read():
            nonlocal answer
            for _ in range(20):
                line = await p.stdout.readline()
                if not line:
                    return
                try:
                    m = json.loads(line)
                except ValueError:
                    return
                if isinstance(m, dict) and m.get("type") in ("agents", "error"):
                    answer = m
                    return
        try:
            await asyncio.wait_for(read(), timeout)
        except (asyncio.TimeoutError, ValueError, ConnectionError):
            pass
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            await asyncio.wait_for(p.wait(), 3)
        except asyncio.TimeoutError:
            pass
        try:
            err = await asyncio.wait_for(p.stderr.read(4096), 1)
        except (asyncio.TimeoutError, ValueError):
            pass
        if answer is None:
            return classify(p.returncode, err.decode("utf-8", "replace")), None
        return "ok", answer
    finally:
        if p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
            await p.wait()


class Netwatch:
    """Wakes `event` when the network changes: a netlink socket the kernel writes to. Nothing polls."""
    def __init__(self, loop, event):
        self.s = None
        try:
            s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0)       # NETLINK_ROUTE
            s.setblocking(False)
            # links, IPv4 and IPv6 addresses
            s.bind((0, 0x1 | 0x10 | 0x100))
            loop.add_reader(s.fileno(), self._read)
            self.s, self.loop, self.event = s, loop, event
        except OSError:
            self.s = None

    def _read(self):
        try:
            while True:
                self.s.recv(65536)
        except BlockingIOError:
            pass
        except OSError:
            self.close()
            return
        self.event.set()

    def close(self):
        if self.s:
            try:
                self.loop.remove_reader(self.s.fileno())
            except (ValueError, OSError):
                pass
            self.s.close()
            self.s = None


class Remote:
    def __init__(self, svc, meta):
        self.svc = svc
        self.meta = meta                     # host, machine, kind, name, level, thread
        self.dir = private_dir(svc.state_d / "remote")
        self.entries, self.by_n = [], {}
        self.rewrite_at = MAX_COPY_FILE
        self.seen = 0
        self.asks = {}
        self.state, self.reason, self.detail, self.background = "ready", None, "", 0
        self.model = None
        self.outbox = files.read_json(self.dir / "outbox.json", [])
        self.outbox = [self._item(o) for o in self.outbox if isinstance(o, dict) and isinstance(o.get("id"), str)
                       and isinstance(o.get("text"), str)][:MAX_OUTBOX] if isinstance(self.outbox, list) else []
        self._sweep_held()
        self.files_ok = None                 # does the other computer's plugin take files? known once it answers
        self.xtask, self.xtask_id, self.xfail = None, None, 0     # the file upload in progress, and how often it failed in a row
        self.copies = {}                     # "Get a copy" downloads in progress
        self.holding = 0
        self.link = {"state": "connecting", "code": "connecting"}
        self.online = False
        self.nothing = False
        self.task = None
        self.proc = None
        self.inflight = None                 # id of the message written and not yet confirmed
        self.wake = asyncio.Event()
        self.retry_now = False
        self.net = None
        self.closed = False
        self._load()

    @staticmethod
    def _item(o):
        """An outbox entry as read from disk, rebuilt field by field."""
        it = {"id": o["id"], "text": o["text"]}
        fl = []
        for f in (o.get("files") if isinstance(o.get("files"), list) else [])[:openfile.MAX_FILES]:
            if isinstance(f, dict) and isinstance(f.get("name"), str) and type(f.get("size")) is int \
                    and isinstance(f.get("sha"), str) and transfer.SHA.fullmatch(f["sha"]):
                fl.append({"name": f["name"], "size": f["size"], "sha": f["sha"], "up": f.get("up") is True})
        if fl:
            it["files"] = fl
        if isinstance(o.get("failed"), str) and o["failed"]:
            it["failed"] = o["failed"][:300]
        return it

    def _held_dir(self, mid):
        return self.dir / "held" / re.sub(r"[^A-Za-z0-9_-]", "_", mid)

    def _sweep_held(self):
        """Held copies with no outbox entry (a crash between the two) are removed at startup."""
        keep = {self._held_dir(o["id"]).name for o in self.outbox}
        try:
            for p in (self.dir / "held").iterdir():
                if p.name not in keep:
                    shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass

    def _held_total(self):
        return sum(f["size"] for o in self.outbox for f in o.get("files", []))

    def _forget(self, mid):
        shutil.rmtree(self._held_dir(mid), ignore_errors=True)

    # ---- the read copy ------------------------------------------------
    def _path(self):
        return self.dir / "thread.jsonl"

    def _load(self):
        try:
            with open(self._path(), errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            lines = []
        by_n = {}
        for l in lines:
            try:
                r = json.loads(l)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            if r.get("e") == "seen" and type(r.get("n")) is int:
                self.seen = r["n"]
            elif r.get("e") == "entry":
                en = clean_entry(r.get("entry"))
                if en:
                    by_n[en["n"]] = en
        self.entries = sorted(by_n.values(), key=lambda e: e["n"])[-MAX_COPY:]
        self.by_n = {e["n"]: e for e in self.entries}

    def _put(self, e):
        if not self.svc.disk.append(self._path(), json.dumps({"e": "entry", "entry": e})):
            return
        try:
            if self._path().stat().st_size > self.rewrite_at:
                self._rewrite()
                self.rewrite_at = max(MAX_COPY_FILE, 2 * self._path().stat().st_size)     # as in service._put
        except OSError:
            pass

    def _rewrite(self, fresh=False):
        self.svc.disk.replace(self._path(), [json.dumps({"e": "entry", "entry": x}) for x in self.entries]
                              + [json.dumps({"e": "seen", "n": self.seen})], fresh)

    def _merge(self, e):
        old = self.by_n.get(e["n"])
        if old is not None:
            if old == e:
                return None
            self.entries[self.entries.index(old)] = e
        else:
            self.entries.append(e)
            self.entries.sort(key=lambda x: x["n"])
            if len(self.entries) > MAX_COPY + 200:
                for gone in self.entries[:-MAX_COPY]:
                    self.by_n.pop(gone["n"], None)
                del self.entries[:-MAX_COPY]
        self.by_n[e["n"]] = e
        self._put(e)
        return e

    def last_n(self):
        return self.entries[-1]["n"] if self.entries else 0

    def unread(self):
        return sum(1 for e in self.entries if e["type"] == "message" and e["from"] == "agent" and e["n"] > self.seen)

    # ---- what panels see --------------------------------------------------
    def agent_view(self):
        m = self.meta
        return {"kind": m["kind"], "name": m["name"], "folder": "", "level": setup.clean_level(m.get("level")),
                "check_reason": m.get("check_reason", ""),
                "broad": False, "model": self.model, "open": None,
                "remote": {"host": m["host"], "machine": m["machine"]}}

    def view_state(self):
        if not self.online:
            return "offline"
        return self.state

    def link_view(self):
        c = self.link["code"]
        text = words("link." + c, self.meta["machine"])
        return {"type": "link", "state": self.link["state"], "code": c, "text": text,
                "retry": self.link.get("retry", 0)}

    def ask_view(self, a):
        v = dict(a)
        v["answerable"] = bool(a["answerable"] and self.online)
        v["away"] = not self.online
        return v

    def outbox_view(self):
        return {"type": "outbox", "items": [
            {"id": o["id"], "text": o["text"],
             "state": "failed" if o.get("failed") else "sending" if o.get("sending") else "waiting",
             "reason": o.get("failed", ""),
             "files": [{"name": f["name"], "size": f["size"], "up": f["up"]} for f in o.get("files", [])],
             "uploading": bool(self.xtask and self.xtask_id == o["id"]),
             "note": "old" if o.get("blocked") else ""} for o in self.outbox]}

    def snapshot(self, after=None):
        es = [e for e in self.entries if after is None or e["n"] > after]
        return {"type": "snapshot", "agent": self.agent_view(), "state": self.view_state(), "reason": self.reason if self.online else None,
                "detail": self.detail if self.online else "", "background": self.background if self.online else 0,
                "entries": es[-TAIL:], "ask": [self.ask_view(a) for a in self.asks.values()], "unread": self.unread(),
                "setup": getattr(self.svc, "last_setup", None), "link": self.link_view(), "outbox": self.outbox_view()["items"]}

    def out(self, obj):
        self.svc.broadcast(obj)

    def _set_link(self, state, code, retry=0):
        self.link = {"state": state, "code": code, "retry": retry}
        self.out(self.link_view())

    def _state_out(self):
        self.out({"type": "state", "state": self.view_state(), "reason": self.reason if self.online else None,
                  "detail": self.detail if self.online else ""})

    def _save_meta(self):
        self.svc.disk.write(self.svc.state_d / "remote.json", json.dumps(self.meta))

    def _save_outbox(self):
        self.svc.disk.write(self.dir / "outbox.json", json.dumps(self.outbox))
        self.out(self.outbox_view())

    # ---- panel requests -------------------------------------------------
    async def handle(self, m, t):
        if t == "hello":
            return self.snapshot(m.get("after") if isinstance(m.get("after"), int) else None)
        if t == "send":
            return await self.queue(m)
        if t == "get_copy":
            return self.get_copy(m)
        if t == "outbox_edit":
            return self.edit(m)
        if t == "outbox_cancel":
            return self.cancel(m)
        if t == "answer":
            return self.answer(m)
        if t == "stop":
            if not self.online:
                return self.svc.err("offline", words("link.cantStop", self.meta["machine"]))
            self.write({"type": "stop"})
            return None
        if t == "seen":
            n = m.get("n")
            if isinstance(n, int) and n > self.seen:
                self.seen = n
                self.svc.disk.append(self._path(), json.dumps({"e": "seen", "n": n}))
                self.out({"type": "unread", "count": self.unread()})
            return None
        if t == "link_retry":
            self.retry_now = True
            self.wake.set()
            return None
        return self.svc.err("remote_only", words("link.notHere", self.meta["machine"]))

    def _hold(self, mid, paths):
        """Copy the chosen files into this outbox now, so later edits to the originals change nothing.
        Returns (rows, refusals)."""
        rows, skipped = [], []
        d = self._held_dir(mid)
        for p in paths[:openfile.MAX_FILES]:
            fd, real, why = openfile.open_checked(p)
            if why:
                skipped.append(f"{openfile.safe_name(p)}: {why}")
                continue
            try:
                if self._held_total() + sum(r["size"] for r in rows) + os.fstat(fd).st_size > MAX_HELD:
                    skipped.append(f"{openfile.safe_name(p)}: {words('xfer.full', self.meta['machine'])}")
                    continue
                d.mkdir(parents=True, exist_ok=True, mode=0o700)
                dest = d / str(len(rows))
                h, n = hashlib.sha256(), 0
                with open(dest, "wb") as out:
                    os.chmod(dest, 0o600)
                    while True:
                        b = os.read(fd, 1 << 20)
                        if not b:
                            break
                        n += len(b)
                        if n > openfile.MAX_BYTES:
                            raise ValueError
                        h.update(b)
                        out.write(b)
                    out.flush()
                    os.fsync(out.fileno())
                rows.append({"name": openfile.safe_name(real), "size": n, "sha": h.hexdigest(), "up": False})
            except (OSError, ValueError):
                skipped.append(f"{openfile.safe_name(p)}: could not be copied")
                (d / str(len(rows))).unlink(missing_ok=True)
            finally:
                os.close(fd)
        return rows, skipped

    async def queue(self, m):
        mid, text = str(m.get("id") or "")[:64], clean(m.get("text"))
        if not mid or not text.strip():
            return self.svc.err("bad_send", "Empty message")
        if any(o["id"] == mid for o in self.outbox):
            return None
        if len(self.outbox) >= MAX_OUTBOX:
            return self.svc.err("busy", words("link.full"))
        paths = [p for p in (m.get("files") or []) if isinstance(p, str)] if isinstance(m.get("files"), list) else []
        rows = []
        if paths:
            if self.online and self.files_ok is False:
                return self.svc.err("proto_old", words("xfer.old", self.meta["machine"]))
            self.holding += 1
            try:
                rows, skipped = await asyncio.to_thread(self._hold, mid, paths)
            finally:
                self.holding -= 1
            if skipped:
                self.out({"type": "error", "code": "file_refused", "text": "Not attached: " + "; ".join(skipped)})
            if any(o["id"] == mid for o in self.outbox):
                return None
        o = {"id": mid, "text": text}
        if rows:
            o["files"] = rows
        self.outbox.append(o)
        self._save_outbox()                  # on disk before anything is sent
        self.pump()
        return None

    def edit(self, m):
        o = next((o for o in self.outbox if o["id"] == m.get("id")), None)
        text = clean(m.get("text"))
        if not o or o.get("sending"):
            return self.svc.err("too_late", words("link.tooLate"))
        if not text.strip():
            return self.svc.err("bad_send", "Empty message")
        o["text"] = text
        self._save_outbox()
        return None

    def cancel(self, m):
        o = next((o for o in self.outbox if o["id"] == m.get("id")), None)
        if not o or o.get("sending"):
            return self.svc.err("too_late", words("link.tooLate"))
        if self.xtask and self.xtask_id == o["id"]:
            self.xtask.cancel()
            self.xtask = None
        self.outbox.remove(o)
        self._forget(o["id"])                # unsend takes the held copy with it
        self._save_outbox()
        self.pump()
        return None

    def answer(self, m):
        aid = str(m.get("ask_id"))
        a = self.asks.get(aid)
        if not a:
            return self.svc.err("stale_ask", "That request is no longer open")
        if not self.online:
            return self.svc.err("offline", words("link.cantAnswer", self.meta["machine"]))
        if not a["answerable"]:
            return self.svc.err("not_answerable", "Answer this on another device")
        out = {"type": "answer", "ask_id": aid, "choice": m.get("choice") if isinstance(m.get("choice"), str) else None}
        if isinstance(m.get("text"), str):
            out["text"] = clean(m["text"], 4000)
        self.write(out)                      # the card closes when the other computer says so
        return None

    # ---- the link ---------------------------------------------------------
    def write(self, obj):
        p = self.proc
        if not self.online or p is None or p.stdin is None or p.stdin.is_closing():
            return False
        try:
            p.stdin.write((json.dumps(obj) + "\n").encode())
        except (OSError, RuntimeError):
            return False
        return True

    def pump(self):
        """Send the first waiting message, if the link is up and nothing is on its way. One at a time keeps the order."""
        if not self.online or self.inflight:
            return
        o = next((o for o in self.outbox if not o.get("failed")), None)      # a Not-sent message waits for the user, not the queue
        if o is None:
            return
        fl = o.get("files", [])
        if not all(f["up"] for f in fl):
            if self.files_ok is False:
                if not o.get("blocked"):
                    o["blocked"] = True
                    self._save_outbox()
            elif self.xtask is None:
                self.xtask_id = o["id"]
                self.xtask = asyncio.create_task(self._ship(o))
                self.out(self.outbox_view())
            return
        if not o.get("sending"):
            o["sending"] = True              # from here it can't be edited or cancelled
            self._save_outbox()
        self.inflight = o["id"]
        line = {"type": "send", "id": o["id"], "text": o["text"]}
        if fl:
            line["uploads"] = [self._uid(o["id"], n) for n in range(len(fl))]
        if not self.write(line):
            self.inflight = None

    @staticmethod
    def _uid(mid, n):
        return re.sub(r"[^A-Za-z0-9._-]", "_", mid)[:70] + f".{n}"

    async def _ship(self, o):
        """Upload the held files of the first message, one by one. The message goes only after all arrived."""
        me, outcome = asyncio.current_task(), "ok"
        try:
            for n, f in enumerate(o["files"]):
                if f["up"] or not self.online:
                    continue
                res, code, _, _ = await transfer.upload(ssh_argv(self.meta["host"]), self._uid(o["id"], n), f["name"],
                                                        f["size"], f["sha"], str(self._held_dir(o["id"]) / str(n)))
                if res == "ok":
                    f["up"] = True
                    self._save_outbox()
                elif res == "old":
                    self.files_ok, outcome = False, "blocked"
                    break
                elif res == "refused" and code not in PASSING:
                    self._refuse(o, code)
                    outcome = "gone"
                    break
                else:                        # no link, or an answer that may pass: try again later
                    outcome = "retry"
                    break
            if outcome == "retry":
                self.xfail += 1
                await asyncio.sleep(UPLOAD_RETRY[min(self.xfail - 1, len(UPLOAD_RETRY) - 1)])
            else:
                self.xfail = 0
        finally:                             # whatever happened, the next message must be able to start
            if self.xtask is me:
                self.xtask = None
                self.out(self.outbox_view())
        self.pump()

    def _refuse(self, o, code):
        """The other computer won't take a file, and never will: the message is not sent, and stays
        in the outbox as Not sent (with the reason) so it can be unsent. Later messages go on."""
        key = "xfer." + code
        text = words(key, self.meta["machine"])
        if text == key:
            text = words("xfer.other", self.meta["machine"])
        o["failed"] = text
        self.out({"type": "error", "code": "file_refused", "text": text})
        self._save_outbox()

    def start(self):
        if self.task is None:
            self.task = asyncio.create_task(self.run())
            self.net = Netwatch(asyncio.get_running_loop(), self.wake)

    async def close(self):
        self.closed = True
        self.wake.set()
        if self.net:
            self.net.close()
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
        for t in [self.xtask, *self.copies.values()]:
            if t:
                t.cancel()
        await self._kill()

    async def _kill(self):
        p, self.proc = self.proc, None
        if p and p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
            await p.wait()

    def busy(self):
        return bool(any(not o.get("failed") for o in self.outbox) or self.copies or self.holding)

    async def run(self):
        n = 0
        while not self.closed:
            self.wake.clear()
            self.retry_now = False
            self._set_link("connecting", "connecting")
            got = await self.session()
            self._down()
            if self.closed:
                return
            if got:
                n = 0
            delay = BACKOFF[min(n, len(BACKOFF) - 1)]
            n += 1
            self._set_link("offline", self.link["code"] if self.link["code"] not in ("connecting",) else "unreachable", delay)
            try:
                await asyncio.wait_for(self.wake.wait(), delay)
                n = 0                        # the network came back, or "try again": start from the short wait
                await asyncio.sleep(1)       # let an address settle
            except asyncio.TimeoutError:
                pass

    def _down(self):
        was = self.online
        self.online, self.inflight, self.nothing = False, None, False
        if was:
            for a in self.asks.values():     # nothing is answered or approved by the drop
                self.out(self.ask_view(a))
            self._state_out()

    async def session(self):
        """One ssh run. True if the other computer answered with a good snapshot."""
        try:
            argv = ssh_argv(self.meta["host"])
        except ValueError:
            self.link = {"state": "offline", "code": "ssh_unset"}
            return False
        try:
            self.proc = p = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=MAX_LINE)
        except OSError:
            self.link = {"state": "offline", "code": "ssh_unset"}
            return False
        errbuf = bytearray()

        async def drain_err():
            try:
                while True:
                    c = await p.stderr.read(1024)
                    if not c:
                        return
                    if len(errbuf) < 4096:
                        errbuf.extend(c)
            except (OSError, ValueError):
                pass
        et = asyncio.create_task(drain_err())
        got, code = False, None
        hello = {"type": "hello", "proto": PROTO, "after": self.last_n(), "thread": self.meta.get("thread")}
        p.stdin.write((json.dumps(hello) + "\n").encode())
        try:
            while True:
                try:
                    line = await p.stdout.readline()
                except ValueError:           # a line over the limit: the other side is not behaving
                    log("remote_line_too_long")
                    code = "garbled"
                    break
                if not line:
                    break
                try:
                    m = json.loads(line)
                except ValueError:
                    code = "garbled"
                    break
                if not isinstance(m, dict):
                    code = "garbled"
                    break
                r = self.on_line(m, got)
                if r == "ok":
                    got = True
                elif r:
                    code = r
                    break
        except (OSError, ConnectionError):
            pass
        finally:
            if p.returncode is None:
                try:
                    p.kill()
                except ProcessLookupError:
                    pass
            await p.wait()
            await et
            self.proc = None
        if code is None and not got:
            code = classify(p.returncode, errbuf.decode("utf-8", "replace"))
        if code:
            log("remote_ended", code=code)
            self.link = {"state": "offline", "code": code}
        else:
            self.link = {"state": "offline", "code": "unreachable"}
        return got

    # ---- lines from the other computer ------------------------------------
    def on_line(self, m, got):
        """Returns "ok" for the first good snapshot, a failure code to end the link, or None."""
        t = m.get("type")
        if not got:
            if t == "error":
                if m.get("code") == "proto":
                    return "proto_old" if not (type(m.get("proto")) is int and m["proto"] > PROTO) else "proto_new"
                return "proto_old"
            if t != "snapshot":
                return None
            if m.get("peer") is not True:    # an older plugin would have treated this as a full connection
                return "proto_old"
            return self.on_snapshot(m)
        if t == "snapshot":
            return self.on_snapshot(m)
        if t == "message" or t == "step":
            e = clean_entry(m)
            if e and self._merge(e):
                self.out(dict(e))
                if e["type"] == "message":
                    if e["from"] == "user" and any(o["id"] == e["id"] for o in self.outbox):
                        self._delivered(e["id"])
                    if e["from"] == "agent":
                        self.out({"type": "unread", "count": self.unread()})
        elif t == "sent":
            if isinstance(m.get("id"), str):
                self._delivered(m["id"])
        elif t == "state":
            s = m.get("state")
            if s in STATES:
                self.state = s
                self.reason = m.get("reason") if m.get("reason") in REASONS else None
                self.detail = clean(m.get("detail"), 200)
                self._state_out()
        elif t == "background":
            n = m.get("count")
            if type(n) is int and 0 <= n:
                self.background = min(n, 999)
                self.out({"type": "background", "count": self.background})
        elif t == "accepted" and isinstance(m.get("id"), str):
            self.out({"type": "accepted", "id": clean(m["id"], 64)})
        elif t == "failed" and isinstance(m.get("id"), str):
            mid = clean(m["id"], 64)
            self._delivered(mid)
            self.out({"type": "failed", "id": mid, "reason": clean(m.get("reason"), 300), "retry": bool(m.get("retry"))})
        elif t == "delta" and isinstance(m.get("id"), str):
            self.out({"type": "delta", "id": clean(m["id"], 64), "text": clean(m.get("text"))})
        elif t == "ask":
            a = clean_ask(m)
            if a and len(self.asks) < 20:
                self.asks[a["ask_id"]] = a
                self.out(self.ask_view(a))
        elif t == "ask_closed":
            aid = str(m.get("ask_id"))[:64]
            if self.asks.pop(aid, None) is not None:
                r = m.get("reason") if m.get("reason") in ("answered", "cancelled", "closed", "denied") else "closed"
                self.out({"type": "ask_closed", "ask_id": aid, "reason": r})
        elif t == "agent":
            a = agent_public(m)
            if a is None:
                self.nothing = True
                self._set_link("online", "nothing")
            else:
                self.meta.update({k: a[k] for k in ("name", "level", "check_reason")})
                self.model = a["model"]
                self._save_meta()
                self.out({"type": "agent", **self.agent_view()})
                if self.nothing:
                    self.nothing = False
                    self._set_link("online", "online")
        elif t == "error" and m.get("code") == "upload_missing" and self.inflight:
            o = next((o for o in self.outbox if o["id"] == self.inflight), None)
            if o:                            # the other side lost them: send the files again
                for f in o.get("files", []):
                    f["up"] = False
                o.pop("sending", None)
                self._save_outbox()
            self.inflight = None
            self.pump()
        elif t == "error" and m.get("code") in ANSWER_ERRORS:
            texts = {"stale_ask": "That request is no longer open", "not_answerable": "Answer this on another device",
                     "bad_choice": "Not one of the choices"}
            self.out(self.svc.err(m["code"], texts[m["code"]]))
        return None

    def _delivered(self, mid):
        o = next((o for o in self.outbox if o["id"] == mid), None)
        if o:
            self.outbox.remove(o)
            self._forget(mid)
            self._save_outbox()
        if self.inflight == mid:
            self.inflight = None
        self.pump()

    def on_snapshot(self, m):
        a = agent_public(m.get("agent"))
        es = m.get("entries")
        if not isinstance(es, list) or len(es) > MAX_SNAPSHOT:
            return "garbled"
        tid = m.get("thread")
        tid = clean(tid, 40) if isinstance(tid, str) else None
        if m.get("reset") is True or (tid and self.meta.get("thread") not in (None, tid)):
            self.entries, self.by_n, self.seen = [], {}, 0
            self._rewrite(fresh=True)
        self.meta["thread"] = tid
        self.online = True
        self.files_ok = m.get("files") == 1
        for o in self.outbox:
            o.pop("blocked", None)
        if a is None:
            self.nothing = True
        else:
            self.meta.update({k: a[k] for k in ("name", "level", "check_reason")})
            self.model = a["model"]
            self.nothing = False
        self._save_meta()
        for raw in es:
            e = clean_entry(raw)
            if e:
                self._merge(e)
        new = {}
        for raw in (m.get("ask") or [])[:20] if isinstance(m.get("ask"), list) else []:
            c = clean_ask(raw)
            if c:
                new[c["ask_id"]] = c
        for aid in [x for x in self.asks if x not in new]:
            self.asks.pop(aid)
            self.out({"type": "ask_closed", "ask_id": aid, "reason": "closed"})
        self.asks.update(new)
        s = m.get("state")
        self.state = s if s in STATES else "ready"
        self.reason = m.get("reason") if m.get("reason") in REASONS else None
        self.detail = clean(m.get("detail"), 200)
        n = m.get("background")
        self.background = min(n, 999) if type(n) is int and n >= 0 else 0
        self._set_link("online", "nothing" if self.nothing else "online")
        self.out(self.snapshot())
        self.inflight = None
        self.pump()
        return "ok"

    def get_copy(self, m):
        """Fetch a file the agent's computer shows as a row. Only a click on that row sends this."""
        mid, idx = m.get("mid"), m.get("idx")
        e = next((e for e in reversed(self.entries) if e["type"] == "message" and e["id"] == mid), None) \
            if isinstance(mid, str) else None
        row = next((r for r in e["files"] if r["idx"] == idx), None) if e and type(idx) is int else None
        if not row:
            return self.svc.err("no_file", "That file is not available")
        key = f"{mid}:{idx}"
        if key in self.copies:
            return None
        if len(self.copies) >= MAX_COPIES:
            return self.svc.err("busy", words("xfer.wait"))
        if not self.online:
            return self.svc.err("offline", words("xfer.offline", self.meta["machine"]))
        self.copies[key] = asyncio.create_task(self._copy_down(key, mid, idx, row["name"]))
        return None

    async def _copy_down(self, key, mid, idx, name):
        base = {"type": "copy_state", "mid": mid, "idx": idx}
        self.out({**base, "state": "getting", "name": name, "reason": ""})
        state, reason, final = "failed", words("xfer.net", self.meta["machine"]), name
        try:
            res, code, _, _ = await transfer.download(ssh_argv(self.meta["host"]), mid, idx, str(downloads_dir()))
            if res == "ok":
                state, reason, final = "done", "", os.path.basename(code)
            elif res == "old":
                reason = words("xfer.old", self.meta["machine"])
            elif res == "refused":
                k = "xfer." + code
                reason = words(k, self.meta["machine"])
                if reason == k:
                    reason = words("xfer.other", self.meta["machine"])
        except asyncio.CancelledError:
            raise
        finally:
            self.copies.pop(key, None)
        self.out({**base, "state": state, "name": final, "reason": reason})

    def leave(self):
        self.svc.disk.forget(self.dir)
        self.svc.disk.forget(self.svc.state_d / "remote.json")
        shutil.rmtree(self.dir, ignore_errors=True)
        try:
            os.unlink(self.svc.state_d / "remote.json")
        except OSError:
            pass


def new_id():
    return f"p{int(time.time() * 1000)}-{random.getrandbits(32):08x}"


def load(svc):
    meta = files.read_json(svc.state_d / "remote.json")
    if not isinstance(meta, dict) or not host_ok(meta.get("host")) or not isinstance(meta.get("kind"), str):
        return None
    meta = {"host": meta["host"], "machine": clean(str(meta.get("machine") or meta["host"]), 60) or meta["host"],
            "kind": clean(meta["kind"], 40), "name": clean(str(meta.get("name") or "Agent"), 60),
            "level": setup.clean_level(meta.get("level")), "check_reason": clean(str(meta.get("check_reason") or ""), 200),
            "thread": meta.get("thread") if isinstance(meta.get("thread"), str) else None}
    return Remote(svc, meta)
