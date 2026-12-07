import base64
import json

import httpx
import pytest
import respx

from interviewer import avatar
from interviewer.config import get_settings


def H(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture()
def live(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "simli_api_key", "simli-secret")
    monkeypatch.setattr(s, "gemini_api_key", "gemini-secret")
    avatar._hits.clear()


def sse(pcm: bytes):
    part = {"inlineData": {"mimeType": "audio/l16; rate=24000", "data": base64.b64encode(pcm).decode()}}
    return httpx.Response(200, text="data: " + json.dumps({"candidates": [{"content": {"parts": [part]}}]}) + "\n\n")


def test_avatar_is_off_without_a_key(client, token):
    assert client.get("/api/topics").json()["avatar"] is False
    assert client.post("/api/avatar/session", headers=H(token), json={"interviewer": "Neha"}).status_code == 404
    assert client.post("/api/tts", headers=H(token), json={"interviewer": "Neha", "text": "Hi"}).status_code == 404


def test_avatar_endpoints_need_login_and_valid_input(client, token, live):
    assert client.post("/api/avatar/session", json={"interviewer": "Neha"}).status_code == 401
    assert client.post("/api/tts", json={"interviewer": "Neha", "text": "Hi"}).status_code == 401
    assert client.post("/api/avatar/session", headers=H(token), json={"interviewer": "Bob"}).status_code == 422
    long = {"interviewer": "Neha", "text": "x" * 701}
    assert client.post("/api/tts", headers=H(token), json=long).status_code == 422


@respx.mock
def test_session_token_without_leaking_the_key(client, token, live):
    t = respx.post("https://api.simli.ai/compose/token").mock(return_value=httpx.Response(200, json={"session_token": "tok"}))
    respx.get("https://api.simli.ai/compose/ice").mock(return_value=httpx.Response(200, json=[{"urls": "stun:x"}]))
    r = client.post("/api/avatar/session", headers=H(token), json={"interviewer": "Rahul", "duration_min": 10})
    assert r.status_code == 200 and r.json()["session_token"] == "tok" and "simli-secret" not in r.text
    sent = json.loads(t.calls[0].request.content)
    assert sent["faceId"] == avatar.PRESET_FACES["Rahul"] and sent["maxSessionLength"] == 270  # 3 min + margin
    assert t.calls[0].request.headers["x-simli-api-key"] == "simli-secret"


@respx.mock
def test_simli_failure_is_reported_without_details(client, token, live):
    respx.post("https://api.simli.ai/compose/token").mock(return_value=httpx.Response(403, text="simli-secret"))
    respx.get("https://api.simli.ai/compose/ice").mock(return_value=httpx.Response(200, json=[]))
    r = client.post("/api/avatar/session", headers=H(token), json={"interviewer": "Neha"})
    assert r.status_code == 502 and "simli-secret" not in r.text


@respx.mock
def test_tts_returns_16khz_pcm_and_uses_fallback_model(client, token, live):
    first = respx.post(url__regex=r".*/gemini-3\.8-flash-tts:streamGenerateContent.*").mock(return_value=httpx.Response(429))
    respx.post(url__regex=r".*/gemini-3\.8-flash-lite-tts:streamGenerateContent.*").mock(return_value=sse(b"\x01\x00" * 2400))
    r = client.post("/api/tts", headers=H(token), json={"interviewer": "Neha", "text": "Hello"})
    assert r.status_code == 200 and len(r.content) == 3200 and first.called  # 0.1 s at 16 kHz


@respx.mock
def test_tts_quota_error_and_rate_limit(client, token, live):
    respx.post(url__regex=r".*streamGenerateContent.*").mock(return_value=httpx.Response(429))
    r = client.post("/api/tts", headers=H(token), json={"interviewer": "Neha", "text": "Hello"})
    assert r.status_code == 503 and "quota" in r.json()["detail"]
    assert all(avatar.allow("x", 1, limit=2) for _ in range(2)) and not avatar.allow("x", 1, limit=2)


def test_downsampler_keeps_leftover_bytes():
    d = avatar.Downsampler()
    assert len(d.feed(b"\x02\x00" * 2 + b"\x02")) == 0
    assert d.feed(b"\x00" + b"\x02\x00" * 3) == b"\x02\x00" * 4


def test_live_minutes_limit_the_session(client, monkeypatch):
    assert client.get("/api/topics").json()["live_minutes"] == 3
    assert avatar.session_seconds(45) == 270
    monkeypatch.setattr(get_settings(), "simli_live_minutes", 0)  # whole interview
    assert avatar.session_seconds(45) == 2820 and avatar.session_seconds(60) == 3600
    monkeypatch.setattr(get_settings(), "simli_live_minutes", 30)
    assert avatar.session_seconds(10) == 720  # never longer than the interview
