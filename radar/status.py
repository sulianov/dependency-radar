"""Weekly status: rules decide, the model narrates, a validator checks.

  python -m radar.status --week 4              # Claude if credentials are found (key or `ant auth login`), else template
  python -m radar.status --week 4 --no-model   # template only

What the model sees is built here and nowhere else: risk groups already
ranked by the rules, the week's diff, and program metadata. No ticket text.
Severity, ranking, program status (Red/Amber/Green) and who decides are set in
code; the model writes the sentences. If its draft fails validation twice, or
the API call fails, the template writes the status instead.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import date
from pathlib import Path

from . import calendar as cal
from . import config, model, render, rules, validate
from .diff import diff as make_diff
from .diff import summary_line

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "claude-sonnet-5-5"
TOP_N = 3

SYSTEM = """You write the weekly cross-team dependency status for a VP of Engineering.

You get JSON produced by a deterministic rule engine. The rules already decided what is a risk, how severe it is, the order, and who decides. Your job is only to say it clearly.

Rules for what you write:
- Use only issue keys, dates, numbers, squad names and people that appear in the input. Never invent or estimate one.
- Write one entry per item in top_risks, same ids, same order. "what": one sentence on what is wrong, citing at least one of that risk's issue keys. "ask": one concrete action that would remove the risk, imperative voice, citing keys where useful.
- If also_high is not empty, "also" names every one of those ids in one short sentence. Otherwise "also" is null. The page already prints "Also high:" before it, so don't start with those words.
- Don't soften. A High risk is not "minor", "slight", "manageable", "on track", "amber" or "green".
- headline: at most 20 words, the one thing the VP must know this week.
- The headline plus all risks and the also line must stay under 120 words together.
- programs: one entry per program, same order, exactly 3 lines each, at most 25 words per line: (1) what drives the forecast (the critical path, and the slack in words: "N business days past target" or "N business days to spare", never a signed number), (2) the biggest risk or "No open risks.", (3) what changed this week. The header above them already states status, forecast and target, so don't repeat it.
- Plain words. No hedging, no filler, no exclamation marks.

Always reply by calling the write_status tool with the result, never in plain text."""


# ---------------------------------------------------------------- input
def _sev_rank(s: str) -> int:
    return rules.SEVERITY_ORDER[s]


def _facts(res: rules.Result, f: rules.Flag) -> dict:
    snap = res.snapshot
    root = snap.issues.get(f.issue_keys[0])
    facts = {"keys": f.issue_keys}
    if root:
        facts.update(squad=root.squad_name, status=root.status, points=root.points,
                     due=root.due.isoformat() if root.due else None,
                     start=root.start.isoformat() if root.start else None)
    facts.update({k: v for k, v in f.detail.items() if k not in ("link_created",)})
    return facts


def risk_groups(res: rules.Result, org: dict) -> list[dict]:
    leads = {s["id"]: (s["lead"], s["name"]) for s in org["squads"]}
    by_root: dict[str, list[rules.Flag]] = {}
    for f in res.primary:
        by_root.setdefault(f.issue_keys[0], []).append(f)
    groups = []
    for root, flags in by_root.items():
        flags.sort(key=rules.sort_key)
        sev = min((f.severity for f in flags), key=_sev_rank)
        warns = [f.warning_days for f in flags if f.warning_days is not None]
        snap = res.snapshot
        owners = [snap.issues[root].squad]
        if any(f.rule == "R4" for f in flags):
            owners = sorted({snap.issues[k].squad for f in flags if f.rule == "R4" for k in f.issue_keys})
        decider = " and ".join(f"{leads[o][0]} ({leads[o][1]})" for o in owners if o in leads) or "squad lead"
        waiting = res.knock_ons(root)
        keys = list(dict.fromkeys(k for f in flags for k in f.issue_keys))
        groups.append({
            "id": root, "severity": sev, "program": snap.issues[root].program,
            "warning_days": min(warns) if warns else None, "decider": decider, "keys": keys,
            "flags": [{"rule": f.rule, "title": f.title, "severity": f.severity, "reason": f.reason,
                       "warning_days": f.warning_days,
                       "need_date": f.need_date.isoformat() if f.need_date else None,
                       "facts": _facts(res, f)} for f in flags],
            "waiting": {"count": len(waiting), "keys": [w.issue_keys[0] for w in waiting]},
        })
    groups.sort(key=lambda g: (_sev_rank(g["severity"]), g["warning_days"] if g["warning_days"] is not None else 10**6, g["id"]))
    return groups


def program_status(res: rules.Result, cfg: dict) -> list[dict]:
    amber_slack = cfg.get("status", {}).get("amber_slack_days", 3)
    out = []
    for pid, fc in res.forecasts.items():
        flags = [f for f in res.primary if f.program == pid]
        if any(f.severity == "High" for f in flags) or (fc.slack is not None and fc.slack < 0):
            status = "Red"
        elif any(f.severity == "Medium" for f in flags) or (fc.slack is not None and fc.slack <= amber_slack):
            status = "Amber"
        else:
            status = "Green"
        out.append({"id": pid, "name": fc.name, "status": status, "target": fc.target.isoformat(),
                    "forecast_end": fc.end.isoformat() if fc.end else None, "slack": fc.slack,
                    "critical_path_end": fc.end_issue,
                    "flags": [{"id": f.id, "rule": f.rule, "title": f.title, "severity": f.severity,
                               "root": f.issue_keys[0]} for f in sorted(flags, key=rules.sort_key)]})
    return out


def _changes(d: dict, res: rules.Result) -> dict:
    if d.get("first_run"):
        return {"summary": summary_line(d), "first_run": True}
    prog = {pid: {"completed": 0, "slips": 0} for pid in res.forecasts}
    for k in d["completed"]:
        p = res.snapshot.issues[k].program
        if p in prog:
            prog[p]["completed"] += 1
    for k in d["slips"]:
        p = res.snapshot.issues[k].program
        if p in prog:
            prog[p]["slips"] += 1
    return {
        "since": d["since"], "summary": summary_line(d),
        "completed": len(d["completed"]), "started": len(d["started"]),
        "slips": [m for m in d["date_moves"] if m["field"] == "due" and m["business_days"] > 0],
        "reestimates": d["reestimates"], "new_links": [f"{a} blocks {b}" for a, b in d["new_links"]],
        "flags_new": d["flags_new"], "flags_cleared": d["flags_cleared"],
        "forecast": d["forecast"], "by_program": prog,
    }


def build_input(res: rules.Result, prev: rules.Result | None, org: dict, cfg: dict) -> dict:
    groups = risk_groups(res, org)
    top = groups[:TOP_N]
    also = [g for g in groups[TOP_N:] if g["severity"] == "High"]
    count = lambda s: sum(1 for g in groups if g["severity"] == s)  # noqa: E731
    return {
        "week": res.snapshot.week, "as_of": res.snapshot.today.isoformat(),
        "counts": {"high": count("High"), "medium": count("Medium"), "info": count("Info"),
                   "knock_ons": sum(g["waiting"]["count"] for g in groups)},
        "top_risks": top,
        "also_high": [{"id": g["id"], "severity": g["severity"], "decider": g["decider"], "keys": g["keys"],
                       "titles": [f["title"] for f in g["flags"]]} for g in also],
        "other_risks": [{"id": g["id"], "severity": g["severity"], "titles": [f["title"] for f in g["flags"]]}
                        for g in groups[TOP_N:] if g["severity"] != "High"],
        "programs": program_status(res, cfg),
        "changes": _changes(make_diff(prev, res), res),
    }


# ---------------------------------------------------------------- template
def _f(s):
    return cal.fmt(date.fromisoformat(s)) if s else "no date"


def _what_ask(g: dict, programs: dict) -> tuple[str, str]:
    f = g["flags"][0]
    x, keys, root = f["facts"], f["facts"]["keys"], g["id"]
    other = keys[1] if len(keys) > 1 else None
    more = [h["title"].lower() for h in g["flags"][1:]]
    tail = f" Also: {', '.join(more)}." if more else ""
    rule = f["rule"]
    if rule == "R1" and "quiet_days" in x:
        what = f"{root} has had no update for {x['quiet_days']} business days; {len(keys) - 1} items wait on it."
        ask = f"Get {root} moving or reassign it this week."
    elif rule == "R1":
        what = f"{root} is {x.get('late_days')} business days late to start."
        ask = f"Confirm when {root} starts."
    elif rule == "R2":
        what = f"{root} is due {_f(x.get('due'))}, after {other} starts {_f(f['need_date'])}."
        ask = f"Bring {root} in or move {other} to start after {_f(x.get('due'))}."
    elif rule == "R3":
        p = programs[g["program"]]
        what = f"{p['name']} forecasts {_f(p['forecast_end'])} against {_f(p['target'])}; the path runs through {root}."
        ask = f"Cut scope behind {root} or move the {_f(p['target'])} target."
    elif rule == "R4":
        what = f"{' and '.join(keys)} block each other."
        ask = f"Decide which of {' and '.join(keys)} goes first."
    elif rule == "R5":
        what = f"{root} blocks {other} across domains with no acknowledgement from {x.get('squad')}."
        ask = f"{x.get('squad')} to accept or decline {root}."
    elif rule == "R6":
        what = f"{root} was added mid-sprint as a blocker of {other}."
        ask = f"Keep {other} in this sprint only if {root} lands first."
    elif rule == "R7":
        what = f"{x.get('squad')} holds up {len(keys) - 1} items in other squads through {root}."
        ask = f"Check {x.get('squad')}'s sprint load."
    else:  # R8
        pts = x.get("points")
        what = f"{root} is a {pts:g}-point blocker under {other}." if pts is not None else f"{root} is a big blocker under {other}."
        ask = f"Split {root} or confirm it lands before {_f(f['need_date'])}."
    return what + tail, ask


def template(inp: dict) -> dict:
    programs = {p["id"]: p for p in inp["programs"]}
    late = [p["name"] for p in inp["programs"] if p["slack"] is not None and p["slack"] < 0]
    c = inp["counts"]
    risks_word = "high risk" if c["high"] == 1 else "high risks"
    headline = (f"{c['high']} {risks_word}; {', '.join(late)} forecast past target." if late
                else f"{c['high']} {risks_word}; every program forecast within target.")
    risks = []
    for g in inp["top_risks"]:
        what, ask = _what_ask(g, programs)
        risks.append({"id": g["id"], "what": what, "ask": ask})
    def name(g):
        return " and ".join(g["keys"][:2]) if "Circular dependency" in g["titles"] else g["id"]
    also = ("; ".join(f"{name(g)} ({', '.join(t.lower() for t in g['titles'])})" for g in inp["also_high"]) + "."
            if inp["also_high"] else None)
    ch = inp["changes"]
    lines = []
    for p in inp["programs"]:
        l1 = (f"Critical path ends at {p['critical_path_end']}." if p["critical_path_end"]
              else "No dated work to forecast.")
        l2 = (f"Top risk: {p['flags'][0]['root']}, {p['flags'][0]['title'].lower()}." if p["flags"]
              else "No open risks.")
        if ch.get("first_run"):
            l3 = "First week tracked."
        else:
            b = ch["by_program"].get(p["id"], {"completed": 0, "slips": 0})
            l3 = f"This week: {b['completed']} done, {b['slips']} due dates moved later."
        lines.append({"id": p["id"], "lines": [l1, l2, l3]})
    return {"headline": headline, "risks": risks, "also": also, "programs": lines}


# ---------------------------------------------------------------- model
FALLBACK_BETA = "server-side-fallback-2026-07-01"
EFFORT = "medium"  # narration from a fixed input; the rules already did the thinking


def _obj(required: list[str], props: dict) -> dict:
    # strict tool use needs every object closed and every property listed as required
    return {"type": "object", "additionalProperties": False, "required": required, "properties": props}


def tool_spec(inp: dict) -> dict:
    """The write_status tool. Strict, so the arguments always match this schema."""
    return {
        "name": "write_status",
        "description": "Return the weekly status text. Always answer by calling this tool, never in plain text.",
        "strict": True,
        "input_schema": _obj(["headline", "risks", "also", "programs"], {
            "headline": {"type": "string"},
            "risks": {"type": "array", "items": _obj(["id", "what", "ask"], {
                "id": {"type": "string", "enum": [g["id"] for g in inp["top_risks"]] or [""]},
                "what": {"type": "string"}, "ask": {"type": "string"}})},
            "also": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "programs": {"type": "array", "items": _obj(["id", "lines"], {
                "id": {"type": "string", "enum": [p["id"] for p in inp["programs"]]},
                "lines": {"type": "array", "items": {"type": "string"}}})},
        }),
    }


def client_from_env():
    """A client if the SDK finds credentials (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an
    `ant auth login` profile), else None and the template writes the status."""
    try:
        import anthropic
    except ImportError:
        return None
    client = anthropic.Anthropic()
    if not any(getattr(client, a, None) for a in ("api_key", "auth_token", "credentials")):
        return None
    return client


def model_drafts(client, model_name: str, inp: dict, org: dict, attempts: int = 2):
    """Yield (draft, errors, served_by) per attempt; feeds the errors back for the retry.

    Current models refuse forced tool choice, so the call uses tool_choice auto and the
    prompt asks for the tool; a reply without the tool call counts as a failed attempt.
    A safety refusal goes to Anthropic's default fallback model server-side; the validator
    checks whatever comes back the same way."""
    messages = [{"role": "user", "content": validate.dump(inp)}]
    tool = tool_spec(inp)
    for _ in range(attempts):
        resp = client.beta.messages.create(
            model=model_name, max_tokens=16000, system=SYSTEM, tools=[tool], tool_choice={"type": "auto"},
            output_config={"effort": EFFORT}, betas=[FALLBACK_BETA], fallbacks="default", messages=messages)
        served = getattr(resp, "model", model_name)
        if resp.stop_reason == "refusal":
            yield None, ["model refused the request"], served
            return
        use = next((b for b in resp.content if getattr(b, "type", None) == "tool_use"
                    and getattr(b, "name", "write_status") == "write_status"), None)
        if use is None:
            errors = [f"no write_status call (stop_reason {resp.stop_reason})"]
            yield None, errors, served
            messages += [{"role": "assistant", "content": resp.content},
                         {"role": "user", "content": "Call the write_status tool with the status. "
                                                     "Don't answer in plain text."}]
            continue
        draft = dict(use.input)
        errors = validate.validate(inp, draft, org)
        yield draft, errors, served
        if not errors:
            return
        messages += [
            {"role": "assistant", "content": resp.content},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": use.id, "is_error": True,
                                          "content": "Rejected by the validator:\n- " + "\n- ".join(errors)
                                          + "\nFix every point and call write_status again."}]},
        ]


def write_status(res: rules.Result, prev: rules.Result | None, org: dict, cfg: dict,
                 client=None, model_name: str | None = None, attempts: int = 2) -> dict:
    inp = build_input(res, prev, org, cfg)
    model_name = model_name or os.environ.get("RADAR_MODEL", DEFAULT_MODEL)
    log, draft, source = [], None, "template"
    if client is not None:
        try:
            for n, (d, errors, served) in enumerate(model_drafts(client, model_name, inp, org, attempts), 1):
                log.append({"attempt": n, "errors": errors, "served_by": served,
                            "invented_keys": validate.invented_keys(inp, d) if d else []})
                if not errors:
                    draft, source, model_name = d, "model", served
        except Exception as e:  # API down, bad key, malformed reply: the template still ships
            log.append({"attempt": len(log) + 1, "errors": [f"model call failed: {type(e).__name__}: {e}"],
                        "invented_keys": []})
    if draft is None:
        draft = template(inp)
        errors = validate.validate(inp, draft, org)
        if errors:  # the template is ours; if it fails, that's a bug, not a fallback case
            raise AssertionError("template failed validation: " + "; ".join(errors))
    md = render.full(inp, draft)
    return {"week": inp["week"], "as_of": inp["as_of"], "source": source,
            "model": model_name if source == "model" else None, "attempts": log,
            "words": render.word_count(render.digest(inp, draft)),
            "invented_keys": validate.invented_keys(inp, draft),
            "input": inp, "draft": draft, "markdown": md}


# ---------------------------------------------------------------- cli
def evaluate_week(data: Path, week: int, org: dict, cfg: dict):
    programs = config.programs(org)
    cur = rules.evaluate(model.load(data / f"issues_week{week}.json"), programs, cfg)
    prev_path = data / f"issues_week{week - 1}.json"
    prev = rules.evaluate(model.load(prev_path), programs, cfg) if prev_path.exists() else None
    return cur, prev


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m radar.status")
    ap.add_argument("--week", type=int, required=True)
    ap.add_argument("--data", type=Path, default=ROOT / "data")
    ap.add_argument("--out", type=Path, default=ROOT / "out")
    ap.add_argument("--no-model", action="store_true", help="skip the API, use the template")
    ap.add_argument("--model", default=None, help=f"model id (default $RADAR_MODEL or {DEFAULT_MODEL})")
    args = ap.parse_args(argv)

    org, cfg = config.load_org(), config.load_rules()
    cur, prev = evaluate_week(args.data, args.week, org, cfg)
    client = None if args.no_model else client_from_env()
    st = write_status(cur, prev, org, cfg, client=client, model_name=args.model)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"status_week{args.week}.json").write_text(json.dumps(st, indent=1, default=str) + "\n")
    (args.out / f"status_week{args.week}.md").write_text(st["markdown"])
    print(st["markdown"])
    print(f"[{st['source']}{' ' + st['model'] if st['model'] else ''}; {st['words']} words; "
          f"{len(st['attempts'])} model attempts]")
    if client is None and not args.no_model:
        print("[no Anthropic credentials (ANTHROPIC_API_KEY or `ant auth login`): wrote the template version]")


if __name__ == "__main__":
    main()
