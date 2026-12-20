"""Files between two computers, over the same ssh link the chat uses (one short ssh session per file).

Lines are JSON; the bytes travel as base64 chunks, so the existing line framing is all there is.
Neither end trusts the other's name, size or checksum: each counts the bytes as they arrive, stops at
its own limit, and checks the checksum itself. A file only appears under its final name after every
check passed, by a rename that cannot overwrite anything."""
import asyncio
import base64
import errno
import binascii
import hashlib
import json
import os
import re
import stat
import time
import uuid

import files
import openfile
from paths import MAX_LINE
from texts import t as words

CHUNK = 192 * 1024
MAX_CHUNK = 512 * 1024          # the most one chunk line may carry
MAX_ACTIVE = 4                  # uploads being received at once
MAX_UNUSED = 40                 # uploads waiting for a message that never came
MAX_TABLE = 200
LINE_WAIT = 45                  # a silent link is a dead link
COPY_TOTAL = 3600               # one copy, start to end: 100 MB fits even on a very slow link
UPLOAD_IDLE = 60                # an upload that sends nothing for this long is dropped, freeing its slot
UPLOAD_KEEP = 24 * 3600         # an upload no message ever used is removed after this long
UID = re.compile(r"[A-Za-z0-9._-]{1,80}")
SHA = re.compile(r"[0-9a-f]{64}")


def err(code, text):
    return {"type": "error", "code": code, "text": text}


def env_num(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


# Read once, at import, before any thread exists: reading it later means changing it for a moment.
UMASK = os.umask(0)
os.umask(UMASK)


def write_all(fd, b):
    """os.write may write less than asked (a full disk): keep going, and raise if it cannot."""
    v = memoryview(b)
    while v:
        n = os.write(fd, v)
        if n <= 0:
            raise OSError(errno.ENOSPC, "short write")
        v = v[n:]


def chunk_line(b):
    return (json.dumps({"type": "chunk", "d": base64.b64encode(b).decode()}) + "\n").encode()


def sha_of(fd):
    """Checksum and length of an open file, read from the start. ValueError if it grows past the limit."""
    h, n = hashlib.sha256(), 0
    for b in openfile.blocks(fd):
        h.update(b)
        n += len(b)
    return h.hexdigest(), n


# ---- this side receives: the computer the agent runs on ----------------------------------
class Up:
    def __init__(self, uid, name, size, sha, part, fd):
        self.seen = self.start = time.monotonic()
        self.uid, self.name, self.size, self.sha, self.part, self.fd = uid, name, size, sha, part, fd
        self.got, self.h = 0, hashlib.sha256()


class Inbox:
    """Uploads from another computer into the work folder's inbox. The other side never names a path:
    it names a file only by an id it chose, and the name is made safe here."""

    def __init__(self, svc):
        self.svc = svc
        self.path = svc.state_d / "uploads.json"
        t = files.read_json(self.path, {})
        self.table = {k: v for k, v in t.items() if isinstance(v, dict)} if isinstance(t, dict) else {}
        self.active = {}            # connection -> Up
        self.reaping = False
        self.sweep()

    def folder(self):
        c = self.svc.cfg
        return c["folder"] if c and not self.svc.remote else None

    def sweep(self):
        f = self.folder()
        if f and os.path.isdir(os.path.join(f, openfile.INBOX)):
            openfile.sweep_parts(os.path.join(f, openfile.INBOX))
        self.expire()

    def expire(self):
        """Remove uploads that no message used within a day (the sender gave up or the message was
        refused). Only the very file we placed goes, and only from inside the inbox: if the name now
        holds something else, it is left alone. The sender re-sends on upload_missing."""
        keep, now, changed = env_num("AGENTCORNER_UPLOAD_KEEP", UPLOAD_KEEP), time.time(), False
        f = self.folder()
        box = os.path.join(os.path.realpath(f), openfile.INBOX) if f else None
        for uid, e in list(self.table.items()):
            if e.get("used") or now - e.get("t", now) < keep:
                continue
            try:
                st = os.lstat(e.get("dest", ""))
                if box and openfile.inside(e["dest"], box) and stat.S_ISREG(st.st_mode) \
                        and (st.st_ino, st.st_size) == (e.get("ino"), e.get("size")):
                    os.unlink(e["dest"])
            except OSError:
                pass
            del self.table[uid]
            changed = True
        if changed:
            self._save()

    def reap(self):
        """Drop uploads that have gone quiet or trickle on for ever: neither may hold a slot."""
        idle, total = env_num("AGENTCORNER_UPLOAD_IDLE", UPLOAD_IDLE), env_num("AGENTCORNER_COPY_TOTAL", COPY_TOTAL)
        for w, u in list(self.active.items()):
            if time.monotonic() - u.seen > idle or time.monotonic() - u.start > total:
                self.drop(w)
                self.svc.quiet.discard(w)
                try:
                    w.close()
                except Exception:
                    pass

    async def _reaper(self):
        while self.active:
            await asyncio.sleep(max(0.2, min(5, env_num("AGENTCORNER_UPLOAD_IDLE", UPLOAD_IDLE) / 4)))
            self.reap()
        self.reaping = False

    def _save(self):
        while len(self.table) > MAX_TABLE:
            self.table.pop(next(iter(self.table)))
        self.svc.disk.write(self.path, json.dumps(self.table))

    async def begin(self, w, m):
        folder = self.folder()
        if not folder:
            return err("no_agent", "No agent attached")
        uid, name, size, sha = m.get("uid"), m.get("name"), m.get("size"), m.get("sha256")
        if not (isinstance(uid, str) and UID.fullmatch(uid) and isinstance(name, str)
                and type(size) is int and 0 <= size and isinstance(sha, str) and SHA.fullmatch(sha)):
            return err("bad_upload", "Not a valid upload")
        if size > openfile.MAX_BYTES:
            return err("too_big", "Larger than 100 MB")
        why = openfile.name_refusal(name)
        if why:
            return err("file_refused", why)
        old = self.table.get(uid)
        if old and old.get("size") == size and old.get("sha") == sha and os.path.isfile(old.get("dest", "")):
            return {"type": "upload_ok", "uid": uid}          # a retry: it is already here
        self.reap()
        self.expire()
        if w in self.active or len(self.active) >= MAX_ACTIVE:
            return err("busy", "Too many uploads at once")
        if sum(1 for v in self.table.values() if not v.get("used")) >= MAX_UNUSED:
            return err("inbox_full", "Too many files are waiting in the inbox")
        try:
            d = await asyncio.to_thread(openfile.inbox_dir, folder)
            part = os.path.join(d, f".part-{uuid.uuid4().hex[:16]}")
            fd = await asyncio.to_thread(openfile.new_part, d, os.path.basename(part))
        except OSError:
            return err("inbox_failed", "Couldn't make room for the file")
        self.active[w] = Up(uid, name, size, sha, part, fd)
        if not self.reaping:
            self.reaping = True
            asyncio.get_running_loop().create_task(self._reaper())
        self.svc.quiet.add(w)
        return {"type": "upload_ready", "uid": uid}

    def chunk(self, w, m):
        u = self.active.get(w)
        if not u:
            return err("no_upload", "No upload is open")
        u.seen = time.monotonic()
        d = m.get("d")
        try:
            b = base64.b64decode(d, validate=True) if isinstance(d, str) and len(d) <= MAX_CHUNK * 4 // 3 + 8 else None
        except (binascii.Error, ValueError):
            b = None
        if b is None:
            return self.fail(w, err("bad_upload", "Not a valid chunk"))
        # Counted as the bytes arrive: the size the other side claimed is only a promise to hold it to.
        if u.got + len(b) > u.size or u.got + len(b) > openfile.MAX_BYTES:
            return self.fail(w, err("too_big", "More data than announced"))
        try:
            write_all(u.fd, b)
        except OSError:
            return self.fail(w, err("inbox_failed", "Couldn't write the file"))
        u.got += len(b)
        u.h.update(b)
        return None

    async def end(self, w):
        u = self.active.get(w)
        if not u:
            return err("no_upload", "No upload is open")
        if u.got != u.size or u.h.hexdigest() != u.sha:
            return self.fail(w, err("bad_checksum", "The file did not arrive intact"))
        try:
            os.fsync(u.fd)
            os.close(u.fd)
            u.fd = None
            dest = await asyncio.to_thread(openfile.place, u.part, os.path.dirname(u.part), u.name)
        except OSError:
            return self.fail(w, err("inbox_failed", "Couldn't save the file"))
        self.active.pop(w, None)
        try:
            ino = os.lstat(dest).st_ino
        except OSError:
            ino = None
        self.table[u.uid] = {"dest": dest, "size": u.size, "sha": u.sha, "t": time.time(), "ino": ino}
        self._save()
        return {"type": "upload_ok", "uid": u.uid}

    def fail(self, w, reply):
        self.drop(w)
        return reply

    def drop(self, w):
        """The connection ended or the upload failed: nothing partial is kept."""
        u = self.active.pop(w, None)
        if u:
            if u.fd is not None:
                os.close(u.fd)
            try:
                os.unlink(u.part)
            except OSError:
                pass

    def resolve(self, uids):
        """Paths of finished uploads, or None if any is missing. Only ids this side issued count."""
        folder = self.folder()
        if not folder or not isinstance(uids, list) or len(uids) > openfile.MAX_FILES:
            return None
        out = []
        for u in uids:
            e = self.table.get(u) if isinstance(u, str) else None
            if not e or not os.path.isfile(e.get("dest", "")) \
                    or not openfile.inside(e["dest"], os.path.join(os.path.realpath(folder), openfile.INBOX)):
                return None
            out.append(e["dest"])
        for u in uids:
            self.table[u]["used"] = True
        self._save()
        return out


async def serve_file(svc, w, m):
    """A to B: stream a file that is a row of a message in this conversation. The request names the
    message and the row number, never a path; the file is opened again and checked as for Open."""
    c = svc.cfg
    mid, idx = m.get("mid"), m.get("idx")
    e = svc.by_key.get(("message", mid)) if isinstance(mid, str) else None
    rows = e.get("files") if e else None
    if not c or svc.remote or type(idx) is not int or not isinstance(rows, list) or not 0 <= idx < len(rows) \
            or not isinstance(rows[idx], dict) or not isinstance(rows[idx].get("path"), str):
        return err("no_file", "That file is not available")
    fd, real, why = await asyncio.to_thread(openfile.open_checked, rows[idx]["path"], c["folder"])
    if why:
        return err("no_file", "That file is not available")
    svc.quiet.add(w)
    try:
        try:
            sha, size = await asyncio.to_thread(sha_of, fd)
        except ValueError:
            return err("file_changed", "The file changed while it was being copied")
        end = time.monotonic() + env_num("AGENTCORNER_COPY_TOTAL", COPY_TOTAL)
        w.write((json.dumps({"type": "file", "name": openfile.safe_name(real), "size": size, "sha256": sha}) + "\n").encode())
        sent = 0
        while sent < size:
            b = os.pread(fd, min(CHUNK, size - sent), sent)
            if not b or time.monotonic() > end:
                return err("file_changed", "The file changed while it was being copied")
            w.write(chunk_line(b))
            await asyncio.wait_for(w.drain(), LINE_WAIT)      # a sleeping reader must not hold this open
            sent += len(b)
        return {"type": "file_end"}
    finally:
        os.close(fd)


# ---- this side asks: the computer that joined --------------------------------------------
async def _start(argv):
    return await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, limit=MAX_LINE)


async def _line(p):
    """The next JSON object the other side sent; None when the link ended or went quiet."""
    try:
        raw = await asyncio.wait_for(p.stdout.readline(), LINE_WAIT)
    except (asyncio.TimeoutError, ValueError, ConnectionError):
        return None
    if not raw:
        return None
    try:
        m = json.loads(raw)
    except ValueError:
        return None
    return m if isinstance(m, dict) else None


async def _finish(p):
    """Returns what ssh said on stderr, and makes sure the process is gone."""
    errb = b""
    try:
        p.stdin.close()
    except OSError:
        pass
    try:
        await asyncio.wait_for(p.wait(), 3)
    except asyncio.TimeoutError:
        pass
    if p.returncode is None:
        try:
            p.kill()
        except ProcessLookupError:
            pass
        await p.wait()
    try:
        errb = await asyncio.wait_for(p.stderr.read(4096), 1)
    except (asyncio.TimeoutError, ValueError):
        pass
    return p.returncode, errb.decode("utf-8", "replace")


def _answer(m):
    """("ok"|"ready"|"refused"|"old", code)"""
    if m is None:
        return "net", ""
    t = m.get("type")
    if t == "upload_ok":
        return "ok", ""
    if t == "upload_ready":
        return "ready", ""
    if t == "error":
        c = m.get("code")
        return ("old", c) if c == "peer_refused" else ("refused", str(c)[:30])
    return "old", ""        # something that is not part of this protocol: an older plugin


async def upload(argv, uid, name, size, sha, path):
    """B to A: send one held file. Returns (result, code, rc, stderr); result is ok, refused, old or net."""
    try:
        p = await _start(argv)
    except OSError:
        return "net", "", 255, ""
    result, code = "net", ""
    fd = None
    try:
        end = time.monotonic() + env_num("AGENTCORNER_COPY_TOTAL", COPY_TOTAL)
        p.stdin.write((json.dumps({"type": "upload", "uid": uid, "name": name, "size": size, "sha256": sha}) + "\n").encode())
        await asyncio.wait_for(p.stdin.drain(), LINE_WAIT)
        result, code = _answer(await _line(p))
        if result == "ready":
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            except OSError:
                return "refused", "held_gone", 0, ""
            sent = 0
            while sent < size:
                b = os.pread(fd, min(CHUNK, size - sent), sent)
                if not b:
                    return "refused", "held_gone", 0, ""
                if time.monotonic() > end:
                    return "net", "", 0, ""
                p.stdin.write(chunk_line(b))
                await asyncio.wait_for(p.stdin.drain(), LINE_WAIT)      # a stalled link must not hold this open
                sent += len(b)
            p.stdin.write(b'{"type":"end"}\n')
            await asyncio.wait_for(p.stdin.drain(), LINE_WAIT)
            result, code = _answer(await _line(p))
            if result == "ready":
                result = "old"
    except (ConnectionError, OSError):
        result = "net"
    finally:
        if fd is not None:
            os.close(fd)
        rc, e = await _finish(p)
    return result, code, rc, e


async def download(argv, mid, idx, dest_dir):
    """A to B: fetch one file into `dest_dir`. Nothing the other side says is trusted: the name is made
    safe here, the bytes are counted against our own limit, and the checksum is checked here.
    Returns (result, code_or_name, rc, stderr); result is ok, refused, old or net."""
    try:
        p = await _start(argv)
    except OSError:
        return "net", "", 255, ""
    part, fd, result, code = None, None, "net", ""
    try:
        p.stdin.write((json.dumps({"type": "fetch", "mid": mid, "idx": idx}) + "\n").encode())
        await p.stdin.drain()
        h = await _line(p)
        if h is None:
            return "net", "", 0, ""
        if h.get("type") == "error":
            c = h.get("code")
            return ("old", "", 0, "") if c == "peer_refused" else ("refused", str(c)[:30], 0, "")
        size, sha = h.get("size"), h.get("sha256")
        if h.get("type") != "file" or type(size) is not int or not 0 <= size <= openfile.MAX_BYTES \
                or not isinstance(sha, str) or not SHA.fullmatch(sha) or not isinstance(h.get("name"), str):
            return "old", "", 0, ""
        name = openfile.safe_name(h["name"])
        if openfile.name_refusal(name):
            return "refused", "file_refused", 0, ""
        os.makedirs(dest_dir, exist_ok=True)
        dest_dir = os.path.realpath(dest_dir)        # the user's own Downloads may be a link
        sweep_old_parts(dest_dir)
        part = os.path.join(dest_dir, f".agentcorner-{uuid.uuid4().hex}.part")      # nothing from the other side in a path
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666)
        got, hh = 0, hashlib.sha256()
        end = time.monotonic() + env_num("AGENTCORNER_COPY_TOTAL", COPY_TOTAL)
        while True:
            m = await _line(p)
            if m is None or time.monotonic() > end:      # a trickle must not hold a copy slot for ever
                return "net", "", 0, ""
            if m.get("type") == "file_end":
                break
            d = m.get("d") if m.get("type") == "chunk" else None
            try:
                b = base64.b64decode(d, validate=True) if isinstance(d, str) and len(d) <= MAX_CHUNK * 4 // 3 + 8 else None
            except (binascii.Error, ValueError):
                b = None
            if b is None or got + len(b) > size:
                return "refused", "bad_checksum", 0, ""
            write_all(fd, b)
            got += len(b)
            hh.update(b)
        if got != size or hh.hexdigest() != sha:
            return "refused", "bad_checksum", 0, ""
        os.fsync(fd)
        os.close(fd)
        fd = None
        dest = await asyncio.to_thread(openfile.place, part, dest_dir, name, 0o666 & ~_umask())
        part = None
        return "ok", dest, 0, ""
    except (ConnectionError, OSError):
        return "net", "", 0, ""
    finally:
        if fd is not None:
            os.close(fd)
        if part:
            try:
                os.unlink(part)
            except OSError:
                pass
        rc, e = await _finish(p)


def _umask():
    return UMASK


def sweep_old_parts(d):
    openfile.sweep_parts(d, ".agentcorner-", older=86400)
