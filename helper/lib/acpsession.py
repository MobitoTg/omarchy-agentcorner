"""The part of an ACP driver that doesn't depend on which agent it is: start the program, turns, steps,
permission requests, Stop and closing. A driver subclasses `Session` and changes what differs.

Everything here talks the driver contract on stdout (see docs/contract.md)."""
import asyncio
import json
import os
import re
import signal
import sys
import time

from acp import Acp, AcpError, AcpTimeout
import chatscope
from askdetail import cut, detail_of
from prompt import prompt_text
import recent
from sanitize import clean
from texts import t


def out(**o):
    sys.stdout.write(json.dumps(o) + "\n")
    sys.stdout.flush()


ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


class Failed(Exception):
    """The program didn't start or didn't answer. `text` is for the person, `reason` is a state reason."""

    def __init__(self, text, reason=None):
        super().__init__(text)
        self.text, self.reason = text, reason


def describe(kind, title, raw):
    """(while running, when done) for a step row. It names the real command or address from the request,
    never the agent's own description, and marks it when it was cut."""
    a = raw if isinstance(raw, dict) else {}
    path = str(a.get("filePath") or a.get("path") or a.get("file_path") or "")
    base = os.path.basename(path.rstrip("/")) or "a file"
    if a.get("command"):
        c = cut(a["command"], 80)
        return f"Run {c}", f"Ran {c}"
    if a.get("url"):
        u = cut(a["url"], 60)
        return f"Look up {u}", f"Looked up {u}"
    if kind == "edit" or kind == "delete" or kind == "move":
        return f"Change {base}", f"Changed {base}"
    if kind == "execute":
        c = cut(title or "a command", 80)
        return f"Run {c}", f"Ran {c}"
    if kind == "fetch":
        u = cut(title or "the web", 60)
        return f"Look up {u}", f"Looked up {u}"
    t = cut(title or kind or "a tool", 60)
    return t, t

TEXT_MAX = 256 << 10            # a longer answer is shown as more than one message


class Session:
    label = "The agent"            # how messages name the agent

    def __init__(self):
        self.proc = None
        self.acp = None
        self.sid = None
        self.work_dir = os.getcwd()
        self.turn = None
        self.turns = 0
        self.seq = 0
        self.text = ""
        self.asks = {}                 # ask id -> {"fut", "options", "tid"}
        self.known = recent.Steps()
        self.denied = recent.Ids()
        self.chat_ok = set()           # what the user allowed for this chat (chatscope); memory only, gone with the driver
        self.reads = 0
        self.closing = False
        self.pgid = None
        self.last_err = ""             # the program's last line on its error output; memory only
        self.err_task = None
        self.echoed = False            # the program sent our own request back to us

    # --- what a driver may change ---
    def describe(self, kind, title, raw):
        return describe(kind, title, raw)

    def ask_view(self, tc, tid):
        """(title, detail, refusal). A refusal is words for a step row, and means: don't ask, deny."""
        raw = tc.get("rawInput") if isinstance(tc.get("rawInput"), dict) else {}
        return self.known[tid]["texts"][0], detail_of(raw, tc.get("title")), None

    def facts(self, tc, tid):
        """All that is known about the step a request is for."""
        return tc

    async def gate(self):
        """Before each message. None to go on, or the reason it can't be sent now."""
        return None

    def turn_failed(self, e):
        self.text += ("\n" if self.text else "") + f"{self.label} stopped with an error: " + str(e)[:200]

    def lost(self):
        """The program ended on its own."""
        out(type="state", state="offline", detail=f"{self.label} stopped")
        os._exit(2)

    # --- the program ---
    async def spawn(self, argv, env=None, stderr=False):
        """Starts the program in its own process group, so that closing ends it and what it started."""
        self.proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE if stderr else asyncio.subprocess.DEVNULL,
            cwd=self.work_dir, env=env, limit=64 << 20, process_group=0)
        self.acp = Acp(self.proc, self.on_request, self.on_notify)
        if stderr:
            self.err_task = asyncio.create_task(self._drain_err())

    def own(self, e=None):
        """The program's own words about what went wrong: its last line on the error output, else its ACP
        error text. Plain, cut to 200 characters, kept in memory only."""
        s = self.last_err or (str(e) if e else "")
        return clean(ANSI.sub("", s).strip(), 200)

    async def greet(self, command, wait):
        """Start the program and do `initialize`: nothing else. Returns what it answered, or raises Failed."""
        program = command[0]
        if not os.path.exists(program):
            raise Failed(t("any.missing", self.label, program), "missing")
        if os.path.isdir(program) or not os.access(program, os.X_OK):
            raise Failed(t("any.cantRun", os.path.basename(program)))
        self.echoed = False
        try:
            await self.spawn(command, stderr=True)
        except OSError:
            raise Failed(t("any.cantRun", os.path.basename(program)))
        try:
            res = await self.acp.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, wait)
        except AcpTimeout:
            raise Failed(t("any.noAnswer", self.label, wait))
        except AcpError as e:
            if self.echoed:
                raise Failed(t("any.notAcp", self.label))
            if e.code == -32000:
                raise Failed(self.sign_in_text(e), "sign_in")
            if self.acp.closed.is_set():
                try:
                    rc = await asyncio.wait_for(self.proc.wait(), 2)
                    await asyncio.wait_for(self.err_task, 1)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    rc = None
                if rc:
                    own = self.own()
                    raise Failed(t("any.stopped", self.label, own) if own else t("any.stoppedBare", self.label))
                raise Failed(t("any.notAcp", self.label))
            raise Failed(t("any.error", self.label, self.own(e)))
        v = res.get("protocolVersion")
        if not isinstance(v, int) or isinstance(v, bool):
            raise Failed(t("any.notAcp", self.label))
        if v != 1:
            raise Failed(t("any.otherVersion", self.label))
        return res

    def sign_in_text(self, e):
        own = self.own(e)
        return t("any.signIn", self.label) + (" " + t("any.own", own) if own else "")

    async def _drain_err(self):
        p = self.proc
        while p and p.stderr:
            try:
                line = await p.stderr.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue
            if not line:
                break
            s = line.decode("utf-8", "replace").strip()
            if s:
                self.last_err = s

    # --- events from the agent ---
    def step(self, sid, text, state):
        out(type="step", id=sid, text=text, state=state)

    def flush(self):
        if self.text.strip():
            self.seq += 1
            out(type="message", id=f"{int(time.time())}-{self.seq}", **{"from": "agent"}, text=self.text,
                files=[], at=time.time(), origin="agent")
        self.text = ""

    def on_notify(self, method, p):
        if method != "session/update" or p.get("sessionId") != self.sid:
            return
        u = p.get("update") or {}
        k = u.get("sessionUpdate")
        if k == "agent_message_chunk":
            c = u.get("content") or {}
            if c.get("type") == "text" and isinstance(c.get("text"), str):
                self.text += c["text"]
                if len(self.text) > TEXT_MAX:
                    self.flush()
                out(type="delta", id=f"d{self.turns}", text=c["text"])
        elif k in ("tool_call", "tool_call_update"):
            self.on_tool(k, u)

    def on_tool(self, k, u):
        tid = recent.step_id(u.get("toolCallId"))
        if not tid or tid in self.denied:
            return
        kind = u.get("kind") or (self.known.get(tid) or {}).get("kind")
        if k == "tool_call":
            self.flush()
        self.remember(tid, u)
        if kind in ("read", "search"):
            if k == "tool_call" and tid not in self.known:
                self.known[tid] = {"kind": kind, "texts": ("", "")}
                self.reads += 1
                self.step(f"reads{self.turns}", f"Read {self.reads} file" + ("" if self.reads == 1 else "s"), "done")
            return
        st = u.get("status")
        e = self.known.get(tid)
        if not e or (u.get("rawInput") and kind):
            texts = self.describe(kind, u.get("title"), u.get("rawInput"))
            e = self.known[tid] = {**(e or {}), "kind": kind, "texts": texts}
        if st == "completed":
            self.step(tid, e["texts"][1], "done")
        elif st == "failed":
            self.step(tid, e["texts"][0], "failed")
        elif k == "tool_call":
            self.step(tid, e["texts"][0], "running")

    def remember(self, tid, u):
        """Hook: keep what a step said, for a later request that names only its id."""

    async def on_request(self, method, p):
        if method == "initialize":
            self.echoed = True          # our own greeting came back: the program just repeats what it reads
        if method != "session/request_permission":
            raise AcpError("not supported")
        tc = p.get("toolCall") or {}
        tid = recent.step_id(tc.get("toolCallId") or f"t{self.seq}")
        aid = f"{tid}-{time.monotonic_ns()}"
        self.seq += 1
        kind = tc.get("kind")
        if tid not in self.known or isinstance(tc.get("rawInput"), dict):
            self.known[tid] = {**self.known.get(tid, {}), "kind": kind or (self.known.get(tid) or {}).get("kind"),
                               "texts": self.describe(kind, tc.get("title"), tc.get("rawInput"))}
            self.step(tid, self.known[tid]["texts"][0], "running")
        title, detail, refusal = self.ask_view(tc, tid)
        opts = p.get("options") or []
        if refusal is None and not any(isinstance(o, dict) and o.get("kind") == "allow_once" for o in opts):
            refusal = self.once_only_note()
        if refusal is not None:
            return self.refuse(tid, opts, refusal)
        once = next((o for o in opts if isinstance(o, dict) and o.get("kind") == "allow_once"), None)
        # Without a once-only option there is nothing safe to answer with, so no "for this chat" either.
        key, scope = (chatscope.acp(self.facts(tc, tid), self.work_dir) if once else None) or (None, None)
        if key and key in self.chat_ok:
            # Answered with the once-only option, as always: the agent is never told "always".
            self.step(f"{tid}-chat", t("perm.chatStep", self.known[tid]["texts"][0]), "done")
            return {"outcome": {"outcome": "selected", "optionId": once.get("optionId")}}
        fut = asyncio.get_running_loop().create_future()
        self.asks[aid] = {"fut": fut, "options": opts, "tid": tid, "key": key}
        out(type="state", state="needs_you", detail="permission")
        out(type="ask", ask_id=aid, kind="permission", title=title, detail=detail,
            options=[], free_text=True, answerable=True, chat=scope)
        choice = await fut
        return {"outcome": choice}

    def once_only_note(self):
        return None

    def refuse(self, tid, opts, note):
        self.denied.add(tid)
        self.step(tid, note or self.known[tid]["texts"][0], "denied")
        opt = next((o for o in opts if isinstance(o, dict) and o.get("kind") == "reject_once"), None)
        if opt:
            return {"outcome": {"outcome": "selected", "optionId": opt.get("optionId")}}
        return {"outcome": {"outcome": "cancelled"}}

    def answer(self, m):
        a = self.asks.pop(m.get("ask_id"), None)
        if not a or a["fut"].done():
            return
        opts = a["options"]
        yes = m.get("choice") in ("allow", "allow_chat") and not m.get("cancelled")
        want = "allow_once" if yes else "reject_once"
        opt = next((o for o in opts if isinstance(o, dict) and o.get("kind") == want), None)
        # Only a once-only option is ever picked: never "always" or "for this session".
        if want == "allow_once" and opt:
            if m.get("choice") == "allow_chat" and a.get("key"):
                self.chat_ok.add(a["key"])
            a["fut"].set_result({"outcome": "selected", "optionId": opt.get("optionId")})
            if not self.asks:
                out(type="state", state="working", detail="")
            return
        self.denied.add(a["tid"])
        self.step(a["tid"], self.known.get(a["tid"], {}).get("texts", ("Action", ""))[0], "denied")
        if opt and not m.get("cancelled"):
            a["fut"].set_result({"outcome": "selected", "optionId": opt.get("optionId")})
        else:
            a["fut"].set_result({"outcome": "cancelled"})
        if not self.asks:
            out(type="state", state="working", detail="")

    # --- messages from the service ---
    async def watch(self):
        await self.acp.closed.wait()
        if not self.closing:
            self.lost()

    async def send(self, m):
        mid = m["id"]
        if self.turn:
            out(type="failed", id=mid, reason=f"{self.label} is busy", retry=True)
            return
        why = await self.gate()
        if why:
            out(type="failed", id=mid, reason=why, retry=False)
            return
        self.turns += 1
        self.turn = mid
        self.reads = 0
        out(type="accepted", id=mid)
        out(type="state", state="working", detail="")
        try:
            await self.acp.call("session/prompt", {"sessionId": self.sid,
                                                   "prompt": [{"type": "text", "text": prompt_text(m)}]},
                                timeout=3600)
        except AcpError as e:
            self.turn_failed(e)
        self.flush()
        self.turn = None
        out(type="state", state="ready", detail="")

    def stop(self):
        if self.acp and self.turn:
            self.acp.notify("session/cancel", {"sessionId": self.sid})

    def kill_group(self, sig):
        try:
            os.killpg(self.pgid, sig)
            return True
        except (ProcessLookupError, PermissionError, AttributeError, TypeError):
            return False

    async def close(self):
        self.closing = True
        for a in self.asks.values():
            if not a["fut"].done():
                a["fut"].set_result({"outcome": "cancelled"})
        p, self.proc = self.proc, None
        if not p:
            return
        self.pgid = p.pid
        try:
            p.stdin.close()
            await asyncio.wait_for(p.wait(), 3)
        except (asyncio.TimeoutError, OSError):
            pass
        # Whatever the program left behind in its group goes too, however it ended.
        if self.kill_group(signal.SIGTERM):
            await asyncio.sleep(0.3)
            self.kill_group(signal.SIGKILL)
        if p.returncode is None:
            try:
                await asyncio.wait_for(p.wait(), 2)
            except asyncio.TimeoutError:
                pass


async def serve(d):
    """The driver's main loop: lines from the service until `shutdown` or end of input."""
    loop = asyncio.get_running_loop()
    rd = asyncio.StreamReader(limit=4 << 20)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(rd), sys.stdin)
    tasks = set()
    while True:
        try:
            line = await rd.readline()
        except (ValueError, asyncio.LimitOverrunError):
            continue
        if not line:
            break
        try:
            m = json.loads(line)
        except ValueError:
            continue
        k = m.get("type")
        if k == "shutdown":
            break
        if k == "answer":
            d.answer(m)
        elif k == "stop":
            d.stop()
        elif k in ("hello", "send"):
            t = asyncio.create_task(d.hello(m) if k == "hello" else d.send(m))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    await d.close()
