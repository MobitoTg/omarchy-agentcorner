"""What a driver remembers about steps, with an end to it: an agent can start steps for as long as it runs,
under ids of any length."""
KEEP = 2000
ID_MAX = 200


def step_id(x):
    """An id an agent made up, as short plain text."""
    return str(x if x is not None else "")[:ID_MAX]


class Steps(dict):
    """A dict that forgets its oldest entry when it is full."""
    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        while len(self) > KEEP:
            del self[next(iter(self))]


class Ids(set):
    """A set that forgets its oldest entry when it is full."""
    def __init__(self):
        super().__init__()
        self._order = {}

    def add(self, x):
        super().add(x)
        self._order[x] = None
        while len(self._order) > KEEP:
            old = next(iter(self._order))
            del self._order[old]
            self.discard(old)
