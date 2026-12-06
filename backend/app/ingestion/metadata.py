from collections import OrderedDict
from collections.abc import Callable
from threading import Lock
from time import monotonic
from typing import cast

from app.ingestion.github import GitHubBranch, GitHubCommit

type Metadata = list[GitHubBranch] | list[GitHubCommit]
type CacheKey = tuple[str, str, str | None, str | None, int]

_TTL_SECONDS = 30
_MAX_KEYS = 128
_entries: OrderedDict[CacheKey, tuple[float, Metadata]] = OrderedDict()
_lock = Lock()


def cached_metadata[T: Metadata](key: CacheKey, load: Callable[[], T]) -> T:
    """Cache authorized GitHub metadata without retaining credentials."""
    with _lock:
        entry = _entries.get(key)
        if entry and entry[0] > monotonic():
            _entries.move_to_end(key)
            return cast(T, entry[1])
        _entries.pop(key, None)

    value = load()
    with _lock:
        _entries[key] = (monotonic() + _TTL_SECONDS, value)
        _entries.move_to_end(key)
        if len(_entries) > _MAX_KEYS:
            _entries.popitem(last=False)
    return value
