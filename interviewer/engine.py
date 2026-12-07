"""Interview state machine, shaped like a real interview:

  greeting + "tell me about yourself" (intro)
    -> ask for resume (upload / link / paste, or skip)
    -> questions on the resume's projects (resume)
    -> core-subject questions from the bank (tech)
    -> "any questions for us?" (candidate_q) -> closing -> scorecard

Time-boxed: the user picks 10/15/30/45 minutes; each phase gets a share of the time and the engine
moves on when a phase runs out. Every answer gets at most `max_follow_ups` follow-ups.
State is plain JSON (lives in Redis, survives reconnects). `now` is injectable for tests.
"""
import time
from collections import defaultdict

from interviewer import conductor
from interviewer.bank import all_questions, pick
from interviewer.config import get_settings
from interviewer.evaluator import evaluate
from interviewer.resume import project_lines

# phase ends at this fraction of the total time
PHASE_END = {"intro": 0.15, "resume": 0.45, "tech": 0.88, "candidate_q": 1.0}


def new_state(duration_min: int, topics: list[str], level: str, candidate: str, now: float | None = None,
              interviewer: str | None = None, fun: bool = False) -> dict:
    n_tech = max(2, duration_min // 4)
    return {
        "duration_min": duration_min, "topics": topics, "level": level, "candidate": candidate or "Candidate",
        "started": now or time.time(), "phase": "intro", "done": False, "fun": fun,
        "interviewer": interviewer or get_settings().interviewer_name,
        "resume_text": None, "resume_asked": [], "resume_target": max(1, round(duration_min / 12)),
        "tech_qids": pick(topics, level, n_tech), "tech_idx": 0,
        "current": None, "results": [], "transcript": [],
    }


def _elapsed_frac(state, now):
    return (now - state["started"]) / (state["duration_min"] * 60)


def minutes_left(state, now):
    return state["duration_min"] - (now - state["started"]) / 60


def _say(state, text, kind="say"):
    state["transcript"].append({"role": "interviewer", "text": text, "phase": state["phase"]})
    return {"type": kind, "text": text, "phase": state["phase"]}


def _ask(state, kind, prompt, qid=None, spoken=None):
    """spoken: what the interviewer actually says (may include a reaction before the question)."""
    state["current"] = {"kind": kind, "prompt": prompt, "qid": qid, "answers": [], "follow_ups": 0}
    msg = _say(state, spoken or prompt, "question")
    if kind == "tech":
        msg["topic"] = all_questions()[qid]["topic"]
    return msg


# ---------- planning: what comes next ----------
def _next_item(state, now) -> dict:
    """Pure: decides the next item without changing state. Returns {kind, prompt?, qid?, plan}."""
    frac = _elapsed_frac(state, now)
    cur = state["current"]["kind"] if state["current"] else None
    if cur == "intro":
        return {"kind": "resume_request",
                "prompt": "Thanks! Could you share your resume now? Upload a PDF, send a link or paste the text, whichever is easiest.",
                "plan": "Thank them for the intro and ask them to share their resume (PDF upload, link or paste)."}
    if cur in (None, "resume_request", "resume") and state["resume_text"] and frac < PHASE_END["resume"] \
            and len(state["resume_asked"]) < state["resume_target"]:
        return {"kind": "resume", "plan": "Ask ONE probing question about a different project/work item from their resume "
                                          f"(not these: {state['resume_asked'] or 'none'})."}
    if cur in (None, "resume_request", "resume", "tech") and state["tech_idx"] < len(state["tech_qids"]) \
            and frac < PHASE_END["tech"]:
        q = all_questions()[state["tech_qids"][state["tech_idx"]]]
        intro = "Let's move on to some core concepts. " if cur != "tech" else ""
        return {"kind": "tech", "qid": q["id"], "prompt": q["q"],
                "plan": f"{'Transition to core CS questions. ' if cur != 'tech' else ''}Ask this question in your own words: \"{q['q']}\"",
                "template": intro + q["q"]}
    if cur != "candidate_q":
        return {"kind": "candidate_q", "prompt": "That is all from my side. Do you have any questions for us?",
                "plan": "Wrap up the questions and ask if the candidate has any questions for you."}
    return {"kind": "close", "plan": f"Answer their question briefly and honestly (this is a practice interview, "
                                     f"you are an AI interviewer named {state['interviewer']}), thank them, and close warmly."}


def start(state, now=None) -> list[dict]:
    d = state["duration_min"]
    hello = (f"Hello {state['candidate']}! I am {state['interviewer']}, and I will be taking your {d} minute interview today. "
             f"We will start with a bit about you, then talk about your resume and projects, then a few questions on "
             f"{', '.join(state['topics'])}, and at the end you can ask me anything. Please relax.")
    if state.get("fun"):
        hello = (f"Hi {state['candidate']}! I'm {state['interviewer']}, your friendly AI interviewer for the next {d} minutes. "
                 f"First a bit about you, then your resume, then some {', '.join(state['topics'])}, and at the end you get to grill me. "
                 f"No tigers here, just questions!")
    return [_say(state, hello), _ask(state, "intro", "Let's begin. Tell me about yourself: your experience, what you are working on now, and what you are looking for.")]


def _commit_next(state, nxt, spoken=None, now=None) -> list[dict]:
    kind = nxt["kind"]
    if kind == "resume_request":
        state["phase"] = "resume"
        state["current"] = {"kind": "resume_request", "prompt": nxt["prompt"], "answers": [], "follow_ups": 0}
        return [_say(state, spoken or nxt["prompt"], "request_resume")]
    if kind == "resume":
        state["phase"] = "resume"
        q = spoken
        if not q:
            q = conductor.llm_resume_question(state, state["resume_asked"]) if get_settings().gemini_api_key else None
        if not q:
            lines = [l for l in project_lines(state["resume_text"]) if l not in state["resume_asked"]]
            line = lines[0] if lines else None
            q = (f"Your resume says: \"{line}\". What exactly was your role, and what was the hardest problem you faced?"
                 if line else "Tell me about the project on your resume you are proudest of. What was your role and the hardest technical problem?")
            state["resume_asked"].append(line or "proud project")
        else:
            state["resume_asked"].append(q[:80])
        return [_ask(state, "resume", q)]
    if kind == "tech":
        state["phase"] = "tech"
        state["tech_idx"] += 1
        return [_ask(state, "tech", nxt["prompt"], nxt["qid"], spoken or nxt.get("template"))]
    if kind == "candidate_q":
        state["phase"] = "candidate_q"
        return [_ask(state, "candidate_q", nxt["prompt"], spoken=spoken)]
    # close
    state["phase"] = "done"
    state["done"] = True
    bye = spoken or "Thank you, it was great talking to you! Your scorecard is ready. All the best!"
    return [_say(state, bye), {"type": "scorecard", "data": scorecard(state, now)}]


def _fallback_eval(item) -> dict:
    """No LLM: keyword rubric for bank questions, simple length/structure signal otherwise."""
    if item["kind"] == "tech":
        ev = evaluate(all_questions()[item["qid"]], item["answers"])
        return {**ev, "action": "follow_up" if ev["follow_up"] else "next", "say": ev["follow_up"]}
    words = len(" ".join(item["answers"]).split())
    if item["kind"] == "resume":
        score = 3 if words < 25 else 5 if words < 60 else 7
        weak = words < 40
        return {"score": score, "covered": [], "feedback": f"The answer was {words} words long (offline mode: depth was not judged).",
                "action": "follow_up" if weak else "next", "mode": "basic",
                "say": "Could you go into more detail? What did you build yourself, with which technology, and what was the result?" if weak else None}
    fb = "The intro was short. Practise a structured 60-90 second intro." if words < 40 else "The intro was good."
    return {"score": None, "covered": [], "feedback": fb if item["kind"] == "intro" else "", "action": "next",
            "mode": "basic", "say": None}


def answer(state, text: str, now=None) -> list[dict]:
    now = now or time.time()
    if state["done"]:
        return [{"type": "error", "text": "The interview has already ended."}]
    item = state["current"]
    if item["kind"] == "resume_request":
        # they typed instead of uploading: treat long text as the resume itself, short text as "no resume"
        return provide_resume(state, text if len(text.split()) > 40 else None, now)
    text = text.strip()[:4000]
    item["answers"].append(text)
    state["transcript"].append({"role": "candidate", "text": text, "phase": state["phase"]})

    s = get_settings()
    nxt = _next_item(state, now)
    if minutes_left(state, now) <= 0 and item["kind"] != "candidate_q":
        nxt = {"kind": "candidate_q", "prompt": "We are almost out of time. Do you have any questions for us?",
               "plan": "Time is up: thank them and ask if they have any questions for you."}
    follow_left = s.max_follow_ups - item["follow_ups"] if item["kind"] in ("resume", "tech") else 0
    rubric = [p["p"] for p in all_questions()[item["qid"]]["points"]] if item["kind"] == "tech" else None

    t0 = time.perf_counter()
    turn = conductor.llm_turn(state, item, nxt["plan"], minutes_left(state, now), rubric, follow_left) \
        if s.gemini_api_key else None
    if turn is None:
        turn = _fallback_eval(item)
        if turn["action"] == "follow_up" and follow_left <= 0:
            turn["action"] = "next"
    turn["eval_ms"] = round((time.perf_counter() - t0) * 1000, 1)

    if turn["action"] == "follow_up" and turn.get("say"):
        item["follow_ups"] += 1
        item["last_eval"] = turn
        state["transcript"].append({"role": "interviewer", "text": turn["say"], "phase": state["phase"]})
        return [{"type": "question", "text": turn["say"], "phase": state["phase"], "follow_up": True}]

    _record(state, item, turn)
    spoken = turn.get("say") if turn.get("mode") == "gemini" else None
    return _commit_next(state, nxt, spoken, now)


def _record(state, item, ev):
    if item["kind"] not in ("intro", "resume", "tech"):
        return
    q = all_questions().get(item.get("qid") or "", {})
    missed = [p["p"] for i, p in enumerate(q.get("points", [])) if i not in ev.get("covered", [])]
    state["results"].append({"kind": item["kind"], "prompt": item["prompt"], "topic": q.get("topic"),
                             "score": ev.get("score"), "feedback": ev.get("feedback", ""), "missed": missed,
                             "mode": ev.get("mode"), "eval_ms": ev.get("eval_ms")})


def provide_resume(state, resume_text: str | None, now=None) -> list[dict]:
    now = now or time.time()
    if not state["current"] or state["current"]["kind"] != "resume_request":
        return [{"type": "error", "text": "A resume has not been requested right now."}]
    state["resume_text"] = resume_text
    ack = "Thanks, I have your resume. " if resume_text else "No problem, let's continue without it. "
    msgs = _commit_next(state, _next_item(state, now), None, now)
    for m in msgs:
        if m["type"] == "question":
            m["text"] = ack + m["text"]
            state["transcript"][-1]["text"] = m["text"]
            break
    return msgs


def skip(state, now=None) -> list[dict]:
    now = now or time.time()
    if state["done"]:
        return []
    item = state["current"]
    if item["kind"] == "resume_request":
        return provide_resume(state, None, now)
    if item["kind"] in ("resume", "tech"):
        _record(state, item, {"score": 0, "feedback": "Skipped.", "mode": "skip"})
    return _commit_next(state, _next_item(state, now), None, now)


def end(state, now=None) -> list[dict]:
    state["done"] = True
    state["phase"] = "done"
    return [{"type": "scorecard", "data": scorecard(state, now)}]


def scorecard(state, now=None) -> dict:
    now = now or time.time()
    res = state["results"]
    scored = [r for r in res if r["score"] is not None]
    by_topic = defaultdict(list)
    for r in scored:
        by_topic[r["topic"] or ("Resume / projects" if r["kind"] == "resume" else "Other")].append(r["score"])
    topics = {t: round(sum(v) / len(v), 1) for t, v in by_topic.items()}
    intro = next((r for r in res if r["kind"] == "intro"), None)
    evals = [r["eval_ms"] for r in res if r.get("eval_ms")]
    study = [f"{r['topic']}: {m}" for r in res if r["kind"] == "tech" for m in r["missed"]]
    return {
        "overall": round(sum(r["score"] for r in scored) / len(scored), 1) if scored else 0,
        "topics": topics,
        "communication": intro["feedback"] if intro else "There was no intro.",
        "resume_discussed": bool(state["resume_text"]),
        "questions": [{"kind": r["kind"], "question": r["prompt"], "score": r["score"], "feedback": r["feedback"],
                       "missed": r["missed"], "mode": r["mode"]} for r in res],
        "study_list": study[:12],
        "strongest": max(topics, key=topics.get) if topics else None,
        "weakest": min(topics, key=topics.get) if topics else None,
        "minutes_used": round(min(state["duration_min"], (now - state["started"]) / 60), 1),
        "duration_min": state["duration_min"],
        "avg_eval_ms": round(sum(evals) / len(evals), 1) if evals else None,
    }
