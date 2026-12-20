"""Service log. Ids and states only, never message text."""
import os
import time

from paths import state_dir, private_dir

_MAX = 512 * 1024


def log(event, **kv):
    try:
        d = private_dir(state_dir())
        p = d / "service.log"
        if p.exists() and p.stat().st_size > _MAX:
            os.replace(p, d / "service.log.1")
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        parts = " ".join(f"{k}={str(v)[:80]!r}" for k, v in kv.items())
        with os.fdopen(fd, "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {event} {parts}\n")
    except OSError:
        pass
