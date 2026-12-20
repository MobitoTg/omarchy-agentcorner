"""A real, unprivileged sshd on 127.0.0.1 with throwaway keys, for tests that link two services."""
import os
import shutil
import socket
import subprocess
import tempfile
import time

from harness import BIN, ROOT

SSHD = shutil.which("sshd") or "/usr/bin/sshd"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Sshd:
    """mode "plain": any command runs, with a agentcorner wrapper on its PATH. mode "forced": restrict + forced command."""

    def __init__(self, a_env, mode="forced", known=True):
        self.d = tempfile.mkdtemp(prefix="lp-ssh-")
        self.port = free_port()
        self.proc = None
        d = self.d
        for k in ("hostkey", "userkey"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{d}/{k}"], check=True)
        pub = open(f"{d}/userkey.pub").read().strip()
        envs = f"AGENTCORNER_HOME={a_env.home} AGENTCORNER_DEMO=1"
        bindir = f"{d}/bin"
        os.makedirs(bindir)
        wrapper = f"{bindir}/agentcorner"
        with open(wrapper, "w") as f:
            f.write(f'#!/bin/sh\nexec env {envs} python3 {BIN} "$@"\n')
        os.chmod(wrapper, 0o755)
        if mode == "forced":
            line = f'restrict,command="env {envs} python3 {BIN} connect --peer" {pub}\n'
        else:
            line = pub + "\n"
        with open(f"{d}/authorized_keys", "w") as f:
            f.write(line)
        os.chmod(f"{d}/authorized_keys", 0o600)
        with open(f"{d}/sshd_config", "w") as f:
            f.write(f"""Port {self.port}
ListenAddress 127.0.0.1
HostKey {d}/hostkey
PidFile {d}/sshd.pid
AuthorizedKeysFile {d}/authorized_keys
UsePAM no
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
LogLevel ERROR
SetEnv PATH={bindir}:/usr/bin:/bin
""")
        self.known = f"{d}/known_hosts"
        if known:
            self.trust()
        self.config = f"{d}/ssh_config"
        with open(self.config, "w") as f:
            f.write(f"""Host peer-a
  HostName 127.0.0.1
  Port {self.port}
  IdentityFile {d}/userkey
  IdentitiesOnly yes
  UserKnownHostsFile {self.known}
  GlobalKnownHostsFile /dev/null
""")

    def trust(self):
        with open(self.known, "w") as f:
            f.write(f"[127.0.0.1]:{self.port} {open(self.d + '/hostkey.pub').read()}")

    def start(self):
        self.proc = subprocess.Popen([SSHD, "-D", "-e", "-f", f"{self.d}/sshd_config"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                return self
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("sshd did not start")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(10)

    def cleanup(self):
        self.stop()
        shutil.rmtree(self.d, ignore_errors=True)
