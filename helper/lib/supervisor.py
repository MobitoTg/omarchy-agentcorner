"""One driver process. Lines in, lines out, nothing else."""
import asyncio
import json
import os
import signal

import outpipe
from log import log
from paths import MAX_LINE


def _in_session(sid):
    """Process ids still in a session. The driver leads one, and whatever it starts stays in it unless
    that program makes a session of its own."""
    found = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return found
    for n in names:
        if not n.isdigit() or int(n) == os.getpid():
            continue
        try:
            with open(f"/proc/{n}/stat") as f:
                rest = f.read().rsplit(")", 1)[1].split()
        except (OSError, IndexError):
            continue
        if len(rest) > 3 and rest[3] == str(sid):
            found.append(int(n))
    return found


async def sweep(sid):
    """End everything left in the driver's session, politely and then for good."""
    for sig, wait in ((signal.SIGTERM, 0.3), (signal.SIGKILL, 0)):
        left = _in_session(sid)
        if not left:
            return
        for pid in left:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        if wait:
            await asyncio.sleep(wait)


class Driver:
    def __init__(self, argv, cwd, on_msg, on_exit):
        self.argv, self.cwd, self.on_msg, self.on_exit = argv, cwd, on_msg, on_exit
        self.proc = None
        self.task = None

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(
            *self.argv, cwd=self.cwd, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=MAX_LINE, start_new_session=True)
        self.task = asyncio.create_task(self._read())

    @property
    def alive(self):
        return self.proc is not None and self.proc.returncode is None

    async def _read(self):
        while True:
            try:
                line = await self.proc.stdout.readline()
            except ValueError:          # line over the limit: drop it
                log("driver_line_too_long")
                continue
            if not line:
                break
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if isinstance(m, dict):
                try:
                    await self.on_msg(m)
                except Exception as ex:     # one bad message must not end the chat
                    log("driver_msg_failed", type=str(m.get("type"))[:30], err=type(ex).__name__)
        rc = await self.proc.wait()
        await sweep(self.proc.pid)
        await self.on_exit(rc)

    def send(self, obj):
        if self.alive:
            try:
                if outpipe.put(self.proc.stdin, (json.dumps(obj) + "\n").encode()):
                    return True
                log("driver_stopped_reading")       # it is stuck: end it, and the chat says it was cut off
                self.proc.kill()
            except (BrokenPipeError, ConnectionResetError):
                pass
        return False

    async def close(self):
        """Polite shutdown, then closing stdin (which drivers treat as refusal), then kill our own child."""
        if not self.alive:
            return
        self.send({"type": "shutdown"})
        try:
            self.proc.stdin.close()
            await asyncio.wait_for(self.proc.wait(), 3)
        except (asyncio.TimeoutError, OSError):
            if self.alive:
                self.proc.kill()
        # The agent the driver started can outlive a driver that was killed: end the whole session.
        await sweep(self.proc.pid)
