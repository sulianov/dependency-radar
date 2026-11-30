"""Scale simulation: does the radar keep coordination cheap as the org grows?

  python -m radar.scale            # -> out/scale.json and a table

Builds seeded synthetic orgs of 6, 12 and 18 squads (config/scale.toml), plants
problems on cross-squad handoffs at fixed rates, and runs the real rules
(R1-R8, config/rules.toml) on each. For every size it reports cross-squad
handoffs, alerts, warning days, and the weekly "touches" a TPM spends: chasing
every open handoff by hand versus one conversation per alert.

Everything here is a synthetic simulation. The rules are the only part shared
with the main scenario.
"""
from __future__ import annotations

import argparse
import json
import random
import statistics
import tomllib
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from . import calendar as cal
from . import config, rules
from .model import Issue, Link, Snapshot

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = "SIM"
PLANT_RULE = {"stalled_blocker": "R1", "date_conflict": "R2", "unacknowledged": "R5",
              "added_mid_sprint": "R6", "big_blocker": "R8"}


def load(path: Path = ROOT / "config" / "scale.toml") -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def _ts(d: date, hh: int = 10, mm: int = 0) -> datetime:
    return datetime.combine(d, time(hh, mm), tzinfo=timezone.utc)


def _prev_bday(d: date) -> date:
    d -= cal.DAY
    while not cal.is_bday(d):
        d -= cal.DAY
    return d


def _sub_bdays(d: date, n: int) -> date:
    for _ in range(n):
        d = _prev_bday(d)
    return d


def _key_prefix(i: int) -> str:
    """S01, S02, ... as Jira project keys."""
    return f"S{i + 1:02d}"


# ---------------------------------------------------------------- one org
def simulate(n_squads: int, seed: int, cfg: dict, rcfg: dict) -> tuple[Snapshot, list[dict]]:
    """A synthetic org snapshot and the problems planted in it (rule, issue keys)."""
    rng = random.Random(f"scale-{n_squads}-{seed}")
    sim, deps, probs = cfg["sim"], cfg["deps"], cfg["problems"]
    today = sim["as_of"]
    as_of = _ts(today, 8)
    sprint = {"id": 1, "name": "Sprint 4", "state": "active",
              "startDate": _ts(sim["sprint_start"], 7).strftime("%Y-%m-%dT%H:%M:%S.000+0000"),
              "endDate": _ts(sim["sprint_end"], 17).strftime("%Y-%m-%dT%H:%M:%S.000+0000")}
    sprint_start_ts = _ts(sim["sprint_start"], 7)
    planning = _ts(date(2026, 12, 10))
    ack = rcfg["R5"]["ack_label"]
    n_domains = max(1, -(-n_squads // sim["squads_per_domain"]))

    issues: dict[str, Issue] = {}
    links: list[Link] = []
    streams: list[list[Issue]] = []
    for s in range(n_squads):
        squad, domain = f"sq-{s + 1:02d}", f"Domain {chr(65 + s % n_domains)}"
        start = cal.add_bdays(sim["quarter_start"], rng.randint(0, sim["max_offset_days"]))
        stream = []
        for k in range(sim["stories_per_squad"]):
            due = cal.add_bdays(start, sim["story_days"] - 1)
            key = f"{_key_prefix(s)}-{101 + k}"
            if due < today:
                status, cat, updated, resolved = "Done", "done", _ts(due, 16), _ts(due, 16)
            elif start <= today:
                status, cat, updated, resolved = "In Progress", "indeterminate", _ts(_prev_bday(today), 15), None
            else:
                status, cat, updated, resolved = "To Do", "new", planning, None
            overlaps = start <= sim["sprint_end"] and due >= sim["sprint_start"] and cat != "done"
            iss = Issue(key=key, summary=f"Squad {s + 1} story {k + 1}", itype="Story", status=status,
                        category=cat, priority="Medium", squad=squad, squad_name=f"Squad {s + 1:02d}",
                        domain=domain, program=PROGRAM, program_name="Simulated quarter", start=start,
                        due=due, points=float(rng.choice([1, 2, 3])), labels=[], created=planning,
                        updated=updated, resolved=resolved, sprints=[dict(sprint)] if overlaps else [],
                        assignee=None)
            issues[key] = iss
            stream.append(iss)
            start = cal.next_bday(due)
        for a, b in zip(stream, stream[1:]):
            links.append(Link(f"in-{a.key}", a.key, b.key, planning))
        streams.append(stream)

    # cross-squad handoffs: upcoming work in squad b waits on open work in squad a
    soon = cal.add_bdays(today, 2)
    handoffs = []
    for a in range(n_squads):
        for b in range(n_squads):
            if a == b or rng.random() >= deps["pair_probability"]:
                continue
            future = [i for i in streams[b] if i.start >= soon]
            if not future:
                continue
            blocked = rng.choice(future)
            cands = [i for i in streams[a] if i.open and i.due < blocked.start]
            if not cands:
                continue
            blocker = cands[-1]
            if any(l.blocker == blocker.key and l.blocked == blocked.key for l in links):
                continue
            lk = Link(f"x-{blocker.key}-{blocked.key}", blocker.key, blocked.key, planning)
            links.append(lk)
            handoffs.append(lk)
            if ack not in blocker.labels:
                blocker.labels.append(ack)

    # plant problems at the configured rates, where each one can apply
    planted = []
    unacked: set[str] = set()
    for lk in handoffs:
        a, b = issues[lk.blocker], issues[lk.blocked]
        if a.in_progress and rng.random() < probs["stalled_blocker"]:
            limit = rules.stall_limit(a, rcfg["R1"])
            a.updated = _ts(_sub_bdays(today, limit + 1), 15)
            planted.append({"problem": "stalled_blocker", "keys": [a.key, b.key]})
        if rng.random() < probs["date_conflict"]:
            a.due = cal.add_bdays(b.start, 2)
            planted.append({"problem": "date_conflict", "keys": [a.key, b.key]})
        if a.domain != b.domain and rng.random() < probs["unacknowledged"]:
            unacked.add(a.key)
            planted.append({"problem": "unacknowledged", "keys": [a.key, b.key]})
        if b.active_sprint and rng.random() < probs["added_mid_sprint"]:
            lk.created = _ts(_prev_bday(today), 11)
            planted.append({"problem": "added_mid_sprint", "keys": [a.key, b.key]})
        if rng.random() < probs["big_blocker"]:
            a.points = float(rcfg["R8"]["big_points"])
            planted.append({"problem": "big_blocker", "keys": [a.key, b.key]})
    for k in unacked:
        issues[k].labels.remove(ack)
    return Snapshot(as_of, None, "simulation", issues, links), planted


def _program(snap: Snapshot) -> dict:
    end = max(i.due for i in snap.issues.values())
    return {PROGRAM: {"name": "Simulated quarter", "target": cal.add_bdays(end, 10), "flow": ""}}


def run_one(n_squads: int, seed: int, cfg: dict, rcfg: dict) -> dict:
    snap, planted = simulate(n_squads, seed, cfg, rcfg)
    res = rules.evaluate(snap, _program(snap), rcfg)
    eff = cfg["effort"]
    cross = [l for l in snap.links if snap.issues[l.blocker].squad != snap.issues[l.blocked].squad]
    open_cross = [l for l in cross if snap.issues[l.blocker].open and snap.issues[l.blocked].open]
    warns = [f.warning_days for f in res.primary if f.warning_days is not None]
    caught = sum(any(f.rule == PLANT_RULE[p["problem"]] and set(p["keys"]) <= set(f.issue_keys)
                     for f in res.flags) for p in planted)
    return {
        "squads": n_squads, "seed": seed, "issues": len(snap.issues), "cross_links": len(cross),
        "open_cross_links": len(open_cross), "planted": len(planted), "caught": caught,
        "alerts": len(res.primary), "high": sum(f.severity == "High" for f in res.primary),
        "knock_ons": len(res.flags) - len(res.primary),
        "warning_median": statistics.median(warns) if warns else None,
        "early": sum(w > 0 for w in warns),
        "manual_touches": eff["manual_touches_per_link"] * len(open_cross),
        "radar_touches": eff["radar_touches_per_alert"] * len(res.primary),
        "by_rule": {r: sum(f.rule == r for f in res.primary) for r in sorted({f.rule for f in res.primary})},
    }


def _stat(rows: list[dict], key: str) -> dict:
    vals = [r[key] for r in rows if r[key] is not None]
    if not vals:
        return {"mean": None, "min": None, "max": None}
    return {"mean": round(statistics.mean(vals), 1), "min": min(vals), "max": max(vals)}


def run(cfg: dict | None = None, rcfg: dict | None = None) -> dict:
    cfg, rcfg = cfg or load(), rcfg or config.load_rules()
    runs = [run_one(n, s, cfg, rcfg) for n in cfg["sim"]["sizes"] for s in cfg["sim"]["seeds"]]
    sizes = []
    for n in cfg["sim"]["sizes"]:
        rows = [r for r in runs if r["squads"] == n]
        sizes.append({
            "squads": n, "squad_pairs": n * (n - 1), "seeds": len(rows),
            **{k: _stat(rows, k) for k in ("issues", "open_cross_links", "alerts", "high", "knock_ons",
                                           "warning_median", "manual_touches", "radar_touches")},
            "caught": sum(r["caught"] for r in rows), "planted": sum(r["planted"] for r in rows),
        })
    return {"synthetic": True, "assumptions": {k: cfg[k] for k in ("deps", "problems", "effort")},
            "sim": {k: str(v) if isinstance(v, date) else v for k, v in cfg["sim"].items()},
            "sizes": sizes, "runs": runs}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m radar.scale")
    ap.add_argument("--out", type=Path, default=ROOT / "out" / "scale.json")
    args = ap.parse_args(argv)
    res = run()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=1) + "\n")
    cap = res["assumptions"]["effort"]["tpm_weekly_touches"]
    print("Synthetic simulation (config/scale.toml); mean over seeds, range in brackets.\n")
    print(f"{'squads':>6} {'open handoffs':>15} {'alerts':>13} {'warning days':>13} "
          f"{'manual touches':>16} {'radar touches':>14} {'caught':>8}")
    for s in res["sizes"]:
        def f(k):
            v = s[k]
            return f"{v['mean']:g} [{v['min']:g}-{v['max']:g}]" if v["mean"] is not None else "n/a"
        print(f"{s['squads']:>6} {f('open_cross_links'):>15} {f('alerts'):>13} {f('warning_median'):>13} "
              f"{f('manual_touches'):>16} {f('radar_touches'):>14} {s['caught']:>4}/{s['planted']}")
    print(f"\nOne TPM can chase about {cap} touches a week.")


if __name__ == "__main__":
    main()
