"""Shared helpers for agents that may run on a model on this machine: is it local, and is it up."""
import ipaddress
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse


def host_of(url):
    try:
        return (urlparse(url).hostname or "").lower()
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


def server_state(url, timeout=2.0):
    """`ready`, `loading` or `stopped` for an OpenAI-style server on this machine or LAN.
    Public servers are not probed (returns `ready`)."""
    if is_local(url) is False:
        return "ready"
    base = url.rstrip("/")
    try:
        req = urllib.request.Request(base + "/models", headers={"User-Agent": "agentcorner"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            json.loads(r.read(1 << 20) or b"{}")
        return "ready"
    except urllib.error.HTTPError as e:
        return "loading" if e.code == 503 else "ready"
    except urllib.error.URLError as e:
        r = getattr(e, "reason", None)
        return "stopped" if isinstance(r, (ConnectionRefusedError, ConnectionResetError)) else "ready"
    except TimeoutError:
        return "ready"           # busy is not stopped
    except OSError:
        return "stopped"
    except ValueError:
        return "ready"
