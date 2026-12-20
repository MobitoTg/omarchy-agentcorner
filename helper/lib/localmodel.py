"""Shared helpers for agents that may run on a model on this machine: is it local, and is it up."""
import ipaddress
import select
import socket
import ssl
import threading
import time
from urllib.parse import quote, urlsplit

# The only addresses the health check may connect to: this computer, the local network and the user's tailnet.
NEAR = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "::1/128", "0.0.0.0/32", "::/128", "10.0.0.0/8", "172.16.0.0/12",
                                          "192.168.0.0/16", "100.64.0.0/10", "fc00::/7", "fe80::/10")]


def host_of(url):
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _addr(host):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def is_local(url):
    """True: this machine. False: somewhere on the internet. "unknown": another machine nearby."""
    h = host_of(url)
    if not h:
        return "unknown"
    if h == "localhost" or h.endswith(".localhost"):
        return True
    a = _addr(h)
    if a is not None:
        if a.is_loopback:
            return True
        return "unknown" if (a.is_private or a.is_link_local
                             or a in ipaddress.ip_network("100.64.0.0/10")) else False
    return "unknown" if (h.endswith(".local") or "." not in h or h.endswith(".ts.net")) else False


def is_near(ip):
    """May the health check connect to this address? Decided on the address itself, never on a name."""
    a = _addr(str(ip).split("%", 1)[0])
    if a is None:
        return False
    a = getattr(a, "ipv4_mapped", None) or a
    return any(a.version == n.version and a in n for n in NEAR)


def _shake(raw, host, end):
    """The TLS handshake against the one deadline. A plain timeout starts again with every piece that arrives."""
    s = ssl.create_default_context().wrap_socket(raw, server_hostname=host, do_handshake_on_connect=False)
    try:
        s.setblocking(False)
        while True:
            try:
                s.do_handshake()
                return s
            except ssl.SSLWantReadError:
                want = ([s], [], [])
            except ssl.SSLWantWriteError:
                want = ([], [s], [])
            left = end - time.monotonic()
            if left <= 0 or not any(select.select(*want, left)):
                raise TimeoutError
    except BaseException:
        s.close()
        raise


def _status(u, host, info, end):
    """The HTTP status from one already checked address, or None. Only the first line is read: a redirect
    is an answer like any other and is never followed, and no proxy setting is used."""
    family, kind, proto, _, sockaddr = info
    port = u.port or (443 if u.scheme == "https" else 80)
    name = f"[{host}]" if ":" in host else host
    path = quote(u.path.rstrip("/") + "/models", safe="/%:@!$&'()*+,;=~-._")
    with socket.socket(family, kind, proto) as raw:
        raw.settimeout(max(0.01, end - time.monotonic()))
        raw.connect(sockaddr)
        s = _shake(raw, host, end) if u.scheme == "https" else raw
        with s:
            s.settimeout(max(0.01, end - time.monotonic()))
            s.sendall(f"GET {path} HTTP/1.0\r\nHost: {name}:{port}\r\nUser-Agent: agentcorner\r\n\r\n".encode("ascii"))
            got = b""
            while b"\n" not in got and len(got) < 1024:
                left = end - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                s.settimeout(left)
                b = s.recv(1024)
                if not b:
                    break
                got += b
    part = got.split(b"\n", 1)[0].split()
    return int(part[1]) if len(part) > 1 and part[0].startswith(b"HTTP/") and part[1].isdigit() else None


def _lookup(host, port, wait):
    """The addresses of a name, or TimeoutError. The system's own lookup can't be given a time limit."""
    got = []

    def ask():
        try:
            got.append(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except (OSError, ValueError) as e:
            got.append(e)

    t = threading.Thread(target=ask, daemon=True)
    t.start()
    t.join(wait)
    if not got:
        raise TimeoutError
    if isinstance(got[0], Exception):
        raise got[0]
    return got[0]


def server_state(url, timeout=2.0):
    """`ready`, `loading` or `stopped` for an OpenAI-style server on this machine or LAN.
    Public servers are not probed (returns `ready`). A name is looked up once, every address it gives is
    judged, and the connection goes to the judged address, so a nearby-looking name can't lead outside."""
    if is_local(url) is False:
        return "ready"
    end = time.monotonic() + timeout
    try:
        u, host = urlsplit(url), host_of(url)
        if u.scheme not in ("http", "https") or not host:
            return "ready"
        found = _lookup(host, u.port or (443 if u.scheme == "https" else 80), timeout)
    except (OSError, ValueError):
        return "ready"
    refused = False
    for info in found:
        if not is_near(info[4][0]):
            continue
        try:
            return "loading" if _status(u, host, info, end) == 503 else "ready"
        except (ConnectionRefusedError, ConnectionResetError):
            refused = True           # the other address of the same name may still answer
        except (OSError, ValueError):
            return "ready"           # busy is not stopped
    return "stopped" if refused else "ready"
