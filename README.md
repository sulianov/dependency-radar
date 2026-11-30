# Dependency Radar

One TPM keeps 16+ squads' cross-team work visible without chasing anyone:
Jira links in, then a dependency map, risk flags with reasons, and a weekly
status the VP reads without asking.

> Work in progress, steps 1-5 of 6: a seeded generator that writes Jira-shaped
> data with nine planted problems, the deterministic rule engine that catches
> them, the weekly status (Claude narrates, a validator checks, a template
> takes over if either fails), and a static report site with the dependency
> map, risks, status, PMO export, eval results, and a scale simulation.

All data is synthetic. The org (5 domains, 16 squads, 3 cross-domain
programs) is invented.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ai]"
python generate.py                      # data/issues_week1..4.json + expected_flags.json
python -m radar data/issues_week4.json  # flags, knock-ons, forecast per program
python -m radar.status --week 4         # weekly digest -> out/ (Claude with ANTHROPIC_API_KEY or `ant auth login`, else template)
python -m radar.eval                    # 10 scenarios: rules recall, High coverage, invented keys
python -m radar.site --no-model         # static report -> site/index.html (drop --no-model to use Claude)
python -m radar.export --week 4         # PMO rollup -> out/pmo_rollup.csv / .json
python -m radar.scale                   # scale simulation, 6 / 12 / 18 squads -> out/scale.json
pytest
```

Requires Python 3.12+.

## Layout

```
config/org.toml     the org, programs, target dates, calendar
config/rules.toml   rule thresholds (stall limits by type and points, big blockers)
config/scale.toml   scale simulation assumptions (dependency density, problem rates, TPM capacity)
generate.py         seeded generator: event timeline -> weekly Jira snapshots
radar/model.py      Jira search/jql response -> issues and links (the only Jira-aware module)
radar/graph.py      blocks graph, cycles, forecast schedule and critical path per program
radar/rules.py      rules R1-R8: each flag has a reason, issue keys and warning days
radar/diff.py       what changed since last week
radar/status.py     risk groups, deciders, Red/Amber/Green; Claude call; template fallback
radar/validate.py   rejects any key, date, number or name not in the input, softened High risks, overlong digests
radar/eval.py       mini eval over 10 fixed scenarios
radar/export.py     PMO rollup, one row per program (CSV and JSON)
radar/scale.py      synthetic orgs of 6 / 12 / 18 squads through the same rules
radar/site.py       static report site: map, risks, weekly status, PMO export, scale, eval
radar/templates/    Jinja2 page template
radar/static/       site CSS and JS (map uses Cytoscape.js from a CDN)
data/               generated snapshots (committed so the site can build from them)
docs/DATA.md        data contract: which Jira fields the radar reads, and the planted problems
docs/RULES.md       what each rule checks, the forecast model, knock-on grouping
docs/STATUS.md      the AI part: what the model sees, what the validator rejects, the eval
docs/SITE.md        the report site: each tab and what it is built from
docs/SCALE.md       the scale simulation: model, assumptions, what it does and doesn't show
tests/              generator, rule unit tests, planted scenario, status pipeline, site and export
```

## How it maps to a real Jira

Each snapshot has the shape of `GET /rest/api/3/search/jql` with
`expand=names,changelog`. Squad, domain and program are custom fields; "blocks"
links and their changelog entries carry the dependency graph. See
[docs/DATA.md](docs/DATA.md).
