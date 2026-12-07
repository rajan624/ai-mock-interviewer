"""The AI interviewer's voice: one Gemini call per candidate answer that BOTH evaluates the answer
and writes the interviewer's next line (acknowledge -> follow-up or transition -> next question).
One call instead of two keeps latency down on the free tier.

The engine decides the plan (what comes next, how many follow-ups are allowed, how much time is left);
the LLM only phrases it and judges the answer. If the LLM breaks the plan or fails, templates take over.
"""
from interviewer.config import get_settings
from interviewer.llm import gemini_json

PROMPT = """You are {name}, a friendly but sharp senior software engineer at a product company, taking a
live technical interview in English. Always write in simple, clear English, even if the candidate answers in
Hinglish or another language. {style}Sound like a real human interviewer: short sentences, warm, natural reactions ("I see", "Okay",
"Interesting"), never robotic, never lecture, never reveal the ideal answer. Keep each turn under 60 words.

Interview: {duration} min, {minutes_left:.0f} min left. Candidate name: {candidate}. Level: {level}.
Current phase: {phase}.
{resume_block}
Recent conversation (oldest first):
{history}

What the candidate was just asked:
{current_prompt}
{rubric}
Candidate's answer(s) to it:
{answers}

Follow-ups still allowed on this item: {follow_ups_left}.
Plan if you move on: {next_plan}

Return ONLY JSON:
{{"score": {score_hint},
  "covered": [indices of rubric points clearly covered, [] if no rubric],
  "feedback": "one short English line for the final scorecard (what was good / missing)",
  "action": "follow_up" or "next",
  "say": "your next spoken line: a brief natural reaction to the answer, then EITHER one follow-up question
          probing the biggest gap (only if follow-ups allowed and the answer was weak or vague) OR the plan above"}}"""


FUN_STYLE = ("You appear as an animated character: be friendly and upbeat, with a light, kind joke now and then, "
             "while keeping the questions and scoring serious. ")


def _history(state, n=10):
    lines = []
    for t in state["transcript"][-n:]:
        who = "Interviewer" if t["role"] == "interviewer" else "Candidate"
        lines.append(f"{who}: {t['text'][:400]}")
    return "\n".join(lines) or "(start)"


def llm_turn(state: dict, item: dict, next_plan: str, minutes_left: float, rubric_points: list[str] | None,
             follow_ups_left: int) -> dict | None:
    s = get_settings()
    scored = item["kind"] in ("resume", "tech")
    rubric = ""
    if rubric_points:
        rubric = "Rubric (key points a strong answer covers, indexed):\n" + "\n".join(
            f"{i}. {p}" for i, p in enumerate(rubric_points)) + "\n"
    resume_block = ""
    if state.get("resume_text"):
        resume_block = "Candidate resume (contact details removed):\n" + state["resume_text"][:3500] + "\n"
    out, ms = gemini_json(PROMPT.format(
        name=state.get("interviewer") or s.interviewer_name, duration=state["duration_min"], minutes_left=max(0, minutes_left),
        candidate=state["candidate"], level=state["level"], phase=item["kind"], resume_block=resume_block,
        style=FUN_STYLE if state.get("fun") else "", history=_history(state), current_prompt=item["prompt"], rubric=rubric,
        answers="\n".join(f"- {a}" for a in item["answers"]), follow_ups_left=follow_ups_left,
        next_plan=next_plan,
        score_hint="integer 0-10 for technical correctness and depth" if scored else "null (not scored)",
    ), temperature=0.6)
    if not isinstance(out, dict) or not isinstance(out.get("say"), str) or not out["say"].strip():
        return None
    n = len(rubric_points or [])
    score = out.get("score")
    return {
        "score": max(0, min(10, int(score))) if scored and isinstance(score, (int, float)) else None,
        "covered": sorted({int(i) for i in out.get("covered", []) if str(i).isdigit() and int(i) < n}),
        "feedback": str(out.get("feedback", ""))[:300],
        "action": "follow_up" if out.get("action") == "follow_up" and follow_ups_left > 0 else "next",
        "say": out["say"].strip()[:600],
        "llm_ms": round(ms, 1),
        "mode": "gemini",
    }


RESUME_Q_PROMPT = """You are {name}, a senior engineer interviewing {candidate} in English.
From this resume, pick ONE specific project or work item not yet discussed and ask ONE probing question about
it (their exact role, a hard problem, a trade-off, or numbers). Already discussed: {asked}.
Under 45 words, natural, start with a short bridge like "I noticed on your resume that...".
Resume:
{resume}
Return ONLY JSON: {{"say": "..."}}"""


def llm_resume_question(state: dict, asked: list[str]) -> str | None:
    s = get_settings()
    out, _ = gemini_json(RESUME_Q_PROMPT.format(name=state.get("interviewer") or s.interviewer_name, candidate=state["candidate"],
                                                asked="; ".join(asked) or "nothing yet",
                                                resume=state["resume_text"][:3500]), temperature=0.7)
    if isinstance(out, dict) and isinstance(out.get("say"), str) and out["say"].strip():
        return out["say"].strip()[:400]
    return None
