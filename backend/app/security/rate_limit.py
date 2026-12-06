import hashlib
from collections import deque
from functools import lru_cache
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request
from redis import Redis
from redis.exceptions import RedisError

from app.core.config import get_settings

_COUNTER_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return count
"""
_local_hits: dict[str, tuple[deque[float], int]] = {}
_local_lock = Lock()


@lru_cache
def redis_client(url: str) -> Redis:
    return Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)


def client_identity(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def local_count(key: str, limit: int, window_seconds: int) -> int:
    now = monotonic()
    with _local_lock:
        if len(_local_hits) >= 4096:
            expired = [
                name for name, (hits, window) in _local_hits.items()
                if now - hits[-1] >= window
            ]
            for name in expired:
                del _local_hits[name]
            if len(_local_hits) >= 4096 and key not in _local_hits:
                raise HTTPException(429, "Too many active clients")
        hits, _ = _local_hits.setdefault(key, (deque(), window_seconds))
        while hits and now - hits[0] >= window_seconds:
            hits.popleft()
        if len(hits) <= limit:
            hits.append(now)
        return len(hits)


def enforce(
    request: Request,
    scope: str,
    identity: str,
    limit: int,
    window_seconds: int = 60,
) -> None:
    hashed = hashlib.sha256(identity.encode()).hexdigest()
    key = f"codeatlas:rate:{scope}:{hashed}"
    redis_url = get_settings().redis_url
    if redis_url:
        try:
            count = int(redis_client(redis_url).eval(_COUNTER_SCRIPT, 1, key, window_seconds))
        except RedisError as exc:
            raise HTTPException(503, "Rate limiting is temporarily unavailable") from exc
    else:
        count = local_count(key, limit, window_seconds)
    if count > limit:
        raise HTTPException(
            429, "Rate limit exceeded", headers={"Retry-After": str(window_seconds)}
        )
