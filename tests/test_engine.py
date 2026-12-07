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
GOOD_INDEX = "Index ek B-tree data structure hai, isse full table scan nahi karna padta, lekin insert aur write slow ho jaate hain."
LONG = " ".join(["maine is project mein celery aur redis use kiya, retries aur idempotency handle ki"] * 4)


def test_question_bank_is_valid():
    qs = bank.all_questions()
    assert len(qs) >= 20
    for q in qs.values():
        assert q["level"] in bank.LEVELS and q["points"] and all(p["k"] for p in q["points"])


def test_offline_keyword_eval():
    q = bank.all_questions()["dbms-1"]
    assert evaluate(q, [GOOD_INDEX])["score"] == 10
    assert evaluate(q, ["pata nahi"])["score"] <= 2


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
    assert "Namaste Rajan" in out[0]["text"] and out[-1]["type"] == "question" and st["phase"] == "intro"
    out = engine.answer(st, "Main Rajan hoon, 4 saal se backend developer hoon, Python aur Django mein kaam karta hoon "
                            "aur ab remote role dhoondh raha hoon jahan scale wali problems hon.", now=T0 + 60)
    assert out[-1]["type"] == "request_resume" and st["phase"] == "resume"
    out = engine.provide_resume(st, scrub(RESUME) if with_resume else None, now=T0 + 90)
    return st, out


def test_real_interview_flow_offline():
    st, out = run_offline_interview()
    q = out[-1]
    assert q["type"] == "question" and q["phase"] == "resume" and "multi-tenant" in q["text"]
    assert q["text"].startswith("Thanks, resume mil gaya.")
    out = engine.answer(st, "haan wo maine banaya", now=T0 + 120)  # short -> follow-up
    assert out[0].get("follow_up") is True
    out = engine.answer(st, LONG, now=T0 + 200)  # follow-up used -> next
    # 15 min => 1 resume question, then technical
    assert out[-1]["phase"] == "tech" and out[-1]["text"].startswith("Ab thode core concepts")
    while st["phase"] == "tech":
        out = engine.answer(st, GOOD_INDEX, now=T0 + 300)
    assert out[-1]["phase"] == "candidate_q"
    out = engine.answer(st, "Team kitni badi hai?", now=T0 + 600)
    assert st["done"] and out[-1]["type"] == "scorecard"
    card = out[-1]["data"]
    kinds = [q["kind"] for q in card["questions"]]
    assert kinds[0] == "intro" and "resume" in kinds and "tech" in kinds
    assert card["resume_discussed"] and card["duration_min"] == 15 and card["communication"]


def test_no_resume_goes_to_technical():
    st, out = run_offline_interview(with_resume=False)
    assert out[-1]["phase"] == "tech" and out[-1]["text"].startswith("Koi baat nahi")


def test_typed_short_reply_to_resume_request_means_skip():
    st = engine.new_state(15, ["OS"], "mid", "R", now=T0)
    engine.start(st)
    engine.answer(st, "Hello main R hoon backend dev", now=T0 + 30)
    out = engine.answer(st, "resume nahi hai abhi", now=T0 + 40)
    assert st["resume_text"] is None and out[-1]["phase"] == "tech"


def test_time_limit_moves_to_wrap_up():
    st, out = run_offline_interview(duration=10)
    out = engine.answer(st, LONG, now=T0 + 11 * 60)  # time over
    assert out[-1]["phase"] == "candidate_q" and "Time almost" in out[-1]["text"]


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
        {"score": 15, "covered": [0, 9], "feedback": "Accha", "action": "follow_up", "say": "Achha! Writes pe kya asar padta hai?"}))
    out = engine.answer(st, "B-tree hota hai", now=T0 + 100)
    assert out[0]["follow_up"] and out[0]["text"] == "Achha! Writes pe kya asar padta hai?"
    respx.post(url__regex=r".*generateContent").mock(return_value=gemini_reply(
        {"score": 15, "covered": [0, 9], "feedback": "Accha", "action": "follow_up", "say": "Theek hai, aapke koi sawaal?"}))
    out = engine.answer(st, "writes slow", now=T0 + 160)  # follow-ups exhausted -> forced 'next'
    assert out[-1]["phase"] == "candidate_q" and out[-1]["text"] == "Theek hai, aapke koi sawaal?"
    r = st["results"][-1]
    assert r["score"] == 10 and r["mode"] == "gemini"  # clamped, bad index dropped below
    assert r["missed"] == [p["p"] for p in bank.all_questions()["dbms-1"]["points"][1:]]


@respx.mock
def test_busy_primary_model_uses_fallback(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "gemini_api_key", "fake")
    primary = respx.post(url__regex=rf".*{s.gemini_model}:generateContent").mock(return_value=httpx.Response(503))
    backup = respx.post(url__regex=rf".*{s.gemini_fallback_model}:generateContent").mock(
        return_value=gemini_reply({"say": "Achha, aapke resume mein dekha ki aapne sync service banayi..."}))
    st, out = run_offline_interview()
    assert primary.called and backup.called and out[-1]["text"].startswith("Thanks, resume mil gaya. Achha")


@respx.mock
def test_gemini_down_falls_back_to_offline(monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "fake")
    respx.post(url__regex=r".*generateContent").mock(return_value=httpx.Response(429))
    st, out = run_offline_interview()
    assert "multi-tenant" in out[-1]["text"]  # template resume question
