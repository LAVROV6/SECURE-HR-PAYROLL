import time
from collections import defaultdict, deque

_hits = defaultdict(deque)


def allow(key: str, limit: int, window: int = 60) -> bool:
    now = time.time()
    q = _hits[key]
    while q and q[0] < now - window:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def reset():
    _hits.clear()
