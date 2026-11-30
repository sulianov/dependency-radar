"""Static report site and PMO export: what each tab is built from, plus a full build.

No network and no API key: the digest comes from the template and the eval runs
one template-only scenario.
"""
import csv
import io
import json
import re
from pathlib import Path

import pytest

from radar import config, export, model, rules, site
from radar import eval as ev
from radar import graph as gr

ROOT = Path(__file__).resolve().parents[1]
ORG, CFG = config.load_org(), config.load_rules()
PROGRAMS = config.programs(ORG)


@pytest.fixture(scope="module")
def history():
    return site.evaluate_weeks(ROOT / "data", 4, ORG, CFG)


@pytest.fixture(scope="module")
def cur(history):
    return history[4]


@pytest.fixture(scope="module")
def view(cur, history):
    return site.risk_view(cur, history, ORG)


@pytest.fixture(scope="module")
def small_eval():
    return ev.run(scenarios=[(42, 4)])


@pytest.fixture(scope="module")
def built(tmp_path_factory, small_eval):
    out = tmp_path_factory.mktemp("site")
    ctx = site.build(out, ROOT / "data", eval_result=small_eval, org=ORG, cfg=CFG)
    return out, ctx


# ---------------------------------------------------------------- risks tab
def test_big_blockers_have_their_own_section(view):
    assert [(r["root"], r["severity"]) for r in view["big"]] == [("CORE-127", "High"), ("ENG-268", "Medium")]
    assert all(r["rule"] == "R8" for r in view["big"])
    assert not any(r["rule"] == "R8" for r in view["main"])


def test_main_list_keeps_rules_order(view, cur):
    expected = [f.id for f in cur.primary if f.rule != "R8"]
    assert [r["id"] for r in view["main"]] == expected


def test_rows_sharing_a_big_blocker_root_are_tagged(view):
    tagged = {r["root"] for r in view["main"] if r["also_big"]}
    assert tagged == {"CORE-127", "ENG-268"}


def test_knock_ons_nested_once_under_their_root(view, cur):
    nested = [(r["root"], k["root"]) for r in view["big"] + view["main"] for k in r["knock_ons"]]
    assert sorted(k for _, k in nested) == sorted(f.issue_keys[0] for f in cur.flags if f.caused_by)
    assert all(root == next(f.caused_by for f in cur.flags if f.issue_keys[0] == k and f.caused_by)
               for root, k in nested)
    by_host = {r["id"]: [k["root"] for k in r["knock_ons"]] for r in view["main"] if r["knock_ons"]}
    assert by_host == {"R2::CORE-127+API-316": ["API-316", "API-317"],
                       "R1:stall:DATA-377+ING-117": ["ENG-270", "ING-117", "PRT-278", "RPT-385"]}
    assert view["orphans"] == []
    assert view["counts"]["knock_ons"] == 6


def test_knock_ons_fall_back_to_the_big_blocker_row(cur, history):
    """If a root's only flag is a big blocker, its knock-ons nest in the big-blocker section."""
    trimmed = rules.Result(cur.snapshot, [f for f in cur.flags
                                          if not (f.rule == "R2" and f.issue_keys[0] == "CORE-127")],
                           cur.forecasts)
    v = site.risk_view(trimmed, history, ORG)
    core = next(r for r in v["big"] if r["root"] == "CORE-127")
    assert [k["root"] for k in core["knock_ons"]] == ["API-316", "API-317"]


def test_first_raised_records_early_warning(history):
    raised = site.first_raised(history)
    assert raised["R8:urgent:CORE-127+API-316"] == {"week": 1, "as_of": "2027-02-01", "warning_days": 10}
    assert raised["R2::CORE-127+API-316"]["week"] == 2
    assert raised["R5::INFRA-231+RPT-387"]["week"] == 1


# ---------------------------------------------------------------- map tab
def test_flagged_edges(cur):
    g = gr.build(cur.snapshot)
    fe = site.flagged_edges(cur, g)
    assert ("CORE-127", "API-316") in fe
    assert ("EVT-218", "IAM-366") in fe and ("IAM-366", "EVT-218") in fe
    r3 = next(f for f in cur.flags if f.rule == "R3")
    hops = set(zip(r3.issue_keys, r3.issue_keys[1:]))
    r3_edges = {e for e, ids in fe.items() if r3.id in ids}
    assert r3_edges and r3_edges <= hops
    assert all(g.has_edge(*e) for e in fe)


def test_map_layout(cur):
    mp = site.map_elements(cur, ORG)
    nodes = {e["data"]["id"]: e for e in mp["elements"] if "source" not in e["data"] and not e["data"].get("lane")}
    edges = [e["data"] for e in mp["elements"] if "source" in e["data"]]
    lanes = [e for e in mp["elements"] if e["data"].get("lane")]
    assert len(nodes) == mp["nodes"] and mp["unlinked"] == len(cur.snapshot.issues) - len(nodes) == 12
    assert len(edges) == len(cur.snapshot.links)
    assert [l["data"]["label"] for l in lanes] == site.domain_order(ORG)
    assert mp["flagged_edges"] == sum(e["flagged"] for e in edges) > 0
    cyc = {"EVT-218", "IAM-366"}
    for e in edges:
        a, b = nodes[e["source"]]["data"], nodes[e["target"]]["data"]
        if {a["id"], b["id"]} <= cyc:
            continue
        assert a["pos_all"]["x"] < b["pos_all"]["x"], e  # blockers sit left of what they block
        if a["category"] != "done" and b["category"] != "done":
            assert a["pos_open"]["x"] < b["pos_open"]["x"], e
    assert nodes["CORE-127"]["data"]["big"] and "big" in nodes["CORE-127"]["classes"]
    assert "done" in nodes[next(k for k, n in nodes.items() if n["data"]["category"] == "done")]["classes"]


# ---------------------------------------------------------------- status tab
def test_md_to_html_escapes_and_links_known_keys():
    out = site.md_to_html("**Week 4.** <script>x</script> CORE-127 and ZZZ-1\n\n1. one\n2. **two**\n\n"
                          "**P1 x.** head\n- a\n- b", {"CORE-127"})
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert '<a class="key" href="#map" data-key="CORE-127">CORE-127</a>' in out
    assert "ZZZ-1" in out and 'data-key="ZZZ-1"' not in out
    assert "<ol><li>one</li><li><strong>two</strong></li></ol>" in out
    assert "<p><strong>P1 x.</strong> head</p><ul><li>a</li><li>b</li></ul>" in out


def test_source_note():
    assert site.source_note({"source": "model", "model": "m", "attempts": [{"errors": []}]})["kind"] == "model"
    assert site.source_note({"source": "template", "model": None, "attempts": []})["kind"] == "template"
    rejected = {"source": "template", "model": None, "attempts": [{"errors": ["x"]}, {"errors": ["y"]}]}
    assert "rejected 2" in site.source_note(rejected)["text"]
    failed = {"source": "template", "model": None, "attempts": [{"errors": ["model call failed: Boom"]}]}
    assert "API call failed" in site.source_note(failed)["text"]


def test_changes_view(history):
    first = site.changes_view(None, history[1])
    assert first == {"first_run": True}
    ch = site.changes_view(history[3], history[4])
    assert ch["counts"]["done"] == len(ch["completed"])
    assert ["CORE-129", "API-318"] in [list(l) for l in ch["new_links"]]
    assert {f["root"] for f in ch["flags_new"]} >= {"CORE-129"}


# ---------------------------------------------------------------- pmo export
def test_rollup(cur):
    rows = export.rollup(cur, ORG, CFG)
    by = {r["program"]: r for r in rows}
    assert list(by) == ["P1", "P2", "P3"]
    assert by["P1"]["status"] == "Red" and by["P1"]["slack_business_days"] == -3
    assert by["P1"]["forecast_end"] == "2027-03-23" and by["P1"]["target"] == "2027-03-18"
    assert by["P1"]["critical_path"].startswith("ENG-268 > ")
    assert sum(r["knock_ons"] for r in rows) == 6
    assert sum(r["big_blockers"] for r in rows) == 2
    assert sum(r["flags_high"] + r["flags_medium"] + r["flags_info"] for r in rows) == len(cur.primary)
    assert sum(r["issues_total"] for r in rows) == sum(1 for i in cur.snapshot.issues.values() if i.program)
    assert by["P2"]["top_risk"] == "CORE-127" and "Aisha Rahman" in by["P2"]["top_risk_decider"]


def test_rollup_csv_and_json(cur, tmp_path):
    rows = export.rollup(cur, ORG, CFG)
    c, j = export.write(rows, cur, tmp_path)
    parsed = list(csv.DictReader(io.StringIO(c.read_text())))
    assert list(parsed[0]) == export.COLUMNS and len(parsed) == 3
    assert parsed[0]["slack_business_days"] == "-3"
    doc = json.loads(j.read_text())
    assert doc["as_of"] == "2027-02-22" and doc["week"] == 4
    assert [p["program"] for p in doc["programs"]] == ["P1", "P2", "P3"]
    assert all("flags" in p for p in doc["programs"])


# ---------------------------------------------------------------- full build
def test_build_writes_every_file(built):
    out, ctx = built
    for name in ("index.html", "pmo_rollup.csv", "pmo_rollup.json", "status_week4.md", "eval.json", "scale.json",
                 "assets/site.css", "assets/site.js"):
        assert (out / name).is_file(), name
    assert (out / "status_week4.md").read_text() == ctx["status"]["markdown"]
    assert ctx["status"]["source"] == "template"


def test_page_sections(built):
    out, ctx = built
    page = (out / "index.html").read_text()
    for tab in ("map", "risks", "status", "pmo", "scale", "eval"):
        assert f'<section id="{tab}" class="panel"' in page
    assert page.index('id="big-blockers"') < page.index("All other flags")
    assert "synthetic simulation" in page and page.count('class="bar s-') == 6
    assert "Weekly TPM touches by org size" in page
    assert "Written by the template" in page
    assert 'href="pmo_rollup.csv"' in page and 'href="pmo_rollup.json"' in page
    assert ctx["eval"]["summary"]["passed"] and "(a) planted problems caught" in page
    assert "Viacheslav Ulianov" in page
    assert "atlassian.net" not in page


def test_page_payload_parses(built, cur):
    out, _ = built
    page = (out / "index.html").read_text()
    m = re.search(r'<script id="radar-data" type="application/json">(.*?)</script>', page, re.S)
    payload = json.loads(m.group(1))
    assert set(payload["flags"]) == {f.id for f in cur.flags}
    assert any(e["data"]["id"] == "CORE-127" for e in payload["elements"])


def test_build_is_deterministic(built, small_eval, tmp_path):
    out, _ = built
    site.build(tmp_path, ROOT / "data", eval_result=small_eval, org=ORG, cfg=CFG)
    assert (tmp_path / "index.html").read_text() == (out / "index.html").read_text()
    assert (tmp_path / "pmo_rollup.csv").read_text() == (out / "pmo_rollup.csv").read_text()


def test_build_for_week_one(small_eval, tmp_path):
    ctx = site.build(tmp_path, ROOT / "data", week=1, eval_result=small_eval, org=ORG, cfg=CFG)
    assert ctx["week"] == 1 and ctx["changes"] == {"first_run": True}
    assert "is the first snapshot" in (tmp_path / "index.html").read_text()
