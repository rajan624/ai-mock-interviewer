import json

import httpx
import respx

from interviewer import bank, engine
from interviewer.config import get_settings
from interviewer.evaluator import evaluate
from interviewer.resume import project_lines, scrub
from tests.pdfutil import RESUME_LINES

T0 = 1_000_000.0
RESUME = "\n".join(RESUME_LINES)
GOOD_INDEX = "An index is a B-tree data structure, so we avoid a full table scan, but insert and write become slower."
LONG = " ".join(["in this project I used celery and redis and handled retries and idempotency"] * 4)


def test_question_bank_is_valid():
    qs = bank.all_questions()
    assert len(qs) >= 20
    for q in qs.values():
        assert q["level"] in bank.LEVELS and q["points"] and all(p["k"] for p in q["points"])


def test_offline_keyword_eval():
    q = bank.all_questions()["dbms-1"]
    assert evaluate(q, [GOOD_INDEX])["score"] == 10
    assert evaluate(q, ["no idea"])["score"] <= 2


def test_scrub_removes_contact_details():
    s = scrub(RESUME + "\nlinkedin.com/in/rajan https://github.com/rajan")
    assert "example.com" not in s and "98765" not in s and "github.com" not in s
    assert "[email]" in s and "[phone]" in s and "Celery" in s


def test_project_lines_offline():
    lines = project_lines(RESUME)
    assert lines and lines[0].startswith("Built a multi-tenant")


def run_offline_interview(duration=15, with_resume=True):
    st = engine.new_state(duration, ["DBMS"], "junior", "Rajan", now=T0)
    out = engine.start(st)
    assert "Hello Rajan" in out[0]["text"] and out[-1]["type"] == "question" and st["phase"] == "intro"
    out = engine.answer(st, "I am Rajan, a backend developer for 4 years, working in Python and Django, "
                            "and now looking for a remote role with problems at scale.", now=T0 + 60)
    assert out[-1]["type"] == "request_resume" and st["phase"] == "resume"
    out = engine.provide_resume(st, scrub(RESUME) if with_resume else None, now=T0 + 90)
    return st, out


def test_real_interview_flow_offline():
    st, out = run_offline_interview()
    q = out[-1]
    assert q["type"] == "question" and q["phase"] == "resume" and "multi-tenant" in q["text"]
    assert q["text"].startswith("Thanks, I have your resume.")
    out = engine.answer(st, "yes I built that", now=T0 + 120)  # short -> follow-up
    assert out[0].get("follow_up") is True
    out = engine.answer(st, LONG, now=T0 + 200)  # follow-up used -> next
    # 15 min => 1 resume question, then technical
    assert out[-1]["phase"] == "tech" and out[-1]["text"].startswith("Let's move on to some core concepts")
    while st["phase"] == "tech":
        out = engine.answer(st, GOOD_INDEX, now=T0 + 300)
    assert out[-1]["phase"] == "candidate_q"
    out = engine.answer(st, "How big is the team?", now=T0 + 600)
    assert st["done"] and out[-1]["type"] == "scorecard"
    card = out[-1]["data"]
    kinds = [q["kind"] for q in card["questions"]]
    assert kinds[0] == "intro" and "resume" in kinds and "tech" in kinds
    assert card["resume_discussed"] and card["duration_min"] == 15 and card["communication"]


def test_no_resume_goes_to_technical():
    st, out = run_offline_interview(with_resume=False)
    assert out[-1]["phase"] == "tech" and out[-1]["text"].startswith("No problem")


def test_typed_short_reply_to_resume_request_means_skip():
    st = engine.new_state(15, ["OS"], "mid", "R", now=T0)
    engine.start(st)
    engine.answer(st, "Hello I am R, a backend dev", now=T0 + 30)
    out = engine.answer(st, "no resume right now", now=T0 + 40)
    assert st["resume_text"] is None and out[-1]["phase"] == "tech"


def test_time_limit_moves_to_wrap_up():
    st, out = run_offline_interview(duration=10)
    out = engine.answer(st, LONG, now=T0 + 11 * 60)  # time over
    assert out[-1]["phase"] == "candidate_q" and "almost out of time" in out[-1]["text"]


def test_chosen_interviewer_introduces_themselves():
    st = engine.new_state(10, ["OS"], "mid", "Rajan", now=T0, interviewer="Rahul")
    assert "I am Rahul" in engine.start(st)[0]["text"]


def test_duration_scales_questions():
    short, long_ = engine.new_state(10, ["DBMS", "OS"], "mid", "x"), engine.new_state(45, ["DBMS", "OS"], "mid", "x")
    assert len(long_["tech_qids"]) > len(short["tech_qids"]) and long_["resume_target"] > short["resume_target"]


def test_state_is_json_serialisable():
    st, _ = run_offline_interview()
    assert json.loads(json.dumps(st)) == st


def gemini_reply(payload: dict):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]})


@respx.mock
def test_gemini_conducts_and_its_output_is_validated(monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "fake")
    st = engine.new_state(15, ["DBMS"], "mid", "Rajan", now=T0)
    st["tech_qids"] = ["dbms-1"]
    engine.start(st)
    engine.answer(st, "intro " * 30, now=T0 + 30) if False else None
    # jump straight to the technical item
    engine._commit_next(st, {"kind": "tech", "qid": "dbms-1", "prompt": "q", "plan": "", "template": "q"})
    respx.post(url__regex=r".*generateContent").mock(return_value=gemini_reply(
        {"score": 15, "covered": [0, 9], "feedback": "Good", "action": "follow_up", "say": "I see. How does it affect writes?"}))
    out = engine.answer(st, "It is a B-tree", now=T0 + 100)
    assert out[0]["follow_up"] and out[0]["text"] == "I see. How does it affect writes?"
    respx.post(url__regex=r".*generateContent").mock(return_value=gemini_reply(
        {"score": 15, "covered": [0, 9], "feedback": "Good", "action": "follow_up", "say": "Okay, any questions for me?"}))
    out = engine.answer(st, "writes slow", now=T0 + 160)  # follow-ups exhausted -> forced 'next'
    assert out[-1]["phase"] == "candidate_q" and out[-1]["text"] == "Okay, any questions for me?"
    r = st["results"][-1]
    assert r["score"] == 10 and r["mode"] == "gemini"  # clamped, bad index dropped below
    assert r["missed"] == [p["p"] for p in bank.all_questions()["dbms-1"]["points"][1:]]


@respx.mock
def test_busy_primary_model_uses_fallback(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "gemini_api_key", "fake")
    primary = respx.post(url__regex=rf".*{s.gemini_model}:generateContent").mock(return_value=httpx.Response(503))
    backup = respx.post(url__regex=rf".*{s.gemini_fallback_model}:generateContent").mock(
        return_value=gemini_reply({"say": "I noticed on your resume that you built a sync service..."}))
    st, out = run_offline_interview()
    assert primary.called and backup.called and out[-1]["text"].startswith("Thanks, I have your resume. I noticed")


@respx.mock
def test_gemini_down_falls_back_to_offline(monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "fake")
    respx.post(url__regex=r".*generateContent").mock(return_value=httpx.Response(429))
    st, out = run_offline_interview()
    assert "multi-tenant" in out[-1]["text"]  # template resume question
