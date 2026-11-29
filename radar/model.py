"""Load a Jira search/jql response into plain objects. This is the only module
that knows Jira's field ids; everything downstream uses these names."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

F_START = "customfield_10015"
F_SPRINT = "customfield_10020"
F_POINTS = "customfield_10016"
F_SQUAD = "customfield_10101"
F_DOMAIN = "customfield_10102"
F_PROGRAM = "customfield_10103"


def parse_ts(s: str | None) -> datetime | None:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%f%z") if s else None


def parse_date(s: str | None) -> date | None:
    return date.fromisoformat(s[:10]) if s else None


@dataclass
class FieldChange:
    ts: datetime
    field: str  # status | duedate | start | points | labels
    old: str | None
    new: str | None


@dataclass
class Issue:
    key: str
    summary: str
    itype: str
    status: str
    category: str  # new | indeterminate | done
    priority: str
    squad: str
    squad_name: str
    domain: str
    program: str | None
    program_name: str | None
    start: date | None
    due: date | None
    points: float | None
    labels: list[str]
    created: datetime
    updated: datetime
    resolved: datetime | None
    sprints: list[dict]
    assignee: str | None
    changes: list[FieldChange] = field(default_factory=list)

    @property
    def open(self) -> bool:
        return self.category != "done"

    @property
    def in_progress(self) -> bool:
        return self.category == "indeterminate"

    @property
    def not_started(self) -> bool:
        return self.category == "new"

    @property
    def active_sprint(self) -> dict | None:
        return next((s for s in self.sprints if s.get("state") == "active"), None)

    @property
    def last_status_change(self) -> datetime | None:
        return max((c.ts for c in self.changes if c.field == "status"), default=None)

    def label(self) -> str:
        pts = "no estimate" if self.points is None else f"{self.points:g} pts"
        return f"{self.key} ({self.itype}, {pts})"


@dataclass
class Link:
    id: str
    blocker: str
    blocked: str
    created: datetime | None  # from the changelog; Jira's link object has no timestamp


@dataclass
class Snapshot:
    as_of: datetime
    week: int | None
    source: str
    issues: dict[str, Issue]
    links: list[Link]

    @property
    def today(self) -> date:
        return self.as_of.date()

    def blocked_by(self, key: str) -> list[Issue]:
        """Issues `key` waits on."""
        return [self.issues[l.blocker] for l in self.links if l.blocked == key]

    def blocks(self, key: str) -> list[Issue]:
        """Issues waiting on `key`."""
        return [self.issues[l.blocked] for l in self.links if l.blocker == key]


_FIELD = {"status": "status", "duedate": "duedate", "Start date": "start",
          "Story point estimate": "points", "labels": "labels"}


def _issue(raw: dict) -> tuple[Issue, list[tuple[str, str, str, datetime]]]:
    f = raw["fields"]
    changes, link_events = [], []
    for h in raw.get("changelog", {}).get("histories", []):
        ts = parse_ts(h["created"])
        for it in h["items"]:
            if it["field"] in _FIELD:
                old, new = it.get("fromString"), it.get("toString")
                if it["field"] in ("duedate", "Start date"):
                    old, new = it.get("from"), it.get("to")
                changes.append(FieldChange(ts, _FIELD[it["field"]], old, new))
            elif it["field"] == "Link" and it.get("to"):
                link_events.append((raw["key"], it["to"], it.get("toString") or "", ts))
    pts = f.get(F_POINTS)
    program = f.get(F_PROGRAM) or {}
    squad = f.get(F_SQUAD) or {}
    iss = Issue(
        key=raw["key"],
        summary=f["summary"],
        itype=f["issuetype"]["name"],
        status=f["status"]["name"],
        category=f["status"]["statusCategory"]["key"],
        priority=(f.get("priority") or {}).get("name", "Medium"),
        squad=squad.get("id") or squad.get("value", "unknown"),
        squad_name=squad.get("value", "unknown"),
        domain=(f.get(F_DOMAIN) or {}).get("value", "unknown"),
        program=program.get("id") or program.get("value"),
        program_name=program.get("value"),
        start=parse_date(f.get(F_START)),
        due=parse_date(f.get("duedate")),
        points=float(pts) if pts is not None else None,
        labels=list(f.get("labels") or []),
        created=parse_ts(f["created"]),
        updated=parse_ts(f["updated"]),
        resolved=parse_ts(f.get("resolutiondate")),
        sprints=list(f.get(F_SPRINT) or []),
        assignee=(f.get("assignee") or {}).get("displayName"),
        changes=sorted(changes, key=lambda c: c.ts),
    )
    return iss, link_events


def load(src: str | Path | dict) -> Snapshot:
    raw = src if isinstance(src, dict) else json.loads(Path(src).read_text())
    issues, link_events = {}, []
    for r in raw["issues"]:
        iss, ev = _issue(r)
        issues[iss.key] = iss
        link_events += ev

    def created_at(blocker: str, blocked: str) -> datetime | None:
        times = [ts for own, other, text, ts in link_events
                 if (own, other) in ((blocker, blocked), (blocked, blocker))
                 and (("blocks" in text and own == blocker) or ("blocked by" in text and own == blocked))]
        return min(times, default=None)

    links, seen = [], set()
    for r in raw["issues"]:
        for l in r["fields"].get("issuelinks", []):
            if l["type"]["name"] != "Blocks" or "outwardIssue" not in l or l["id"] in seen:
                continue
            seen.add(l["id"])
            a, b = r["key"], l["outwardIssue"]["key"]
            if a in issues and b in issues:  # ignore links leaving the query scope
                links.append(Link(l["id"], a, b, created_at(a, b)))
    meta = raw.get("_radar", {})
    as_of = parse_ts(meta["as_of"]) if meta.get("as_of") else max(i.updated for i in issues.values())
    return Snapshot(as_of, meta.get("week"), meta.get("source", "jira"), issues, links)
