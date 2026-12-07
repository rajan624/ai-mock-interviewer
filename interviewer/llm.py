"""Minimal Gemini client (REST). Returns parsed JSON or None; callers must have a fallback."""
import json
import time

import httpx

from interviewer.config import get_settings

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def gemini_json(prompt: str) -> tuple[dict | None, float]:
    """Returns (json_or_None, latency_ms)."""
    s = get_settings()
    if not s.gemini_api_key:
        return None, 0.0
    t0 = time.perf_counter()
    try:
        r = httpx.post(
            URL.format(model=s.gemini_model),
            headers={"x-goog-api-key": s.gemini_api_key},
            json={"contents": [{"parts": [{"text": prompt}]}],
                  "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4}},
            timeout=s.llm_timeout_seconds,
        )
        r.raise_for_status()
        text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
        return json.loads(text), (time.perf_counter() - t0) * 1000
    except Exception:  # noqa: BLE001 - network, quota (429), bad JSON...
        return None, (time.perf_counter() - t0) * 1000
