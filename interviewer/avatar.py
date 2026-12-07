"""Optional live avatar: Simli renders a lip-synced face in the browser from audio that Gemini TTS makes.

API keys stay on the server. The browser gets a short-lived Simli session token and raw audio, nothing else.
Everything the interviewer says (which can quote the resume) is sent to Google for speech and to Simli for video.
"""
import base64
import json
import time
from array import array
from collections import defaultdict, deque

import httpx

from interviewer.config import get_settings

SIMLI = "https://api.simli.ai"
GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/"
# Simli preset faces (available on the free plan): "Lina" and "Mateo"
PRESET_FACES = {"Neha": "8b1a04c8-b548-452f-bf7f-04907ea9720f", "Rahul": "99767950-9d68-4783-a305-9118006d3363"}
VOICES = {"Neha": "Aoede", "Rahul": "Charon"}
TTS_FALLBACK_MODEL = "gemini-3.8-flash-lite-tts"
MAX_TTS_CHARS = 700


class AvatarError(Exception):
    pass


def configured() -> bool:
    s = get_settings()
    return bool(s.simli_api_key.strip() and s.gemini_api_key.strip())


_hits: dict[tuple, deque] = defaultdict(deque)


def allow(kind: str, user_id: int, limit: int, window_s: int = 600) -> bool:
    """Light per-user rate limit (single process), to protect the free quotas."""
    now, q = time.monotonic(), _hits[(kind, user_id)]
    while q and now - q[0] > window_s:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def session_seconds(duration_min: int) -> int:
    """Hard stop for Simli. The page leaves after SIMLI_LIVE_MINUTES at the end of a line; 90 s is the margin."""
    limit = get_settings().simli_live_minutes
    whole = min(3600, duration_min * 60 + 120)
    return min(whole, limit * 60 + 90) if limit > 0 else whole


def create_session(interviewer: str, duration_min: int) -> dict:
    s = get_settings()
    face = (s.simli_face_rahul if interviewer == "Rahul" else s.simli_face_neha).strip() or PRESET_FACES[interviewer]
    headers = {"x-simli-api-key": s.simli_api_key.strip()}
    body = {"faceId": face, "handleSilence": True, "maxSessionLength": session_seconds(duration_min),
            "maxIdleTime": 300}
    try:
        with httpx.Client(timeout=15, headers=headers) as c:
            token = c.post(f"{SIMLI}/compose/token", json=body)
            ice = c.get(f"{SIMLI}/compose/ice")
        token.raise_for_status()
        ice.raise_for_status()
        return {"session_token": token.json()["session_token"], "ice_servers": ice.json()}
    except httpx.HTTPStatusError as exc:
        raise AvatarError(f"Simli refused the session (HTTP {exc.response.status_code})") from None
    except (httpx.HTTPError, KeyError, ValueError):
        raise AvatarError("Could not reach Simli") from None


class Downsampler:
    """24 kHz mono PCM16 -> 16 kHz (what Simli expects), keeping the remainder between chunks."""

    def __init__(self):
        self.rest = b""

    def feed(self, data: bytes) -> bytes:
        data = self.rest + data
        usable = len(data) - len(data) % 6  # 3 input samples -> 2 output samples
        self.rest = data[usable:]
        src, out = array("h", data[:usable]), array("h")
        for i in range(0, len(src), 3):
            out.append(src[i])
            out.append((src[i + 1] + src[i + 2]) // 2)
        return out.tobytes()


def speech(text: str, interviewer: str):
    """Returns a generator of 16 kHz PCM16 chunks. Raises AvatarError before the first chunk if TTS is unavailable."""
    s = get_settings()
    body = {"contents": [{"role": "user", "parts": [{"text": text[:MAX_TTS_CHARS]}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": VOICES[interviewer]}}}}}
    client = httpx.Client(timeout=30, headers={"x-goog-api-key": s.gemini_api_key.strip()})
    status = None
    for model in dict.fromkeys((s.gemini_tts_model, TTS_FALLBACK_MODEL)):
        try:
            res = client.send(client.build_request("POST", f"{GEMINI}{model}:streamGenerateContent?alt=sse", json=body),
                              stream=True)
        except httpx.HTTPError:
            continue
        if res.status_code == 200:
            return _pcm(client, res)
        status = res.status_code
        res.close()
    client.close()
    raise AvatarError("Voice quota reached" if status == 429 else "Voice service unavailable")


def _pcm(client, res):
    down = Downsampler()
    try:
        for line in res.iter_lines():
            if not line.startswith("data:"):
                continue
            for cand in json.loads(line[5:]).get("candidates", [])[:1]:
                for part in cand.get("content", {}).get("parts", []):
                    if "inlineData" in part:
                        chunk = down.feed(base64.b64decode(part["inlineData"]["data"]))
                        if chunk:
                            yield chunk
    finally:
        res.close()
        client.close()
