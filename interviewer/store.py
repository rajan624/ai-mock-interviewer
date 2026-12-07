"""Live interview state: Redis if REDIS_URL is set (survives reconnects / multiple workers),
otherwise an in-process dict (fine for local dev, lost on restart)."""
import json

from interviewer.config import get_settings

_mem: dict[str, str] = {}
_r = None
TTL = 3 * 3600


def _redis():
    global _r
    url = get_settings().redis_url
    if not url:
        return None
    if _r is None:
        import redis

        _r = redis.Redis.from_url(url)
    return _r


def save(sid: str, state: dict):
    raw = json.dumps(state)
    r = _redis()
    if r:
        r.setex(f"iv:{sid}", TTL, raw)
    else:
        _mem[sid] = raw


def load(sid: str) -> dict | None:
    r = _redis()
    raw = r.get(f"iv:{sid}") if r else _mem.get(sid)
    return json.loads(raw) if raw else None


def delete(sid: str):
    r = _redis()
    if r:
        r.delete(f"iv:{sid}")
    else:
        _mem.pop(sid, None)
