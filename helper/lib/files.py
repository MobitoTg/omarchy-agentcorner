"""Small helpers for files only this user can read."""
import json
import os
import stat

LATE_LINES = 5000               # what is kept in memory for one log while the disk is full
LATE_BYTES = 16 << 20
JSON_MAX = 8 << 20              # a settings or state file larger than this is not ours
LOG_MAX = 64 << 20              # of a log, at most this much of its end is read back


def open_plain(path, follow=True):
    """Open a file to read it, or raise OSError when it is anything but a file. An agent can put a named pipe
    where a file is expected, and opening one the usual way would wait for ever."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC | (0 if follow else os.O_NOFOLLOW))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read_capped(path, cap=JSON_MAX):
    """The whole of a file, or OSError when it is larger than `cap` or not a file."""
    with open_plain(path) as f:
        b = f.read(cap + 1)
    if len(b) > cap:
        raise OSError("too large")
    return b


def tail_lines(path, cap=LOG_MAX):
    """The lines at the end of a log, never more than `cap` bytes of them."""
    try:
        with open_plain(path) as f:
            start = max(0, os.fstat(f.fileno()).st_size - cap)
            f.seek(start)
            b = f.read(cap)
    except OSError:
        return []
    lines = b.decode("utf-8", "replace").splitlines()
    return lines[1:] if start else lines        # the first one is most likely cut


def _write_all(fd, b):
    while b:
        b = b[os.write(fd, b):]


def write_private(path, data):
    """Replace the file whole, or leave the old one as it was and raise OSError."""
    tmp = f"{path}.tmp{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        try:
            _write_all(fd, data.encode())
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path, default=None):
    try:
        return json.loads(read_capped(path))
    except (OSError, ValueError, RecursionError):
        return default


def append_private(path, line):
    """Add one line, or leave the file as it was and raise OSError. A full disk can take half a line,
    and the next one would then be joined to it and both lost."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        size = os.fstat(fd).st_size
        torn = size and os.pread(fd, 1, size - 1) != b"\n"       # cut off earlier, e.g. by a power loss
        try:
            _write_all(fd, (("\n" if torn else "") + line + "\n").encode())
        except OSError:
            os.ftruncate(fd, size)
            raise
    finally:
        os.close(fd)


class Disk:
    """Saves that never stop a chat. What can't be written (the disk is full) waits in memory, in order,
    and is written as soon as there is room. `changed` is called when that starts and when it is over."""

    def __init__(self, changed):
        self.changed = changed
        self.late = {}                  # path -> the whole text of a small file
        self.logs = {}                  # path -> lines still to add
        self.was = False

    @property
    def full(self):
        return bool(self.late or self.logs)

    def _tell(self):
        if self.full != self.was:
            self.was = self.full
            self.changed()

    def write(self, path, data):
        self.late[str(path)] = data
        return self._one(str(path))

    def append(self, path, line):
        q = self.logs.setdefault(str(path), [])
        q.append(line)
        if len(q) > 1 and (len(q) > LATE_LINES or sum(map(len, q)) > LATE_BYTES):
            del q[:len(q) // 10 + 1]
        return self._one(str(path))

    def replace(self, path, lines, fresh=False):
        """Write a log anew. If that fails the old one stays, or with `fresh` (the old one no longer
        counts) it goes and the new lines wait."""
        path = str(path)
        try:
            write_private(path, "".join(x + "\n" for x in lines))
            self.logs.pop(path, None)
            ok = True
        except OSError:
            ok = False
            if fresh:
                self.forget(path)
                try:
                    os.unlink(path)
                except OSError:
                    pass
                self.logs[path] = list(lines)
        self._tell()
        return ok

    def _try(self, path):
        try:
            if path in self.late:
                write_private(path, self.late[path])
                del self.late[path]
            q = self.logs.get(path)
            while q:
                append_private(path, q[0])
                q.pop(0)
            self.logs.pop(path, None)
            return True
        except OSError:
            return False

    def _one(self, path):
        ok = self._try(path)
        if ok and self.full:
            self.retry()                # there is room again: the others too
        self._tell()
        return ok

    def retry(self):
        for p in [*self.late, *self.logs]:
            self._try(p)
        self._tell()

    def forget(self, path):
        """The file, or everything in the folder, is about to be removed."""
        path = str(path)
        for d in (self.late, self.logs):
            for p in [p for p in d if p == path or p.startswith(path + os.sep)]:
                del d[p]
        self._tell()
