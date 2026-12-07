"""Scores an answer against the question's key points.

Gemini mode: the LLM judges which key points the candidate covered (semantic, handles Hinglish),
gives a 0-10 score, a short Hinglish feedback line and an optional follow-up question.
Offline mode (no key / LLM error): keyword matching on each key point. Less smart, fully
deterministic, so tests and demos run without any API.
"""
from interviewer.llm import gemini_json

PROMPT = """You are a friendly but strict senior engineer taking a technical interview in Hinglish
(Hindi in Latin script mixed with English, like Indian developers speak).

Question: {q}
Key points a good answer covers (indexed):
{points}

Candidate's answer(s) so far for this question:
{answers}

Return ONLY JSON:
{{"covered": [indices of key points clearly covered],
  "score": integer 0-10 (technical correctness + coverage; wrong statements reduce it),
  "feedback": "one short Hinglish line: what was good, what was missing",
  "follow_up": "one short Hinglish follow-up question that probes the biggest gap WITHOUT revealing the answer, or null if the answer is already strong"}}"""


def _keyword_eval(question: dict, answers: list[str]) -> dict:
    text = " ".join(answers).lower()
    covered = [i for i, p in enumerate(question["points"]) if any(k in text for k in p["k"])]
    n = len(question["points"])
    score = round(10 * len(covered) / n) if n else 0
    if len(text.split()) < 5:
        score = min(score, 2)  # one-word answers do not get credit
    missed = [question["points"][i]["p"] for i in range(n) if i not in covered]
    follow = None
    if missed and score < 8:
        follow = "Theek hai. Isme koi important point abhi miss ho raha hai, thoda aur detail mein ek example ke saath samjhao?"
    feedback = "Accha jawab, main points cover hue." if not missed else f"{len(covered)}/{n} key points cover hue."
    return {"covered": covered, "score": score, "feedback": feedback, "follow_up": follow, "mode": "keywords"}


def evaluate(question: dict, answers: list[str]) -> dict:
    points = "\n".join(f"{i}. {p['p']}" for i, p in enumerate(question["points"]))
    ans = "\n".join(f"- {a}" for a in answers)
    out, ms = gemini_json(PROMPT.format(q=question["q"], points=points, answers=ans))
    n = len(question["points"])
    if isinstance(out, dict) and isinstance(out.get("score"), (int, float)):
        covered = sorted({int(i) for i in out.get("covered", []) if str(i).isdigit() and int(i) < n})
        fu = out.get("follow_up")
        return {"covered": covered, "score": max(0, min(10, int(out["score"]))),
                "feedback": str(out.get("feedback", ""))[:300],
                "follow_up": fu.strip()[:300] if isinstance(fu, str) and fu.strip() else None,
                "mode": "gemini", "llm_ms": round(ms, 1)}
    res = _keyword_eval(question, answers)
    res["llm_ms"] = round(ms, 1) if ms else None
    return res
