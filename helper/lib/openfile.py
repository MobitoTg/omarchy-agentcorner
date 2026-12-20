"""Opening a file the agent made. Nothing is ever run: only kinds known to be plain documents or media
are opened, and everything else is shown in the file manager instead."""
import errno
import os
import shutil
import stat
import subprocess
import time

from sanitize import clean

MAX_BYTES = 100 * 1024 * 1024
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


def _judge(path, folder):
    """(what to do, its path, (device, inode) of the judged file), or None. Place, kind and content are all
    read from one open file, so a name swapped half way can't mix one file's answer with another's."""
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
        if not stat.S_ISREG(st.st_mode) or real != p:       # a folder on the way was swapped for a link
            return None
        ident = (st.st_dev, st.st_ino)
        return ("show", os.path.dirname(p), ident) if _unsafe(fd, st, os.path.basename(p)) else ("open", p, ident)
    except OSError:
        return None
    finally:
        os.close(fd)


def plan(path, folder):
    """("open", file) or ("show", folder-of-file), or None when the file is not a real file in the folder."""
    j = _judge(path, folder)
    return j[:2] if j else None


def launch(path, folder):
    """Open what was judged. The name is judged again right before it is handed over, and must still be the
    same file. The opener takes a name, not an open file, so a program that already runs as you could still
    swap it in the moment after; a private copy would close that, but then edits you save would be lost."""
    pl = _judge(path, folder)
    if not pl or _judge(path, folder) != pl:
        return None
    opener = os.environ.get("AGENTCORNER_OPENER") or "xdg-open"
    subprocess.Popen([opener, pl[1]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return pl[0]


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
    with os.fdopen(fd, "rb") as src:
        try:
            d = inbox_dir(folder)
        except PermissionError as e:
            return None, str(e)
        part = os.path.join(d, f".part-{os.getpid()}-{time.monotonic_ns()}")
        try:
            with os.fdopen(new_part(d, os.path.basename(part)), "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            return place(part, d, real), None
        except OSError:
            sweep_parts(d, f".part-{os.getpid()}-")
            return None, "could not be copied"
