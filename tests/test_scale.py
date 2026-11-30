"""Scale simulation: synthetic orgs, same rules, honest numbers."""
import pytest

from radar import config, rules, site
from radar import scale as sc

CFG, RCFG = sc.load(), config.load_rules()


@pytest.fixture(scope="module")
def result():
    return sc.run(CFG, RCFG)


def test_deterministic():
    assert sc.run_one(12, 3, CFG, RCFG) == sc.run_one(12, 3, CFG, RCFG)


def test_every_planted_problem_is_caught(result):
    for s in result["sizes"]:
        assert s["planted"] > 0 and s["caught"] == s["planted"], s["squads"]


def test_handoffs_grow_faster_than_headcount(result):
    by = {s["squads"]: s for s in result["sizes"]}
    small, large = min(by), max(by)
    growth = by[large]["open_cross_links"]["mean"] / by[small]["open_cross_links"]["mean"]
    assert growth > large / small


def test_touch_arithmetic(result):
    eff = CFG["effort"]
    for r in result["runs"]:
        assert r["manual_touches"] == eff["manual_touches_per_link"] * r["open_cross_links"]
        assert r["radar_touches"] == eff["radar_touches_per_alert"] * r["alerts"]


def test_simulated_snapshot_is_consistent():
    snap, planted = sc.simulate(18, 1, CFG, RCFG)
    today = snap.today
    for i in snap.issues.values():
        assert (i.category == "done") == (i.due < today) or any(i.key in p["keys"] for p in planted)
        if i.not_started:
            assert i.start > today
    conflicts = {tuple(p["keys"]) for p in planted if p["problem"] == "date_conflict"}
    moved = {k[0] for k in conflicts}
    for l in snap.links:
        a, b = snap.issues[l.blocker], snap.issues[l.blocked]
        if a.key not in moved:
            assert a.due < b.start, (a.key, b.key)


def test_only_simulated_names(result):
    snap, _ = sc.simulate(6, 1, CFG, RCFG)
    assert all(k.startswith("S0") for k in snap.issues)
    assert snap.source == "simulation"


def test_scale_view(result):
    v = site.scale_view(result)
    assert v["first_over"] is not None and v["radar_over"] is None  # the point the tab makes
    assert [t["v"] for t in v["ticks"]][0] == 0
    assert v["ticks"][-1]["v"] >= max(s["manual_touches"]["max"] for s in result["sizes"])
    assert v["top"] <= v["cap_y"] <= v["base"]
    assert len(v["groups"]) == len(CFG["sim"]["sizes"]) and all(len(g["bars"]) == 2 for g in v["groups"])
