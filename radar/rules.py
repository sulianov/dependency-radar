"""Deterministic risk rules. Rules decide; nothing here calls a model.

Every flag carries the rule, a severity, a one-sentence reason that names its
issue keys and dates, the keys themselves, and warning days: business days
left before the blocked work needs to start (R3: before the program target).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date

from . import calendar as cal
from . import graph as gr
from .model import Issue, Snapshot

SEVERITY_ORDER = {"High": 0, "Medium": 1, "Info": 2}

TITLES = {
    "R1": "Blocker not moving",
    "R2": "Date conflict",
    "R3": "Negative slack",
    "R4": "Circular dependency",
    "R5": "Unowned interface",
    "R6": "Late dependency",
    "R7": "Hub squad",
    "R8": "Big blocker",
}


@dataclass
class Flag:
    rule: str
    severity: str
    title: str
    reason: str
    issue_keys: list[str]
    warning_days: int | None
    need_date: date | None = None
    program: str | None = None
    squads: list[str] = field(default_factory=list)
    kind: str | None = None          # sub-type, e.g. R1 "stall" / "late_start"
    caused_by: str | None = None     # set when this flag is a knock-on of another flagged issue
    detail: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        """Stable across weeks, so the diff can tell new flags from ongoing ones."""
        if self.rule == "R3":
            return f"R3::{self.program}"
        if self.rule == "R7":
            return f"R7::{self.squads[0]}"
        return f"{self.rule}:{self.kind or ''}:{'+'.join(self.issue_keys[:2])}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"] = self.id
        d["need_date"] = str(self.need_date) if self.need_date else None
        return d


def sort_key(f: Flag):
    return (SEVERITY_ORDER[f.severity], f.warning_days if f.warning_days is not None else 10**6, f.id)


# ---------------------------------------------------------------- helpers
def _open_blocked(snap: Snapshot, key: str) -> list[Issue]:
    return [i for i in snap.blocks(key) if i.open]


def _need(snap: Snapshot, waiting: list[Issue]) -> date | None:
    """Earliest date any of the waiting issues needs to start."""
    dates = [d for d in (i.start or _sprint_start(i) for i in waiting) if d]
    return min(dates) if dates else None


def _warn(snap: Snapshot, need: date | None) -> int | None:
    return cal.until(snap.today, need) if need else None


def _keys(issues) -> str:
    keys = [i.key for i in issues]
    return keys[0] if len(keys) == 1 else ", ".join(keys[:-1]) + " and " + keys[-1]


def stall_limit(iss: Issue, r1: dict) -> int:
    if iss.itype in r1.get("stall_by_type", {}):
        return r1["stall_by_type"][iss.itype]
    if iss.points is None:
        return r1["stall_unestimated_days"]
    bands = sorted((float(k), v) for k, v in r1["stall_by_points"].items())
    return next((v for k, v in bands if iss.points <= k), bands[-1][1])


# ---------------------------------------------------------------- rules
def r1_not_moving(snap: Snapshot, cfg: dict) -> list[Flag]:
    r1, out = cfg["R1"], []
    for key in sorted({l.blocker for l in snap.links}):
        iss = snap.issues[key]
        waiting = _open_blocked(snap, key)
        if not iss.open or not waiting:
            continue
        need = _need(snap, waiting)
        if iss.in_progress:
            quiet, limit = cal.full_between(iss.updated.date(), snap.today), stall_limit(iss, r1)
            if quiet >= limit:
                out.append(Flag(
                    "R1", r1["severity"], "Stalled blocker",
                    f"{iss.label()} has had no update for {quiet} business days "
                    f"(limit {limit}) and blocks {_keys(waiting)}.",
                    [key] + [i.key for i in waiting], _warn(snap, need), need, iss.program,
                    sorted({iss.squad_name} | {i.squad_name for i in waiting}), kind="stall",
                    detail={"quiet_days": quiet, "limit": limit}))
        elif iss.not_started and iss.start and iss.start < snap.today:
            late = cal.full_between(iss.start - cal.DAY, snap.today)
            if late >= r1["late_start_days"]:
                out.append(Flag(
                    "R1", r1["severity"], "Blocker not started",
                    f"{iss.key} was planned to start {cal.fmt(iss.start)} and is still To Do, "
                    f"{late} business days late; it blocks {_keys(waiting)}.",
                    [key] + [i.key for i in waiting], _warn(snap, need), need, iss.program,
                    sorted({iss.squad_name} | {i.squad_name for i in waiting}), kind="late_start",
                    detail={"late_days": late}))
    return out


def r2_date_conflict(snap: Snapshot, cfg: dict) -> list[Flag]:
    out = []
    for l in snap.links:
        a, b = snap.issues[l.blocker], snap.issues[l.blocked]
        start = b.start or _sprint_start(b)
        if not (a.open and b.open and a.due and start) or a.due <= start:
            continue
        overlap = cal.until(start, a.due)
        out.append(Flag(
            "R2", cfg["R2"]["severity"], TITLES["R2"],
            f"{a.key} is due {cal.fmt(a.due)} but {b.key} is planned to start {cal.fmt(start)}: "
            f"{overlap} business days of overlap.",
            [a.key, b.key], _warn(snap, start), start, b.program,
            sorted({a.squad_name, b.squad_name}), detail={"overlap_days": overlap}))
    return out


def r3_negative_slack(snap: Snapshot, cfg: dict, forecasts: dict[str, gr.ProgramForecast]) -> list[Flag]:
    out = []
    for pid, fc in forecasts.items():
        if fc.slack is None or fc.slack >= 0:
            continue
        path = fc.critical_path or [fc.end_issue]
        root = _reestimated(snap, path)
        chain = path[0] if len(path) == 1 else f"{path[0]} -> ... -> {path[-1]} ({len(path)} issues)"
        reason = (f"{fc.name} forecasts {cal.fmt(fc.end)} against a {cal.fmt(fc.target)} target, "
                  f"{-fc.slack} business days late. Critical path: {chain}.")
        if root:
            reason += f" {root[0]} was re-estimated on {cal.fmt(root[1])} ({cal.fmt(root[2])} -> {cal.fmt(root[3])})."
        out.append(Flag(
            "R3", cfg["R3"]["severity"], TITLES["R3"], reason, path, _warn(snap, fc.target), fc.target, pid,
            sorted({snap.issues[k].squad_name for k in path}),
            detail={"slack": fc.slack, "forecast_end": str(fc.end), "root_cause": root[0] if root else None}))
    return out


def _reestimated(snap: Snapshot, path: list[str]):
    """First issue on the path whose due date moved later without its start moving (a re-estimate)."""
    for k in path:
        changes = snap.issues[k].changes
        for c in changes:
            if c.field == "duedate" and c.old and c.new and c.new > c.old:
                moved_start = any(o.field == "start" and abs((o.ts - c.ts).total_seconds()) < 60 for o in changes)
                if not moved_start:
                    return k, c.ts.date(), date.fromisoformat(c.old), date.fromisoformat(c.new)
    return None


def r4_cycles(snap: Snapshot, cfg: dict, g) -> list[Flag]:
    out = []
    for cyc in gr.cycles(g):
        issues = [snap.issues[k] for k in cyc]
        if not any(i.open for i in issues):
            continue
        squads = sorted({i.squad_name for i in issues})
        between = " and ".join(squads) if len(squads) > 1 else squads[0]
        loop = " -> ".join(cyc + [cyc[0]])
        need = min((i.start for i in issues if i.start), default=None)
        out.append(Flag(
            "R4", cfg["R4"]["severity"], TITLES["R4"],
            f"{loop}: {between} each wait on the other, so none of these can finish first.",
            cyc, _warn(snap, need), need, issues[0].program, squads))
    return out


def r5_unowned(snap: Snapshot, cfg: dict) -> list[Flag]:
    label, out = cfg["R5"]["ack_label"], []
    for l in snap.links:
        a, b = snap.issues[l.blocker], snap.issues[l.blocked]
        if not (a.open and b.open) or a.domain == b.domain or label in a.labels:
            continue
        need = b.start or _sprint_start(b)
        out.append(Flag(
            "R5", cfg["R5"]["severity"], TITLES["R5"],
            f"{a.key} ({a.squad_name}, {a.domain}) blocks {b.key} ({b.squad_name}, {b.domain}), "
            f"but {a.squad_name} hasn't acknowledged it (no {label} label).",
            [a.key, b.key], _warn(snap, need), need, b.program, sorted({a.squad_name, b.squad_name})))
    return out


def r6_late_dependency(snap: Snapshot, cfg: dict) -> list[Flag]:
    out = []
    for l in snap.links:
        a, b = snap.issues[l.blocker], snap.issues[l.blocked]
        sprint = b.active_sprint
        if not (b.open and sprint and l.created):
            continue
        sprint_start = _ts(sprint["startDate"])
        if l.created <= sprint_start:
            continue
        into = cal.full_between(sprint_start.date() - cal.DAY, l.created.date())
        need = b.start or sprint_start.date()
        out.append(Flag(
            "R6", cfg["R6"]["severity"], TITLES["R6"],
            f"{a.key} was added as a blocker of {b.key} on {cal.fmt(l.created.date())}, "
            f"{into} business days into {sprint['name']}.",
            [a.key, b.key], _warn(snap, need), need, b.program, sorted({a.squad_name, b.squad_name}),
            detail={"link_created": l.created.isoformat(), "days_into_sprint": into}))
    return out


def r7_hub(snap: Snapshot, cfg: dict) -> list[Flag]:
    reach: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    via: dict[str, set] = defaultdict(set)
    waiting_on: dict[str, list[Issue]] = defaultdict(list)
    for l in snap.links:
        a, b = snap.issues[l.blocker], snap.issues[l.blocked]
        if a.open and b.open and a.active_sprint and a.squad != b.squad:
            reach[a.squad_name][b.squad_name].add(b.key)
            via[a.squad_name].add(a.key)
            waiting_on[a.squad_name].append(b)
    out = []
    for squad, others in sorted(reach.items()):
        if len(others) < cfg["R7"]["min_squads"]:
            continue
        need = _need(snap, waiting_on[squad])
        keys = sorted(via[squad]) + sorted({k for ks in others.values() for k in ks})
        out.append(Flag(
            "R7", cfg["R7"]["severity"], TITLES["R7"],
            f"{squad} blocks {len(others)} other squads this sprint ({', '.join(sorted(others))}) "
            f"through {', '.join(sorted(via[squad]))}.",
            keys, _warn(snap, need), need, snap.issues[keys[0]].program, [squad, *sorted(others)]))
    return out


def r8_big_blocker(snap: Snapshot, cfg: dict) -> list[Flag]:
    r8, out = cfg["R8"], []
    for key in sorted({l.blocker for l in snap.links}):
        a = snap.issues[key]
        if not a.open or a.points is None:
            continue
        waiting = _open_blocked(snap, key)
        urgent = [b for b in waiting if b.priority in r8["urgent_priorities"]]
        if urgent and a.points >= r8["urgent_points"]:
            hit, sev, why = urgent, r8["urgent_severity"], f"{urgent[0].priority}-priority " if len(urgent) == 1 else "urgent "
        elif waiting and a.points >= r8["big_points"]:
            hit, sev, why = waiting, r8["big_severity"], ""
        else:
            continue
        need = _need(snap, hit)
        out.append(Flag(
            "R8", sev, TITLES["R8"],
            f"{a.key} ({a.points:g} pts, {a.status}) blocks {why}{_keys(hit)}.",
            [key] + [b.key for b in hit], _warn(snap, need), need, a.program,
            sorted({a.squad_name} | {b.squad_name for b in hit}), kind="urgent" if urgent and hit is urgent else "big",
            detail={"points": a.points}))
    return out


def _ts(s: str):
    from .model import parse_ts
    return parse_ts(s)


def _sprint_start(iss: Issue) -> date | None:
    s = iss.active_sprint
    return _ts(s["startDate"]).date() if s else None


# ---------------------------------------------------------------- grouping
def group_knock_ons(snap: Snapshot, flags: list[Flag]) -> None:
    """A late start whose blocker is already flagged is a knock-on: point it at the root.

    Walk up through open blockers until reaching an issue that carries a primary
    flag (anything except another late start). The report shows knock-ons under
    their root instead of as separate rows.
    """
    primary = {f.issue_keys[0] for f in flags if f.kind != "late_start"}
    for f in flags:
        if f.kind != "late_start":
            continue
        seen, frontier = {f.issue_keys[0]}, [f.issue_keys[0]]
        while frontier and not f.caused_by:
            cur = frontier.pop(0)
            for b in sorted(snap.blocked_by(cur), key=lambda i: i.key):
                if not b.open or b.key in seen:
                    continue
                if b.key in primary:
                    f.caused_by = b.key
                    break
                seen.add(b.key)
                frontier.append(b.key)
        if f.caused_by:
            f.reason += f" Waiting on {f.caused_by}, already flagged."


# ---------------------------------------------------------------- entry point
@dataclass
class Result:
    snapshot: Snapshot
    flags: list[Flag]
    forecasts: dict[str, gr.ProgramForecast]

    @property
    def primary(self) -> list[Flag]:
        return [f for f in self.flags if not f.caused_by]

    def knock_ons(self, root: str) -> list[Flag]:
        return [f for f in self.flags if f.caused_by == root]


def evaluate(snap: Snapshot, programs: dict[str, dict], cfg: dict) -> Result:
    g = gr.build(snap)
    forecasts = gr.forecast(snap, g, programs)
    flags = [
        *r1_not_moving(snap, cfg),
        *r2_date_conflict(snap, cfg),
        *r3_negative_slack(snap, cfg, forecasts),
        *r4_cycles(snap, cfg, g),
        *r5_unowned(snap, cfg),
        *r6_late_dependency(snap, cfg),
        *r7_hub(snap, cfg),
        *r8_big_blocker(snap, cfg),
    ]
    group_knock_ons(snap, flags)
    return Result(snap, sorted(flags, key=sort_key), forecasts)
