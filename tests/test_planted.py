"""The radar against the generated scenario: every planted problem caught from
its first week, nothing unexpected flagged, and early warning measurable."""
import json
from pathlib import Path

import pytest

from radar import config, model, rules

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = json.loads((ROOT / "data" / "expected_flags.json").read_text())["flags"]
PROGRAMS = config.programs(config.load_org())
CFG = config.load_rules()
WEEKS = [1, 2, 3, 4]


@pytest.fixture(scope="module")
def results():
    return {w: rules.evaluate(model.load(ROOT / "data" / f"issues_week{w}.json"), PROGRAMS, CFG) for w in WEEKS}


def matches(flag, exp):
    return flag.rule == exp["rule"] and set(exp["issue_keys"]) <= set(flag.issue_keys)


@pytest.mark.parametrize("week", WEEKS)
def test_every_planted_problem_caught_from_its_first_week(results, week):
    for exp in EXPECTED:
        hit = [f for f in results[week].primary if matches(f, exp)]
        assert bool(hit) == (week >= exp["first_week"]), (week, exp["problem"], exp["rule"])


@pytest.mark.parametrize("week", WEEKS)
def test_no_unexpected_flags(results, week):
    live = [e for e in EXPECTED if e["first_week"] <= week]
    for f in results[week].primary:
        assert any(matches(f, e) for e in live), f.reason


@pytest.mark.parametrize("week", WEEKS)
def test_knock_ons_point_at_planted_roots(results, week):
    roots = {e["issue_keys"][0] for e in EXPECTED}
    for f in results[week].flags:
        if f.caused_by:
            assert f.kind == "late_start" and f.caused_by in roots, f.reason


def test_r3_names_the_reestimate(results):
    exp = next(e for e in EXPECTED if e["rule"] == "R3")
    f = next(f for f in results[4].flags if f.rule == "R3")
    assert f.detail["root_cause"] == exp["root_cause"] and f.issue_keys[-1] == exp["chain_end"]


def test_big_blocker_warns_a_week_before_the_date_conflict(results):
    """The early-warning claim, checked: R8 on CORE-127 is up in week 1 with 10 business
    days to spare; the R2 date conflict it predicts only appears in week 2, with 5."""
    r8 = next(f for f in results[1].flags if f.rule == "R8" and f.issue_keys[0] == "CORE-127")
    r2 = next(f for f in results[2].flags if f.rule == "R2" and f.issue_keys[0] == "CORE-127")
    assert not any(f.rule == "R2" for f in results[1].flags)
    assert (r8.warning_days, r2.warning_days) == (10, 5)


def test_stall_reports_quiet_days_against_limit(results):
    f = next(f for f in results[4].flags if f.rule == "R1" and f.kind == "stall")
    assert f.issue_keys[0] == "DATA-377" and f.detail == {"quiet_days": 7, "limit": 7}
