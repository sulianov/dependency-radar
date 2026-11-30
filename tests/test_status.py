"""Weekly diff, status input, validator, and the model -> retry -> template path.

The model is replaced by a fake client that returns scripted drafts, so these
tests need no API key and no network.
"""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from radar import config, model, rules, validate
from radar import status as st
from radar.diff import diff

ROOT = Path(__file__).resolve().parents[1]
ORG, CFG = config.load_org(), config.load_rules()
PROGRAMS = config.programs(ORG)


def res(week):
    return rules.evaluate(model.load(ROOT / "data" / f"issues_week{week}.json"), PROGRAMS, CFG)


@pytest.fixture(scope="module")
def weeks():
    return {w: res(w) for w in (1, 2, 3, 4)}


@pytest.fixture(scope="module")
def inp4(weeks):
    return st.build_input(weeks[4], weeks[3], ORG, CFG)


class FakeClient:
    """Returns the scripted replies in order and records every request. A dict is a
    write_status call with that draft; TEXT is a reply with no tool call; REFUSE is a refusal."""

    TEXT, REFUSE = "text", "refuse"

    def __init__(self, *drafts, fail=None):
        self.drafts, self.fail, self.calls = list(drafts), fail, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(copy.deepcopy(kw))
        if self.fail:
            raise self.fail
        d = self.drafts.pop(0)
        model = kw["model"]
        if d == self.REFUSE:
            return SimpleNamespace(content=[], stop_reason="refusal", model=model)
        if d == self.TEXT:
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="Here is the status...")],
                                   stop_reason="end_turn", model=model)
        return SimpleNamespace(content=[SimpleNamespace(type="tool_use", id=f"tu{len(self.calls)}",
                                                        name="write_status", input=d)],
                               stop_reason="tool_use", model=model)


# ---------------------------------------------------------------- diff
def test_diff_week1_to_2(weeks):
    d = diff(weeks[1], weeks[2])
    assert ("EVT-218", "IAM-366") in d["new_links"]
    core = next(m for m in d["date_moves"] if m["key"] == "CORE-127" and m["field"] == "due")
    assert (core["from"], core["to"], core["business_days"]) == ("2027-02-12", "2027-02-24", 8)
    assert {"R2::CORE-127+API-316", "R4::EVT-218+IAM-366"} <= set(d["flags_new"])
    assert d["forecast"]["P2"]["slack_from"] == 13 and d["forecast"]["P2"]["slack_to"] == 5


def test_diff_week2_to_3_catches_reestimate_and_replan(weeks):
    d = diff(weeks[2], weeks[3])
    assert {"key": "ENG-268", "from": 3.0, "to": 8.0} in d["reestimates"]
    starts = {m["key"] for m in d["date_moves"] if m["field"] == "start"}
    assert "ONB-300" in starts and "ENG-268" not in starts
    assert "R3::P1" in d["flags_new"]


def test_diff_first_run(weeks):
    assert diff(None, weeks[1])["first_run"] is True


# ---------------------------------------------------------------- input
def test_input_is_rules_output_not_ticket_text(weeks, inp4):
    text = validate.dump(inp4)
    summaries = [i.summary for i in weeks[4].snapshot.issues.values()]
    assert not any(s in text for s in summaries)


def test_input_ranks_and_assigns_deciders(inp4):
    assert [g["id"] for g in inp4["top_risks"]] == ["CORE-127", "DATA-377", "ENG-268"]
    assert inp4["top_risks"][0]["decider"] == "Aisha Rahman (Core Services)"
    assert [g["id"] for g in inp4["also_high"]] == ["EVT-218"]
    assert inp4["also_high"][0]["decider"] == "Nora Fitzgerald (Events and Webhooks) and Sofia Petrova (Identity and Access)"
    assert {p["id"]: p["status"] for p in inp4["programs"]} == {"P1": "Red", "P2": "Red", "P3": "Red"}


def test_program_status_week1(weeks):
    inp = st.build_input(weeks[1], None, ORG, CFG)
    assert {p["id"]: p["status"] for p in inp["programs"]} == {"P1": "Amber", "P2": "Red", "P3": "Amber"}


# ---------------------------------------------------------------- template
@pytest.mark.parametrize("week", [1, 2, 3, 4])
def test_template_passes_validation(weeks, week):
    inp = st.build_input(weeks[week], weeks.get(week - 1), ORG, CFG)
    assert validate.validate(inp, st.template(inp), ORG) == []


# ---------------------------------------------------------------- validator
def good(inp):
    return st.template(inp)


def errs(inp, mutate):
    d = copy.deepcopy(good(inp))
    mutate(d)
    return validate.validate(inp, d, ORG)


def test_validator_accepts_reworded_draft(inp4):
    def m(d):
        d["risks"][0]["what"] = "CORE-127 lands Feb 24, but API-316 was meant to start Feb 15."
        d["risks"][0]["ask"] = "Decide today whether CORE-127 is pulled in or API-316 moves."
    assert errs(inp4, m) == []


@pytest.mark.parametrize("mutate,expect", [
    (lambda d: d["risks"][0].update(what="CORE-127 and CORE-999 slip."), "invented issue key CORE-999"),
    (lambda d: d["risks"][0].update(ask="Land CORE-127 by Feb 19."), "date Feb 19 is not in the input"),
    (lambda d: d["risks"][1].update(what="DATA-377 has been quiet for 11 business days."), "number 11 is not in the input"),
    (lambda d: d["risks"][0].update(ask="Ask Chen Wei to step in on CORE-127."), "mentions Chen Wei"),
    (lambda d: d["risks"][0].update(what="A minor overlap on CORE-127."), "softens a High risk: 'minor'"),
    (lambda d: d.update(headline="Things are on track overall."), "softens a High risk: 'on track'"),
    (lambda d: d["risks"][2].update(what="The program is late."), "must cite at least one of its issue keys"),
    (lambda d: d.update(also="One more cycle to look at."), "High risk EVT-218 is not mentioned"),
    (lambda d: d.update(also=None), "also is empty"),
    (lambda d: d["risks"].reverse(), "risks must be"),
    (lambda d: d["programs"][0]["lines"].pop(), "needs exactly 3 lines"),
    (lambda d: d["risks"][0].update(what="CORE-127 " + "really " * 120), "digest is"),
])
def test_validator_rejects(inp4, mutate, expect):
    assert any(expect in e for e in errs(inp4, mutate)), errs(inp4, mutate)


def test_validator_allows_negative_slack_numbers(inp4):
    def m(d):
        d["programs"][0]["lines"][0] = "Slack is -3 business days against Mar 18."
    assert errs(inp4, m) == []


# ---------------------------------------------------------------- model path
def test_model_draft_accepted(weeks, inp4):
    draft = good(inp4)
    draft["headline"] = "Three programs red; Scoring v2 is 3 business days past target."
    out = st.write_status(weeks[4], weeks[3], ORG, CFG, client=FakeClient(draft), model_name="fake")
    assert out["source"] == "model" and out["model"] == "fake"
    assert out["attempts"] == [{"attempt": 1, "errors": [], "served_by": "fake", "invented_keys": []}]
    assert "Three programs red" in out["markdown"]


def test_invalid_draft_retried_with_validator_feedback(weeks, inp4):
    bad = copy.deepcopy(good(inp4))
    bad["risks"][0]["what"] = "CORE-127 is blocked by CORE-901."
    fixed = good(inp4)
    client = FakeClient(bad, fixed)
    out = st.write_status(weeks[4], weeks[3], ORG, CFG, client=client, model_name="fake")
    assert out["source"] == "model"
    assert out["attempts"][0]["invented_keys"] == ["CORE-901"]
    feedback = client.calls[1]["messages"][-1]["content"][0]
    assert feedback["type"] == "tool_result" and feedback["is_error"] and "CORE-901" in feedback["content"]


def test_two_bad_drafts_fall_back_to_template(weeks, inp4):
    bad = copy.deepcopy(good(inp4))
    bad["headline"] = "Minor wobbles, all green."
    out = st.write_status(weeks[4], weeks[3], ORG, CFG, client=FakeClient(bad, bad), model_name="fake")
    assert out["source"] == "template" and len(out["attempts"]) == 2
    assert out["draft"] == st.template(inp4)


def test_api_failure_falls_back_to_template(weeks):
    out = st.write_status(weeks[4], weeks[3], ORG, CFG, client=FakeClient(fail=RuntimeError("503")), model_name="x")
    assert out["source"] == "template" and "model call failed" in out["attempts"][0]["errors"][0]


def test_no_client_uses_template(weeks):
    out = st.write_status(weeks[1], None, ORG, CFG)
    assert out["source"] == "template" and out["attempts"] == []


def test_model_request_carries_only_the_input(weeks, inp4):
    client = FakeClient(good(inp4))
    st.write_status(weeks[4], weeks[3], ORG, CFG, client=client, model_name="fake")
    call = client.calls[0]
    assert json.loads(call["messages"][0]["content"]) == json.loads(validate.dump(inp4))
    # current models reject forced tool choice: auto + a strict tool + the prompt asks for the call
    assert call["tool_choice"] == {"type": "auto"}
    tool = call["tools"][0]
    assert tool["name"] == "write_status" and tool["strict"] is True
    assert call["fallbacks"] == "default" and call["betas"] == [st.FALLBACK_BETA]
    assert call["output_config"] == {"effort": st.EFFORT} and call["max_tokens"] >= 16000

    def closed(schema):
        if schema.get("type") == "object":
            assert schema["additionalProperties"] is False and set(schema["required"]) == set(schema["properties"])
            for v in schema["properties"].values():
                closed(v)
        for v in schema.get("anyOf", []):
            closed(v)
        if "items" in schema:
            closed(schema["items"])
    closed(tool["input_schema"])


def test_reply_without_tool_call_is_retried(weeks, inp4):
    client = FakeClient(FakeClient.TEXT, good(inp4))
    out = st.write_status(weeks[4], weeks[3], ORG, CFG, client=client, model_name="fake")
    assert out["source"] == "model" and len(out["attempts"]) == 2
    assert "no write_status call" in out["attempts"][0]["errors"][0]
    assert "write_status" in client.calls[1]["messages"][-1]["content"]


def test_refusal_falls_back_to_template(weeks, inp4):
    out = st.write_status(weeks[4], weeks[3], ORG, CFG, client=FakeClient(FakeClient.REFUSE), model_name="fake")
    assert out["source"] == "template" and out["attempts"][0]["errors"] == ["model refused the request"]


@pytest.mark.parametrize("attrs,expected", [
    ({}, False), ({"api_key": "k"}, True), ({"auth_token": "t"}, True), ({"credentials": object()}, True)])
def test_client_from_env_needs_resolved_credentials(monkeypatch, attrs, expected):
    import anthropic

    class Fake:
        def __init__(self):
            self.api_key = self.auth_token = self.credentials = None
            for k, v in attrs.items():
                setattr(self, k, v)
    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    assert (st.client_from_env() is not None) == expected


def test_eval_passes_on_template():
    from radar import eval as ev
    summary = ev.run()["summary"]
    assert summary["passed"] and summary["c_invented_keys_shipped"] == 0


def test_also_line_prefix_not_doubled(inp4):
    from radar import render
    draft = {**st.template(inp4), "also": "Also High: EVT-218 and IAM-366 block each other."}
    assert "Also high: EVT-218 and IAM-366" in render.digest(inp4, draft)
    assert "Also high: Also" not in render.digest(inp4, draft)


def test_slack_in_words():
    from radar.render import slack_words
    assert slack_words(-3) == "3 business days past target"
    assert slack_words(-1) == "1 business day past target"
    assert slack_words(0) == "on target, no buffer"
    assert slack_words(5) == "5 business days to spare"
    assert slack_words(None) == "no forecast"
