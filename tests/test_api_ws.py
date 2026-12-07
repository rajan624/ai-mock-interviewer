import pytest
from starlette.websockets import WebSocketDisconnect


def test_auth_and_topics(client):
    assert client.post("/api/register", json={"email": "a@b.co", "password": "short"}).status_code == 422
    client.post("/api/register", json={"email": "a@b.co", "password": "password123"})
    assert client.post("/api/register", json={"email": "A@b.co", "password": "password123"}).status_code == 409
    assert client.post("/api/login", data={"username": "a@b.co", "password": "wrong-pass"}).status_code == 401
    assert client.get("/api/interviews").status_code == 401
    assert "DBMS" in client.get("/api/topics").json()["topics"]
    assert client.get("/").status_code == 200


def test_ws_rejects_bad_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/interview?token=bad") as ws:
            ws.receive_json()


def recv_until(ws, kind):
    msgs = []
    while True:
        m = ws.receive_json()
        msgs.append(m)
        if m["type"] == kind:
            return msgs


def test_full_interview_over_websocket(client, token):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json({"type": "start", "topics": ["CN"], "level": "junior", "num_questions": 2})
        msgs = recv_until(ws, "question")
        assert msgs[0]["type"] == "session" and msgs[-1]["total"] == 2
        ws.send_json({"type": "skip"})
        recv_until(ws, "question")
        ws.send_json({"type": "end"})
        card = recv_until(ws, "scorecard")[-1]["data"]
        assert card["overall"] == 0
    hist = client.get("/api/interviews", headers={"Authorization": f"Bearer {token}"}).json()
    assert len(hist) == 1 and hist[0]["topics"] == ["CN"]
    detail = client.get(f"/api/interviews/{hist[0]['id']}", headers={"Authorization": f"Bearer {token}"}).json()
    assert detail["transcript"][0]["role"] == "interviewer"


def test_resume_after_disconnect(client, token):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json({"type": "start", "topics": ["OS"], "level": "mid", "num_questions": 3})
        sid = recv_until(ws, "question")[0]["id"]
        ws.send_json({"type": "skip"})
        recv_until(ws, "question")
    with client.websocket_connect(f"/ws/interview?token={token}&session={sid}") as ws:
        msgs = recv_until(ws, "question")
        assert msgs[-1]["index"] == 2  # resumed at question 2


def test_other_user_cannot_resume_session(client, token):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json({"type": "start", "topics": ["OS"], "num_questions": 2})
        sid = recv_until(ws, "question")[0]["id"]
    other = client.post("/api/register", json={"email": "x@y.co", "password": "password123"}).json()["access_token"]
    with client.websocket_connect(f"/ws/interview?token={other}&session={sid}") as ws:
        assert ws.receive_json()["type"] == "error"
