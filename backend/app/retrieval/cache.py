import hashlib
import json
import time
from collections import OrderedDict
from functools import lru_cache
from threading import Lock

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from app.core.config import get_settings

Ranking = list[tuple[str, float]]
_TTL_SECONDS = 90
_MAX_LOCAL_ENTRIES = 128
_LOCAL: OrderedDict[str, tuple[float, Ranking]] = OrderedDict()
_LOCK = Lock()


def ranking_key(*parts: str | int | None) -> str:
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
    return f"codeatlas:retrieval:v1:{digest}"


@lru_cache(maxsize=4)
def _redis(url: str) -> Redis:
    return Redis.from_url(
        url,
        socket_connect_timeout=0.15,
        socket_timeout=0.15,
        retry=Retry(NoBackoff(), 0),
        decode_responses=True,
    )


def get_ranking(key: str) -> Ranking | None:
    with _LOCK:
        entry = _LOCAL.get(key)
        if entry and entry[0] > time.monotonic():
            _LOCAL.move_to_end(key)
            return entry[1]
        _LOCAL.pop(key, None)

    url = get_settings().redis_url
    if url:
        try:
            raw = _redis(url).get(key)
            if raw is not None:
                return [(str(chunk_id), float(score)) for chunk_id, score in json.loads(raw)]
        except (RedisError, ValueError, TypeError):
            pass
    return None


def put_ranking(key: str, ranking: Ranking) -> None:
    with _LOCK:
        _LOCAL[key] = (time.monotonic() + _TTL_SECONDS, ranking)
        _LOCAL.move_to_end(key)
        if len(_LOCAL) > _MAX_LOCAL_ENTRIES:
            _LOCAL.popitem(last=False)

    url = get_settings().redis_url
    if url:
        try:
            _redis(url).setex(key, _TTL_SECONDS, json.dumps(ranking))
        except (RedisError, ValueError):
            pass
