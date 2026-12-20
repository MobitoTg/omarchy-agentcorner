"""Start a real service in a throwaway home and talk to it over its socket."""
import json
import os
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "helper", "agentcorner")
# Tests that import the service directly also use the demo driver; a normal run never sees it.
os.environ["AGENTCORNER_DEMO"] = "1"


class Env:
    def __init__(self, path=None):
        self.home = tempfile.mkdtemp(prefix="lp-test-")
        self.work = tempfile.mkdtemp(prefix="lp-work-")
        self.env = {"PATH": path if path is not None else os.environ["PATH"], "AGENTCORNER_HOME": self.home, "AGENTCORNER_DEMO": "1",
                    "HOME": self.home, "AGENTCORNER_SHOW_HIDDEN": "1",
                    "AGENTCORNER_ASK_CHECK": "0"}   # the ask check starts the agent; tests that count starts turn it on
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen([sys.executable, BIN, "serve"], env=self.env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        sp = os.path.join(self.home, "run", "sock")
        for _ in range(100):
            try:
                socket.socket(socket.AF_UNIX).connect(sp)
                break
            except OSError:
                time.sleep(0.05)
        return self

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(10)

    def kill(self):
        self.proc.kill()
        self.proc.wait(10)

    def cleanup(self):
        self.stop()
        shutil.rmtree(self.home, ignore_errors=True)
        shutil.rmtree(self.work, ignore_errors=True)

    def client(self):
        return Client(os.path.join(self.home, "run", "sock"))

    def run(self, *args, **kw):
        return subprocess.run([sys.executable, BIN, *args], env=self.env, capture_output=True, text=True,
                              timeout=30, **kw)


class Client:
    def __init__(self, sp):
        self.s = socket.socket(socket.AF_UNIX)
        self.s.connect(sp)
        self.buf = b""
        self.log = []

    def send(self, **m):
        self.s.sendall((json.dumps(m) + "\n").encode())

    def raw(self, b):
        self.s.sendall(b)

    def get(self, pred=None, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            while b"\n" in self.buf:
                l, self.buf = self.buf.split(b"\n", 1)
                m = json.loads(l)
                self.log.append(m)
                if pred is None or pred(m):
                    return m
            r, _, _ = select.select([self.s], [], [], 0.2)
            if r:
                d = self.s.recv(65536)
                if not d:
                    return None
                self.buf += d
        return None

    def until(self, typ, **kv):
        return self.get(lambda m: m.get("type") == typ and all(m.get(k) == v for k, v in kv.items()))

    def close(self):
        self.s.close()
