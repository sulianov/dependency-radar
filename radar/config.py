from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _toml(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_org(path: Path = ROOT / "config" / "org.toml") -> dict:
    return _toml(path)


def programs(org: dict) -> dict[str, dict]:
    return {p["id"]: {"name": p["name"], "target": p["target"], "flow": p.get("flow", "")}
            for p in org["programs"]}


def load_rules(path: Path = ROOT / "config" / "rules.toml") -> dict:
    return _toml(path)
