import httpx
import pytest
from starlette.websockets import WebSocketDisconnect

from interviewer import resume
from tests.pdfutil import RESUME_LINES, make_pdf


def H(t):
    return {"Authorization": f"Bearer {t}"}


def test_auth_and_topics(client):
    assert client.post("/api/register", json={"email": "a@b.co", "password": "short"}).status_code == 422
    client.post("/api/register", json={"email": "a@b.co", "password": "password123"})
    assert client.post("/api/register", json={"email": "A@b.co", "password": "password123"}).status_code == 409
    assert client.post("/api/login", data={"username": "a@b.co", "password": "wrong-pass"}).status_code == 401
    assert client.get("/api/interviews").status_code == 401
    t = client.get("/api/topics").json()
    assert "DBMS" in t["topics"] and t["durations"] == [10, 15, 30, 45]
    assert client.get("/").status_code == 200


def test_resume_upload_pdf_text_and_errors(client, token):
    r = client.post("/api/resume", headers=H(token), files={"file": ("cv.pdf", make_pdf(RESUME_LINES), "application/pdf")})
    assert r.status_code == 201, r.text
    assert r.json()["source"] == "pdf" and "example.com" not in r.json()["preview"]
    r = client.post("/api/resume", headers=H(token), data={"text": "\n".join(RESUME_LINES)})
    assert r.status_code == 201 and r.json()["source"] == "text"
    assert client.post("/api/resume", headers=H(token), data={"text": "short"}).status_code == 422
    assert client.post("/api/resume", headers=H(token), files={"file": ("x.pdf", b"not a pdf", "application/pdf")}).status_code == 422
    assert client.post("/api/resume", data={"text": "x" * 100}).status_code == 401


def test_link_ssrf_guard():
    for bad in ["http://example.com/cv.pdf", "https://127.0.0.1/cv.pdf", "https://localhost/cv.pdf", "file:///etc/passwd"]:
        with pytest.raises(resume.ResumeError):
            resume.from_link(bad, 10**6)


def test_drive_link_is_converted_and_fetched():
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        return httpx.Response(200, content=make_pdf(RESUME_LINES))

    text = resume.from_link("https://drive.google.com/file/d/ABC123/view?usp=sharing", 10**6,
                            transport=httpx.MockTransport(handler))
    assert seen["url"] == "https://drive.google.com/uc?export=download&id=ABC123" and "Celery" in text


def recv_until(ws, kind):
    msgs = []
    while True:
        m = ws.receive_json()
        msgs.append(m)
        if m["type"] == kind:
            return msgs


def test_full_interview_over_websocket_with_resume(client, token):
    rid = client.post("/api/resume", headers=H(token), data={"text": "\n".join(RESUME_LINES)}).json()["id"]
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json({"type": "start", "topics": ["CN"], "level": "junior", "duration_min": 10, "name": "Rajan"})
        msgs = recv_until(ws, "question")
        assert msgs[0]["type"] == "session" and msgs[0]["ends_at"] > 0 and "Namaste Rajan" in msgs[1]["text"]
        ws.send_json({"type": "answer", "text": "Main Rajan hoon, 4 saal ka backend experience hai Python Django mein."})
        recv_until(ws, "request_resume")
        ws.send_json({"type": "resume_ready", "resume_id": rid})
        q = recv_until(ws, "question")[-1]
        assert q["phase"] == "resume"
        ws.send_json({"type": "skip"})
        assert recv_until(ws, "question")[-1]["phase"] == "tech"
        ws.send_json({"type": "end"})
        card = recv_until(ws, "scorecard")[-1]["data"]
        assert card["resume_discussed"] is True
    hist = client.get("/api/interviews", headers=H(token)).json()
    assert len(hist) == 1


def test_other_users_resume_is_ignored(client, token):
    other = client.post("/api/register", json={"email": "x@y.co", "password": "password123"}).json()["access_token"]
    rid = client.post("/api/resume", headers=H(other), data={"text": "\n".join(RESUME_LINES)}).json()["id"]
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json({"type": "start", "topics": ["OS"], "duration_min": 15})
        recv_until(ws, "question")
        ws.send_json({"type": "answer", "text": "hello"})
        recv_until(ws, "request_resume")
        ws.send_json({"type": "resume_ready", "resume_id": rid})
        assert recv_until(ws, "question")[-1]["phase"] == "tech"  # treated as no resume


def test_ws_rejects_bad_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/interview?token=bad") as ws:
            ws.receive_json()


def test_resume_after_disconnect(client, token):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json({"type": "start", "topics": ["OS"], "duration_min": 15})
        sid = recv_until(ws, "question")[0]["id"]
        ws.send_json({"type": "answer", "text": "hello main backend developer hoon"})
        recv_until(ws, "request_resume")
    with client.websocket_connect(f"/ws/interview?token={token}&session={sid}") as ws:
        assert recv_until(ws, "request_resume")[-1]["phase"] == "resume"


def test_other_user_cannot_resume_session(client, token):
    with client.websocket_connect(f"/ws/interview?token={token}") as ws:
        ws.send_json({"type": "start", "topics": ["OS"]})
        sid = recv_until(ws, "question")[0]["id"]
    other = client.post("/api/register", json={"email": "z@y.co", "password": "password123"}).json()["access_token"]
    with client.websocket_connect(f"/ws/interview?token={other}&session={sid}") as ws:
        assert ws.receive_json()["type"] == "error"
