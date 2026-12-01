"""Agent-facing query functions, checked against the planted scenario (seed 42, week 4)."""
import json

import pytest

from radar import tools


def _by_id(items):
    return {x["id"]: x for x in items}


def test_list_risks_has_planted_flags():
    out = tools.list_risks(4)
    ids = {r["id"] for r in out["risks"]}
    assert "R1:stall:DATA-377+ING-117" in ids
    assert "R2::CORE-127+API-316" in ids
    r2 = _by_id(out["risks"])["R2::CORE-127+API-316"]
    assert r2["issue_keys"] == ["CORE-127", "API-316"]
    assert r2["severity"] == "High"
    assert r2["decider"].startswith("Aisha Rahman")
    assert {"API-316", "API-317"} <= set(r2["knock_ons"])
    assert not out["truncated"] and out["returned"] == out["total"]


def test_list_risks_hides_knock_ons_by_default():
    primary = tools.list_risks(4)
    every = tools.list_risks(4, include_knock_ons=True)
    assert all("caused_by" not in r for r in primary["risks"])
    knock = [r for r in every["risks"] if "caused_by" in r]
    assert len(knock) == 6
    assert {r["caused_by"] for r in knock} == {"CORE-127", "DATA-377"}


def test_list_risks_filters():
    high = tools.list_risks(4, severity="high")
    assert high["risks"] and all(r["severity"] == "High" for r in high["risks"])
    p2 = tools.list_risks(4, program="Partner API GA")
    assert p2["filters"]["program"] == "P2"
    assert p2["risks"] and all(r["program"] == "P2" for r in p2["risks"])


def test_program_status_p1_late_on_eng_268():
    progs = _by_id(tools.program_status(4)["programs"])
    p1 = progs["P1"]
    assert p1["slack_bdays"] == -3
    assert p1["slack"] == "3 business days past target"
    assert p1["status"] == "Red"
    assert p1["critical_path"][0] == "ENG-268"
    assert p1["top_risk"]["id"] == "R3::P1"
    assert progs["P2"]["slack_bdays"] == 5 and progs["P3"]["slack_bdays"] == 12


def test_issue_detail_core_127():
    d = tools.issue_detail("core-127", 4)
    assert d["key"] == "CORE-127"
    assert "API-316" in {b["key"] for b in d["blocks"]}
    assert d["on_critical_path_of"] == ["P2"]
    assert {"R2::CORE-127+API-316", "R8:urgent:CORE-127+API-316"} <= {f["id"] for f in d["flags"]}
    assert {f["issue_keys"][0] for f in d["knock_ons_caused"]} == {"API-316", "API-317"}


def test_first_raised_comes_from_earlier_weeks():
    risks = _by_id(tools.list_risks(4)["risks"])
    assert risks["R8:urgent:CORE-127+API-316"]["first_raised"] == {"week": 1, "as_of": "2027-02-01", "warning_days": 10}
    assert risks["R5::INFRA-231+RPT-387"]["first_raised"]["week"] == 1
    assert risks["R2::CORE-127+API-316"]["first_raised"]["week"] == 2
    assert risks["R6::CORE-129+API-318"]["first_raised"]["week"] == 4
    # a week-2 view must not see week 3 or 4
    assert all(r["first_raised"]["week"] <= 2 for r in tools.list_risks(2)["risks"])


def test_issue_detail_history_shows_reestimate():
    hist = tools.issue_detail("ENG-268")["history"]
    assert {"date": "2027-02-10", "field": "points", "from": "3", "to": "8"} in hist
    assert {"date": "2027-02-10", "field": "duedate", "from": "2027-02-17", "to": "2027-02-25",
            "shift_bdays": 6} in hist
    core = tools.issue_detail("CORE-127")["history"]
    assert {"date": "2027-02-05", "field": "duedate", "from": "2027-02-12", "to": "2027-02-24",
            "shift_bdays": 8} in core


def test_what_if_new_flags_have_no_history():
    new = tools.what_if_slip("CORE-127", 6)["new_flags"]
    assert new and all("first_raised" not in f for f in new)


def test_what_if_slip_core_127_five_days():
    out = tools.what_if_slip("CORE-127", 5, 4)
    progs = _by_id(out["programs"])
    p2 = progs["P2"]
    assert (p2["before"]["forecast_end"], p2["before"]["slack_bdays"]) == ("2027-04-02", 5)
    assert (p2["after"]["forecast_end"], p2["after"]["slack_bdays"]) == ("2027-04-09", 0)
    assert p2["changed"] and p2["slip_bdays"] == 5
    for pid, slack in (("P1", -3), ("P3", 12)):
        assert progs[pid]["before"] == progs[pid]["after"]
        assert progs[pid]["after"]["slack_bdays"] == slack and not progs[pid]["changed"]
    r2 = _by_id(out["changed_flags"])["R2::CORE-127+API-316"]
    assert "Mar 3" in r2["after"]["reason"]


def test_what_if_slip_one_more_day_raises_r3():
    out = tools.what_if_slip("CORE-127", 6, 4)
    p2 = _by_id(out["programs"])["P2"]["after"]
    assert p2["slack_bdays"] == -1 and p2["slack"] == "1 business day past target"
    assert "R3::P2" in {f["id"] for f in out["new_flags"]}


def test_what_if_slip_leaves_snapshot_unchanged():
    snap = tools._result(4).snapshot
    due, start = snap.issues["CORE-127"].due, snap.issues["CORE-127"].start
    before = tools.program_status(4)
    tools.what_if_slip("CORE-127", 10, 4)
    assert (snap.issues["CORE-127"].due, snap.issues["CORE-127"].start) == (due, start)
    assert tools.program_status(4) == before


@pytest.mark.parametrize("call, msg", [
    (lambda: tools.issue_detail("NOPE-1"), "unknown issue key"),
    (lambda: tools.what_if_slip("NOPE-1", 5), "unknown issue key"),
    (lambda: tools.program_status(9), "week must be one of"),
    (lambda: tools.list_risks(True), "week must be one of"),
    (lambda: tools.what_if_slip("CORE-127", 0), "business_days must be"),
    (lambda: tools.what_if_slip("CORE-127", 31), "business_days must be"),
    (lambda: tools.list_risks(4, severity="urgent"), "severity must be one of"),
    (lambda: tools.list_risks(4, program="P9"), "unknown program"),
])
def test_bad_input_raises_clear_error(call, msg):
    with pytest.raises(ValueError, match=msg):
        call()


def test_outputs_are_json_safe_for_every_week():
    for week in tools.WEEKS:
        json.dumps([tools.program_status(week), tools.list_risks(week, include_knock_ons=True)])
    json.dumps([tools.issue_detail("DATA-377"), tools.what_if_slip("ENG-268", 3)])
