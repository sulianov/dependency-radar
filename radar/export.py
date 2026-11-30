"""PMO rollup: one row per program, as CSV and JSON.

  python -m radar.export --week 4      # -> out/pmo_rollup.csv, out/pmo_rollup.json

Everything here comes from the rules and the forecast; nothing is typed by a
person or written by the model. Status (Red/Amber/Green) is the same value the
weekly status uses.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path

from . import config, rules
from . import status as st

ROOT = Path(__file__).resolve().parents[1]

COLUMNS = [
    "week", "as_of", "program", "name", "status", "target", "forecast_end", "slack_business_days",
    "critical_path", "critical_path_issues", "issues_total", "issues_done", "issues_in_progress",
    "issues_not_started", "points_total", "points_done", "open_blockers", "flags_high", "flags_medium",
    "flags_info", "big_blockers", "knock_ons", "top_risk", "top_risk_title", "top_risk_decider",
]


def rollup(res: rules.Result, org: dict, cfg: dict) -> list[dict]:
    snap = res.snapshot
    deciders = {g["id"]: g["decider"] for g in st.risk_groups(res, org)}
    open_blockers = {l.blocker for l in snap.links
                     if snap.issues[l.blocker].open and snap.issues[l.blocked].open}
    rows = []
    for p in st.program_status(res, cfg):
        pid = p["id"]
        fc = res.forecasts[pid]
        issues = [i for i in snap.issues.values() if i.program == pid]
        primary = [f for f in res.primary if f.program == pid]
        sev = lambda s: sum(f.severity == s for f in primary)  # noqa: E731
        top = p["flags"][0] if p["flags"] else None
        rows.append({
            "week": snap.week, "as_of": snap.today.isoformat(), "program": pid, "name": p["name"],
            "status": p["status"], "target": p["target"], "forecast_end": p["forecast_end"],
            "slack_business_days": p["slack"],
            "critical_path": " > ".join(fc.critical_path), "critical_path_issues": len(fc.critical_path),
            "issues_total": len(issues),
            "issues_done": sum(not i.open for i in issues),
            "issues_in_progress": sum(i.in_progress for i in issues),
            "issues_not_started": sum(i.not_started for i in issues),
            "points_total": sum(i.points or 0 for i in issues),
            "points_done": sum(i.points or 0 for i in issues if not i.open),
            "open_blockers": sum(i.key in open_blockers for i in issues),
            "flags_high": sev("High"), "flags_medium": sev("Medium"), "flags_info": sev("Info"),
            "big_blockers": sum(f.rule == "R8" for f in primary),
            "knock_ons": sum(1 for f in res.flags if f.caused_by and f.program == pid),
            "top_risk": top["root"] if top else None,
            "top_risk_title": top["title"] if top else None,
            "top_risk_decider": deciders.get(top["root"]) if top else None,
            "flags": [{"id": f.id, "rule": f.rule, "severity": f.severity, "title": f.title,
                       "issue_keys": f.issue_keys, "warning_days": f.warning_days,
                       "need_date": f.need_date.isoformat() if f.need_date else None,
                       "reason": f.reason} for f in primary],
        })
    return rows


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if r[k] is None else r[k]) for k in COLUMNS})
    return buf.getvalue()


def to_json(rows: list[dict], res: rules.Result) -> str:
    snap = res.snapshot
    doc = {"week": snap.week, "as_of": snap.today.isoformat(), "source": snap.source,
           "columns": COLUMNS, "programs": rows}
    return json.dumps(doc, indent=1) + "\n"


def write(rows: list[dict], res: rules.Result, out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    c, j = out / "pmo_rollup.csv", out / "pmo_rollup.json"
    c.write_text(to_csv(rows))
    j.write_text(to_json(rows, res))
    return c, j


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m radar.export")
    ap.add_argument("--week", type=int, required=True)
    ap.add_argument("--data", type=Path, default=ROOT / "data")
    ap.add_argument("--out", type=Path, default=ROOT / "out")
    args = ap.parse_args(argv)
    org, cfg = config.load_org(), config.load_rules()
    cur, _ = st.evaluate_week(args.data, args.week, org, cfg)
    rows = rollup(cur, org, cfg)
    for p in write(rows, cur, args.out):
        print(p)


if __name__ == "__main__":
    main()
