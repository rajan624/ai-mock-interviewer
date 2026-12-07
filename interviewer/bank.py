import json
import random
from functools import lru_cache
from pathlib import Path

LEVELS = ["junior", "mid", "senior"]


@lru_cache
def all_questions() -> dict[str, dict]:
    data = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
    return {q["id"]: q for q in data}


def topics() -> list[str]:
    return sorted({q["topic"] for q in all_questions().values()})


def pick(chosen_topics: list[str], level: str, n: int, seed: int | None = None) -> list[str]:
    """Round-robin across topics so a 5-question interview covers several topics.
    Prefers the chosen level, then the next lower levels."""
    rnd = random.Random(seed)
    allowed = LEVELS[: LEVELS.index(level) + 1] if level in LEVELS else LEVELS
    pools = {}
    for t in chosen_topics:
        qs = [q for q in all_questions().values() if q["topic"] == t and q["level"] in allowed]
        rnd.shuffle(qs)
        qs.sort(key=lambda q: q["level"] != level)  # chosen level first (stable sort keeps shuffle)
        pools[t] = qs
    out = []
    while len(out) < n and any(pools.values()):
        for t in chosen_topics:
            if pools[t] and len(out) < n:
                out.append(pools[t].pop(0)["id"])
    return out
