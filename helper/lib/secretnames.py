"""Files and folders that usually hold passwords, keys or saved logins. Reading is otherwise free for a
tested agent inside its folder; these always ask. Names only: a secret under an ordinary name is not found.
The list is `drivers/secrets.json`. `drivers/pi-gate.ts` has the same list in its own language; a test compares the two."""
import json

import paths

# Not guarded: without the list an agent must not start.
with open(paths.builtin_drivers_dir() / "secrets.json", encoding="utf-8") as _f:
    _d = json.load(_f)
FILES, DIRS = _d["files"], _d["dirs"]
# One path for each entry, for the checks at start and the tests.
SAMPLES = ["/home/u/p/" + f.replace("*", "x") for f in FILES] + ["/home/u/" + d + "/sub/x" for d in DIRS] \
    + [".env", "app/.env.local"] + [d + "/x" for d in DIRS]
