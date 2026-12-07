# AI Mock Interviewer (live)

**An AI interviewer that runs a real-feeling interview, in English.** You pick how long it should be (10, 15, 30
or 45 minutes). The interviewer (Neha, or Rahul) greets you, asks you to introduce yourself, asks for your resume (PDF,
link or pasted text), questions you about your own projects, then moves to core subjects (DBMS, OS, CN, OOPS,
System Design), asks follow-ups when an answer is weak, invites your questions, and closes with a scorecard.
Neha always speaks English; with Gemini you can also answer in Hinglish.
Voice or text, both work.

**The interview room looks like a video call:** a large interviewer tile, your own camera tile (a local preview
that is never uploaded), an in-call chat on the side, captions, and a control bar for mic, camera, captions, chat
and ending the call.

| Setup | Interview | Scorecard |
|---|---|---|
| ![setup](docs/setup.png) | ![interview](docs/interview.png) | ![scorecard](docs/scorecard.png) |

*Screenshots from a real run in offline mode (no Gemini key) in headless Edge, with the drawn face and no camera.*

## Interviewer face (optional)

By default the interviewer is an animated drawing with a moving mouth. You can use photos or short video loops
instead by adding files to `interviewer/static/avatar/` ([file names and sizes](interviewer/static/avatar/README.md)).
Adding Rahul's photo or video also adds the choice between Neha and Rahul, with a female or male voice to match.
Use AI-generated, fictional people only. These media files are git-ignored, so a fresh clone shows the drawing.

## How an interview flows

```mermaid
flowchart LR
    I[Greeting + intro<br/>'tell me about yourself'] --> R[Resume request<br/>PDF / link / paste / skip]
    R --> P[Resume questions<br/>about YOUR projects]
    R -- skipped --> T
    P --> T[Core subjects<br/>from question bank]
    T --> C[Any questions for us?]
    C --> E[Closing + scorecard]
```

The interview is **time-boxed**. Each phase gets a share of the chosen duration (intro 15%, resume up to 45%,
technical up to 88%, then candidate questions). If time runs out, the engine moves straight to wrap-up, the same
way a real interviewer says "we are out of time, last question". Longer interviews get more questions
(technical = duration / 4, resume questions = duration / 12, at least 2 and 1).

## Architecture

```mermaid
flowchart LR
    B[Browser<br/>mic -> text, text -> voice] <-- WebSocket JSON --> A[FastAPI<br/>/ws/interview]
    B -- REST: login, resume upload, history --> A
    A --> E[Engine<br/>phases + timer + planner]
    E --> C[Conductor<br/>Gemini: score + decide + speak]
    C -- primary busy 429/5xx --> F[Fallback Gemini model]
    C -- no key / both fail --> K[Offline: keyword rubric<br/>+ template lines]
    A --> RS[Resume intake<br/>PDF parse, link fetch, PII scrub]
    E <--> S[(Redis<br/>live session state)]
    A --> P[(Postgres<br/>users, resumes, interviews)]
```

| Part | File | What it does |
|---|---|---|
| Engine | `interviewer/engine.py` | Phases, timer, and a **pure planner** (`_next_item`) that decides what comes next. State is plain JSON (Redis), so a reconnect resumes the same interview. |
| Conductor | `interviewer/conductor.py` | One Gemini call per answer returns `{score, covered, feedback, action: follow_up/next, say}`. The interviewer reacts to your answer and asks the next question in their own words. Output is validated: score clamped, bad indexes dropped, a follow-up is turned into "next" when the follow-up limit is reached. |
| LLM client | `interviewer/llm.py` | Gemini REST in JSON mode. Primary model first, fallback model on 429/5xx. |
| Resume intake | `interviewer/resume.py` | PDF text (pypdf), public link (Google Drive share links converted to download links), or pasted text. Email, phone and URLs are scrubbed **before** storage and before anything goes to Gemini. |
| Question bank | `interviewer/questions.json`, `bank.py` | 23 questions, each with the key points a good answer covers. This rubric is what Gemini scores against. |
| API | `interviewer/main.py` | JWT auth, `POST /api/resume`, WebSocket protocol, `?session=` to resume after a disconnect. |
| Frontend | `interviewer/static/index.html` | One file, no build. Video-call room (face, local camera, chat, captions, controls), countdown timer, resume box, en-IN voice, optional hands-free mic. |

**Design rule:** the code owns the structure (phases, time, how many follow-ups, the rubric); the LLM only judges
an answer against the rubric and phrases what the interviewer says. If Gemini is down, the interview still runs.

### WebSocket protocol
```
client -> {"type":"start","duration_min":15,"name":"Rajan","topics":["DBMS","OS"],"level":"mid","interviewer":"Neha"}
server <- {"type":"session","id":"...","ends_at":1765100000}
server <- {"type":"say","text":"Hello Rajan! I am Neha...","phase":"intro"}
server <- {"type":"question","text":"Tell me about yourself...","phase":"intro"}
client -> {"type":"answer","text":"..."}
server <- {"type":"request_resume","text":"Could you share your resume now?..."}
client -> POST /api/resume (file | link | text)  ->  {"type":"resume_ready","resume_id":1}   (or {"type":"skip"})
server <- {"type":"thinking"} ... {"type":"question",...} ... {"type":"scorecard","data":{...}}
```

## Run it

### Without Docker (SQLite, in-memory sessions)
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest -q                                    # 23 tests
cp .env.example .env                                   # add GEMINI_API_KEY (optional)
uvicorn interviewer.main:app --reload
# open http://localhost:8000 in Chrome or Edge (mic needs localhost or https)
```

### With Docker (Postgres + Redis)
```bash
cp .env.example .env
docker compose up --build   # http://localhost:8000
```

### Gemini (free tier)
Key from https://aistudio.google.com/apikey, put it in `.env` as `GEMINI_API_KEY=...` (never in `.env.example`).
Models are set with `GEMINI_MODEL` and `GEMINI_FALLBACK_MODEL`. Free-tier models can return 503 "busy"; the app
then tries the fallback model, and after that uses offline mode for that turn.

**Privacy:** on the free tier Google may use your prompts to improve its models. Contact details are scrubbed from
resumes, but don't paste company code or confidential project details.

## What was tested / measured (7 Dec 2026)
- 23 automated tests, including: full interview over WebSocket with a PDF resume; no-resume path; short typed reply
  to the resume request counts as a skip; time running out moves to wrap-up; duration changes the number of
  questions; Gemini output validation (mocked); busy primary model uses the fallback; Gemini down falls back
  offline; resume PII scrub; link SSRF guard; Google Drive link conversion; another user's resume or session can't
  be used.
- Full UI flow in a browser, offline mode: register, pick 10 min, intro, resume paste, resume question +
  follow-up, technical questions + follow-ups, candidate questions, closing, scorecard. No console errors.
- **Not measured yet:** Gemini latency and quality of Gemini's judgement; voice and camera (mic, speaker and
  camera weren't available in the test browser); Docker and Postgres (written, not run here).

## Honest limitations
- **No real lip sync.** The drawing moves its mouth while speaking, not in time with the words. A photo does not
  move its lips at all (only a border and a slight zoom), and video loops are generic talking clips.
- **Voices depend on your OS and browser.** If no matching male or female English voice is installed, another one is used.
- **Offline mode is simple**: keyword rubric for technical answers and a word-count heuristic for intro/resume
  answers, with fixed template lines. It is easy to game. Gemini mode is the real interviewer.
- **Resume questions need Gemini** to be specific. Offline, the interviewer asks generic "proudest project" questions.
- **Scanned PDFs** (images) have no text layer, so nothing is extracted; paste the text instead.
- **Resume links** must be public (Drive "Anyone with the link"). Only https, public IPs, max 5 MB.
- The timer is server-side but soft: a long answer can run past the end by one turn.
- Speech recognition quality depends on the browser; `en-IN` suits Indian English accents.
- LLM scores vary between runs; treat them as a practice signal, not a grade.
- JWT in the WebSocket URL can appear in logs; production should use a short-lived ticket.

## Roadmap
- Stream the interviewer's reply token by token
- Gemini Live (audio in/out) instead of browser speech
- Company-specific question sets; progress chart across interviews

## Tech
Python, FastAPI, WebSockets, SQLAlchemy, Postgres, Redis, JWT + bcrypt, Gemini API (REST, JSON mode, model
fallback), pypdf, httpx, vanilla JS, Web Speech API, pytest + respx, Docker Compose, GitHub Actions.
