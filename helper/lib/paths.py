"""Names and folders. The only place that knows the product name."""
import os
import pathlib
import stat

NAME = "agentcorner"
PLUGIN_ID = "mbito.agentcorner"
PROTO = 1
MAX_LINE = 1024 * 1024      # one JSON line, either direction
MAX_TEXT = 64 * 1024        # one message


def _home():
    return os.environ.get("AGENTCORNER_HOME")


def config_dir():
    h = _home()
    base = pathlib.Path(h) / "config" if h else pathlib.Path(
        os.environ.get("XDG_CONFIG_HOME") or pathlib.Path.home() / ".config") / NAME
    return base


def state_dir():
    h = _home()
    return pathlib.Path(h) / "state" if h else pathlib.Path(
        os.environ.get("XDG_STATE_HOME") or pathlib.Path.home() / ".local/state") / NAME


def runtime_dir():
    h = _home()
    if h:
        return pathlib.Path(h) / "run"
    r = os.environ.get("XDG_RUNTIME_DIR")
    return pathlib.Path(r) / NAME if r else pathlib.Path(f"/tmp/{NAME}-{os.getuid()}")


def downloads_dir():
    h = _home()
    return pathlib.Path(h) / "downloads" if h else pathlib.Path.home() / "Downloads"


def socket_path():
    return runtime_dir() / "sock"


def builtin_drivers_dir():
    return pathlib.Path(__file__).resolve().parent.parent / "drivers"


def user_drivers_dir():
    return config_dir() / "drivers"


def private_dir(p):
    p = pathlib.Path(p)
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    # A folder in a shared place (like /tmp) could have been made first by someone else, or be a link.
    st = os.lstat(p)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
        raise PermissionError(f"{p} is not a real folder of yours")
    os.chmod(p, 0o700)
    return p


def start_wait():
    """Seconds an agent program has to start. The test run shortens it."""
    try:
        return max(1, int(os.environ.get("AGENTCORNER_START_WAIT", "45")))
    except ValueError:
        return 45
