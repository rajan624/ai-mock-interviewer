"""Minimal Gemini client (REST). Returns parsed JSON or None; callers must have a fallback.
Tries the primary model, then a fallback model on 429/5xx (free-tier models get busy)."""
import json
import time

import httpx

from interviewer.config import get_settings

URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def gemini_json(prompt: str, temperature: float = 0.4) -> tuple[dict | None, float]:
    """Returns (json_or_None, latency_ms)."""
    s = get_settings()
    if not s.gemini_api_key:
        return None, 0.0
    t0 = time.perf_counter()
    for model in dict.fromkeys(m for m in (s.gemini_model, s.gemini_fallback_model) if m):
        try:
            config = {"responseMimeType": "application/json", "temperature": temperature}
            # little "thinking": a spoken conversation cannot wait several seconds for each reply
            for extra in ({"thinkingConfig": {"thinkingLevel": "low"}}, {}):
                r = httpx.post(
                    URL.format(model=model),
                    headers={"x-goog-api-key": s.gemini_api_key},
                    json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {**config, **extra}},
                    timeout=s.llm_timeout_seconds,
                )
                if r.status_code != 400:  # 400: the model does not know thinkingLevel, ask again without it
                    break
            if r.status_code == 429 or r.status_code >= 500:
                continue  # busy / rate limited -> try the fallback model
            r.raise_for_status()
            text = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"])
            return json.loads(text), (time.perf_counter() - t0) * 1000
        except Exception:  # noqa: BLE001 - network, bad JSON...
            continue
    return None, (time.perf_counter() - t0) * 1000
