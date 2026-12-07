"""Interview state machine. Pure Python + JSON-serialisable state, so it can live in Redis
and be resumed by any server process (e.g. after a WebSocket reconnect).

    ASK question -> receive answer -> evaluate
        weak answer and follow-ups left -> ASK follow-up (same question)
        else -> next question, or FINISH with a scorecard
"""
import time
from collections import defaultdict

from interviewer.bank import all_questions
from interviewer.config import get_settings
from interviewer.evaluator import evaluate

INTRO = "Namaste! Main aapka interviewer hoon. {n} sawaal honge: {topics}. Aaram se, apne words mein jawab dijiye. Pehla sawaal:"


def new_state(question_ids: list[str], topics: list[str], level: str) -> dict:
    return {"qids": question_ids, "topics": topics, "level": level, "idx": 0, "follow_ups": 0,
            "answers": [], "results": {}, "transcript": [], "done": False, "started": time.time()}


def _q(state) -> dict:
    return all_questions()[state["qids"][state["idx"]]]


def _ask(state, text: str, follow_up: bool) -> dict:
    q = _q(state)
    state["transcript"].append({"role": "interviewer", "qid": q["id"], "text": text, "follow_up": follow_up})
    return {"type": "question", "text": text, "topic": q["topic"], "index": state["idx"] + 1,
            "total": len(state["qids"]), "follow_up": follow_up}


def start(state) -> list[dict]:
    intro = INTRO.format(n=len(state["qids"]), topics=", ".join(state["topics"]))
    return [{"type": "say", "text": intro}, _ask(state, _q(state)["q"], False)]


def _advance(state) -> list[dict]:
    state["idx"] += 1
    state["follow_ups"] = 0
    state["answers"] = []
    if state["idx"] >= len(state["qids"]):
        state["done"] = True
        return [{"type": "say", "text": "Bas itna hi. Shukriya! Aapka scorecard ready hai."},
                {"type": "scorecard", "data": scorecard(state)}]
    return [{"type": "say", "text": "Theek hai, agla sawaal."}, _ask(state, _q(state)["q"], False)]


def answer(state, text: str) -> list[dict]:
    if state["done"]:
        return [{"type": "error", "text": "Interview khatam ho chuka hai."}]
    text = text.strip()[:4000]
    q = _q(state)
    state["answers"].append(text)
    state["transcript"].append({"role": "candidate", "qid": q["id"], "text": text})
    t0 = time.perf_counter()
    ev = evaluate(q, state["answers"])
    ev["eval_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    state["results"][q["id"]] = ev  # latest evaluation covers all answers to this question
    if ev["follow_up"] and ev["score"] < 8 and state["follow_ups"] < get_settings().max_follow_ups:
        state["follow_ups"] += 1
        return [_ask(state, ev["follow_up"], True)]
    return _advance(state)


def skip(state) -> list[dict]:
    if state["done"]:
        return []
    q = _q(state)
    state["results"].setdefault(q["id"], {"covered": [], "score": 0, "feedback": "Skip kiya.", "mode": "skip"})
    return _advance(state)


def scorecard(state) -> dict:
    bank = all_questions()
    per_q, by_topic = [], defaultdict(list)
    study = []
    asked = state["qids"][: min(state["idx"] + 1, len(state["qids"]))]  # "End" early: unasked ones don't count
    for qid in asked:
        q = bank[qid]
        r = state["results"].get(qid, {"covered": [], "score": 0, "feedback": "Jawab nahi diya.", "mode": "none"})
        missed = [p["p"] for i, p in enumerate(q["points"]) if i not in r["covered"]]
        per_q.append({"id": qid, "topic": q["topic"], "question": q["q"], "score": r["score"],
                      "feedback": r["feedback"], "missed": missed, "mode": r.get("mode")})
        by_topic[q["topic"]].append(r["score"])
        study += [f"{q['topic']}: {m}" for m in missed]
    topics = {t: round(sum(s) / len(s), 1) for t, s in by_topic.items()}
    overall = round(sum(x["score"] for x in per_q) / len(per_q), 1) if per_q else 0
    evals = [r["eval_ms"] for r in state["results"].values() if r.get("eval_ms") is not None]
    return {"overall": overall, "topics": topics, "questions": per_q, "study_list": study[:12],
            "strongest": max(topics, key=topics.get) if topics else None,
            "weakest": min(topics, key=topics.get) if topics else None,
            "avg_eval_ms": round(sum(evals) / len(evals), 1) if evals else None}
