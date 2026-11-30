"""Static report site: one page, six tabs, built from data/ with no server.

  python -m radar.site                       # latest week in data/ -> site/
  python -m radar.site --week 3 --no-model   # template digest and template-only eval
  python -m radar.site --eval-from out/eval.json

Tabs: Map, Risks, Weekly status, PMO export, Scale (placeholder until step 5),
Eval. Everything on the page is computed here from the snapshots; the only
model-written text is the digest, and it has passed the validator (or it is
the template).
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
from datetime import date
from pathlib import Path

import networkx as nx
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from . import calendar as cal
from . import config, export, model, render, rules
from . import scale as sc
from . import eval as ev
from . import graph as gr
from . import status as st
from .diff import diff as make_diff

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
KEY_RE = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")

COL_W, ROW_H, LANE_GAP = 150, 46, 40   # map layout, in px


# ---------------------------------------------------------------- inputs
def available_weeks(data: Path) -> list[int]:
    return sorted(int(m.group(1)) for p in data.glob("issues_week*.json")
                  if (m := re.fullmatch(r"issues_week(\d+)\.json", p.name)))


def evaluate_weeks(data: Path, upto: int, org: dict, cfg: dict) -> dict[int, rules.Result]:
    programs = config.programs(org)
    return {w: rules.evaluate(model.load(data / f"issues_week{w}.json"), programs, cfg)
            for w in available_weeks(data) if w <= upto}


def first_raised(history: dict[int, rules.Result]) -> dict[str, dict]:
    """Flag id -> the week it first appeared and the warning days it had then."""
    out: dict[str, dict] = {}
    for w in sorted(history):
        for f in history[w].flags:
            out.setdefault(f.id, {"week": w, "as_of": history[w].snapshot.today.isoformat(),
                                  "warning_days": f.warning_days})
    return out


# ---------------------------------------------------------------- risks tab
def _row(f: rules.Flag, raised: dict, deciders: dict) -> dict:
    return {"id": f.id, "rule": f.rule, "title": f.title, "severity": f.severity, "reason": f.reason,
            "keys": f.issue_keys, "root": f.issue_keys[0], "squads": f.squads, "program": f.program,
            "kind": f.kind, "caused_by": f.caused_by, "warning_days": f.warning_days,
            "need_date": f.need_date.isoformat() if f.need_date else None,
            "decider": deciders.get(f.issue_keys[0]), "raised": raised.get(f.id), "knock_ons": [],
            "also_big": False}


def risk_view(res: rules.Result, history: dict[int, rules.Result], org: dict) -> dict:
    """Big blockers (R8) in their own section; every other primary flag in the main list,
    already in rules order (severity, then warning days). Each knock-on is nested once,
    under the first row for its root: the main list if the root has a row there, else the
    big-blocker section."""
    raised = first_raised(history)
    deciders = {g["id"]: g["decider"] for g in st.risk_groups(res, org)}
    rows = [_row(f, raised, deciders) for f in res.primary]
    big = [r for r in rows if r["rule"] == "R8"]
    main = [r for r in rows if r["rule"] != "R8"]
    big_roots = {r["root"] for r in big}
    for r in main:
        r["also_big"] = r["root"] in big_roots
    host: dict[str, dict] = {}
    for r in main + big:
        host.setdefault(r["root"], r)
    orphans = []
    for f in res.flags:
        if f.caused_by:
            k = _row(f, raised, deciders)
            (host[f.caused_by]["knock_ons"] if f.caused_by in host else orphans).append(k)
    count = lambda s: sum(r["severity"] == s for r in rows)  # noqa: E731
    return {"big": big, "main": main, "orphans": orphans,
            "counts": {"total": len(rows), "high": count("High"), "medium": count("Medium"),
                       "info": count("Info"), "big": len(big),
                       "knock_ons": sum(1 for f in res.flags if f.caused_by)}}


# ---------------------------------------------------------------- map tab
def flagged_edges(res: rules.Result, g: nx.DiGraph) -> dict[tuple[str, str], list[str]]:
    """Links a flag is about. R3 marks only consecutive hops on its critical path;
    every other rule marks the links among its own issue keys."""
    out: dict[tuple[str, str], list[str]] = {}
    for f in res.flags:
        ks = f.issue_keys
        pairs = (list(zip(ks, ks[1:])) if f.rule == "R3"
                 else [(a, b) for a in ks for b in ks if a != b])
        for e in pairs:
            if g.has_edge(*e):
                out.setdefault(e, []).append(f.id)
    return out


def domain_order(org: dict) -> list[str]:
    return list(dict.fromkeys(s["domain"] for s in org["squads"]))


def swimlanes(snap, g: nx.DiGraph, keys: list[str], domains: list[str]) -> tuple[dict, dict]:
    """Lay out `keys`: one lane per domain, columns by dependency depth within `keys`
    (blockers left of what they block; a cycle shares one column). Returns node
    positions and lane boxes (centre x, centre y, width, height)."""
    sub = g.subgraph(keys)
    cond = nx.condensation(sub)
    depth = {n: i for i, layer in enumerate(nx.topological_generations(cond))
             for scc in layer for n in cond.nodes[scc]["members"]}
    cells: dict[tuple[str, int], list[str]] = {}
    for n in sorted(keys, key=lambda k: (snap.issues[k].program or "", k)):
        cells.setdefault((snap.issues[n].domain, depth[n]), []).append(n)
    max_depth = max(depth.values(), default=0)
    pos, lanes, y = {}, {}, 0.0
    for d in domains:
        h = max((len(v) for (dom, _), v in cells.items() if dom == d), default=0)
        if not h:
            continue
        lanes[d] = {"x": (max_depth / 2) * COL_W, "y": y + (h - 1) * ROW_H / 2,
                    "w": (max_depth + 1) * COL_W, "h": h * ROW_H + LANE_GAP / 2}
        for (dom, col), ks in cells.items():
            if dom == d:
                for row, k in enumerate(ks):
                    pos[k] = {"x": col * COL_W, "y": y + row * ROW_H}
        y += h * ROW_H + LANE_GAP
    return pos, lanes


def map_elements(res: rules.Result, org: dict) -> dict:
    """Nodes, edges and two precomputed swimlane layouts: every linked issue, and open
    work only (used while "Hide done" is on, so done work leaves no gaps). Positions are
    computed here so the map is the same every build. Issues with no links are left off
    the map and counted."""
    snap = res.snapshot
    g = gr.build(snap)
    domains = domain_order(org)
    linked = sorted(n for n in g if g.degree(n) > 0)
    open_linked = [k for k in linked if snap.issues[k].open]
    pos_all, lanes_all = swimlanes(snap, g, linked, domains)
    pos_open, lanes_open = swimlanes(snap, g, open_linked, domains)

    flag_by_issue: dict[str, list[str]] = {}
    for f in res.flags:
        for k in f.issue_keys:
            flag_by_issue.setdefault(k, []).append(f.id)
    big = {f.issue_keys[0] for f in res.flags if f.rule == "R8"}
    edges_flagged = flagged_edges(res, g)

    lanes = [{"data": {"id": f"lane::{d}", "label": d, "lane": True, "domain_index": domains.index(d),
                       "all": lanes_all[d], "open": lanes_open.get(d)},
              "position": {"x": lanes_all[d]["x"], "y": lanes_all[d]["y"]}, "classes": "lane"}
             for d in domains if d in lanes_all]
    nodes = []
    for k in linked:
        i = snap.issues[k]
        nodes.append({"data": {
            "id": k, "label": k, "summary": i.summary, "domain": i.domain,
            "domain_index": domains.index(i.domain), "squad": i.squad_name,
            "program": i.program, "program_name": i.program_name, "type": i.itype,
            "status": i.status, "category": i.category, "priority": i.priority,
            "points": i.points, "start": i.start.isoformat() if i.start else None,
            "due": i.due.isoformat() if i.due else None, "assignee": i.assignee,
            "flags": flag_by_issue.get(k, []), "flagged": bool(flag_by_issue.get(k)),
            "big": k in big, "pos_all": pos_all[k], "pos_open": pos_open.get(k, pos_all[k])},
            "position": dict(pos_all[k]),
            "classes": " ".join(c for c in (
                "done" if not i.open else "", "flagged" if flag_by_issue.get(k) else "",
                "big" if k in big else "") if c)})

    edges = []
    for l in snap.links:
        fl = edges_flagged.get((l.blocker, l.blocked), [])
        done = not (snap.issues[l.blocker].open and snap.issues[l.blocked].open)
        edges.append({"data": {"id": f"link-{l.id}", "source": l.blocker, "target": l.blocked,
                               "flags": fl, "flagged": bool(fl)},
                      "classes": " ".join(c for c in ("flagged" if fl else "", "done" if done else "") if c)})
    return {"elements": lanes + nodes + edges, "domains": domains,
            "unlinked": len(snap.issues) - len(linked), "nodes": len(nodes), "edges": len(edges),
            "open_nodes": len(open_linked),
            "flagged_edges": sum(1 for e in edges if e["data"]["flagged"])}


def flag_index(res: rules.Result) -> dict[str, dict]:
    return {f.id: {"id": f.id, "rule": f.rule, "title": f.title, "severity": f.severity,
                   "reason": f.reason, "keys": f.issue_keys, "warning_days": f.warning_days,
                   "caused_by": f.caused_by} for f in res.flags}


# ---------------------------------------------------------------- status tab
def _inline(text: str, keys: set[str] | None) -> str:
    """Escape, then **bold**, then link issue keys to the map (all keys if `keys` is None)."""
    s = html.escape(text, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return KEY_RE.sub(lambda m: (f'<a class="key" href="#map" data-key="{m.group(0)}">{m.group(0)}</a>'
                                 if keys is None or m.group(0) in keys else m.group(0)), s)


def md_to_html(md: str, keys: set[str] = frozenset()) -> str:
    """The digest's small markdown subset: paragraphs, **bold**, numbered and bullet lists."""
    out = []
    for block in re.split(r"\n\s*\n", md.strip()):
        lines = block.splitlines()
        if all(re.match(r"\d+\. ", l) for l in lines):
            out.append("<ol>" + "".join(f"<li>{_inline(re.sub(r'^\d+\. ', '', l), keys)}</li>" for l in lines) + "</ol>")
        elif lines[0].startswith("- ") or (len(lines) > 1 and all(l.startswith("- ") for l in lines[1:])):
            head = [] if lines[0].startswith("- ") else [f"<p>{_inline(lines[0], keys)}</p>"]
            items = lines if lines[0].startswith("- ") else lines[1:]
            out.append("".join(head) + "<ul>" + "".join(f"<li>{_inline(l[2:], keys)}</li>" for l in items) + "</ul>")
        else:
            out.append(f"<p>{_inline(' '.join(lines), keys)}</p>")
    return "\n".join(out)


def source_note(status: dict) -> dict:
    tries = status["attempts"]
    if status["source"] == "model":
        return {"kind": "model", "text": f"Written by Claude ({status['model']}); passed the validator "
                f"on attempt {len(tries)} of {max(len(tries), 2)}."}
    if not tries:
        return {"kind": "template", "text": "Written by the template: no model was called this run "
                "(no Anthropic credentials, or --no-model)."}
    failed = any(e.startswith("model call failed") for a in tries for e in a["errors"])
    why = "the API call failed" if failed else f"the validator rejected {len(tries)} model drafts"
    return {"kind": "fallback", "text": f"Written by the template because {why}."}


def changes_view(prev: rules.Result | None, cur: rules.Result) -> dict:
    d = make_diff(prev, cur)
    if d.get("first_run"):
        return {"first_run": True}
    def label(fid, res):
        f = next((x for x in res.flags if x.id == fid), None)
        return {"id": fid, "title": f.title, "severity": f.severity, "root": f.issue_keys[0],
                "reason": f.reason} if f else {"id": fid, "title": fid, "severity": "", "root": "", "reason": ""}
    progs = {pid: fc.name for pid, fc in cur.forecasts.items()}
    return {
        "first_run": False, "since": d["since"], "as_of": d["as_of"],
        "counts": {"done": len(d["completed"]), "started": len(d["started"]), "slips": len(d["slips"]),
                   "new_links": len(d["new_links"]), "flags_new": len(d["flags_new"]),
                   "flags_cleared": len(d["flags_cleared"])},
        "flags_new": [label(i, cur) for i in d["flags_new"]],
        "flags_cleared": [label(i, prev) for i in d["flags_cleared"]],
        "new_links": d["new_links"], "removed_links": d["removed_links"],
        "date_moves": d["date_moves"], "reestimates": d["reestimates"],
        "completed": d["completed"], "started": d["started"],
        "forecast": [{"id": pid, "name": progs.get(pid, pid), **v} for pid, v in d["forecast"].items()],
    }


# ---------------------------------------------------------------- scale tab
def _nice_scale(v: float) -> tuple[int, int]:
    """Axis max and tick step: 4-5 round ticks covering v plus a little headroom."""
    for step in (5, 10, 20, 25, 40, 50, 100, 200, 250, 500):
        top = int(-(-v * 1.08 // step) * step)
        if top / step <= 5:
            return top, step
    return int(v * 1.1), int(v * 1.1)


def scale_view(scale: dict) -> dict:
    """Grouped bars per org size: manual chase touches vs radar alerts (mean over seeds,
    with a min-max range line), and one TPM's weekly capacity as a reference line."""
    cap = scale["assumptions"]["effort"]["tpm_weekly_touches"]
    sizes = scale["sizes"]
    W, H, L, R, T, B = 640, 300, 44, 16, 16, 36
    pw, ph = W - L - R, H - T - B
    ymax, step = _nice_scale(max([s["manual_touches"]["max"] for s in sizes] + [cap]))
    y = lambda v: T + ph - ph * v / ymax  # noqa: E731
    gw, bw, gap = pw / len(sizes), 40, 2
    groups = []
    for i, s in enumerate(sizes):
        cx = L + gw * (i + 0.5)
        bars = []
        for j, (key, cls, name) in enumerate((("manual_touches", "s-manual", "Manual chase"),
                                              ("radar_touches", "s-radar", "Radar alerts"))):
            st = s[key]
            x = cx - bw - gap / 2 if j == 0 else cx + gap / 2
            top, base = y(st["mean"]), y(0)
            r = min(4, max(0, base - top))
            path = (f"M{x:.1f},{base:.1f} V{top + r:.1f} Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f} "
                    f"H{x + bw - r:.1f} Q{x + bw:.1f},{top:.1f} {x + bw:.1f},{top + r:.1f} V{base:.1f} Z")
            bars.append({"cls": cls, "name": name, "path": path, "x": x + bw / 2, "label_y": y(st["max"]) - 6,
                         "mean": st["mean"], "min": st["min"], "max": st["max"],
                         "range": (y(st["min"]), y(st["max"]))})
        groups.append({"squads": s["squads"], "x": cx, "bars": bars})
    ticks = [{"v": v, "y": y(v)} for v in range(0, ymax + 1, step)]
    first_over = next((s["squads"] for s in sizes if s["manual_touches"]["mean"] > cap), None)
    radar_over = next((s["squads"] for s in sizes if s["radar_touches"]["mean"] > cap), None)
    big = sizes[-1]
    return {"w": W, "h": H, "left": L, "right": W - R, "base": y(0), "top": T, "groups": groups, "ticks": ticks,
            "cap": cap, "cap_y": y(cap), "first_over": first_over, "radar_over": radar_over, "largest": big,
            "sizes": sizes, "assumptions": scale["assumptions"], "sim": scale["sim"]}


# ---------------------------------------------------------------- render
def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(HERE / "templates"),
                      autoescape=select_autoescape(["html", "j2"]), trim_blocks=True, lstrip_blocks=True)
    env.filters["d"] = lambda s: cal.fmt(date.fromisoformat(s)) if s else "no date"
    env.filters["signed"] = lambda n: "n/a" if n is None else f"{n:+d}"
    env.filters["slack"] = render.slack_words
    env.filters["linkkeys"] = lambda t: Markup(_inline(str(t), None))
    return env


def build(out: Path = ROOT / "site", data: Path = ROOT / "data", week: int | None = None,
          client=None, model_name: str | None = None, eval_result: dict | None = None,
          org: dict | None = None, cfg: dict | None = None) -> dict:
    org, cfg = org or config.load_org(), cfg or config.load_rules()
    weeks = available_weeks(data)
    if not weeks:
        raise SystemExit(f"no issues_week*.json in {data}; run python generate.py")
    week = week or weeks[-1]
    history = evaluate_weeks(data, week, org, cfg)
    cur, prev = history[week], history.get(week - 1)

    status = st.write_status(cur, prev, org, cfg, client=client, model_name=model_name)
    if eval_result is None:
        eval_result = ev.run(client, model_name if client else None)
    rows = export.rollup(cur, org, cfg)
    scale_result = sc.run(rcfg=cfg)
    mp = map_elements(cur, org)
    keys = set(cur.snapshot.issues)

    ctx = {
        "week": week, "weeks": weeks, "as_of": cur.snapshot.today.isoformat(),
        "source": cur.snapshot.source, "org_counts": {"domains": len(mp["domains"]), "squads": len(org["squads"]),
                                                     "issues": len(cur.snapshot.issues),
                                                     "links": len(cur.snapshot.links)},
        "programs": status["input"]["programs"], "rollup": rows, "columns": export.COLUMNS,
        "risks": risk_view(cur, history, org), "map": mp,
        "status": status, "source_note": source_note(status),
        "digest_html": md_to_html(status["markdown"], keys),
        "changes": changes_view(prev, cur), "eval": eval_result, "scale": scale_view(scale_result),
        "author": "Viacheslav Ulianov", "cfg": cfg,
    }
    ctx["asset_v"] = hashlib.sha256(b"".join(p.read_bytes() for p in sorted((HERE / "static").iterdir()))).hexdigest()[:10]
    payload = {"elements": mp["elements"], "flags": flag_index(cur), "domains": mp["domains"]}

    out.mkdir(parents=True, exist_ok=True)
    page = _env().get_template("index.html.j2").render(
        **ctx, payload=json.dumps(payload, separators=(",", ":")).replace("</", "<\\/"))
    (out / "index.html").write_text(page)
    export.write(rows, cur, out)
    (out / f"status_week{week}.md").write_text(status["markdown"])
    (out / "eval.json").write_text(json.dumps(eval_result, indent=1) + "\n")
    (out / "scale.json").write_text(json.dumps(scale_result, indent=1) + "\n")
    assets = out / "assets"
    if assets.exists():
        shutil.rmtree(assets)
    shutil.copytree(HERE / "static", assets)
    return ctx


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m radar.site")
    ap.add_argument("--week", type=int, default=None, help="default: latest week in --data")
    ap.add_argument("--data", type=Path, default=ROOT / "data")
    ap.add_argument("--out", type=Path, default=ROOT / "site")
    ap.add_argument("--no-model", action="store_true", help="template digest; template-only eval")
    ap.add_argument("--model", default=None)
    ap.add_argument("--eval-from", type=Path, default=None,
                    help="reuse a saved eval (e.g. out/eval.json) instead of running it")
    args = ap.parse_args(argv)
    client = None if args.no_model else st.client_from_env()
    model_name = (args.model or st.os.environ.get("RADAR_MODEL", st.DEFAULT_MODEL)) if client else None
    saved = json.loads(args.eval_from.read_text()) if args.eval_from else None
    ctx = build(args.out, args.data, args.week, client, model_name, saved)
    r = ctx["risks"]["counts"]
    print(f"{args.out / 'index.html'}: week {ctx['week']}, {r['total']} flags ({r['big']} big blockers), "
          f"{r['knock_ons']} knock-ons; digest by {ctx['status']['source']}; "
          f"eval {'passed' if ctx['eval']['summary']['passed'] else 'FAILED'}")


if __name__ == "__main__":
    main()
