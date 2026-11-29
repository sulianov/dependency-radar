#!/usr/bin/env python3
"""Seeded generator for Dependency Radar's synthetic Jira data.

Builds one fictional org (config/org.toml) as a timeline of events, then
renders a snapshot per simulated week in the shape of a Jira Cloud
/rest/api/3/search/jql response (issues with fields, issuelinks and
changelog). Same seed, same bytes.

Problems are planted on purpose (see World._plant and
data/expected_flags.json). Everything else is kept clean so each flag the
radar raises can be traced to a planted cause.

    python generate.py                 # weeks 1-4 into data/
    python generate.py --weeks 5       # one more simulated week
    python generate.py --weeks 1-8 --seed 7 --out /tmp/radar
"""
from __future__ import annotations

import argparse
import json
import random
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UTC = timezone.utc
DAY = timedelta(days=1)

# Jira field ids. Start date and Sprint match Jira Cloud defaults; the three
# org fields are site-specific custom fields (a real adapter maps them).
F_START = "customfield_10015"
F_SPRINT = "customfield_10020"
F_POINTS = "customfield_10016"
F_SQUAD = "customfield_10101"
F_DOMAIN = "customfield_10102"
F_PROGRAM = "customfield_10103"
FIELD_NAMES = {
    "summary": "Summary", "status": "Status", "duedate": "Due date",
    "assignee": "Assignee", "issuelinks": "Linked Issues", "labels": "Labels",
    F_START: "Start date", F_SPRINT: "Sprint", F_POINTS: "Story point estimate",
    F_SQUAD: "Squad", F_DOMAIN: "Domain", F_PROGRAM: "Program",
}
ACK_LABEL = "dep-ack"  # blocking squad has accepted a cross-domain commitment

# name -> (id, category key, category id, category name, colour)
STATUSES = {
    "To Do": ("10000", "new", 2, "To Do", "blue-gray"),
    "In Progress": ("3", "indeterminate", 4, "In Progress", "yellow"),
    "In Review": ("10001", "indeterminate", 4, "In Progress", "yellow"),
    "Done": ("10002", "done", 3, "Done", "green"),
}
ISSUE_TYPES = {"Story": "10001", "Task": "10002", "Bug": "10003"}
PRIORITY_IDS = {"Highest": "1", "High": "2", "Medium": "3", "Low": "4"}
BLOCKS = {"id": "10000", "name": "Blocks", "inward": "is blocked by", "outward": "blocks"}

STEPS = {
    1: [None],
    2: ["design and contract", "build and roll out"],
    3: ["design and contract", "build", "test and roll out"],
    4: ["design and contract", "build", "integration tests", "roll out"],
    5: ["design and contract", "build core", "edge cases", "integration tests", "roll out"],
}
FIRST = ["Alex", "Bea", "Carlos", "Dina", "Emil", "Farah", "Gus", "Ines", "Jae", "Kofi",
         "Lena", "Mateo", "Nadia", "Omar", "Pia", "Quinn", "Rosa", "Sami", "Tara", "Uma",
         "Viktor", "Wen", "Yara", "Zane", "Ana", "Ben", "Cleo", "Dev", "Eva", "Finn"]
LAST = ["Abara", "Berg", "Castro", "Dahl", "Eriksen", "Fontaine", "Garcia", "Holm", "Ito",
        "Jensen", "Kaur", "Lopez", "Moreau", "Novak", "Ortiz", "Park", "Quist", "Rossi",
        "Silva", "Tanaka", "Ueda", "Varga", "Walsh", "Xu", "Young", "Zieli"]


# ---------------------------------------------------------------- calendar
def is_bday(d: date) -> bool:
    return d.weekday() < 5


def add_bdays(d: date, n: int) -> date:
    """Move n business days forward from business day d (n >= 0)."""
    while not is_bday(d):
        d += DAY
    while n > 0:
        d += DAY
        if is_bday(d):
            n -= 1
    return d


def next_bday(d: date) -> date:
    d += DAY
    while not is_bday(d):
        d += DAY
    return d


def sub_bdays(d: date, n: int) -> date:
    """Move n business days back from business day d (n >= 0)."""
    while n > 0:
        d -= DAY
        if is_bday(d):
            n -= 1
    return d


def bday_span(start: date, due: date) -> int:
    """Business days from start to due, inclusive."""
    n, d = 0, start
    while d <= due:
        n += is_bday(d)
        d += DAY
    return n


def at(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime.combine(d, time(hh, mm), tzinfo=UTC)


def jira_ts(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.000+0000")


# ---------------------------------------------------------------- model
@dataclass(frozen=True)
class Person:
    name: str
    account_id: str

    def json(self) -> dict:
        return {"accountId": self.account_id, "displayName": self.name, "active": True}


@dataclass
class Change:
    ts: datetime
    author: Person
    field: str  # status | duedate | start | labels | link
    old: object
    new: object


@dataclass
class Issue:
    key: str
    id: str
    squad: dict
    program: dict
    summary: str
    created: datetime
    reporter: Person
    assignee: Person | None
    points: int | None
    start: date | None
    due: date | None
    labels: list[str] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    wp: str | None = None
    actual_start: date | None = None
    actual_done: date | None = None
    stall: tuple[datetime, datetime] | None = None  # no activity between these
    itype: str = "Story"
    priority: str = "Medium"

    def value_at(self, name: str, t: datetime | None = None):
        v = {"start": self.start, "duedate": self.due, "labels": list(self.labels),
             "points": self.points}[name]
        for c in self.changes:
            if c.field == name and (t is None or c.ts <= t):
                v = c.new
        return v

    def status_at(self, t: datetime) -> tuple[str, datetime | None]:
        s, when = "To Do", None
        for c in self.changes:
            if c.field == "status" and c.ts <= t:
                s, when = c.new, c.ts
        return s, when


@dataclass
class Link:
    id: str
    blocker: Issue
    blocked: Issue
    created: datetime
    author: Person


class World:
    def __init__(self, cfg: dict, seed: int):
        self.cfg = cfg
        self.seed = seed
        self.rng = random.Random(seed)
        sim = cfg["sim"]
        self.start: date = sim["start"]
        self.sprint_len: int = sim["sprint_length_days"]
        self.week1: date = sim["week1_as_of"]
        self.base_url: str = sim["jira_base_url"]
        self.squads = {s["id"]: s for s in cfg["squads"]}
        self.programs = {p["id"]: p for p in cfg["programs"]}
        self.issues: list[Issue] = []
        self.links: list[Link] = []
        self.by_wp: dict[str, list[Issue]] = {}
        self.no_ack: set[str] = set()  # link ids that must stay unacknowledged
        self.expected: list[dict] = []
        self._ids = 10000
        self._link_ids = 20000
        self._key_next: dict[str, int] = {}
        self.people: dict[str, list[Person]] = {}
        self.leads: dict[str, Person] = {}
        self._make_people()

    # ---- helpers
    def _account(self) -> str:
        return "712020:" + "%08x-%04x-%04x" % (self.rng.getrandbits(32), self.rng.getrandbits(16),
                                               self.rng.getrandbits(16))

    def _make_people(self):
        used = set()
        for sid, sq in self.squads.items():
            self.leads[sid] = Person(sq["lead"], self._account())
            team = [self.leads[sid]]
            while len(team) < 5:
                n = f"{self.rng.choice(FIRST)} {self.rng.choice(LAST)}"
                if n not in used:
                    used.add(n)
                    team.append(Person(n, self._account()))
            self.people[sid] = team
            self._key_next[sq["key"]] = self.rng.randint(100, 400)

    def planning_ts(self) -> datetime:
        s, e = self.cfg["sim"]["planning_start"], self.cfg["sim"]["planning_end"]
        days = [s + DAY * i for i in range((e - s).days + 1) if is_bday(s + DAY * i)]
        return at(self.rng.choice(days), self.rng.randint(9, 16), self.rng.randint(0, 59))

    def new_issue(self, squad_id, program_id, summary, created, start, due, wp=None,
                  assignee=True, itype="Story") -> Issue:
        sq = self.squads[squad_id]
        key = f"{sq['key']}-{self._key_next[sq['key']]}"
        self._key_next[sq["key"]] += 1
        self._ids += 1
        span = bday_span(start, due) if start and due else None
        points = None
        if span and itype != "Bug":  # bugs go unestimated
            points = self.rng.choice({1: [0.5, 1], 2: [1, 2], 3: [2, 3], 4: [3, 5], 5: [3, 5]}.get(span, [5, 8]))
        iss = Issue(
            key=key, id=str(self._ids), squad=sq, program=self.programs[program_id],
            summary=summary, created=created, reporter=self.leads[squad_id],
            assignee=self.rng.choice(self.people[squad_id][1:]) if assignee else None,
            points=points, start=start, due=due, wp=wp, itype=itype,
        )
        self.issues.append(iss)
        return iss

    def link(self, blocker: Issue, blocked: Issue, created: datetime | None = None,
             author: Person | None = None) -> Link:
        if created is None:
            created = max(blocker.created, blocked.created) + timedelta(minutes=self.rng.randint(3, 50))
        self._link_ids += 1
        lk = Link(str(self._link_ids), blocker, blocked, created,
                  author or self.leads[blocked.squad["id"]])
        self.links.append(lk)
        return lk

    def change(self, iss: Issue, ts, author, fld, new):
        old = iss.value_at(fld, ts)
        iss.changes.append(Change(ts, author, fld, old, new))
        iss.changes.sort(key=lambda c: c.ts)

    def shift(self, iss: Issue, ts, author, n_bdays):
        """Replan: move start and due later by n business days."""
        s, d = iss.value_at("start"), iss.value_at("duedate")
        self.change(iss, ts, author, "start", add_bdays(s, n_bdays))
        self.change(iss, ts + timedelta(seconds=1), author, "duedate", add_bdays(d, n_bdays))

    def sprint_index(self, d: date) -> int:
        return (d - self.start).days // self.sprint_len + 1

    def sprint_bounds(self, n: int) -> tuple[datetime, datetime]:
        s = self.start + DAY * (self.sprint_len * (n - 1))
        return at(s, 7), at(s + DAY * (self.sprint_len - 3), 17)  # Mon 07:00 .. Fri 17:00

    def as_of(self, week: int) -> datetime:
        return at(self.week1 + DAY * 7 * (week - 1), 8)

    # ---- build
    def build(self):
        for prog in self.cfg["programs"]:
            self._build_program(prog)
        self._prereqs()
        self._plant()
        self._size_and_priority()
        self._acknowledge()
        self._schedule_actuals()
        self._transitions()
        return self

    def _build_program(self, prog):
        last_due: dict[str, date] = {}
        for wp in prog["wps"]:
            n = wp["stories"]
            days = wp["days"] if isinstance(wp["days"], list) else [wp["days"]] * n
            assert len(days) == n, wp["id"]
            s = add_bdays(self.start, wp.get("offset", 0))
            for a in wp.get("after", []):
                assert a in last_due, f"{wp['id']}: 'after' must reference an earlier wp ({a})"
                s = max(s, next_bday(last_due[a]))
            stories = []
            for k, step in enumerate(STEPS[n]):
                due = add_bdays(s, days[k] - 1)
                summary = wp["theme"] if step is None else f"{wp['theme']}: {step}"
                itype = "Task" if step and "roll out" in step else "Story"
                stories.append(self.new_issue(wp["squad"], prog["id"], summary,
                                              self.planning_ts(), s, due, wp=wp["id"], itype=itype))
                s = next_bday(due)
            for a, b in zip(stories, stories[1:]):
                self.link(a, b)
            for a in wp.get("after", []):
                self.link(self.by_wp[a][-1], stories[0])
            self.by_wp[wp["id"]] = stories
            last_due[wp["id"]] = stories[-1].due

    def _prereqs(self):
        """Small Tasks and known Bugs a squad clears just before a work package starts."""
        for pr in self.cfg.get("scenario", {}).get("prereqs", []):
            first = self.by_wp[pr["before"]][0]
            due = sub_bdays(first.start, 1)
            start = sub_bdays(due, pr["days"] - 1)
            assert start >= self.start, pr
            iss = self.new_issue(first.squad["id"], first.program["id"], pr["title"], self.planning_ts(),
                                 start, due, itype=pr["type"])
            iss.points = pr.get("points")
            if pr["type"] == "Bug":
                iss.priority = "High"
            self.link(iss, first)

    def _size_and_priority(self):
        """Keep sizes and priorities from tripping R8 anywhere it isn't planted."""
        planted = {k for f in self.expected if f["rule"] == "R8" for k in f["issue_keys"]}
        blockers = {l.blocker.key for l in self.links}
        for iss in self.issues:
            if iss.key in blockers and iss.key not in planted and (iss.points or 0) >= 5:
                iss.points = 3
        for wp_id in ("p2-l1", "p3-l4", "p1-l2"):  # some urgent standalone work
            self.by_wp[wp_id][0].priority = "High"
        for l in self.links:  # other blockers of urgent work stay small
            if l.blocked.priority in ("High", "Highest") and l.blocker.key not in planted:
                if (l.blocker.points or 0) >= 3:
                    l.blocker.points = 2
                assert all(c.field != "points" for c in l.blocker.changes), l.blocker.key

    def _expect(self, problem, rule, title, keys, first_week, **extra):
        self.expected.append({"problem": problem, "rule": rule, "title": title,
                              "issue_keys": [i.key for i in keys], "first_week": first_week, **extra})

    def _plant(self):
        wk = self.as_of
        lead = self.leads

        # 4. Cross-domain interface nobody acknowledged: Infrastructure owes
        #    Reports regional export storage (still open in week 4); the link
        #    has been there since planning, but INFRA never added dep-ack.
        infra, rpt = self.by_wp["p3-infra2"][-1], self.by_wp["p3-rpt"][2]
        assert infra.due < rpt.start, (infra.due, rpt.start)
        self.no_ack.add(self.link(infra, rpt, created=self.planning_ts()).id)
        self._expect(4, "R5", "Cross-domain interface with no owner acknowledgement",
                     [infra, rpt], 1, program="P3")

        # 7. Info: Data Platform's storage story blocks four squads in four
        #    domains, a hub.
        hub = self.by_wp["p3-data"][-1]
        downstream = [self.by_wp[w][0] for w in ("p3-ing", "p3-eng", "p3-prt", "p3-rpt")]
        assert {i.squad["id"] for i in downstream} == {"col-ingest", "sco-engine", "int-partners",
                                                       "exp-reports"}
        self._expect(7, "R7", "Hub squad blocks 4+ others this sprint", [hub], 1,
                     program="P3", squad="plt-data")

        # 2. Date conflict: Core Services re-estimates the last rate-limiting
        #    story (+8 business days) on Fri of week 1; Public API keeps its
        #    start date. Blocker now due after the blocked work starts, and
        #    still open in week 4.
        core, api1 = self.by_wp["p2-core"][-1], self.by_wp["p2-api"][0]
        assert core.due == date(2027, 2, 12) and api1.start == date(2027, 2, 15), (core.due, api1.start)
        self.change(core, at(date(2027, 2, 5), 15, 10), lead["plt-core"], "duedate", add_bdays(core.due, 8))
        self._expect(2, "R2", "Date conflict: blocker due after blocked work starts",
                     [core, api1], 2, program="P2")

        # 8. Big blocker under urgent work: the first Partner API endpoint is
        #    High priority and waits on a 3-point Core story. Visible from the
        #    day the link exists, a week before the date conflict shows up.
        core.points, api1.priority = 3, "High"
        self._expect(8, "R8", "Big blocker: 3+ points under urgent work", [core, api1], 1,
                     program="P2", severity="High")

        # 3. Circular dependency between two squads. Two backlog stories; the
        #    reverse link is added in week 2.
        iam = self.new_issue("plt-identity", "P3", "Sign webhooks with tenant-region keys",
                             self.planning_ts(), None, None, assignee=False)
        evt = self.new_issue("int-events", "P3", "Route events by tenant region",
                             self.planning_ts(), None, None, assignee=False)
        self.link(iam, evt)
        self.link(evt, iam, created=at(date(2027, 2, 4), 11, 5), author=lead["int-events"])
        self._expect(3, "R4", "Circular dependency between two squads", [iam, evt], 2, program="P3")

        # 6. Long chain, negative slack. Scoring Engine re-estimates story 3 of
        #    the v2 scoring path (+6 business days) before it starts; every
        #    downstream squad replans honestly the next morning. No date
        #    conflicts, but the program now ends after its target.
        eng3 = self.by_wp["p1-eng"][2]
        assert eng3.start == date(2027, 2, 15), eng3.start
        eng3.points = 3
        self.change(eng3, at(date(2027, 2, 10), 14, 20), lead["sco-engine"], "duedate",
                    add_bdays(eng3.due, 6))
        self.change(eng3, at(date(2027, 2, 10), 14, 21), lead["sco-engine"], "points", 8)
        down, seen, frontier = [], {eng3.key}, [eng3]
        while frontier:
            cur = frontier.pop(0)
            for l in self.links:
                if l.blocker is cur and l.blocked.key not in seen:
                    seen.add(l.blocked.key)
                    down.append(l.blocked)
                    frontier.append(l.blocked)
        for k, iss in enumerate(down):
            self.shift(iss, at(date(2027, 2, 11), 10, 5 + k), lead[iss.squad["id"]], 6)
        end = self.by_wp["p1-onb"][-1]
        self._expect(6, "R3", "Long chain with negative slack to program target", [eng3, end], 3,
                     program="P1", root_cause=eng3.key, chain_end=end.key)
        #    The same re-estimate takes it from 3 to 8 points: a big blocker
        #    the moment it is resized.
        self._expect(9, "R8", "Big blocker: 5+ points", [eng3, self.by_wp["p1-eng"][3]], 3,
                     program="P1", severity="Medium")

        # 1. Stalled blocker: the hub story (2 points, stall after 7 business
        #    days) goes In Progress on Wed Feb 10 and nothing happens after
        #    that day until the Wed after week 4.
        assert hub.start == date(2027, 2, 10), hub.start
        hub.points = 2
        hub.stall = (at(date(2027, 2, 10), 15, 50), at(date(2027, 2, 24), 9, 0))
        self._expect(1, "R1", "Blocker stalled In Progress with no update", [hub], 4,
                     program="P3", quiet_business_days_at_first_week=7)

        # 5. Dependency added mid-sprint: two days into Sprint 4, Core Services
        #    picks up per-partner quota overrides that Public API story 3 now
        #    needs.
        api3 = self.by_wp["p2-api"][2]
        assert api3.start == date(2027, 2, 23), api3.start
        new = self.new_issue("plt-core", "P2", "Per-partner quota overrides",
                             at(date(2027, 2, 17), 10, 20), date(2027, 2, 17), date(2027, 2, 22))
        new.reporter = lead["int-api"]
        self.link(new, api3, created=at(date(2027, 2, 17), 10, 26), author=lead["int-api"])
        self._expect(5, "R6", "Dependency added mid-sprint", [new, api3], 4, program="P2")

        # Noise: a few standalone stories slip a couple of days. Not risks,
        # just movement for the weekly diff.
        for wp_id in ("p1-l3", "p2-l1", "p3-l2"):
            iss = self.by_wp[wp_id][0]
            when = at(add_bdays(iss.start, 1), 11, self.rng.randint(0, 59))
            self.change(iss, when, iss.assignee, "duedate", add_bdays(iss.due, 2))

    def _acknowledge(self):
        """Cross-domain blockers get dep-ack from their own squad 1-3 days after the link."""
        first_link: dict[str, Link] = {}
        for lk in sorted(self.links, key=lambda l: l.created):
            if lk.blocker.squad["domain"] != lk.blocked.squad["domain"] and lk.id not in self.no_ack:
                first_link.setdefault(lk.blocker.key, lk)
        for lk in first_link.values():
            b = lk.blocker
            if lk.created.date() < self.start:  # planning-time links: acked over the next few days
                when = at(add_bdays(lk.created.date(), self.rng.randint(1, 3)), self.rng.randint(9, 17),
                          self.rng.randint(0, 59))
            else:  # links added mid-flight are agreed on the spot
                when = lk.created + timedelta(hours=2, minutes=self.rng.randint(0, 59))
            self.change(b, when, self.leads[b.squad["id"]], "labels", sorted(b.labels + [ACK_LABEL]))
        for lk in self.links:  # a planted unacked interface must not be acked via another link
            if lk.id in self.no_ack:
                assert lk.blocker.key not in first_link, lk.blocker.key

    def _schedule_actuals(self):
        """Work starts at its planned start or once every blocker is done, whichever is later."""
        dated = [i for i in self.issues if i.start]
        blockers = defaultdict(list)
        for l in self.links:
            if l.blocked.start and l.blocker.start:
                blockers[l.blocked.key].append(l.blocker)
        done: dict[str, date] = {}
        pending = {i.key: i for i in dated}
        while pending:
            progressed = False
            for key, iss in list(pending.items()):
                if any(b.key not in done for b in blockers[key]):
                    continue
                s, d = iss.value_at("start"), iss.value_at("duedate")
                span = bday_span(s, d)
                for b in blockers[key]:
                    s = max(s, next_bday(done[b.key]))
                iss.actual_start = s
                iss.actual_done = add_bdays(s, span - 1)
                if iss.stall:  # resumes the Wed after week 4, done the Monday after
                    iss.actual_done = date(2027, 3, 1)
                done[key] = iss.actual_done
                del pending[key]
                progressed = True
            assert progressed, "cycle among dated issues"

    def _transitions(self):
        """To Do -> In Progress -> (review/rework every 3 bdays) -> In Review -> Done."""
        for iss in self.issues:
            if not iss.actual_start:
                continue
            who = iss.assignee or self.leads[iss.squad["id"]]
            r = random.Random(f"{self.seed}:{iss.key}:tr")
            hm = lambda: (r.randint(9, 11), r.randint(0, 59))  # noqa: E731
            steps = [(at(iss.actual_start, *hm()), "In Progress")]
            if iss.stall:
                steps += [(at(date(2027, 2, 26), 14, 5), "In Review"), (at(iss.actual_done, 15, 30), "Done")]
            else:
                t, review_day = iss.actual_start, iss.actual_done
                if bday_span(iss.actual_start, iss.actual_done) >= 3:
                    review_day = add_bdays(iss.actual_start, bday_span(iss.actual_start, iss.actual_done) - 2)
                while bday_span(t, review_day) > 4:
                    t = add_bdays(t, 3)
                    steps.append((at(t, 13, r.randint(0, 59)), "In Review"))
                    t = next_bday(t)
                    steps.append((at(t, 10, r.randint(0, 59)), "In Progress"))
                if review_day != iss.actual_done:
                    steps.append((at(review_day, 14, r.randint(0, 59)), "In Review"))
                steps.append((at(iss.actual_done, 16, r.randint(0, 59)), "Done"))
            prev = "To Do"
            for ts, s in steps:
                iss.changes.append(Change(ts, who, "status", prev, s))
                prev = s
            iss.changes.sort(key=lambda c: c.ts)

    # ---- render
    def last_activity(self, iss: Issue, t: datetime) -> datetime | None:
        """Comments and commits: one touch per business day while work is in flight."""
        status, _ = iss.status_at(t)
        if STATUSES[status][1] != "indeterminate":
            return None
        d = t.date()
        while d >= iss.actual_start:
            if is_bday(d):
                r = random.Random(f"{self.seed}:{iss.key}:{d}")
                ts = at(d, r.randint(9, 17), r.randint(0, 59))
                if ts <= t and not (iss.stall and iss.stall[0] < ts < iss.stall[1]):
                    return ts
            d -= DAY
        return None

    def sprints_at(self, iss: Issue, t: datetime) -> list[dict] | None:
        s = iss.value_at("start", t)
        if not s:
            return None
        first = self.sprint_index(s)
        if self.sprint_bounds(first)[0] > t:
            return None
        cur = self.sprint_index(t.date())
        done_on = iss.actual_done if iss.status_at(t)[0] == "Done" else None
        out = []
        for n in range(first, max(first, cur) + 1):
            start, end = self.sprint_bounds(n)
            if start > t:
                break
            if n > first and done_on and done_on <= self.sprint_bounds(n - 1)[1].date():
                break
            state = "future" if start > t else ("closed" if end < t else "active")
            board = list(self.squads).index(iss.squad["id"]) + 1
            sp = {"id": board * 100 + n, "name": f"{iss.squad['key']} Sprint {n}", "state": state,
                  "boardId": board, "goal": "", "startDate": jira_ts(start), "endDate": jira_ts(end)}
            if state == "closed":
                sp["completeDate"] = jira_ts(end)
            out.append(sp)
        return out or None

    def _status_json(self, name: str) -> dict:
        sid, ckey, cid, cname, colour = STATUSES[name]
        return {"self": f"{self.base_url}/rest/api/3/status/{sid}", "id": sid, "name": name,
                "statusCategory": {"id": cid, "key": ckey, "colorName": colour, "name": cname}}

    def _brief(self, iss: Issue, t: datetime) -> dict:
        return {"id": iss.id, "key": iss.key, "self": f"{self.base_url}/rest/api/3/issue/{iss.id}",
                "fields": {"summary": iss.summary, "status": self._status_json(iss.status_at(t)[0]),
                           "priority": {"name": iss.priority, "id": PRIORITY_IDS[iss.priority]},
                           "issuetype": {"id": ISSUE_TYPES[iss.itype], "name": iss.itype}}}

    def render_issue(self, iss: Issue, t: datetime) -> dict:
        status, _ = iss.status_at(t)
        links, link_items = [], []
        for l in self.links:
            if l.created > t or (l.blocker is not iss and l.blocked is not iss):
                continue
            base = {"id": l.id, "self": f"{self.base_url}/rest/api/3/issueLink/{l.id}",
                    "type": {**BLOCKS, "self": f"{self.base_url}/rest/api/3/issueLinkType/10000"}}
            if l.blocker is iss:
                links.append({**base, "outwardIssue": self._brief(l.blocked, t)})
                link_items.append((l.created, l.author, {"field": "Link", "fieldtype": "jira",
                                   "from": None, "fromString": None, "to": l.blocked.key,
                                   "toString": f"This issue blocks {l.blocked.key}"}))
            else:
                links.append({**base, "inwardIssue": self._brief(l.blocker, t)})
                link_items.append((l.created, l.author, {"field": "Link", "fieldtype": "jira",
                                   "from": None, "fromString": None, "to": l.blocker.key,
                                   "toString": f"This issue is blocked by {l.blocker.key}"}))

        items = list(link_items)
        for c in iss.changes:
            if c.ts > t:
                continue
            if c.field == "status":
                it = {"field": "status", "fieldtype": "jira", "fieldId": "status",
                      "from": STATUSES[c.old][0], "fromString": c.old,
                      "to": STATUSES[c.new][0], "toString": c.new}
            elif c.field == "duedate":
                it = {"field": "duedate", "fieldtype": "jira", "fieldId": "duedate",
                      "from": str(c.old), "fromString": f"{c.old} 00:00:00.0",
                      "to": str(c.new), "toString": f"{c.new} 00:00:00.0"}
            elif c.field == "start":
                it = {"field": "Start date", "fieldtype": "custom", "fieldId": F_START,
                      "from": str(c.old), "fromString": str(c.old), "to": str(c.new), "toString": str(c.new)}
            elif c.field == "points":
                it = {"field": "Story point estimate", "fieldtype": "custom", "fieldId": F_POINTS,
                      "from": str(c.old), "fromString": str(c.old), "to": str(c.new), "toString": str(c.new)}
            else:  # labels
                it = {"field": "labels", "fieldtype": "jira", "fieldId": "labels", "from": None,
                      "fromString": " ".join(c.old), "to": None, "toString": " ".join(c.new)}
            items.append((c.ts, c.author, it))

        items.sort(key=lambda x: (x[0], x[2]["field"]))
        histories, grouped = [], defaultdict(list)
        for ts, who, it in items:
            grouped[(ts, who)].append(it)
        for n, ((ts, who), its) in enumerate(sorted(grouped.items(), key=lambda kv: kv[0][0])):
            histories.append({"id": f"{iss.id}{n:03d}", "author": who.json(), "created": jira_ts(ts),
                              "items": its})

        touched = [iss.created] + [ts for ts, _, _ in items]
        act = self.last_activity(iss, t)
        if act:
            touched.append(act)
        start, due, labels = iss.value_at("start", t), iss.value_at("duedate", t), iss.value_at("labels", t)
        done_ts = next((c.ts for c in reversed(iss.changes) if c.field == "status" and c.new == "Done"
                        and c.ts <= t), None)
        fields = {
            "summary": iss.summary,
            "issuetype": {"id": ISSUE_TYPES[iss.itype], "name": iss.itype, "subtask": False},
            "project": {"key": iss.squad["key"], "name": iss.squad["name"]},
            "status": self._status_json(status),
            "priority": {"name": iss.priority, "id": PRIORITY_IDS[iss.priority]},
            "assignee": iss.assignee.json() if iss.assignee else None,
            "reporter": iss.reporter.json(),
            "created": jira_ts(iss.created),
            "updated": jira_ts(max(touched)),
            "resolutiondate": jira_ts(done_ts) if done_ts else None,
            "duedate": str(due) if due else None,
            "labels": labels,
            "issuelinks": links,
            F_START: str(start) if start else None,
            F_SPRINT: self.sprints_at(iss, t),
            F_POINTS: iss.value_at("points", t),
            F_SQUAD: {"value": iss.squad["name"], "id": iss.squad["id"]},
            F_DOMAIN: {"value": iss.squad["domain"]},
            F_PROGRAM: {"value": iss.program["name"], "id": iss.program["id"]},
        }
        return {"expand": "operations,changelog", "id": iss.id,
                "self": f"{self.base_url}/rest/api/3/issue/{iss.id}", "key": iss.key, "fields": fields,
                "changelog": {"startAt": 0, "maxResults": len(histories), "total": len(histories),
                              "histories": histories}}

    def snapshot(self, week: int) -> dict:
        t = self.as_of(week)
        issues = [self.render_issue(i, t) for i in sorted(self.issues, key=lambda i: int(i.id))
                  if i.created <= t]
        return {
            "_radar": {"source": "synthetic", "week": week, "as_of": jira_ts(t), "seed": self.seed,
                       "active_sprint": self.sprint_index(t.date())},
            # Shape of GET /rest/api/3/search/jql?expand=names,changelog (one page, isLast).
            "issues": issues,
            "isLast": True,
            "names": FIELD_NAMES,
        }


# ---------------------------------------------------------------- cli
def load_config(path: Path = ROOT / "config" / "org.toml") -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def parse_weeks(spec: str) -> list[int]:
    if "-" in spec:
        a, b = spec.split("-", 1)
        return list(range(int(a), int(b) + 1))
    return [int(spec)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--weeks", default="1-4", help="week or range, e.g. 3 or 1-4")
    ap.add_argument("--seed", type=int, help="override sim.seed")
    ap.add_argument("--config", type=Path, default=ROOT / "config" / "org.toml")
    ap.add_argument("--out", type=Path, default=ROOT / "data")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    seed = args.seed if args.seed is not None else cfg["sim"]["seed"]
    world = World(cfg, seed).build()
    args.out.mkdir(parents=True, exist_ok=True)
    for w in parse_weeks(args.weeks):
        snap = world.snapshot(w)
        (args.out / f"issues_week{w}.json").write_text(json.dumps(snap, indent=1) + "\n")
        print(f"week {w}: {len(snap['issues'])} issues as of {snap['_radar']['as_of']}")
    (args.out / "expected_flags.json").write_text(json.dumps(
        {"seed": seed, "note": "Ground truth for the eval. Never sent to the model.",
         "flags": world.expected}, indent=1) + "\n")


if __name__ == "__main__":
    main()
