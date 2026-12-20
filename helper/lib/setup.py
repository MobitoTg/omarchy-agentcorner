"""What is on this machine: which agents, and Tailscale. Neutral about agent kind:
each driver answers its own `probe`."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys

import added
import capped
import paths
import tailscale
from sanitize import clean
from log import log

KIND_OK = set("abcdefghijklmnopqrstuvwxyz0123456789_-")


def valid_kind(k):
    return isinstance(k, str) and 0 < len(k) <= 32 and set(k) <= KIND_OK


# Ids of added commands start with this. A private script can't use it, so it can't stand in for one.
ADDED_PREFIX = "acp-"
# Drivers in helper/drivers that are not agents of their own: the general ACP driver serves added commands.
NOT_AN_AGENT = {"acp"}
# The demo driver is for tests and previews. A normal run neither lists nor starts it, and it is never
# counted as tested (it stays out of the release bundle too).
DEMO = {"fake"}


def _demo_on():
    return os.environ.get("AGENTCORNER_DEMO") == "1"


def driver_path(kind):
    """Built-in drivers first, then the user's own folder (which must be private)."""
    if not valid_kind(kind):
        return None
    if kind.startswith(ADDED_PREFIX):
        # An added command is run by the general driver; a private script can't use these names.
        g = paths.builtin_drivers_dir() / "acp"
        return str(g) if added.get(kind) and g.is_file() and os.access(g, os.X_OK) else None
    p = paths.builtin_drivers_dir() / kind
    if p.is_file() and os.access(p, os.X_OK) and (kind not in DEMO or _demo_on()):
        return str(p)
    u = paths.user_drivers_dir() / kind
    try:
        st = u.stat()
        dst = u.parent.stat()
    except OSError:
        return None
    ok = (u.is_file() and os.access(u, os.X_OK) and st.st_uid == os.getuid()
          and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
          and dst.st_uid == os.getuid() and not dst.st_mode & (stat.S_IWGRP | stat.S_IWOTH))
    return str(u) if ok else None


def level(kind):
    """`tested` only for our own drivers, judged by where the driver file lives and nothing it says.
    Everything else, every private script included, is `added`."""
    p = driver_path(kind)
    if kind.startswith(ADDED_PREFIX):
        return "added"
    if p and kind not in NOT_AN_AGENT and os.path.dirname(p) == str(paths.builtin_drivers_dir()):
        return "tested"
    return "added"


# What the panel is told. `tested` and `added` also decide what attach needs; the rest only say what an
# added agent's own ask check saw, and never change what the service allows.
LEVELS = ("tested", "added", "asked", "acts", "unknown", "checking")


def clean_level(v):
    return v if v in LEVELS else "added"


def shown_level(kind):
    """`level`, refined for an added agent by its ask check. For display only."""
    if level(kind) == "tested":
        return "tested"
    row = added.get(kind) if kind.startswith(ADDED_PREFIX) else None
    return added.level_of(row) if row else "added"


DRIVER_MAX = 8 << 20        # a larger driver can't be accepted


def fingerprint(kind):
    """What the user accepted for an untested agent: the script's contents. None if it can't be read."""
    if kind.startswith(ADDED_PREFIX):
        row = added.get(kind)
        return added.fingerprint(row) if row else None
    p = driver_path(kind)
    try:
        with open(p, "rb") as f:
            b = f.read(DRIVER_MAX + 1)
        return "sha256:" + hashlib.sha256(b).hexdigest() if len(b) <= DRIVER_MAX else None
    except (OSError, TypeError):
        return None


def driver_argv(kind, *args):
    p = driver_path(kind)
    if not p:
        return None
    builtin = os.path.dirname(p) == str(paths.builtin_drivers_dir())
    return ([sys.executable, p] if builtin else [p]) + list(args)


def list_kinds():
    kinds = set()
    for d in (paths.builtin_drivers_dir(), paths.user_drivers_dir()):
        try:
            kinds.update(n for n in os.listdir(d) if valid_kind(n))
        except OSError:
            pass
    # A private script can't take an added agent's name, so it is never listed or used.
    return sorted(k for k in kinds if k not in NOT_AN_AGENT and not k.startswith(ADDED_PREFIX) and driver_path(k))


def probe(kind):
    argv = driver_argv(kind, "probe")
    base = {"kind": kind, "label": kind, "installed": "unknown", "signed_in": "unknown",
            "version": None, "supported": "unknown", "note": "", "asks": "unknown", "asks_note": "",
            "sign_in": None, "model": None}
    try:
        _, text = capped.run(argv, 8, 1 << 20)
        d = json.loads(text.strip().splitlines()[-1])
        if not isinstance(d, dict):
            raise ValueError
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        log("probe_failed", kind=kind)
        base["note"] = "probe failed"
        return base
    out = dict(base)
    for k in base:
        if k in d:
            out[k] = d[k]
    out["kind"] = kind
    out["hidden"] = bool(d.get("hidden"))
    for k in ("installed", "supported", "asks"):
        if out[k] not in (True, False):
            out[k] = "unknown"
    if out["signed_in"] not in (True, False, "not_needed"):
        out["signed_in"] = "unknown"
    for k in ("label", "note"):
        out[k] = str(out[k])[:120]
    out["asks_note"] = clean(out["asks_note"], 200)
    si = out["sign_in"]
    out["sign_in"] = [str(x)[:60] for x in si][:8] if isinstance(si, list) and si else None
    out["model"] = _model(out["model"])
    out["profiles"] = _profiles(d.get("profiles"))
    out["version"] = str(out["version"])[:40] if out["version"] else None
    return out


def _profiles(rows):
    """The user's own set-ups of this agent, when the driver reports any, with which one is the usual."""
    out = []
    for r in rows[:100] if isinstance(rows, list) else []:
        if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"] and r["id"] == clean(r["id"], 80):
            out.append({"id": r["id"], "plain": r.get("plain") is True, "usual": r.get("usual") is True})
    return out


def _model(m):
    """What the driver says it will use: a name, whether it runs on this machine, and whether it is ready."""
    if not isinstance(m, dict):
        return None
    st = m.get("state")
    return {"name": clean(m.get("name"), 120),
            "local": m.get("local") if m.get("local") in (True, False) else "unknown",
            "state": st if st in ("ready", "stopped", "loading", "none") else "unknown"}


# Agents we know by name but have no way to use yet. Shown only when installed, never attachable.
KNOWN_UNBUILT = {"codex": "Codex"}


def _suggest():
    try:
        with open(paths.builtin_drivers_dir() / "suggest.json", encoding="utf-8") as f:
            d = json.load(f)
        return d.get("agents", []), d.get("notes", [])
    except (OSError, ValueError):
        return [], []


def _blank(kind, label, **kw):
    return {"kind": kind, "label": label, "installed": True, "signed_in": "unknown", "version": None,
            "supported": True, "note": "", "asks": "unknown", "asks_note": "", "sign_in": None, "model": None,
            "level": "added", "command": None, **kw}


def unbuilt(have):
    out = []
    for kind, label in KNOWN_UNBUILT.items():
        if kind not in have and shutil.which(kind):
            out.append(_blank(kind, label, supported=False, unbuilt=True, source="suggested",
                              note="This version can't use it yet."))
    return out


def added_rows():
    """The agents the user added. Nothing is run: only whether the program is still there."""
    return [_blank(r["id"], r["name"][:60], source="acp", command=list(r["argv"]), program=r["program"],
                   installed=os.path.isfile(r["program"]) and os.access(r["program"], os.X_OK),
                   level=added.level_of(r), check_reason=added.check_reason(r))
            for r in added.rows()]


def suggested_rows(rows):
    """Agents we recognise, shown when installed, with the command to add. Not attachable as they are."""
    have = {tuple(r["argv"]) for r in added.rows()}
    out = []
    agents, notes = _suggest()
    for a in agents:
        cmd = a.get("command")
        if cmd and tuple(cmd) not in have and shutil.which(cmd[0]):
            out.append(_blank(a["id"], a["name"], source="suggested", command=list(cmd), unbuilt=True, note="Not tested"))
    for n in notes:
        if shutil.which(n["program"]):
            out.append(_blank(n["id"], n["name"], source="suggested", supported=False, unbuilt=True,
                              note=n.get("note", ""), how="own-agent"))
    return out


def script_row(kind):
    return {"kind": kind, "label": kind[:60], "installed": True, "signed_in": "unknown", "version": None,
            "supported": True, "note": "", "asks": "unknown", "asks_note": "", "sign_in": None, "model": None,
            "level": "added", "source": "script", "command": None}


def check():
    show_hidden = os.environ.get("AGENTCORNER_SHOW_HIDDEN") == "1"
    agents = []
    for k in list_kinds():
        if level(k) == "added":
            agents.append(script_row(k))      # never run before the user has accepted the warning
            continue
        a = probe(k)
        if show_hidden or not a.get("hidden"):
            agents.append({**a, "level": "tested", "source": "builtin", "command": None})
    for a in agents:
        a.pop("hidden", None)
    agents += added_rows()
    agents += suggested_rows(agents)
    agents += unbuilt({a["kind"] for a in agents})
    out = {"agents": agents, "tailscale": tailscale.status()}
    _, why = added.load()
    if why:
        out["added_problem"] = {"code": why, "text": added.problem_text(why)}
    return out


def _yn(v):
    return v if v in ("unknown", "not_needed") else ("yes" if v else "no")


def doctor_text(s):
    out = ["Agents"]
    if not s["agents"]:
        out.append("  none found")
    for a in s["agents"]:
        out.append(f"  {a['kind']}: installed {_yn(a['installed'])}, signed in {_yn(a['signed_in'])},"
                   f" version {a['version'] or 'unknown'}, supported {_yn(a['supported'])}"
                   + (f", model {a['model']['name']} ({'local' if a['model']['local'] is True else 'not local' if a['model']['local'] is False else 'unknown'}, {a['model']['state']})" if a["model"] else "")
                   + (f" ({a['note']})" if a["note"] else "")
                   + f"; asks first: {_yn(a['asks'])}")
        if a["asks"] is not True and a["asks_note"]:
            out.append(f"    {a['asks_note']}")
    t = s["tailscale"]
    out.append("Tailscale")
    out.append(f"  installed {_yn(t['installed'])}, state {t['state']}, other devices online {t['devices']}")
    return "\n".join(out)
