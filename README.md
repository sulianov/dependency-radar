# Dependency Radar

One TPM keeps 16+ squads' cross-team work visible without chasing anyone:
Jira links in, then a dependency map, risk flags with reasons, and a weekly
status the VP reads without asking.

> Work in progress, steps 1-3 of 6: a seeded generator that writes Jira-shaped
> data with nine planted problems, the deterministic rule engine that catches
> them, and the weekly status (Claude narrates, a validator checks, a template
> takes over if either fails).

All data is synthetic. The org (5 domains, 16 squads, 3 cross-domain
programs) is invented.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ai]"
python generate.py                      # data/issues_week1..4.json + expected_flags.json
python -m radar data/issues_week4.json  # flags, knock-ons, forecast per program
python -m radar.status --week 4         # weekly digest -> out/ (template unless ANTHROPIC_API_KEY is set)
python -m radar.eval                    # 10 scenarios: rules recall, High coverage, invented keys
pytest
```

Requires Python 3.12+.

## Layout

```
config/org.toml     the org, programs, target dates, calendar
config/rules.toml   rule thresholds (stall limits by type and points, big blockers)
generate.py         seeded generator: event timeline -> weekly Jira snapshots
radar/model.py      Jira search/jql response -> issues and links (the only Jira-aware module)
radar/graph.py      blocks graph, cycles, forecast schedule and critical path per program
radar/rules.py      rules R1-R8: each flag has a reason, issue keys and warning days
radar/diff.py       what changed since last week
radar/status.py     risk groups, deciders, Red/Amber/Green; Claude call; template fallback
radar/validate.py   rejects any key, date, number or name not in the input, softened High risks, overlong digests
radar/eval.py       mini eval over 10 fixed scenarios
data/               generated snapshots (committed so the site can build from them)
docs/DATA.md        data contract: which Jira fields the radar reads, and the planted problems
docs/RULES.md       what each rule checks, the forecast model, knock-on grouping
docs/STATUS.md      the AI part: what the model sees, what the validator rejects, the eval
tests/              generator, rule unit tests, and the planted-scenario check
```

## How it maps to a real Jira

Each snapshot has the shape of `GET /rest/api/3/search/jql` with
`expand=names,changelog`. Squad, domain and program are custom fields; "blocks"
links and their changelog entries carry the dependency graph. See
[docs/DATA.md](docs/DATA.md).
