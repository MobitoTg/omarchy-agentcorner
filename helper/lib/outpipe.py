"""Writing to a program or connection that may have stopped reading."""
import json

from paths import MAX_LINE

CAP = 32 << 20          # unread bytes held for one reader: more than the largest snapshot, far less than a problem


def put(w, data, cap=CAP):
    """Queue `data` for `w`, unless it already has `cap` bytes it has not read: then nothing is queued and
    the answer is False. So one reader can never hold more than the cap and one line.
    Asking the transport how much is unread walks every queued line, so it is asked only once the bytes
    written since the last time could have used up the room there was."""
    room = getattr(w, "outpipe_room", -1)
    if room < 0:
        room = cap - w.transport.get_write_buffer_size()
        if room < 0:
            return False
    w.outpipe_room = room - len(data)
    w.write(data)
    return True


def newest(entries, cap=MAX_LINE // 2):
    """The newest of `entries` that fit in `cap` bytes as JSON, always at least one. A snapshot is one line,
    and the other side drops a line over MAX_LINE."""
    keep = []
    for e in reversed(entries):
        cap -= len(json.dumps(e)) + 2
        if cap < 0 and keep:
            break
        keep.append(e)
    return keep[::-1]
