"""A small Agent Client Protocol client: JSON-RPC over the agent's stdin and stdout, one object per line.

It advertises no file or terminal abilities, so the agent has to do its own work (and ask first)."""
import asyncio
import json

import outpipe


class AcpError(Exception):
    def __init__(self, message="", code=None):
        super().__init__(message)
        self.code = code        # the agent's own error code, so -32000 (sign in) can be told apart


class AcpTimeout(AcpError):
    pass


class Acp:
    def __init__(self, proc, on_request, on_notify):
        self.proc = proc
        self.on_request = on_request        # async (method, params) -> result; raise AcpError to refuse
        self.on_notify = on_notify          # (method, params)
        self.n = 0
        self.wait = {}
        self.closed = asyncio.Event()
        self.task = asyncio.create_task(self._read())

    def _write(self, o):
        o["jsonrpc"] = "2.0"
        try:
            if not outpipe.put(self.proc.stdin, (json.dumps(o) + "\n").encode()):
                self.proc.kill()        # it asks and asks but never reads the answers
        except (OSError, AttributeError):
            pass

    def notify(self, method, params=None):
        self._write({"method": method, "params": params or {}})

    async def call(self, method, params=None, timeout=30):
        self.n += 1
        rid = self.n
        fut = asyncio.get_running_loop().create_future()
        self.wait[rid] = fut
        self._write({"id": rid, "method": method, "params": params or {}})
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise AcpTimeout(f"{method} timed out")
        finally:
            self.wait.pop(rid, None)

    async def _read(self):
        while True:
            try:
                line = await self.proc.stdout.readline()
            except (ValueError, asyncio.LimitOverrunError):
                continue
            except OSError:
                break
            if not line:
                break
            try:
                m = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(m, dict):
                continue
            try:
                self._take(m)
            except Exception:
                continue            # not shaped as the protocol says: leave it out and read on
        self.closed.set()
        for f in self.wait.values():
            if not f.done():
                f.set_exception(AcpError("the agent program stopped"))

    def _take(self, m):
        if "method" in m and "id" in m:
            asyncio.create_task(self._serve(m))
        elif "method" in m:
            self.on_notify(m["method"], m.get("params") or {})
        elif m.get("id") in self.wait:
            f = self.wait[m["id"]]
            if f.done():
                return
            if "error" in m:
                e = m["error"] if isinstance(m["error"], dict) else {"message": m["error"]}
                f.set_exception(AcpError(str(e.get("message", e))[:200], e.get("code")))
            else:
                f.set_result(m.get("result") or {})

    async def _serve(self, m):
        try:
            self._write({"id": m["id"], "result": await self.on_request(m["method"], m.get("params") or {})})
        except AcpError as e:
            self._write({"id": m["id"], "error": {"code": -32601, "message": str(e)[:200]}})
        except Exception:
            self._write({"id": m["id"], "error": {"code": -32603, "message": "internal error"}})
