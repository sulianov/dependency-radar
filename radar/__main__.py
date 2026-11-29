"""python -m radar data/issues_week4.json [--json]"""
from __future__ import annotations

import argparse
import json
import sys

from . import calendar as cal
from . import config, model, rules


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m radar", description="Run the risk rules on one snapshot.")
    ap.add_argument("snapshot")
    ap.add_argument("--json", action="store_true", help="print flags and forecasts as JSON")
    args = ap.parse_args(argv)

    org = config.load_org()
    res = rules.evaluate(model.load(args.snapshot), config.programs(org), config.load_rules())
    if args.json:
        json.dump({"as_of": res.snapshot.as_of.isoformat(), "flags": [f.to_dict() for f in res.flags],
                   "forecasts": {p: {"end": str(fc.end), "target": str(fc.target), "slack": fc.slack,
                                     "critical_path": fc.critical_path}
                                 for p, fc in res.forecasts.items()}}, sys.stdout, indent=1)
        print()
        return
    print(f"As of {res.snapshot.as_of:%a %b %d %Y}: {len(res.primary)} flags, "
          f"{len(res.flags) - len(res.primary)} knock-ons\n")
    shown = set()
    for f in res.primary:
        warn = "-" if f.warning_days is None else f"{f.warning_days:+d}d"
        print(f"{f.severity:<6} {f.rule} {warn:>5}  {f.reason}")
        root = f.issue_keys[0]
        if root not in shown:
            shown.add(root)
            for k in res.knock_ons(root):
                print(f"{'':19}  -> {k.reason}")
    print()
    for p, fc in res.forecasts.items():
        print(f"{p} {fc.name}: forecast {cal.fmt(fc.end)}, target {cal.fmt(fc.target)}, slack {fc.slack:+d}")


if __name__ == "__main__":
    main()
