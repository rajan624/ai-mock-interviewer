"""End must work while a turn is still being worked on."""
import time

from interviewer import engine

START = {"type": "start", "duration_min": 10, "name": "Asha", "topics": ["DBMS"], "level": "mid"}


def test_end_during_a_slow_turn_returns_the_scorecard_at_once(client, token, monkeypatch):
    real = engine.answer

    def slow(state, text):
        time.sleep(3)
        return real(state, text)

    monkeypatch.setattr(engine, "answer", slow)
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json(START)
        for _ in range(3):  # session, greeting, first question
            ws.receive_json()
        ws.send_json({"type": "answer", "text": "I build APIs in Python."})
        assert ws.receive_json()["type"] == "thinking"
        began = time.time()
        ws.send_json({"type": "end"})
        card = ws.receive_json()
        assert card["type"] == "scorecard" and time.time() - began < 2
        assert not card["data"]["questions"]  # the unfinished answer was thrown away
        ws.send_json({"type": "skip"})
        assert ws.receive_json()["type"] == "error"  # nothing from the old turn leaks through
