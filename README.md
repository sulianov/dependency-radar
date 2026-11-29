# Dependency Radar

One TPM keeps 16+ squads' cross-team work visible without chasing anyone:
Jira links in, then a dependency map, risk flags with reasons, and a weekly
status the VP reads without asking.

> Work in progress. Step 1 of 6 is in: the fictional org and a seeded
> generator that writes Jira-shaped data with nine planted problems.

All data is synthetic. The org (5 domains, 16 squads, 3 cross-domain
programs) is invented.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python generate.py          # writes data/issues_week1..4.json + expected_flags.json
pytest
```

Requires Python 3.12+.

## Layout

```
config/org.toml     the org, programs, target dates, calendar
config/rules.toml   rule thresholds (stall limits by type and points, big blockers)
generate.py         seeded generator: event timeline -> weekly Jira snapshots
data/               generated snapshots (committed so the site can build from them)
docs/DATA.md        data contract: which Jira fields the radar reads, and the planted problems
tests/              generator tests
```

## How it maps to a real Jira

Each snapshot has the shape of `GET /rest/api/3/search/jql` with
`expand=names,changelog`. Squad, domain and program are custom fields; "blocks"
links and their changelog entries carry the dependency graph. See
[docs/DATA.md](docs/DATA.md).
