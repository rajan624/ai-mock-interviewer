import httpx
import respx

from interviewer import bank, engine
from interviewer.config import get_settings
from interviewer.evaluator import evaluate

Q = bank.all_questions()["dbms-1"]
GOOD = "Index ek B-tree data structure hai, isse full table scan nahi karna padta, lekin insert aur write slow ho jaate hain."


def test_question_bank_is_valid():
    qs = bank.all_questions()
    assert len(qs) >= 20
    for q in qs.values():
        assert q["level"] in bank.LEVELS and q["points"] and all(p["k"] for p in q["points"])
    assert {"DBMS", "OS", "CN", "OOPS", "System Design"} <= set(bank.topics())


def test_pick_spreads_across_topics_and_respects_level():
    ids = bank.pick(["DBMS", "OS"], "junior", 4, seed=1)
    qs = [bank.all_questions()[i] for i in ids]
    assert len(set(ids)) == len(ids) == 4
    assert {q["topic"] for q in qs} == {"DBMS", "OS"}
    assert all(q["level"] == "junior" for q in qs)


def test_offline_eval_good_vs_weak():
    good, weak = evaluate(Q, [GOOD]), evaluate(Q, ["pata nahi"])
    assert good["score"] == 10 and good["follow_up"] is None and good["mode"] == "keywords"
    assert weak["score"] <= 2 and weak["follow_up"]


def test_follow_up_then_next_question():
    st = engine.new_state(["dbms-1", "os-1"], ["DBMS", "OS"], "mid")
    out = engine.start(st)
    assert out[-1]["type"] == "question" and out[-1]["index"] == 1
    out = engine.answer(st, "index se query fast hoti hai")  # weak -> follow-up on same question
    assert out[0]["follow_up"] is True and out[0]["index"] == 1
    out = engine.answer(st, "kyunki b-tree use hota hai aur full scan bachta hai")  # max 1 follow-up -> move on
    assert out[-1]["type"] == "question" and out[-1]["index"] == 2
    # both answers to Q1 count together
    assert st["results"]["dbms-1"]["score"] == 7


def test_finish_gives_scorecard():
    st = engine.new_state(["dbms-1"], ["DBMS"], "mid")
    engine.start(st)
    out = engine.answer(st, GOOD)
    card = out[-1]["data"]
    assert st["done"] and out[-1]["type"] == "scorecard"
    assert card["overall"] == 10 and card["topics"] == {"DBMS": 10} and card["study_list"] == []


def test_skip_scores_zero_and_lists_gaps():
    st = engine.new_state(["os-1"], ["OS"], "mid")
    engine.start(st)
    card = engine.skip(st)[-1]["data"]
    assert card["overall"] == 0 and len(card["study_list"]) == 3


@respx.mock
def test_gemini_eval_used_and_validated(monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "fake")
    body = '{"covered": [0, 2, 9], "score": 14, "feedback": "Accha", "follow_up": "Write pe asar kyun?"}'
    respx.post(url__regex=r".*generateContent").mock(
        return_value=httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": body}]}}]}))
    ev = evaluate(Q, ["kuch bhi"])
    assert ev["mode"] == "gemini" and ev["covered"] == [0, 2]  # bad index 9 dropped
    assert ev["score"] == 10 and ev["follow_up"] == "Write pe asar kyun?"  # clamped


@respx.mock
def test_gemini_quota_error_falls_back(monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "fake")
    respx.post(url__regex=r".*generateContent").mock(return_value=httpx.Response(429))
    assert evaluate(Q, [GOOD])["mode"] == "keywords"


def test_state_is_json_serialisable():
    import json
    st = engine.new_state(["dbms-1"], ["DBMS"], "mid")
    engine.start(st)
    engine.answer(st, "test answer here")
    assert json.loads(json.dumps(st)) == st


def test_end_early_only_counts_asked_questions():
    st = engine.new_state(["dbms-1", "os-1", "cn-1"], ["DBMS", "OS", "CN"], "mid")
    engine.start(st)
    engine.answer(st, GOOD)  # Q1 strong -> moves to Q2
    card = engine.scorecard(st)
    assert [q["id"] for q in card["questions"]] == ["dbms-1", "os-1"]
