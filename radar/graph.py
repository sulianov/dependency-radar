"""Dependency graph, cycles, and a forecast schedule with critical path per program.

Forecast model (business days):
  * Done: finished on its resolution date.
  * In progress: finishes on its due date, or today if it is already overdue.
  * Not started: starts at the latest of its planned start, today, and the day
    after each blocker's forecast finish; keeps its planned duration.
So a blocker that slips pushes everything behind it, even if nobody has
updated those dates yet. Issues inside a cycle or without dates are left out
of the schedule (R4 covers cycles).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import networkx as nx

from . import calendar as cal
from .model import Snapshot


def build(snap: Snapshot) -> nx.DiGraph:
    g = nx.DiGraph()
    for k, iss in snap.issues.items():
        g.add_node(k, squad=iss.squad, domain=iss.domain, program=iss.program)
    for l in snap.links:
        g.add_edge(l.blocker, l.blocked, link_id=l.id)
    return g


def cycles(g: nx.DiGraph) -> list[list[str]]:
    """Each elementary cycle once, rotated to start at its smallest key."""
    out = []
    for c in nx.simple_cycles(g):
        i = c.index(min(c))
        out.append(c[i:] + c[:i])
    return sorted(out)


@dataclass
class ProgramForecast:
    program: str
    name: str
    target: date
    end: date | None
    slack: int | None              # business days; negative = late
    critical_path: list[str]       # remaining work, first to last
    end_issue: str | None
    finish: dict[str, date] = field(default_factory=dict)


def forecast(snap: Snapshot, g: nx.DiGraph, programs: dict[str, dict]) -> dict[str, ProgramForecast]:
    today = cal.roll_forward(snap.today)
    in_cycle = {n for scc in nx.strongly_connected_components(g) if len(scc) > 1 for n in scc}
    dated = [k for k, i in snap.issues.items() if i.start and i.due and k not in in_cycle]
    sub = g.subgraph(dated)

    finish: dict[str, date] = {}
    driver: dict[str, str | None] = {}
    for k in nx.lexicographical_topological_sort(sub):
        iss = snap.issues[k]
        driver[k] = None
        if not iss.open:
            finish[k] = iss.resolved.date() if iss.resolved else iss.due
            continue
        if iss.in_progress:
            finish[k] = max(iss.due, today)
            continue
        es, why = max(iss.start, today), None
        # latest-finishing blocker drives; ties go to the blocker so handoffs show on the path
        for p in sorted(sub.predecessors(k), key=lambda p: (finish[p], p)):
            cand = cal.next_bday(finish[p])
            if cand >= es:
                es, why = cand, p
        finish[k] = cal.add_bdays(es, cal.span(iss.start, iss.due) - 1)
        driver[k] = why

    out = {}
    for pid, p in programs.items():
        keys = [k for k in finish if snap.issues[k].program == pid]
        if not keys:
            out[pid] = ProgramForecast(pid, p["name"], p["target"], None, None, [], None, {})
            continue
        end_key = max(keys, key=lambda k: (finish[k], k))
        path, cur = [], end_key
        while cur is not None and snap.issues[cur].open:
            path.append(cur)
            cur = driver[cur]
        end = finish[end_key]
        out[pid] = ProgramForecast(pid, p["name"], p["target"], end, cal.slack(end, p["target"]),
                                   path[::-1], end_key, {k: finish[k] for k in keys})
    return out
