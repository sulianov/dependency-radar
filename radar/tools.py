"""Task-shaped query functions over the radar, for agents (see radar/mcp_server.py).

Each function returns a JSON-safe dict built from the rules engine: keys, ISO
dates, business days, severities. Nothing here phrases or estimates; the agent
does the phrasing. Everything is read-only. `what_if_slip` works on a deep copy
of the snapshot and never touches `data/`.

Bad input raises ValueError with a message meant to be shown to the agent.
"""
from __future__ import annotations

import copy
from datetime import date
from functools import lru_cache

from . import calendar as cal
from . import config, model, rules, site, status

DATA = config.ROOT / "data"
WEEKS = (1, 2, 3, 4)
MAX_ITEMS = 20
MAX_SLIP = 30


# ---------------------------------------------------------------- loading + validation
@lru_cache(maxsize=1)
def _org() -> dict:
    return config.load_org()


@lru_cache(maxsize=1)
def _cfg() -> dict:
    return config.load_rules()


def _programs() -> dict[str, dict]:
    return config.programs(_org())


@lru_cache(maxsize=len(WEEKS))
def _result(week: int) -> rules.Result:
    snap = model.load(DATA / f"issues_week{week}.json")
    return rules.evaluate(snap, _programs(), _cfg())


@lru_cache(maxsize=len(WEEKS))
def _raised(week: int) -> dict[str, dict]:
    """Flag id -> first week it was raised (up to `week`) and its warning days then."""
    return site.first_raised({w: _result(w) for w in WEEKS if w <= week})


def _week(week) -> int:
    if isinstance(week, bool) or not isinstance(week, int) or week not in WEEKS:
        raise ValueError(f"week must be one of {list(WEEKS)} (synthetic snapshots Feb 1-22 2027); got {week!r}")
    return week


def _key(res: rules.Result, key) -> str:
    k = str(key).strip().upper()
    if k not in res.snapshot.issues:
        raise ValueError(f"unknown issue key {key!r} in week {res.snapshot.week}; "
                         "use list_risks or program_status to find valid keys")
    return k


def _program(program) -> str:
    progs = _programs()
    p = str(program).strip().upper()
    if p in progs:
        return p
    by_name = {v["name"].lower(): k for k, v in progs.items()}
    if str(program).strip().lower() in by_name:
        return by_name[str(program).strip().lower()]
    raise ValueError(f"unknown program {program!r}; use one of "
                     + ", ".join(f"{k} ({v['name']})" for k, v in progs.items()))


def _severity(severity) -> str:
    s = str(severity).strip().capitalize()
    if s not in rules.SEVERITY_ORDER:
        raise ValueError(f"severity must be one of {list(rules.SEVERITY_ORDER)}; got {severity!r}")
    return s


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def _slack_words(slack: int | None) -> str | None:
    if slack is None:
        return None
    if slack == 0:
        return "on the target date, no days to spare"
    n = abs(slack)
    days = f"{n} business day{'s' if n != 1 else ''}"
    return f"{days} past target" if slack < 0 else f"{days} to spare"


def _header(res: rules.Result) -> dict:
    return {"week": res.snapshot.week, "as_of": res.snapshot.as_of.isoformat(), "data": "synthetic"}


def _deciders(res: rules.Result) -> dict[str, str]:
    return {g["id"]: g["decider"] for g in status.risk_groups(res, _org())}


def _flag(f: rules.Flag, deciders: dict[str, str], res: rules.Result, raised: dict | None = None) -> dict:
    d = {
        "id": f.id, "rule": f.rule, "severity": f.severity, "title": f.title, "reason": f.reason,
        "issue_keys": f.issue_keys, "warning_days": f.warning_days, "need_date": _iso(f.need_date),
        "program": f.program, "squads": f.squads,
    }
    if raised is not None:
        d["first_raised"] = raised.get(f.id)  # None for a flag that only exists in a what-if
    if f.caused_by:
        d["caused_by"] = f.caused_by
    else:
        d["decider"] = deciders.get(f.issue_keys[0])
        d["knock_ons"] = [k.issue_keys[0] for k in res.knock_ons(f.issue_keys[0])]
    return d


def _forecast(fc) -> dict:
    return {"forecast_end": _iso(fc.end), "slack_bdays": fc.slack, "slack": _slack_words(fc.slack),
            "critical_path": fc.critical_path}


# ---------------------------------------------------------------- tools
def program_status(week: int = 4) -> dict:
    """Per program: target, forecast end, slack, Red/Amber/Green, critical path, top risk."""
    res = _result(_week(week))
    deciders, raised = _deciders(res), _raised(week)
    out = []
    for p in status.program_status(res, _cfg()):
        fc = res.forecasts[p["id"]]
        top = next((f for f in res.primary if f.program == p["id"]), None)
        out.append({
            "id": p["id"], "name": p["name"], "status": p["status"], "target": p["target"],
            **_forecast(fc),
            "open_risks": len(p["flags"]),
            "top_risk": _flag(top, deciders, res, raised) if top else None,
        })
    return {**_header(res), "programs": out}


def list_risks(week: int = 4, program: str | None = None, severity: str | None = None,
               include_knock_ons: bool = False) -> dict:
    """Flags ranked by severity then warning days. Knock-ons are hidden unless asked for."""
    res = _result(_week(week))
    pid = _program(program) if program else None
    sev = _severity(severity) if severity else None
    flags = res.flags if include_knock_ons else res.primary
    flags = [f for f in flags if (pid is None or f.program == pid) and (sev is None or f.severity == sev)]
    deciders, raised = _deciders(res), _raised(week)
    return {**_header(res), "filters": {"program": pid, "severity": sev, "include_knock_ons": include_knock_ons},
            "total": len(flags), "returned": min(len(flags), MAX_ITEMS), "truncated": len(flags) > MAX_ITEMS,
            "risks": [_flag(f, deciders, res, raised) for f in flags[:MAX_ITEMS]]}


def _neighbour(i: model.Issue) -> dict:
    return {"key": i.key, "squad": i.squad_name, "domain": i.domain, "status": i.status,
            "status_category": i.category, "start": _iso(i.start), "due": _iso(i.due)}


def _change(c: model.FieldChange) -> dict:
    d = {"date": c.ts.date().isoformat(), "field": c.field, "from": c.old, "to": c.new}
    if c.field in ("duedate", "start") and c.old and c.new:
        # business days moved; positive = later. Given so the agent never counts days itself.
        d["shift_bdays"] = cal.slack(date.fromisoformat(c.old[:10]), date.fromisoformat(c.new[:10]))
    return d


def issue_detail(key: str, week: int = 4) -> dict:
    """One issue: fields, what it blocks and waits on, flags that mention it, knock-ons it causes."""
    res = _result(_week(week))
    k = _key(res, key)
    snap, i = res.snapshot, res.snapshot.issues[k]
    deciders, raised = _deciders(res), _raised(week)
    mentions = [f for f in res.flags if k in f.issue_keys]
    finish = {pid: fc.finish[k] for pid, fc in res.forecasts.items() if k in fc.finish}
    return {
        **_header(res),
        "key": k, "summary": i.summary, "type": i.itype, "priority": i.priority,
        "status": i.status, "status_category": i.category,
        "squad": i.squad_name, "domain": i.domain, "program": i.program, "program_name": i.program_name,
        "start": _iso(i.start), "due": _iso(i.due), "points": i.points, "assignee": i.assignee,
        "updated": i.updated.isoformat(),
        "forecast_finish": _iso(next(iter(finish.values()), None)),
        "on_critical_path_of": [pid for pid, fc in res.forecasts.items() if k in fc.critical_path],
        "blocks": [_neighbour(b) for b in snap.blocks(k)][:MAX_ITEMS],
        "blocked_by": [_neighbour(b) for b in snap.blocked_by(k)][:MAX_ITEMS],
        "history": [_change(c) for c in i.changes][-MAX_ITEMS:],
        "flags": [_flag(f, deciders, res, raised) for f in mentions[:MAX_ITEMS]],
        "knock_ons_caused": [_flag(f, deciders, res, raised) for f in res.knock_ons(k)][:MAX_ITEMS],
    }


def what_if_slip(key: str, business_days: int, week: int = 4) -> dict:
    """Re-run the rules with one issue's due date moved later by N business days.

    A not-started issue keeps its duration (start moves too); an in-progress one
    keeps its start. Works on a copy; the loaded snapshot is unchanged.
    """
    base = _result(_week(week))
    k = _key(base, key)
    if isinstance(business_days, bool) or not isinstance(business_days, int) or not 1 <= business_days <= MAX_SLIP:
        raise ValueError(f"business_days must be a whole number from 1 to {MAX_SLIP}; got {business_days!r}")
    orig = base.snapshot.issues[k]
    if not orig.open:
        raise ValueError(f"{k} is already done; only open issues can slip")
    if not orig.due:
        raise ValueError(f"{k} has no due date, so there is nothing to slip")

    snap = copy.deepcopy(base.snapshot)
    iss = snap.issues[k]
    iss.due = cal.add_bdays(iss.due, business_days)
    if iss.not_started and iss.start:
        iss.start = cal.add_bdays(iss.start, business_days)
    after = rules.evaluate(snap, _programs(), _cfg())

    programs = []
    for pid, fb in base.forecasts.items():
        fa = after.forecasts[pid]
        programs.append({
            "id": pid, "name": fb.name, "target": _iso(fb.target),
            "before": _forecast(fb), "after": _forecast(fa),
            "slip_bdays": (fb.slack - fa.slack) if fb.slack is not None and fa.slack is not None else None,
            "changed": (fb.end, fb.critical_path) != (fa.end, fa.critical_path),
        })
    ids_b, ids_a = {f.id for f in base.flags}, {f.id for f in after.flags}
    deciders_a, deciders_b = _deciders(after), _deciders(base)
    new = [_flag(f, deciders_a, after) for f in after.flags if f.id not in ids_b]
    cleared = [_flag(f, deciders_b, base) for f in base.flags if f.id not in ids_a]
    by_id_b = {f.id: f for f in base.flags}
    changed = []
    for f in after.flags:
        b = by_id_b.get(f.id)
        if b and (b.severity, b.reason, b.warning_days) != (f.severity, f.reason, f.warning_days):
            changed.append({"id": f.id, "rule": f.rule, "title": f.title,
                            "before": {"severity": b.severity, "reason": b.reason, "warning_days": b.warning_days},
                            "after": {"severity": f.severity, "reason": f.reason, "warning_days": f.warning_days}})
    return {
        **_header(base),
        "scenario": {"key": k, "business_days": business_days,
                     "due_before": _iso(orig.due), "due_after": _iso(iss.due),
                     "start_before": _iso(orig.start), "start_after": _iso(iss.start)},
        "programs": programs,
        "new_flags": new[:MAX_ITEMS], "cleared_flags": cleared[:MAX_ITEMS],
        "changed_flags": changed[:MAX_ITEMS],
    }
