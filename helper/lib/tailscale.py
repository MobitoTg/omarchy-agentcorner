"""Tailscale status, read only. Optional: chat never depends on it."""
import json
import re
import shutil
import subprocess

from sanitize import clean

_IP = re.compile(r"[0-9a-fA-F:.]{3,45}")


def status():
    exe = shutil.which("tailscale")
    if not exe:
        return {"installed": False, "state": "not_installed", "devices": 0}
    try:
        r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=5)
        d = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {"installed": True, "state": "unknown", "devices": 0}
    backend = d.get("BackendState", "")
    state = {"Running": "running", "Stopped": "stopped", "NeedsLogin": "signed_out",
             "NeedsMachineAuth": "signed_out"}.get(backend, "unknown")
    peers = d.get("Peer") or {}
    n = sum(1 for p in peers.values() if isinstance(p, dict) and p.get("Online"))
    return {"installed": True, "state": state, "devices": n}


def _since(p):
    """LastSeen as an ISO time, only for a device that is offline and has a real time (never year 1)."""
    s = p.get("LastSeen")
    if p.get("Online") or not isinstance(s, str) or s.startswith("0001"):
        return None
    return s[:25]


def _read():
    exe = shutil.which("tailscale")
    if not exe:
        return None, {"state": "not_installed"}
    try:
        r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=6)
        d = json.loads(r.stdout)
        if not isinstance(d, dict):
            raise ValueError
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None, {"state": "unknown"}
    state = {"Running": "running", "Stopped": "stopped", "NeedsLogin": "signed_out",
             "NeedsMachineAuth": "signed_out"}.get(d.get("BackendState", ""), "unknown")
    return d, {"state": state}


def _name(p, fallback):
    """HostName, or the first label of DNSName when HostName is empty or just "localhost" (phones)."""
    n = clean(str(p.get("HostName") or ""), 60)
    if n and n.lower() != "localhost":
        return n
    return clean(str(p.get("DNSName") or "").split(".")[0], 60) or n or fallback


def devices():
    """This machine and the user's own untagged devices. Names are untrusted text and are
    never used to address a device: `id` is its Tailscale address, taken from this read."""
    d, out = _read()
    out.update({"self": None, "devices": []})
    if d is None:
        return out
    me = d.get("Self") if isinstance(d.get("Self"), dict) else {}
    out["self"] = {"name": _name(me, ""), "os": clean(str(me.get("OS") or ""), 20)}
    running = out["state"] == "running"
    for p in (d.get("Peer") or {}).values():
        if not isinstance(p, dict) or p.get("Tags") or p.get("UserID") != me.get("UserID"):
            continue
        ips = [i for i in (p.get("TailscaleIPs") or []) if isinstance(i, str) and _IP.fullmatch(i)]
        if not ips:
            continue
        online = bool(p.get("Online")) and running
        reason = None
        if not running:
            reason = "Can't be reached"
        elif not online:
            reason = "Offline"
        elif p.get("TaildropTarget") != 1:
            reason = clean(str(p.get("NoFileSharingReason") or ""), 120) or "Not allowed to receive files"
        out["devices"].append({"id": ips[0], "name": _name(p, "Device"),
                               "os": clean(str(p.get("OS") or ""), 20), "online": online,
                               "since": _since(p), "can_send": reason is None, "reason": reason})
    # Two devices can still share a name: tell them apart by address.
    seen = {}
    for dv in out["devices"]:
        seen[dv["name"].lower()] = seen.get(dv["name"].lower(), 0) + 1
    for dv in out["devices"]:
        if seen[dv["name"].lower()] > 1:
            dv["name"] = f'{dv["name"]} ({dv["id"]})'
    out["devices"].sort(key=lambda x: (not x["online"], x["name"].lower()))
    return out
