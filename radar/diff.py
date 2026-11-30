"""What changed since last week: issues, links, status moves, date moves,
re-estimates, flags raised and cleared, and forecast movement per program."""
from __future__ import annotations

from datetime import date

from . import calendar as cal
from .rules import Result


def _bdelta(a: date, b: date) -> int:
    """Signed business days from a to b (positive = later)."""
    return cal.slack(a, b)


def diff(prev: Result | None, cur: Result) -> dict:
    s1 = cur.snapshot
    out = {"since": prev.snapshot.as_of.date().isoformat() if prev else None,
           "as_of": s1.today.isoformat()}
    if prev is None:
        out.update(first_run=True, flags_new=[f.id for f in cur.primary], flags_cleared=[])
        return out
    s0 = prev.snapshot

    out["new_issues"] = sorted(set(s1.issues) - set(s0.issues))
    links0 = {(l.blocker, l.blocked) for l in s0.links}
    links1 = {(l.blocker, l.blocked) for l in s1.links}
    out["new_links"] = sorted(links1 - links0)
    out["removed_links"] = sorted(links0 - links1)

    moves, dates, points = [], [], []
    for k, i1 in sorted(s1.issues.items()):
        i0 = s0.issues.get(k)
        if not i0:
            continue
        if i0.status != i1.status:
            moves.append({"key": k, "from": i0.status, "to": i1.status})
        for fld in ("due", "start"):
            a, b = getattr(i0, fld), getattr(i1, fld)
            if a and b and a != b:
                dates.append({"key": k, "field": fld, "from": a.isoformat(), "to": b.isoformat(),
                              "business_days": _bdelta(a, b)})
        if i0.points != i1.points and i0.points is not None and i1.points is not None:
            points.append({"key": k, "from": i0.points, "to": i1.points})
    out["status_moves"] = moves
    out["completed"] = [m["key"] for m in moves if s1.issues[m["key"]].category == "done"]
    out["started"] = [m["key"] for m in moves if m["from"] == "To Do" and m["to"] != "Done"]
    out["date_moves"] = dates
    out["slips"] = [d["key"] for d in dates if d["field"] == "due" and d["business_days"] > 0]
    out["reestimates"] = points

    ids0, ids1 = {f.id for f in prev.primary}, {f.id for f in cur.primary}
    out["flags_new"] = sorted(ids1 - ids0)
    out["flags_cleared"] = sorted(ids0 - ids1)
    out["flags_ongoing"] = sorted(ids0 & ids1)

    fc = {}
    for pid, f1 in cur.forecasts.items():
        f0 = prev.forecasts.get(pid)
        if f0 and f0.end and f1.end:
            fc[pid] = {"end_from": f0.end.isoformat(), "end_to": f1.end.isoformat(),
                       "slack_from": f0.slack, "slack_to": f1.slack}
    out["forecast"] = fc
    return out


def summary_line(d: dict) -> str:
    if d.get("first_run"):
        return "First run: no previous week to compare."
    parts = [f"{len(d['completed'])} done", f"{len(d['started'])} started",
             f"{len(d['slips'])} due dates moved later", f"{len(d['new_links'])} new links",
             f"{len(d['flags_new'])} new flags", f"{len(d['flags_cleared'])} cleared"]
    return ", ".join(parts) + "."
