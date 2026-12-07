import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from interviewer import bank, engine, store
from interviewer.auth import check_pw, current_user, hash_pw, make_token, user_id_from_token
from interviewer.config import get_settings
from interviewer.db import SessionLocal, get_db, init_db
from interviewer.models import Interview, User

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
    return {"topics": bank.topics(), "levels": bank.LEVELS}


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


@app.websocket("/ws/interview")
async def ws_interview(ws: WebSocket, token: str = "", session: str = ""):
    """Protocol (JSON messages):
    client: {"type":"start","topics":[...],"level":"mid","num_questions":5}
            {"type":"answer","text":"..."} | {"type":"skip"} | {"type":"end"}
    server: {"type":"session","id"} {"type":"say","text"} {"type":"question",...}
            {"type":"thinking"} {"type":"scorecard","data"} {"type":"error","text"}
    Reconnect: open with ?session=<id> to resume (state is in the store, not in this socket)."""
    uid = user_id_from_token(token)
    if not uid:
        await ws.close(code=4401)
        return
    await ws.accept()
    sid = session or None
    try:
        if sid:
            state = store.load(sid)
            if not state or state.get("user_id") != uid:
                await ws.send_json({"type": "error", "text": "Session not found"})
                sid = None
            else:
                await ws.send_json({"type": "session", "id": sid})
                if not state["done"]:
                    last = [t for t in state["transcript"] if t["role"] == "interviewer"][-1]
                    await ws.send_json({"type": "question", "text": last["text"], "topic": bank.all_questions()[last["qid"]]["topic"],
                                        "index": state["idx"] + 1, "total": len(state["qids"]), "follow_up": last["follow_up"]})
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "start":
                chosen = [t for t in msg.get("topics", []) if t in bank.topics()] or bank.topics()
                level = msg.get("level") if msg.get("level") in bank.LEVELS else "mid"
                n = max(1, min(10, int(msg.get("num_questions") or get_settings().default_num_questions)))
                qids = bank.pick(chosen, level, n)
                state = engine.new_state(qids, chosen, level)
                state["user_id"] = uid
                sid = uuid.uuid4().hex
                out = [{"type": "session", "id": sid}] + engine.start(state)
            elif not sid:
                out = [{"type": "error", "text": "Pehle start bhejo"}]
            elif kind == "answer":
                await ws.send_json({"type": "thinking"})
                out = await run_in_threadpool(engine.answer, state, str(msg.get("text", "")))  # LLM call is blocking
            elif kind == "skip":
                out = engine.skip(state)
            elif kind == "end":
                state["done"] = True
                out = [{"type": "scorecard", "data": engine.scorecard(state)}]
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
