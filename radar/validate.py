"""Reject a status draft that says anything the input can't back up.

The model only narrates. Every issue key, date, number, squad and person in
its draft must appear in the input it was given; every High risk must be
mentioned; the digest must fit in the word limit; and High risks can't be
talked down ("on track", "minor", ...). Any failure and the run falls back to
the deterministic template.
"""
from __future__ import annotations

import json
import re
from datetime import date

from . import render

KEY_RE = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
MONTH_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?\b")
ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?!\w)")
SOFTENERS = ["on track", "minor", "low risk", "no concern", "nothing to worry", "should be fine",
             "amber", "green", "slight", "small delay", "manageable", "under control"]
DIGEST_WORDS = 150
HEADLINE_WORDS = 25
LINE_WORDS = 30


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _numbers_in(obj, out: set):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(abs(float(obj)))
    elif isinstance(obj, str):
        out |= _numbers(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _numbers_in(v, out)


def _strip(text: str) -> str:
    return ISO_RE.sub(" ", MONTH_RE.sub(" ", KEY_RE.sub(" ", text)))


def _numbers(text: str) -> set[float]:
    return {float(n) for n in NUM_RE.findall(_strip(text))}


def _dates(text: str) -> set[tuple[int, int]]:
    out = {(MONTHS.index(m) + 1, int(d)) for m, d in MONTH_RE.findall(text)}
    out |= {(int(m), int(d)) for _, m, d in ISO_RE.findall(text)}
    return out


def allowed(inp: dict) -> dict:
    text = "\n".join(_strings(inp))
    nums: set[float] = set()
    _numbers_in(inp, nums)
    return {"keys": set(KEY_RE.findall(text)), "dates": _dates(text), "numbers": nums, "text": text}


def draft_texts(draft: dict) -> list[tuple[str, str]]:
    """(where, text) for every string the model wrote."""
    out = [("headline", draft.get("headline") or "")]
    for r in draft.get("risks", []):
        out += [(f"risk {r.get('id')} what", r.get("what") or ""), (f"risk {r.get('id')} ask", r.get("ask") or "")]
    if draft.get("also"):
        out.append(("also", draft["also"]))
    for p in draft.get("programs", []):
        out += [(f"{p.get('id')} line {n}", line) for n, line in enumerate(p.get("lines", []), 1)]
    return out


def validate(inp: dict, draft: dict, org: dict) -> list[str]:
    errors: list[str] = []
    ok = allowed(inp)

    # structure
    want_risks = [r["id"] for r in inp["top_risks"]]
    got_risks = [r.get("id") for r in draft.get("risks", [])]
    if got_risks != want_risks:
        errors.append(f"risks must be {want_risks} in that order, got {got_risks}")
    want_progs = [p["id"] for p in inp["programs"]]
    got_progs = [p.get("id") for p in draft.get("programs", [])]
    if got_progs != want_progs:
        errors.append(f"programs must be {want_progs} in that order, got {got_progs}")
    for p in draft.get("programs", []):
        if len(p.get("lines", [])) != 3:
            errors.append(f"{p.get('id')} needs exactly 3 lines, got {len(p.get('lines', []))}")
    if inp["also_high"] and not draft.get("also"):
        errors.append("also is empty but there are more High risks: " + ", ".join(g["id"] for g in inp["also_high"]))
    if errors:
        return errors  # the rest assumes the right shape

    # nothing the input can't back up
    names = [s["name"] for s in org["squads"]] + [s["lead"] for s in org["squads"]]
    for where, text in draft_texts(draft):
        for k in KEY_RE.findall(text):
            if k not in ok["keys"]:
                errors.append(f"{where}: invented issue key {k}")
        for m, d in _dates(text):
            if (m, d) not in ok["dates"]:
                errors.append(f"{where}: date {MONTHS[m - 1]} {d} is not in the input")
        for n in _numbers(text):
            if n not in ok["numbers"]:
                errors.append(f"{where}: number {n:g} is not in the input")
        for name in names:
            if name in text and name not in ok["text"]:
                errors.append(f"{where}: mentions {name}, who isn't in the input")

    # every risk cites its own issues; every High risk is mentioned
    groups = {g["id"]: g for g in inp["top_risks"]}
    for r in draft["risks"]:
        if not set(KEY_RE.findall(r["what"])) & set(groups[r["id"]]["keys"]):
            errors.append(f"risk {r['id']}: 'what' must cite at least one of its issue keys")
    for g in inp["also_high"]:
        if g["id"] not in (draft.get("also") or ""):
            errors.append(f"High risk {g['id']} is not mentioned")

    # no smoothing red into amber
    high_text = [draft["headline"]] if inp["counts"]["high"] else []
    high_text += [r["what"] + " " + r["ask"] for r in draft["risks"] if groups[r["id"]]["severity"] == "High"]
    for text in high_text:
        for w in SOFTENERS:
            if re.search(rf"\b{re.escape(w)}\b", text, re.I):
                errors.append(f"softens a High risk: '{w}'")

    # length
    words = render.word_count(render.digest(inp, draft))
    if words > DIGEST_WORDS:
        errors.append(f"digest is {words} words, limit {DIGEST_WORDS}")
    if render.word_count(draft["headline"]) > HEADLINE_WORDS:
        errors.append(f"headline over {HEADLINE_WORDS} words")
    for p in draft["programs"]:
        for n, line in enumerate(p["lines"], 1):
            if render.word_count(line) > LINE_WORDS:
                errors.append(f"{p['id']} line {n} over {LINE_WORDS} words")
    return errors


def invented_keys(inp: dict, draft: dict) -> list[str]:
    ok = allowed(inp)["keys"]
    return sorted({k for _, t in draft_texts(draft) for k in KEY_RE.findall(t) if k not in ok})


def dump(inp: dict) -> str:
    return json.dumps(inp, indent=1, default=str)
