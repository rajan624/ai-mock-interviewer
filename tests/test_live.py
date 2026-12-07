"""Live voice bridge, with a fake Gemini Live socket (no network)."""
import asyncio
import base64
import json

import pytest

from interviewer import live
from interviewer.config import get_settings

START = {"type": "start", "duration_min": 10, "name": "Asha", "topics": ["DBMS"], "level": "mid",
         "interviewer": "Rahul", "fun": True, "live_voice": True}


class FakeGemini:
    """Answers each kind of client message with a scripted server message."""

    def __init__(self):
        self.sent, self.queue = [], None

    async def send(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg)
        self.queue = self.queue or asyncio.Queue()
        audio = msg.get("realtimeInput", {}).get("audio")
        if "realtimeInput" in msg and "text" in msg["realtimeInput"]:
            self.put({"serverContent": {"modelTurn": {"parts": [{"inlineData": {"data": base64.b64encode(b"\1\0" * 40).decode()}}]},
                                        "outputTranscription": {"text": "Hi!"}}})
            self.put({"serverContent": {"turnComplete": True}})
        elif "toolResponse" in msg:
            self.put({"serverContent": {"turnComplete": True}})
        elif audio:  # the candidate spoke: transcribe it and say the answer is complete
            self.put({"serverContent": {"inputTranscription": {"text": "I am a backend developer with four years of Python."}}})
            self.put({"toolCall": {"functionCalls": [{"id": "c1", "name": "answer_complete", "args": {}}]}})

    def put(self, msg):
        self.queue.put_nowait(json.dumps(msg))

    async def recv(self):
        self.queue = self.queue or asyncio.Queue()
        return await self.queue.get()

    async def close(self):
        pass


@pytest.fixture
def gemini(monkeypatch):
    fake = FakeGemini()

    async def open_fake(state, handle=None):
        fake.state = state
        return fake

    monkeypatch.setattr(live, "available", lambda: True)
    monkeypatch.setattr(live, "open_gemini", open_fake)
    return fake


def read_until(ws, kind):
    seen = []
    while True:
        packet = ws.receive()
        msg = {"type": "audio"} if packet.get("bytes") else json.loads(packet["text"])
        seen.append(msg)
        if msg["type"] == kind:
            return seen


def test_live_conversation_runs_on_the_engine(client, token, gemini):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json(START)
        opening = read_until(ws, "turn_complete")
        assert opening[0]["type"] == "session"
        assert all(m["spoken"] for m in opening if m["type"] in ("say", "question"))
        assert {"audio", "caption"} <= {m["type"] for m in opening}
        assert "friendly AI interviewer" in opening[1]["text"] and gemini.state["fun"]

        ws.send_bytes(b"\0\0" * 1600)
        turn = read_until(ws, "request_resume")  # the engine moved on from the intro
        assert "four years" in next(m["text"] for m in turn if m["type"] == "heard")
        read_until(ws, "turn_complete")
        reply = next(m["toolResponse"] for m in gemini.sent if "toolResponse" in m)
        assert "resume" in reply["functionResponses"][0]["response"]["say_next"].lower()

        ws.send_json({"type": "end"})
        card = read_until(ws, "scorecard")[-1]
        assert card["data"]["duration_min"] == 10
    assert client.get("/api/interviews", headers={"Authorization": f"Bearer {token}"}).json()


def test_end_closes_the_call_while_the_interviewer_is_talking(client, token, gemini):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json(START)
        read_until(ws, "audio")  # the opening is still being spoken
        ws.send_json({"type": "end"})
        assert read_until(ws, "scorecard")
        ws.send_json({"type": "answer", "text": "hello?"})  # the voice bridge is gone, the socket still answers
        assert read_until(ws, "error")


def test_scorecard_waits_for_the_goodbye(client, token, gemini):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json(START)
        read_until(ws, "turn_complete")
        ws.send_json({"type": "skip"})  # intro -> resume request
        read_until(ws, "turn_complete")
        for _ in range(12):  # skip to the end; the closing line is spoken before the scorecard arrives
            ws.send_json({"type": "skip"})
            seen = read_until(ws, "turn_complete")
            if any(m["type"] == "say" for m in seen):
                break
        assert "audio" in [m["type"] for m in seen]
        assert read_until(ws, "scorecard")


def test_falls_back_to_text_when_live_cannot_start(client, token, monkeypatch):
    async def broken(state, handle=None):
        raise OSError("quota")

    monkeypatch.setattr(live, "available", lambda: True)
    monkeypatch.setattr(live, "open_gemini", broken)
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json(START)
        msgs = read_until(ws, "question")
        assert [m["type"] for m in msgs] == ["session", "live_off", "say", "question"]
        assert not any(m.get("spoken") for m in msgs)
        ws.send_json({"type": "answer", "text": "I build APIs in Python."})
        assert read_until(ws, "request_resume")


def test_setup_message_and_availability(monkeypatch):
    state = {"interviewer": "Neha", "candidate": "Asha"}
    setup = live.setup_message(state, handle="h1")["setup"]
    assert setup["model"] == "models/gemini-4-live" and setup["sessionResumption"] == {"handle": "h1"}
    assert setup["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Aoede"
    assert not live.available()  # no key in tests
    monkeypatch.setattr(get_settings(), "gemini_api_key", "k")
    assert live.available()
    monkeypatch.setattr(get_settings(), "gemini_live_model", "")
    assert not live.available()
