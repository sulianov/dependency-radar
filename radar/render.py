"""Markdown for the weekly status. Shared by the writer and the validator so the
word limit is checked on exactly what the VP reads."""
from __future__ import annotations

import re
from datetime import date

from . import calendar as cal


def _d(s: str | None) -> str:
    return cal.fmt(date.fromisoformat(s)) if s else "no date"


def digest(inp: dict, draft: dict) -> str:
    top = {r["id"]: r for r in inp["top_risks"]}
    lines = [f"**Week {inp['week']}, {_d(inp['as_of'])}.** {draft['headline']}", ""]
    for n, r in enumerate(draft["risks"], 1):
        g = top[r["id"]]
        lines.append(f"{n}. **{g['severity']}: {r['what']}** Ask: {r['ask']} Decides: {g['decider']}.")
    also = re.sub(r"^(\s*also high\s*:\s*)+", "", draft.get("also") or "", flags=re.I)
    if also:
        lines += ["", f"Also high: {also}"]
    return "\n".join(lines)


def programs(inp: dict, draft: dict) -> str:
    by_id = {p["id"]: p for p in inp["programs"]}
    out = []
    for p in draft["programs"]:
        meta = by_id[p["id"]]
        slack = "" if meta["slack"] is None else f" ({meta['slack']:+d} business days)"
        out.append(f"**{meta['id']} {meta['name']}: {meta['status']}.** Forecast {_d(meta['forecast_end'])}, "
                   f"target {_d(meta['target'])}{slack}.")
        out += [f"- {line}" for line in p["lines"]]
        out.append("")
    return "\n".join(out).rstrip()


def full(inp: dict, draft: dict) -> str:
    return digest(inp, draft) + "\n\n" + programs(inp, draft) + "\n"


def word_count(text: str) -> int:
    return len([w for w in text.replace("**", " ").split() if any(c.isalnum() for c in w)])
