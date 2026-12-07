import asyncio
import copy
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from interviewer import avatar, bank, engine, live, resume, store
from interviewer.auth import check_pw, current_user, hash_pw, make_token, user_id_from_token
from interviewer.config import get_settings
from interviewer.db import SessionLocal, get_db, init_db
from interviewer.models import Interview, Resume, User

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_):
    init_db()
    yield


app = FastAPI(title="AI Mock Interviewer", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    return {"status": "ok", "llm": "gemini" if get_settings().gemini_api_key else "offline-keywords"}


class Creds(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=72)


@app.post("/api/register", status_code=201)
def register(c: Creds, db: Session = Depends(get_db)):
    u = User(email=c.email.lower(), password_hash=hash_pw(c.password))
    db.add(u)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Email already registered")
    return {"access_token": make_token(u.id), "token_type": "bearer"}


@app.post("/api/login")
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    u = db.scalar(select(User).where(User.email == form.username.lower()))
    if not u or not check_pw(form.password, u.password_hash):
        raise HTTPException(401, "Wrong email or password")
    return {"access_token": make_token(u.id), "token_type": "bearer"}


@app.get("/api/topics")
def topics():
    return {"topics": bank.topics(), "levels": bank.LEVELS, "durations": get_settings().durations,
            "avatar": avatar.configured(),
            "voice": bool(get_settings().gemini_api_key.strip()), "live_voice": live.available(),
            "live_minutes": get_settings().simli_live_minutes}


@app.post("/api/resume", status_code=201)
async def upload_resume(file: UploadFile | None = File(default=None), link: str = Form(default=""),
                        text: str = Form(default=""), db: Session = Depends(get_db), user: User = Depends(current_user)):
    """One of: a PDF file, a public link (PDF / Google Drive share link), or pasted text."""
    max_bytes = get_settings().max_resume_mb * 1024 * 1024
    try:
        if file is not None and file.filename:
            data = await file.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise resume.ResumeError("The file is too large.")
            clean, source = resume.from_pdf(data), "pdf"
        elif link.strip():
            clean, source = await run_in_threadpool(resume.from_link, link, max_bytes), "link"
        elif text.strip():
            clean, source = resume.from_text(text), "text"
        else:
            raise resume.ResumeError("Send a PDF, a link or some text.")
    except resume.ResumeError as e:
        raise HTTPException(422, str(e))
    r = Resume(user_id=user.id, text=clean, source=source)
    db.add(r)
    db.commit()
    return {"id": r.id, "source": source, "chars": len(clean), "preview": clean[:300]}


class AvatarSessionIn(BaseModel):
    interviewer: str = Field(pattern="^(Neha|Rahul)$")
    duration_min: int = Field(default=15, ge=1, le=60)


class SpeechIn(BaseModel):
    interviewer: str = Field(pattern="^(Neha|Rahul)$")
    text: str = Field(min_length=1, max_length=avatar.MAX_TTS_CHARS)


@app.post("/api/avatar/session")
def avatar_session(body: AvatarSessionIn, user: User = Depends(current_user)):
    if not avatar.configured():
        raise HTTPException(404, "Live avatar is not configured")
    if not avatar.allow("session", user.id, limit=6):
        raise HTTPException(429, "Too many live avatar sessions, try again later")
    try:
        return avatar.create_session(body.interviewer, body.duration_min)
    except avatar.AvatarError as e:
        raise HTTPException(502, str(e))


@app.post("/api/tts")
def tts(body: SpeechIn, user: User = Depends(current_user)):
    """The interviewer's line as raw 16 kHz mono PCM16, streamed as it is generated."""
    if not get_settings().gemini_api_key.strip():
        raise HTTPException(404, "Voice is not configured")
    if not avatar.allow("tts", user.id, limit=60):
        raise HTTPException(429, "Too many voice requests, try again later")
    try:
        chunks = avatar.speech(body.text, body.interviewer)
    except avatar.AvatarError as e:
        raise HTTPException(503, str(e))
    return StreamingResponse(chunks, media_type="application/octet-stream")


@app.get("/api/interviews")
def history(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(Interview).where(Interview.user_id == user.id).order_by(Interview.id.desc()).limit(50))
    return [{"id": r.id, "topics": r.topics, "level": r.level, "overall": r.overall,
             "created_at": r.created_at} for r in rows]


@app.get("/api/interviews/{iid}")
def interview_detail(iid: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    r = db.get(Interview, iid)
    if not r or r.user_id != user.id:
        raise HTTPException(404, "Not found")
    return {"id": r.id, "scorecard": r.scorecard, "transcript": r.transcript}


def _persist(user_id: int, state: dict, card: dict):
    with SessionLocal() as db:
        db.add(Interview(user_id=user_id, topics=state["topics"], level=state["level"],
                         overall=card["overall"], scorecard=card, transcript=state["transcript"]))
        db.commit()


class _Inbox:
    """Messages from the browser, readable while a slow turn is running."""

    def __init__(self, ws: WebSocket):
        self.ws, self.waiting, self.backlog = ws, None, []

    def _receive(self) -> asyncio.Task:
        self.waiting = self.waiting or asyncio.create_task(self.ws.receive_json())
        return self.waiting

    async def next(self) -> dict:
        if self.backlog:
            return self.backlog.pop(0)
        msg = await self._receive()
        self.waiting = None
        return msg

    async def turn(self, state: dict, fn, *args) -> list[dict]:
        """Runs an engine step on a copy of the state. If End arrives first, the step is thrown away."""
        if any(m.get("type") == "end" for m in self.backlog):
            return []
        draft = copy.deepcopy(state)
        work = asyncio.create_task(run_in_threadpool(fn, draft, *args))  # the LLM call is blocking
        while True:
            receive = self._receive()
            await asyncio.wait({work, receive}, return_when=asyncio.FIRST_COMPLETED)
            if receive.done():
                msg, self.waiting = receive.result(), None
                if msg.get("type") == "end":
                    return engine.end(state)
                self.backlog.append(msg)
            elif work.done():
                out = work.result()
                state.clear()
                state.update(draft)
                return out

    def close(self):
        if self.waiting:
            self.waiting.cancel()


def _resume_text(user_id: int, resume_id) -> str | None:
    with SessionLocal() as db:
        r = db.get(Resume, int(resume_id or 0))
    return r.text if r and r.user_id == user_id else None


async def _live_voice(ws: WebSocket, uid: int, sid: str, state: dict, opening: list[dict]) -> str:
    async def finish(st, card):
        await run_in_threadpool(_persist, uid, st, card)
        store.delete(sid)

    def save(st):
        if not st["done"]:
            store.save(sid, st)

    return await live.Bridge(ws, state, save, lambda rid: _resume_text(uid, rid), finish).run(opening)


@app.websocket("/ws/interview")
async def ws_interview(ws: WebSocket, token: str = "", session: str = ""):
    """Protocol (JSON messages):
    client: {"type":"start","duration_min":15,"name":"Rajan","topics":[...],"level":"mid","interviewer":"Neha"|"Rahul",
             "fun":true,"live_voice":true}   (live_voice: audio protocol, see interviewer/live.py)
            {"type":"answer","text":"..."} | {"type":"resume_ready","resume_id":1} | {"type":"skip"} | {"type":"end"}
    server: {"type":"session","id","ends_at"} {"type":"say","text","phase"} {"type":"question","text","phase",...}
            {"type":"request_resume","text"} {"type":"thinking"} {"type":"scorecard","data"} {"type":"error","text"}
    Reconnect: open with ?session=<id> to resume (state is in the store, not in this socket)."""
    uid = user_id_from_token(token)
    if not uid:
        await ws.close(code=4401)
        return
    await ws.accept()
    sid = session or None
    inbox = _Inbox(ws)
    try:
        if sid:
            state = store.load(sid)
            if not state or state.get("user_id") != uid:
                await ws.send_json({"type": "error", "text": "Session not found"})
                sid = None
            else:
                await ws.send_json({"type": "session", "id": sid, "ends_at": state["started"] + state["duration_min"] * 60})
                if not state["done"]:
                    last = [t for t in state["transcript"] if t["role"] == "interviewer"][-1]
                    kind = "request_resume" if state["current"]["kind"] == "resume_request" else "question"
                    await ws.send_json({"type": kind, "text": last["text"], "phase": state["phase"]})
        while True:
            msg = await inbox.next()
            kind = msg.get("type")
            if kind == "start":
                chosen = [t for t in msg.get("topics", []) if t in bank.topics()] or bank.topics()
                level = msg.get("level") if msg.get("level") in bank.LEVELS else "mid"
                dur = int(msg.get("duration_min") or 15)
                dur = dur if dur in get_settings().durations else 15
                name = str(msg.get("name") or "").strip()[:40]
                who = msg.get("interviewer") if msg.get("interviewer") in ("Neha", "Rahul") else None
                state = engine.new_state(dur, chosen, level, name, interviewer=who, fun=bool(msg.get("fun")))
                state["user_id"] = uid
                sid = uuid.uuid4().hex
                out = [{"type": "session", "id": sid, "ends_at": state["started"] + dur * 60}] + engine.start(state)
                if msg.get("live_voice") and live.available() and avatar.allow("live", uid, limit=6):
                    store.save(sid, state)
                    await ws.send_json(out[0])
                    result = await _live_voice(ws, uid, sid, state, out[1:])
                    if result == "closed":
                        return
                    if result == "done":
                        sid = None
                    continue  # "fallback": the same interview carries on in text mode
                if msg.get("live_voice"):
                    out.insert(1, {"type": "live_off", "text": "The live voice is not available"})
            elif not sid:
                out = [{"type": "error", "text": "Send start first"}]
            elif kind == "answer":
                await ws.send_json({"type": "thinking"})
                out = await inbox.turn(state, engine.answer, str(msg.get("text", "")))
            elif kind == "resume_ready":
                await ws.send_json({"type": "thinking"})
                text = _resume_text(uid, msg.get("resume_id"))
                out = await inbox.turn(state, engine.provide_resume, text)
            elif kind == "skip":
                out = await inbox.turn(state, engine.skip)
            elif kind == "end":
                out = engine.end(state)
            else:
                out = [{"type": "error", "text": f"Unknown message type: {kind}"}]
            if sid:
                store.save(sid, state)
            for m in out:
                await ws.send_json(m)
                if m["type"] == "scorecard":
                    await run_in_threadpool(_persist, uid, state, m["data"])
                    store.delete(sid)
                    sid = None
    except WebSocketDisconnect:
        pass  # state stays in the store for TTL, client can resume with ?session=
    finally:
        inbox.close()
