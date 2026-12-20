"""Files for a device that is offline. Taildrop does not hold a file for an offline device, so this
service keeps a private copy and sends it when the device is back. It looks at Tailscale only while
something is held, never otherwise."""
import asyncio
import json
import os
import time
import uuid

import files
import openfile
import tailscale
from log import log
from paths import private_dir
from sanitize import clean
from texts import t as words

CAP = 5 << 30                   # held in total, including items marked Not sent. AGENTCORNER_HELD_CAP is for tests.
KEEP = 14 * 86400               # after this a waiting item becomes "Not sent"
POLL = 30                       # seconds between looks while something is held


def env_num(name, default):
    try:
        return max(0.05, float(os.environ.get(name, default)))
    except ValueError:
        return default


CAP = int(env_num("AGENTCORNER_HELD_CAP", CAP))


class Held:
    def __init__(self, svc):
        self.svc = svc
        self.dir = private_dir(svc.state_d / "outbox")
        self.index = self.dir / "index.json"
        raw = files.read_json(self.index, [])
        self.items = [i for i in raw if isinstance(i, dict) and isinstance(i.get("id"), str) and i["id"].isalnum()
                      and isinstance(i.get("dev"), str)][:200] if isinstance(raw, list) else []
        for i in self.items:
            if i.get("state") == "sending":     # the service stopped mid-send: try again from the copy
                i["state"] = "held"
        self.task = None
        self._sweep()

    def _sweep(self):
        known = {i["id"] + ".dat" for i in self.items}
        for n in os.listdir(self.dir):
            if n != "index.json" and n not in known:
                try:
                    os.unlink(self.dir / n)
                except OSError:
                    pass

    def _save(self):
        self.svc.disk.write(self.index, json.dumps(self.items))
        self.svc.broadcast(self.view())

    def view(self):
        return {"type": "held", "total": self.total(), "cap": CAP,
                "items": [{"id": i["id"], "device": i["device"], "name": i["name"], "size": i["size"],
                           "at": i["at"], "state": i["state"], "reason": i.get("reason", "")} for i in self.items]}

    def total(self):
        return sum(i["size"] for i in self.items)

    def waiting(self):
        """Something is being waited for: the service must stay up."""
        return any(i["state"] in ("held", "sending") for i in self.items)

    def _copy(self, fd, dest):
        n = 0
        with open(dest, "xb") as out:
            os.chmod(dest, 0o600)
            while True:
                b = os.read(fd, 1 << 20)
                if not b:
                    break
                n += len(b)
                if n > openfile.MAX_BYTES:       # grew after it was checked
                    raise ValueError
                out.write(b)
            out.flush()
            os.fsync(out.fileno())
        return n

    async def add(self, fd, dev, device, name):
        """Keep a copy of the checked open file `fd` for a device that is offline. Closes fd."""
        try:
            if len(self.items) >= 200 or self.total() + os.fstat(fd).st_size > CAP:
                return self.svc.err("held_full", words("held.full"))
            iid = uuid.uuid4().hex[:16]
            dest = self.dir / f"{iid}.dat"
            try:
                size = await asyncio.to_thread(self._copy, fd, str(dest))
            except (OSError, ValueError):
                dest.unlink(missing_ok=True)
                return self.svc.err("bad_send", "That file can't be held")
            if self.total() + size > CAP:        # several adds at once
                dest.unlink(missing_ok=True)
                return self.svc.err("held_full", words("held.full"))
        finally:
            os.close(fd)
        self.items.append({"id": iid, "dev": dev, "device": clean(device, 60), "name": name, "size": size,
                           "at": time.time(), "state": "held"})
        self._save()
        self.start(first_wait=True)
        return None

    def get(self, iid):
        return next((i for i in self.items if i["id"] == iid), None)

    def cancel(self, iid):
        i = self.get(iid)
        if not i:
            return None
        if i["state"] == "sending":
            return self.svc.err("too_late", words("held.tooLate"))
        self.items.remove(i)
        (self.dir / f"{i['id']}.dat").unlink(missing_ok=True)
        self._save()
        return None

    def start(self, first_wait=False):
        if self.task is None or self.task.done():
            if any(i["state"] == "held" for i in self.items):
                self.task = asyncio.create_task(self._loop(first_wait))

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass

    def expire(self):
        old = env_num("AGENTCORNER_HELD_EXPIRE", KEEP)
        changed = False
        for i in self.items:
            if i["state"] == "held" and time.time() - i["at"] > old:
                i["state"], i["reason"] = "not_sent", words("held.notSent")
                changed = True
        if changed:
            self._save()

    async def _loop(self, first_wait):
        gap = env_num("AGENTCORNER_HELD_POLL", POLL)
        try:
            while True:
                if first_wait:
                    await asyncio.sleep(gap)
                first_wait = True
                self.expire()
                held = [i for i in self.items if i["state"] == "held"]
                if not held:
                    return
                info = await asyncio.to_thread(tailscale.devices)
                for i in held:
                    d = next((x for x in info["devices"] if x["id"] == i["dev"]), None)
                    if d and d["can_send"]:
                        self.release(i)
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            log("held_loop_error", err=type(ex).__name__)

    def release(self, i):
        """The device is back: send the copy. The send itself is the usual one, from the copy's open file."""
        sv = self.svc
        if len(sv.sends) >= sv.max_sends:
            return
        try:
            fd = os.open(self.dir / f"{i['id']}.dat", os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            i["state"], i["reason"] = "not_sent", words("held.gone")      # say so; never vanish silently
            self._save()
            return
        i["state"], i["reason"] = "sending", ""
        self._save()
        sv.start_drop(i["device"], i["name"], fd, i["dev"], held=i["id"])

    def finished(self, iid, state, reason):
        i = self.get(iid)
        if not i:
            return
        if state == "sent":
            self.items.remove(i)
            (self.dir / f"{iid}.dat").unlink(missing_ok=True)
        else:
            i["state"], i["reason"] = "held", reason     # try again at the next look
        self._save()
        self.start(first_wait=True)
