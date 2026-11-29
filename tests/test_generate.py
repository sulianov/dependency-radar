"""Generator tests.

These read the generated JSON the way the radar will (no access to the
generator's internals) and check three things: the data is Jira-shaped and
deterministic, each planted problem shows up from its first week onward, and
nothing else in the scenario trips the same conditions. The checks here are
deliberately naive; the real rules arrive in step 2 and are tested there.
"""
from __future__ import annotations

import json
import tomllib
from datetime import date, datetime
from pathlib import Path

import pytest

import generate

ROOT = Path(__file__).resolve().parents[1]
WEEKS = [1, 2, 3, 4]


@pytest.fixture(scope="module")
def snaps():
    world = generate.World(generate.load_config(), 42).build()
    return {w: world.snapshot(w) for w in WEEKS}, world.expected


@pytest.fixture(scope="module")
def cfg():
    with open(ROOT / "config" / "org.toml", "rb") as f:
        return tomllib.load(f)


def ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.000%z")


def d(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def index(snap):
    return {i["key"]: i for i in snap["issues"]}


def blocks(snap):
    """(blocker_key, blocked_key, link_id) from the blocker side."""
    return [(i["key"], l["outwardIssue"]["key"], l["id"])
            for i in snap["issues"] for l in i["fields"]["issuelinks"] if "outwardIssue" in l]


def cat(issue):
    return issue["fields"]["status"]["statusCategory"]["key"]


def expected(exp, rule):
    return next(f for f in exp if f["rule"] == rule)


# ---------------------------------------------------------------- shape
def test_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    generate.main(["--out", str(a)])
    generate.main(["--out", str(b)])
    for f in sorted(a.iterdir()):
        assert f.read_bytes() == (b / f.name).read_bytes(), f.name


def test_committed_data_is_current(tmp_path):
    generate.main(["--out", str(tmp_path)])
    for f in sorted(tmp_path.iterdir()):
        assert f.read_bytes() == (ROOT / "data" / f.name).read_bytes(), f"regenerate data/: {f.name}"


def test_org_shape(cfg):
    squads = cfg["squads"]
    assert len(squads) == 16
    by_domain = {}
    for s in squads:
        by_domain.setdefault(s["domain"], []).append(s)
    assert set(by_domain) == {"Collection", "Scoring", "Platform", "Integrations", "Experience"}
    assert all(3 <= len(v) <= 4 for v in by_domain.values())
    assert [p["id"] for p in cfg["programs"]] == ["P1", "P2", "P3"]


def test_jira_shape(snaps):
    s, _ = snaps
    snap = s[4]
    assert 110 <= len(snap["issues"]) <= 130
    assert snap["isLast"] is True and len({i["key"] for i in snap["issues"]}) == len(snap["issues"])
    for i in snap["issues"]:
        f = i["fields"]
        assert i["key"].split("-")[0] == f["project"]["key"]
        assert f["status"]["statusCategory"]["key"] in {"new", "indeterminate", "done"}
        for k in ("customfield_10101", "customfield_10102", "customfield_10103"):
            assert f[k]["value"]
        for h in i["changelog"]["histories"]:
            assert ts(h["created"]) <= ts(snap["_radar"]["as_of"])
        assert ts(f["created"]) <= ts(f["updated"]) <= ts(snap["_radar"]["as_of"])


def test_links_symmetric(snaps):
    s, _ = snaps
    for snap in s.values():
        ix = index(snap)
        for a, b, lid in blocks(snap):
            inward = [l for l in ix[b]["fields"]["issuelinks"] if l["id"] == lid]
            assert inward and inward[0]["inwardIssue"]["key"] == a


def test_snapshots_only_grow(snaps):
    s, _ = snaps
    for w in WEEKS[1:]:
        assert set(index(s[w - 1])) <= set(index(s[w]))
        assert {x[2] for x in blocks(s[w - 1])} <= {x[2] for x in blocks(s[w])}


# ---------------------------------------------------------------- naive checks
def date_conflicts(snap):
    ix = index(snap)
    out = set()
    for a, b, _ in blocks(snap):
        due, start = d(ix[a]["fields"]["duedate"]), d(ix[b]["fields"]["customfield_10015"])
        if cat(ix[a]) != "done" and due and start and due > start:
            out.add((a, b))
    return out


def cycles(snap):
    graph = {}
    for a, b, _ in blocks(snap):
        graph.setdefault(a, set()).add(b)
    members = set()
    for start in graph:
        stack, seen = [(start, [start])], set()
        while stack:
            node, path = stack.pop()
            for nxt in graph.get(node, ()):
                if nxt == start:
                    members.update(path)
                elif nxt not in seen:
                    seen.add(nxt)
                    stack.append((nxt, path + [nxt]))
    return members


def unacked(snap):
    ix = index(snap)
    return {(a, b) for a, b, _ in blocks(snap)
            if ix[a]["fields"]["customfield_10102"] != ix[b]["fields"]["customfield_10102"]
            and "dep-ack" not in ix[a]["fields"]["labels"]}


def stalled(snap, days=7):
    ix, now = index(snap), ts(snap["_radar"]["as_of"])
    blockers = {a for a, _, _ in blocks(snap)}
    out = {}
    for k in blockers:
        i = ix[k]
        if cat(i) != "indeterminate":
            continue
        last_status = max(ts(h["created"]) for h in i["changelog"]["histories"]
                          if any(it["field"] == "status" for it in h["items"]))
        quiet = min((now - ts(i["fields"]["updated"])).days, (now - last_status).days)
        if quiet >= days:
            out[k] = quiet
        # status alone should never sit still a week in this scenario
        assert (now - last_status).days < days or k in out, k
    return out


def late_links(snap):
    ix = index(snap)
    out = set()
    for a, b, lid in blocks(snap):
        sprints = ix[b]["fields"]["customfield_10020"]
        if not sprints:
            continue
        sprint_start = ts(sprints[-1]["startDate"])
        created = next(ts(h["created"]) for h in ix[b]["changelog"]["histories"]
                       for it in h["items"] if it["field"] == "Link" and it["to"] == a)
        if created > sprint_start:
            out.add((a, b))
    return out


def program_ends(snap):
    ends = {}
    for i in snap["issues"]:
        due = d(i["fields"]["duedate"])
        if due:
            p = i["fields"]["customfield_10103"]["id"]
            ends[p] = max(ends.get(p, due), due)
    return ends


def hubs(snap, n=4):
    ix = index(snap)
    reach = {}
    for a, b, _ in blocks(snap):
        sprints = ix[a]["fields"]["customfield_10020"] or []
        if cat(ix[a]) == "done" or not any(s["state"] == "active" for s in sprints):
            continue
        sa, sb = ix[a]["fields"]["customfield_10101"]["id"], ix[b]["fields"]["customfield_10101"]["id"]
        if sa != sb:
            reach.setdefault(sa, set()).add(sb)
    return {sq for sq, others in reach.items() if len(others) >= n}


# ---------------------------------------------------------------- planted problems
@pytest.mark.parametrize("week", WEEKS)
def test_p1_stalled_blocker(snaps, week):
    s, exp = snaps
    f = expected(exp, "R1")
    got = stalled(s[week])
    if week >= f["first_week"]:
        assert got == {f["issue_keys"][0]: f["stalled_days_at_first_week"] + 7 * (week - f["first_week"])}
    else:
        assert got == {}


@pytest.mark.parametrize("week", WEEKS)
def test_p2_date_conflict(snaps, week):
    s, exp = snaps
    f = expected(exp, "R2")
    want = {tuple(f["issue_keys"])} if week >= f["first_week"] else set()
    assert date_conflicts(s[week]) == want


@pytest.mark.parametrize("week", WEEKS)
def test_p3_cycle(snaps, week):
    s, exp = snaps
    f = expected(exp, "R4")
    want = set(f["issue_keys"]) if week >= f["first_week"] else set()
    assert cycles(s[week]) == want


@pytest.mark.parametrize("week", WEEKS)
def test_p4_unowned_interface(snaps, week):
    s, exp = snaps
    f = expected(exp, "R5")
    assert unacked(s[week]) == {tuple(f["issue_keys"])}


@pytest.mark.parametrize("week", WEEKS)
def test_p5_late_dependency(snaps, week):
    s, exp = snaps
    f = expected(exp, "R6")
    want = {tuple(f["issue_keys"])} if week >= f["first_week"] else set()
    assert late_links(s[week]) == want


@pytest.mark.parametrize("week", WEEKS)
def test_p6_negative_slack(snaps, cfg, week):
    s, exp = snaps
    f = expected(exp, "R3")
    targets = {p["id"]: p["target"] for p in cfg["programs"]}
    ends = program_ends(s[week])
    late = {p for p, end in ends.items() if end > targets[p]}
    assert late == ({f["program"]} if week >= f["first_week"] else set())
    if week >= f["first_week"]:
        ix = index(s[week])
        assert d(ix[f["chain_end"]]["fields"]["duedate"]) == ends[f["program"]]


@pytest.mark.parametrize("week", WEEKS)
def test_hub_info(snaps, week):
    s, exp = snaps
    assert hubs(s[week]) == {expected(exp, "R7")["squad"]}


def test_all_six_live_in_latest_week(snaps):
    _, exp = snaps
    required = [f for f in exp if f.get("required", True)]
    assert sorted(f["problem"] for f in required) == [1, 2, 3, 4, 5, 6]
    assert all(f["first_week"] <= 4 for f in required)
