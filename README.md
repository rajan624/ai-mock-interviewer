# AI Mock Interviewer (Hinglish, live)

**A technical interviewer you can talk to in Hinglish.** It asks DBMS, OS, CN, OOPS and System Design
questions, listens to your answer (voice or text), asks a follow-up when your answer is weak, and ends with a
scorecard and a study list.

| Interview | Scorecard |
|---|---|
| ![interview](docs/interview.png) | ![scorecard](docs/scorecard.png) |

*Screenshots taken from a real run in offline mode (no Gemini key), headless Chrome.*

## Architecture

```mermaid
flowchart LR
    B[Browser<br/>Web Speech API: mic -> text, text -> voice] <-- WebSocket JSON --> A[FastAPI<br/>/ws/interview]
    B -- REST: login, history --> A
    A --> E[Interview engine<br/>state machine]
    E --> V[Evaluator]
    V -- key set --> G[Gemini free tier<br/>JSON output]
    V -- no key / error / 429 --> K[Keyword scorer<br/>offline fallback]
    E <--> S[(Redis<br/>live session state)]
    A --> P[(Postgres<br/>users, finished interviews)]
    Q[questions.json<br/>23 questions + key points] --> E
```

| Part | File | What it does |
|---|---|---|
| Question bank | `interviewer/questions.json`, `bank.py` | 23 curated questions, each with key points and keywords. Picker rotates across chosen topics, chosen level first. |
| Engine | `interviewer/engine.py` | Ask -> answer -> evaluate -> follow-up (max 1) or next -> scorecard. State is plain JSON, so it lives in Redis and survives a reconnect. |
| Evaluator | `interviewer/evaluator.py` | Gemini judges which key points were covered (understands Hinglish), score 0-10, feedback, follow-up. Output is validated (bad indexes dropped, score clamped). Fallback: keyword matching. |
| WebSocket API | `interviewer/main.py` | JWT in query string, JSON protocol (`start`, `answer`, `skip`, `end`), `?session=` to resume. Blocking LLM call runs in a thread pool. |
| Frontend | `interviewer/static/index.html` | Single file, no build step. Mic via `SpeechRecognition` (`en-IN` or `hi-IN`), voice via `speechSynthesis`, auto-reconnect. |

### WebSocket protocol
```
client -> {"type":"start","topics":["DBMS","OS"],"level":"mid","num_questions":5}
server <- {"type":"session","id":"..."}  {"type":"say","text":"Namaste!..."}
server <- {"type":"question","text":"...","topic":"DBMS","index":1,"total":5,"follow_up":false}
client -> {"type":"answer","text":"..."}        (or {"type":"skip"} / {"type":"end"})
server <- {"type":"thinking"} ... {"type":"question",...} ... {"type":"scorecard","data":{...}}
```

## Run it

### Without Docker (SQLite, in-memory sessions)
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q                                    # 15 tests
uvicorn interviewer.main:app --reload
# open http://localhost:8000 in Chrome (mic needs Chrome/Edge and localhost or https)
```

### With Docker (Postgres + Redis)
```bash
cp .env.example .env        # add GEMINI_API_KEY for real AI evaluation
docker compose up --build   # http://localhost:8000
```

### Gemini (free tier)
Key from https://aistudio.google.com/apikey -> `.env` `GEMINI_API_KEY=...`.
Default model `gemini-3.8-flash` (listed free-tier on Google's pricing page, checked 7 Dec 2026).
Free-tier rate limits apply; when Gemini returns 429 or any error, that answer is scored offline instead, and the
scorecard shows which mode scored each question.

## What was tested / measured (7 Dec 2026)
- 15 automated tests: engine flow, follow-up limit, scoring, Gemini output validation (mocked), 429 fallback,
  WebSocket full interview, resume after disconnect, other user cannot resume a session.
- Full UI flow run in headless Chrome (register -> interview -> follow-up -> scorecard -> history), no console errors.
- **Not measured yet:** Gemini response latency and answer-quality of Gemini scoring (needs a key). The voice
  part (mic/speaker) cannot run in headless Chrome, so it was not tested here; test it on your laptop.

## Honest limitations
- **Offline keyword scoring is easy to game**: saying the right words scores points even if the explanation is
  wrong. It exists so the app works without a key; Gemini mode is the real evaluator.
- **Hinglish speech recognition** quality depends on Chrome's engine. `en-IN` handles mixed speech better than
  `hi-IN` (which outputs Devanagari). Text box is always there as fallback.
- 23 questions only; junior level has few questions per topic.
- LLM evaluation can be inconsistent between runs; scores are a practice signal, not a grade.
- JWT in the WebSocket URL can appear in server logs; for production use a short-lived ticket.
- Docker setup written but not run in the build environment (no Docker daemon there).

## Roadmap
- Stream the interviewer's reply token by token
- Let users add their own questions; company-specific question sets
- Progress chart across interviews
- Gemini Live (audio in/out) instead of browser speech

## Tech
Python, FastAPI, WebSockets, SQLAlchemy, Postgres, Redis, JWT + bcrypt, Gemini API (REST, JSON mode), vanilla JS,
Web Speech API, pytest + respx, Docker Compose, GitHub Actions.
