"""Run a short command and read what it prints, with a limit on both the time and the amount."""
import os
import selectors
import signal
import subprocess
import time

CAP = 8 << 20


class TooMuch(OSError):
    """The command printed more than we are willing to hold."""


def run(argv, timeout, cap=CAP, env=None, cwd=None):
    """(return code, standard output as text). Its error output is dropped. Over the limit or out of time it is
    ended with everything it started, and OSError or subprocess.TimeoutExpired is raised."""
    end = time.monotonic() + timeout
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         env=env, cwd=cwd, start_new_session=True)
    got, size, done = [], 0, False
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ)
            while True:
                left = end - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                if not sel.select(left):
                    continue
                b = os.read(p.stdout.fileno(), 65536)
                if not b:
                    break
                size += len(b)
                if size > cap:
                    raise TooMuch(f"{os.path.basename(str(argv[0]))} printed too much")
                got.append(b)
        rc = p.wait(max(0.01, end - time.monotonic()))
        done = True
        return rc, b"".join(got).decode("utf-8", "replace")
    finally:
        if not done:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
        p.stdout.close()
