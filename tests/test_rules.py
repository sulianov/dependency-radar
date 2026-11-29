"""Unit tests for the calendar, forecast and each rule, on hand-built snapshots.

All snapshots are taken Monday 2027-02-22 08:00 UTC unless stated.
"""
from datetime import date

import pytest

from jira_fixture import SPRINT_3, SPRINT_4, Jira
from radar import calendar as cal
from radar import config, graph, rules

CFG = config.load_rules()
PROGRAMS = {"P1": {"name": "Prog One", "target": date(2027, 3, 1)}}


def run(j: Jira, programs=PROGRAMS):
    return rules.evaluate(j.snap(), programs, CFG)


def only(res, rule, kind=None):
    return [f for f in res.flags if f.rule == rule and (kind is None or f.kind == kind)]


# ---------------------------------------------------------------- calendar
def test_calendar():
    mon, fri = date(2027, 2, 22), date(2027, 2, 19)
    assert cal.full_between(fri, mon) == 0                      # Fri update, Mon check
    assert cal.until(date(2027, 2, 1), date(2027, 2, 15)) == 10
    assert cal.until(mon, date(2027, 2, 15)) == -5
    assert cal.until(mon, mon) == 0
    assert cal.slack(date(2027, 3, 15), date(2027, 3, 18)) == 3
    assert cal.slack(date(2027, 3, 23), date(2027, 3, 18)) == -3
    assert cal.span(date(2027, 2, 10), date(2027, 2, 17)) == 6
    assert cal.add_bdays(fri, 1) == mon


@pytest.mark.parametrize("itype,points,limit", [
    ("Bug", None, 3), ("Bug", 8, 3), ("Task", 0.5, 3), ("Story", 1, 4), ("Story", 1.5, 7),
    ("Story", 2, 7), ("Story", 3, 10), ("Story", 4, 15), ("Story", 8, 20), ("Story", 13, 20),
    ("Story", None, 7),
])
def test_stall_limit(itype, points, limit):
    j = Jira().issue("A-1", itype=itype, points=points)
    assert rules.stall_limit(j.snap().issues["A-1"], CFG["R1"]) == limit


# ---------------------------------------------------------------- R1
def _blocker(j, key="A-1", **kw):
    j.issue(key, **kw).issue("B-1", squad="sq-b", start="2027-03-01", due="2027-03-03").link(key, "B-1")
    return j


@pytest.mark.parametrize("updated,fires", [("2027-02-16", False), ("2027-02-15", True)])
def test_r1_stall_one_pointer_after_four_quiet_days(updated, fires):
    res = run(_blocker(Jira(), status="In Progress", points=1, updated=updated))
    flags = only(res, "R1", "stall")
    assert bool(flags) == fires
    if fires:
        assert flags[0].issue_keys == ["A-1", "B-1"] and flags[0].detail == {"quiet_days": 4, "limit": 4}
        assert flags[0].warning_days == cal.until(date(2027, 2, 22), date(2027, 3, 1))


@pytest.mark.parametrize("updated,fires", [("2027-02-17", False), ("2027-02-16", True)])
def test_r1_stall_bug_after_three_days_whatever_its_points(updated, fires):
    res = run(_blocker(Jira(), status="In Review", itype="Bug", points=8, updated=updated))
    assert bool(only(res, "R1", "stall")) == fires


def test_r1_ignores_done_blockers_and_done_blocked_work():
    j = Jira().issue("A-1", status="Done", points=1, updated="2027-02-01")
    j.issue("B-1", squad="sq-b", start="2027-03-01").link("A-1", "B-1")
    j.issue("C-1", status="In Progress", points=1, updated="2027-02-01")
    j.issue("D-1", status="Done").link("C-1", "D-1")
    assert only(run(j), "R1") == []


def test_r1_only_blockers_count():
    j = Jira().issue("A-1", status="In Progress", points=1, updated="2027-02-01")
    assert only(run(j), "R1") == []


@pytest.mark.parametrize("start,fires", [("2027-02-19", True), ("2027-02-22", False), ("2027-02-24", False)])
def test_r1_late_start_after_one_business_day(start, fires):
    res = run(_blocker(Jira(), status="To Do", start=start, due="2027-02-26"))
    flags = only(res, "R1", "late_start")
    assert bool(flags) == fires
    if fires:
        assert flags[0].detail["late_days"] == 1


def test_r1_in_progress_blocker_that_started_late_is_not_late():
    res = run(_blocker(Jira(), status="In Progress", start="2027-02-10", points=3, updated="2027-02-19"))
    assert only(res, "R1") == []


# ---------------------------------------------------------------- R2
@pytest.mark.parametrize("due,fires", [("2027-02-24", True), ("2027-02-23", False), ("2027-02-19", False)])
def test_r2_blocker_due_after_blocked_start(due, fires):
    j = Jira().issue("A-1", status="In Progress", due=due)
    j.issue("B-1", start="2027-02-23").link("A-1", "B-1")
    flags = only(run(j), "R2")
    assert bool(flags) == fires
    if fires:
        assert flags[0].issue_keys == ["A-1", "B-1"] and flags[0].detail["overlap_days"] == 1


def test_r2_uses_sprint_start_when_blocked_has_no_start_date():
    j = Jira().issue("A-1", due="2027-02-17").issue("B-1", sprint=SPRINT_4).link("A-1", "B-1")
    assert only(run(j), "R2")[0].need_date == date(2027, 2, 15)


def test_r2_ignores_done_blocker():
    j = Jira().issue("A-1", status="Done", due="2027-02-24").issue("B-1", start="2027-02-23")
    assert only(run(j.link("A-1", "B-1")), "R2") == []


# ---------------------------------------------------------------- R3 and forecast
def _slipping_chain(j):
    # A is overdue and still in progress, so it finishes today at best; B can't start until tomorrow.
    j.issue("A-1", status="In Progress", start="2027-02-15", due="2027-02-17", points=2)
    j.issue("B-1", squad="sq-b", start="2027-02-18", due="2027-02-26", points=3)
    return j.link("A-1", "B-1")


def test_forecast_pushes_downstream_work():
    snap = _slipping_chain(Jira()).snap()
    fc = graph.forecast(snap, graph.build(snap), PROGRAMS)["P1"]
    assert fc.finish["A-1"] == date(2027, 2, 22)
    assert fc.end == date(2027, 3, 3)            # 7 business days starting Tue Feb 23
    assert fc.slack == -2 and fc.critical_path == ["A-1", "B-1"]


def test_r3_flags_negative_slack_with_path_and_reestimate():
    j = _slipping_chain(Jira()).due_change("B-1", "2027-02-10", "2027-02-24", "2027-02-26")
    f = only(run(j), "R3")[0]
    assert f.issue_keys == ["A-1", "B-1"] and f.program == "P1"
    assert f.detail["root_cause"] == "B-1" and f.detail["slack"] == -2
    assert f.warning_days == cal.until(date(2027, 2, 22), date(2027, 3, 1))


def test_r3_replan_is_not_a_reestimate():
    j = _slipping_chain(Jira()).due_change("B-1", "2027-02-10", "2027-02-24", "2027-02-26")
    j.history("B-1", "2027-02-10T10:00:00.000+0000", {"field": "Start date", "from": "2027-02-16", "to": "2027-02-18"})
    assert only(run(j), "R3")[0].detail["root_cause"] is None


def test_r3_quiet_when_slack_positive():
    assert only(run(_slipping_chain(Jira()), {"P1": {"name": "P", "target": date(2027, 3, 10)}}), "R3") == []


def test_forecast_skips_cycles():
    j = Jira().issue("A-1", start="2027-03-01", due="2027-03-02").issue("B-1", start="2027-03-03", due="2027-03-04")
    j.link("A-1", "B-1").link("B-1", "A-1")
    snap = j.snap()
    assert graph.forecast(snap, graph.build(snap), PROGRAMS)["P1"].end is None


# ---------------------------------------------------------------- R4
def test_r4_cycle_flagged_once():
    j = Jira().issue("X-1", squad="sq-x").issue("Y-1", squad="sq-y").link("X-1", "Y-1").link("Y-1", "X-1")
    flags = only(run(j), "R4")
    assert len(flags) == 1 and flags[0].issue_keys == ["X-1", "Y-1"] and flags[0].warning_days is None


def test_r4_ignores_finished_cycle():
    j = Jira().issue("X-1", status="Done").issue("Y-1", status="Done").link("X-1", "Y-1").link("Y-1", "X-1")
    assert only(run(j), "R4") == []


# ---------------------------------------------------------------- R5
@pytest.mark.parametrize("blocked_domain,labels,fires", [
    ("Experience", (), True), ("Experience", ("dep-ack",), False), ("Platform", (), False)])
def test_r5_cross_domain_needs_ack(blocked_domain, labels, fires):
    j = Jira().issue("A-1", domain="Platform", labels=labels)
    j.issue("B-1", squad="sq-b", domain=blocked_domain, start="2027-03-01").link("A-1", "B-1")
    assert bool(only(run(j), "R5")) == fires


# ---------------------------------------------------------------- R6
@pytest.mark.parametrize("created,sprint,fires", [
    ("2027-02-17", SPRINT_4, True), ("2027-02-10", SPRINT_4, False),
    ("2027-02-17", None, False), ("2027-02-17", SPRINT_3, False)])
def test_r6_link_added_after_sprint_start(created, sprint, fires):
    j = Jira().issue("A-1").issue("B-1", sprint=sprint, start="2027-02-23").link("A-1", "B-1", created=created)
    flags = only(run(j), "R6")
    assert bool(flags) == fires
    if fires:
        assert flags[0].detail["days_into_sprint"] == 2


# ---------------------------------------------------------------- R7
@pytest.mark.parametrize("n,sprint,fires", [(4, SPRINT_4, True), (3, SPRINT_4, False), (4, SPRINT_3, False)])
def test_r7_hub(n, sprint, fires):
    j = Jira().issue("H-1", squad="hub", sprint=sprint)
    for k in range(n):
        j.issue(f"S{k}-1", squad=f"sq-{k}", start="2027-03-01").link("H-1", f"S{k}-1")
    flags = only(run(j), "R7")
    assert bool(flags) == fires
    if fires:
        assert flags[0].severity == "Info" and flags[0].issue_keys[0] == "H-1"


def test_r7_same_squad_links_do_not_count():
    j = Jira().issue("H-1", squad="hub", sprint=SPRINT_4)
    for k in range(5):
        j.issue(f"S{k}-1", squad="hub").link("H-1", f"S{k}-1")
    assert only(run(j), "R7") == []


# ---------------------------------------------------------------- R8
@pytest.mark.parametrize("points,status,priority,severity", [
    (5, "To Do", "Medium", "Medium"), (8, "In Progress", "Medium", "Medium"),
    (3, "To Do", "High", "High"), (5, "To Do", "Highest", "High"),
    (3, "To Do", "Medium", None), (2, "To Do", "High", None), (8, "Done", "High", None), (None, "To Do", "High", None)])
def test_r8_big_blocker(points, status, priority, severity):
    j = Jira().issue("A-1", points=points, status=status)
    j.issue("B-1", squad="sq-b", priority=priority, start="2027-03-01").link("A-1", "B-1")
    flags = only(run(j), "R8")
    assert [f.severity for f in flags] == ([severity] if severity else [])


# ---------------------------------------------------------------- grouping and order
def test_late_starts_group_under_flagged_root():
    j = Jira().issue("R-1", status="In Progress", points=1, updated="2027-02-15")    # stalled
    j.issue("L-1", squad="sq-l", start="2027-02-18", due="2027-02-18")              # waits on R-1
    j.issue("M-1", squad="sq-m", start="2027-02-19", due="2027-02-26")              # waits on L-1
    j.issue("N-1", squad="sq-n", start="2027-03-01")
    j.link("R-1", "L-1").link("L-1", "M-1").link("M-1", "N-1")
    res = run(j, {})
    late = {f.issue_keys[0]: f.caused_by for f in only(res, "R1", "late_start")}
    assert late == {"L-1": "R-1", "M-1": "R-1"}
    assert [f.kind for f in res.primary if f.rule == "R1"] == ["stall"]
    assert {f.issue_keys[0] for f in res.knock_ons("R-1")} == {"L-1", "M-1"}


def test_late_start_without_flagged_root_stands_alone():
    res = run(_blocker(Jira(), start="2027-02-18", due="2027-02-26"))
    assert [f.caused_by for f in only(res, "R1", "late_start")] == [None]


def test_flags_sorted_by_severity_then_warning():
    j = Jira().issue("A-1", points=5).issue("B-1", squad="sq-b", start="2027-03-01").link("A-1", "B-1")  # R8 Medium
    j.issue("C-1", due="2027-03-10").issue("D-1", start="2027-03-08").link("C-1", "D-1")                 # R2 High
    j.issue("E-1", due="2027-02-26").issue("F-1", start="2027-02-24").link("E-1", "F-1")                 # R2 High, sooner
    res = run(j, {})
    assert [(f.rule, f.issue_keys[0]) for f in res.flags] == [("R2", "E-1"), ("R2", "C-1"), ("R8", "A-1")]
