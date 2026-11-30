"""Mini eval: 10 fixed scenarios, three checks.

  (a) the rules catch every planted problem live that week, and nothing else
  (b) the final digest mentions every High risk
  (c) the final digest contains zero invented issue keys

It also counts what the validator caught in model drafts it rejected, which
is the evidence for "the model narrates, it doesn't decide".

  python -m radar.eval              # uses Claude if credentials are found (key or `ant auth login`)
  python -m radar.eval --no-model   # template only
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import config, model, rules
from . import status as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import generate  # noqa: E402

SCENARIOS = [(42, 1), (42, 2), (42, 3), (42, 4), (1, 2), (1, 4), (2, 3), (2, 4), (3, 3), (3, 4)]


def _matches(flag, exp) -> bool:
    return flag.rule == exp["rule"] and set(exp["issue_keys"]) <= set(flag.issue_keys)


def run_scenario(seed: int, week: int, org: dict, cfg: dict, client=None, model_name=None) -> dict:
    world = generate.World(org, seed).build()
    programs = config.programs(org)
    cur = rules.evaluate(model.load(world.snapshot(week)), programs, cfg)
    prev = rules.evaluate(model.load(world.snapshot(week - 1)), programs, cfg) if week > 1 else None

    live = [e for e in world.expected if e["first_week"] <= week]
    missed = [f"{e['rule']} {'+'.join(e['issue_keys'][:2])}" for e in live
              if not any(_matches(f, e) for f in cur.primary)]
    unexpected = [f.id for f in cur.primary if not any(_matches(f, e) for e in live)]

    out = st.write_status(cur, prev, org, cfg, client=client, model_name=model_name)
    high_roots = [g["id"] for g in st.risk_groups(cur, org) if g["severity"] == "High"]
    digest = out["markdown"].split("\n\n**P")[0]
    unmentioned = [k for k in high_roots if not re.search(rf"\b{re.escape(k)}\b", digest)]
    rejected = [a for a in out["attempts"] if a["errors"]]
    return {
        "seed": seed, "week": week, "planted_live": len(live), "caught": len(live) - len(missed),
        "missed": missed, "unexpected": unexpected,
        "high_risks": len(high_roots), "high_unmentioned": unmentioned,
        "invented_keys": out["invented_keys"], "source": out["source"], "words": out["words"],
        "model_attempts": len(out["attempts"]), "drafts_rejected": len(rejected),
        "validator_caught": [e for a in rejected for e in a["errors"]],
    }


def run(client=None, model_name=None, scenarios=SCENARIOS) -> dict:
    org, cfg = config.load_org(), config.load_rules()
    rows = [run_scenario(s, w, org, cfg, client, model_name) for s, w in scenarios]
    planted = sum(r["planted_live"] for r in rows)
    caught = sum(r["caught"] for r in rows)
    summary = {
        "scenarios": len(rows),
        "a_rules_recall": f"{caught}/{planted}",
        "a_unexpected_flags": sum(len(r["unexpected"]) for r in rows),
        "b_high_risks_mentioned": f"{sum(r['high_risks'] - len(r['high_unmentioned']) for r in rows)}/"
                                  f"{sum(r['high_risks'] for r in rows)}",
        "c_invented_keys_shipped": sum(len(r["invented_keys"]) for r in rows),
        "digests_by_model": sum(r["source"] == "model" for r in rows),
        "digests_by_template": sum(r["source"] == "template" for r in rows),
        "model_drafts_rejected": sum(r["drafts_rejected"] for r in rows),
        "max_words": max(r["words"] for r in rows),
        "passed": caught == planted and all(not r["unexpected"] and not r["high_unmentioned"]
                                            and not r["invented_keys"] for r in rows),
    }
    return {"summary": summary, "model": model_name if client else None, "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m radar.eval")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--model", default=None)
    ap.add_argument("--out", type=Path, default=ROOT / "out" / "eval.json")
    args = ap.parse_args(argv)
    client = None if args.no_model else st.client_from_env()
    model_name = (args.model or st.os.environ.get("RADAR_MODEL", st.DEFAULT_MODEL)) if client else None
    res = run(client, model_name)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=1) + "\n")
    print(f"{'seed':>4} {'wk':>2}  caught  extra  high  invented  source    rejected")
    for r in res["rows"]:
        print(f"{r['seed']:>4} {r['week']:>2}  {r['caught']}/{r['planted_live']:<4} {len(r['unexpected']):>5}  "
              f"{r['high_risks'] - len(r['high_unmentioned'])}/{r['high_risks']:<3} {len(r['invented_keys']):>8}  "
              f"{r['source']:<9} {r['drafts_rejected']}")
    print(json.dumps(res["summary"], indent=1))
    if not res["summary"]["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
