"""Tiny builder for hand-made Jira search/jql responses, for unit tests."""
from __future__ import annotations

from radar import model

CATEGORY = {"To Do": "new", "In Progress": "indeterminate", "In Review": "indeterminate", "Done": "done"}
SPRINT_4 = {"id": 4, "name": "Sprint 4", "state": "active",
            "startDate": "2027-02-15T07:00:00.000+0000", "endDate": "2027-02-26T17:00:00.000+0000"}
SPRINT_3 = {"id": 3, "name": "Sprint 3", "state": "closed",
            "startDate": "2027-02-01T07:00:00.000+0000", "endDate": "2027-02-12T17:00:00.000+0000"}


def ts(d: str, hm: str = "10:00") -> str:
    return f"{d}T{hm}:00.000+0000"


class Jira:
    def __init__(self, as_of: str = "2027-02-22"):  # a Monday
        self.as_of = ts(as_of, "08:00")
        self.issues: dict[str, dict] = {}
        self._link = 0

    def issue(self, key, *, squad="sq-a", domain="Platform", program="P1", status="To Do", itype="Story",
              points=None, priority="Medium", start=None, due=None, labels=(), updated="2027-02-19",
              sprint=None, resolved=None):
        self.issues[key] = {
            "key": key,
            "fields": {
                "summary": f"{key} summary", "issuetype": {"name": itype},
                "status": {"name": status, "statusCategory": {"key": CATEGORY[status]}},
                "priority": {"name": priority},
                "assignee": None,
                "created": ts("2026-12-08"), "updated": ts(updated, "15:00"),
                "resolutiondate": ts(resolved, "16:00") if resolved else None,
                "duedate": due, "labels": list(labels), "issuelinks": [],
                model.F_START: start, model.F_SPRINT: [sprint] if isinstance(sprint, dict) else sprint,
                model.F_POINTS: points,
                model.F_SQUAD: {"id": squad, "value": squad.upper()},
                model.F_DOMAIN: {"value": domain},
                model.F_PROGRAM: {"id": program, "value": program},
            },
            "changelog": {"histories": []},
        }
        return self

    def link(self, a, b, created="2026-12-10"):
        self._link += 1
        lid = str(self._link)
        t = {"name": "Blocks", "inward": "is blocked by", "outward": "blocks"}
        self.issues[a]["fields"]["issuelinks"].append({"id": lid, "type": t, "outwardIssue": {"key": b}})
        self.issues[b]["fields"]["issuelinks"].append({"id": lid, "type": t, "inwardIssue": {"key": a}})
        when = ts(created) if len(created) == 10 else created
        self.history(a, when, {"field": "Link", "to": b, "toString": f"This issue blocks {b}"})
        self.history(b, when, {"field": "Link", "to": a, "toString": f"This issue is blocked by {a}"})
        return self

    def history(self, key, when, item):
        self.issues[key]["changelog"]["histories"].append({"created": when, "items": [item]})
        return self

    def due_change(self, key, when, old, new):
        return self.history(key, ts(when), {"field": "duedate", "from": old, "to": new})

    def raw(self) -> dict:
        return {"_radar": {"as_of": self.as_of, "source": "test"}, "issues": list(self.issues.values())}

    def snap(self):
        return model.load(self.raw())
