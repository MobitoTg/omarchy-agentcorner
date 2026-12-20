"""Opening a file the agent made. Nothing is ever run: only kinds known to be plain documents or media
are opened, and everything else is shown in the file manager instead."""
import errno
import os
import shutil
import stat
import subprocess
import time
import uuid

from paths import private_dir, state_dir
from sanitize import clean

MAX_BYTES = 100 * 1024 * 1024
COPY_WAIT = 120                 # seconds to read one file on this computer, start to end
OPENED_KEEP = 86400             # copies made for Open are removed after a day,
OPENED_MAX = 10                 # and there are never more than this many
MAX_FILES = 8
INBOX = ".agentcorner-inbox"

# The only kinds that are opened: plain text, pictures, sound, video, PDF and office files without macros.
# Anything else, known or not, is shown in the file manager.
SAFE_EXT = {"txt", "md", "log", "csv", "tsv", "json", "jsonl", "yaml", "yml", "toml", "ini", "conf", "diff", "patch",
            "png", "jpg", "jpeg", "gif", "webp", "bmp", "avif", "heic", "tif", "tiff",
            "mp3", "wav", "ogg", "opus", "flac", "m4a", "mp4", "mkv", "webm", "mov",
            "pdf", "docx", "xlsx", "pptx", "odt", "ods", "odp"}
# Names that look like secrets: never attached.
SECRET_EXT = {"pem", "key", "p12", "pfx", "kdbx", "gpg", "asc", "crt", "cer", "keystore", "jks"}


def inside(path, folder):
    try:
        p, f = os.path.realpath(path), os.path.realpath(folder)
    except (OSError, ValueError):
        return None
    return p if p != f and p.startswith(f.rstrip("/") + "/") else None


def _unsafe(fd, st, name):
    name = name.lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext not in SAFE_EXT or st.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
        return True
    try:
        head = os.pread(fd, 4, 0)
    except OSError:
        return True
    return head[:2] == b"#!" or head == b"\x7fELF"


def blocks(fd, limit=None, wait=COPY_WAIT):
    """An open file's bytes from the start, block by block. The size was checked earlier, but a file can grow
    while it is read: past `limit` bytes or `wait` seconds this raises ValueError. Every copy and checksum of
    a file someone else may be writing goes through here."""
    limit = MAX_BYTES if limit is None else limit
    n, end = 0, time.monotonic() + wait
    while b := os.pread(fd, 1 << 20, n):
        n += len(b)
        if n > limit:
            raise ValueError("larger than 100 MB")
        if time.monotonic() > end:
            raise ValueError("took too long to read")
        yield b


def _judge(path, folder):
    """(what to do, its path, the judged file still open), or None. Place, kind and content are all read from
    one open file, so a name swapped half way can't mix one file's answer with another's. The caller closes it."""
    p = inside(path, folder)
    if not p:
        return None
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        real = os.readlink(f"/proc/self/fd/{fd}")
        if stat.S_ISREG(st.st_mode) and real == p:       # else a folder on the way was swapped for a link
            show = st.st_size > MAX_BYTES or _unsafe(fd, st, os.path.basename(p))
            return ("show", os.path.dirname(p), fd) if show else ("open", p, fd)
    except OSError:
        pass
    os.close(fd)
    return None


def plan(path, folder):
    """("open", file) or ("show", folder-of-file), or None when the file is not a real file in the folder."""
    j = _judge(path, folder)
    if not j:
        return None
    os.close(j[2])
    return j[:2]


def launch(path, folder):
    """Open what was judged. The opener takes a name, and the agent can change what a name in its folder holds
    at any moment, so it never gets that name: it gets a read-only copy, outside the folder, made from the
    very file that was judged. A folder is handed over with a closing "/", which can only ever be a folder."""
    j = _judge(path, folder)
    if not j:
        return None
    how, target, fd = j
    try:
        if how == "open":
            try:
                target = _opened_copy(fd, os.path.basename(target))
            except (OSError, ValueError):       # no room, or it grew: show where it is instead
                how, target = "show", os.path.dirname(target)
    finally:
        os.close(fd)
    if how == "show":
        target = target.rstrip("/") + "/"
    opener = os.environ.get("AGENTCORNER_OPENER") or "xdg-open"
    subprocess.Popen([opener, target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return how


def _opened_copy(fd, name):
    """A private read-only copy of the open file, under its own name. Judged once more on the finished copy:
    the content may have changed since the first look, and the copy is what will be opened."""
    top = private_dir(state_dir() / "opened")
    sweep_opened(top, OPENED_MAX - 1)
    d = private_dir(top / uuid.uuid4().hex)
    try:
        dest = d / name
        with open(dest, "x+b") as out:
            for b in blocks(fd):
                out.write(b)
            out.flush()
            os.fchmod(out.fileno(), 0o400)
            if _unsafe(out.fileno(), os.fstat(out.fileno()), name):
                raise ValueError("changed into something that is not opened")
        return str(dest)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise


def sweep_opened(top, keep=OPENED_MAX):
    """Remove copies made for Open that are over a day old, and the oldest past `keep`."""
    try:
        rows = sorted(((e.stat(follow_symlinks=False).st_mtime, e.path) for e in os.scandir(top)), reverse=True)
    except OSError:
        return
    for i, (t, p) in enumerate(rows):
        if i >= keep or time.time() - t > OPENED_KEEP:
            shutil.rmtree(p, ignore_errors=True)


def safe_name(name):
    base = os.path.basename(str(name).replace("\\", "/"))
    base = "".join(c if c.isalnum() or c in "._- " else "_" for c in clean(base, 120)).strip(" .")
    return base[:100] or "file"


def _name_reason(name):
    name = name.lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if (name == ".env" or name.startswith(".env.") or ext in SECRET_EXT
            or name in ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".netrc", ".npmrc", ".pgpass")):
        return "looks like a key or secret"
    return None


def open_checked(path, folder=None):
    """Open a file once and judge that very file: (fd, real path, None) or (None, None, reason).
    Everything is checked on the open descriptor, so what is checked is what is read or sent, even if
    the path is swapped a moment later. The name check is on the file's real name. It judges the name only:
    a secret copied to an innocent name is not detected. The caller closes the descriptor."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as e:
        return None, None, "links are not attached" if e.errno == errno.ELOOP else "not found"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("only single files are attached")
        if st.st_size > MAX_BYTES:
            raise ValueError("larger than 100 MB")
        real = os.readlink(f"/proc/self/fd/{fd}")
        if real.endswith(" (deleted)"):
            real = real[:-len(" (deleted)")]
        if folder is not None and not inside(real, folder):
            raise ValueError("That file is not in the work folder")
        why = _name_reason(os.path.basename(real)) or _name_reason(os.path.basename(path))
        if why:
            raise ValueError(why)
        os.set_blocking(fd, True)
        return fd, real, None
    except (ValueError, OSError) as e:
        os.close(fd)
        return None, None, str(e) if isinstance(e, ValueError) else "not found"


def refuse_reason(path):
    """Why a file may not be attached, or None."""
    fd, _, why = open_checked(path)
    if fd is not None:
        os.close(fd)
    return why


def inbox_dir(folder):
    """The folder's inbox, made if needed. Refused when it is a link or not ours."""
    d = os.path.join(os.path.realpath(folder), INBOX)
    try:
        st = os.lstat(d)
    except FileNotFoundError:
        os.mkdir(d, 0o700)
        st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
        raise PermissionError("the inbox folder is a link or not yours")
    return d


def open_dir(d):
    """Hold a folder open by its real identity: a link, or a folder that isn't ours, is refused. What is then
    made through this descriptor lands in that very folder, even if the name is swapped a moment later."""
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    if os.fstat(fd).st_uid != os.geteuid():
        os.close(fd)
        raise PermissionError("the folder is not yours")
    return fd


def new_part(d, name):
    """An exclusive new file in folder `d`, never through a link. Returns its descriptor."""
    dfd = open_dir(d)
    try:
        return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dfd)
    finally:
        os.close(dfd)


def place(part, d, name, mode=0o600):
    """Move a finished file, already in folder `d`, to its name there: a plain name that is not taken, and never overwrite.
    A hard link is the atomic step: it fails if the name exists. Some folders cannot hard-link (exFAT,
    NTFS, some network shares); there the name is first claimed with an exclusive create, then the
    finished file is renamed over our own empty claim, so no half-written file is ever visible under
    the final name. Returns the new path."""
    name = safe_name(name)
    here, dest, n, linked = os.path.basename(part), name, 1, True
    dfd = open_dir(d)
    try:
        at = {"src_dir_fd": dfd, "dst_dir_fd": dfd}
        os.chmod(here, mode, dir_fd=dfd)
        while True:
            try:
                if linked:
                    os.link(here, dest, **at)
                else:
                    os.close(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd))
                    try:
                        os.replace(here, dest, **at)
                    except OSError:
                        os.unlink(dest, dir_fd=dfd)
                        raise
                break
            except FileExistsError:
                n += 1
                stem, dot, ext = name.rpartition(".")
                dest = f"{stem} {n}.{ext}" if dot and stem else f"{name} {n}"
            except OSError:
                if not linked:
                    raise
                linked = False          # this folder has no hard links: try the other way on the same name
        if linked:
            os.unlink(here, dir_fd=dfd)
    finally:
        os.close(dfd)
    return os.path.join(d, dest)


def name_refusal(name):
    """Why a name from another computer is not accepted, or None."""
    return _name_reason(str(name)) or _name_reason(safe_name(name))


def sweep_parts(d, prefix=".part-", older=0):
    """Remove unfinished files left by a cut transfer."""
    try:
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        p = os.path.join(d, n)
        try:
            if n.startswith(prefix) and os.path.isfile(p) and not os.path.islink(p) \
                    and (not older or time.time() - os.lstat(p).st_mtime > older):
                os.unlink(p)
        except OSError:
            pass


def to_inbox(path, folder):
    """Copy a chosen file into the folder's inbox under a plain name; returns (copied path or None, reason)."""
    fd, real, r = open_checked(path)
    if r:
        return None, r
    with os.fdopen(fd, "rb"):
        try:
            d = inbox_dir(folder)
        except PermissionError as e:
            return None, str(e)
        part = os.path.join(d, f".part-{os.getpid()}-{time.monotonic_ns()}")
        try:
            with os.fdopen(new_part(d, os.path.basename(part)), "wb") as out:
                for b in blocks(fd):
                    out.write(b)
            return place(part, d, real), None
        except (OSError, ValueError):
            sweep_parts(d, f".part-{os.getpid()}-")
            return None, "could not be copied"
