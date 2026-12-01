# Dependency Radar

**One TPM keeps 16 squads' cross-team work visible without chasing anyone.**
Jira "blocks" links go in; a dependency map, risk flags with reasons and a
weekly status a VP can read without asking come out.

![The report site: three programs with status and slack, and the dependency map in swimlanes by domain, flagged links in red](docs/img/map.png)

All data is synthetic. The org (5 domains, 16 squads, 3 cross-domain
programs) is invented. Built by Viacheslav Ulianov.

## What it does

- **Map.** Every "blocks" link as a graph, laid out in swimlanes by domain with
  blockers left of what they block. The links a flag is about are red.
- **Risks with reasons.** Eight rules (stalled blocker, date conflict, forecast
  past target, cycle, unacknowledged handoff, late dependency, hub, big
  blocker) each say what is wrong, which keys, how many business days of
  warning are left, and who decides. Knock-on late starts sit under their root
  cause instead of adding noise. Big blockers get their own section because
  they show up before the stall or the slip they predict: in the scenario the
  big-blocker flag on CORE-127 fires in week 1, with 10 business days of
  warning, a week before the date conflict it leads to.
- **Weekly status.** Rules set severity, ranking, Red/Amber/Green and the
  decider. Claude only writes the sentences, from a structured summary with no
  ticket text. A validator rejects any issue key, date, number, squad or
  person not in that summary, any softened High risk, and any digest over 150
  words; one retry with the errors, then a template takes over.
- **Eval.** 10 fixed scenarios. Last run with Claude: 70/70 planted problems
  caught, 30/30 High risks mentioned, 0 invented keys. The validator rejected
  7 first drafts, all for length, and every retry passed.
- **PMO export.** One row per program (CSV and JSON): status, forecast,
  slack, critical path, top risk and who decides.
- **Scale.** A labelled synthetic simulation of 6, 12 and 18 squads through the
  same rules: chasing every handoff by hand outgrows one TPM's week at 12
  squads, and alerts stay inside it at 18.
- **Agent access (MCP).** Four read-only tools let Claude Code or Claude
  Desktop answer "what's on P1's critical path?" or "what breaks if CORE-127
  slips 5 days?" with every number taken from the rules engine.

The Monday GitHub Actions run tests, rebuilds the site and publishes it to
GitHub Pages ([weekly.yml](.github/workflows/weekly.yml)).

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

Requires Python 3.12+. Claude is used when `ANTHROPIC_API_KEY` is set (or
after `ant auth login`); without credentials everything runs on the template.
Model: `claude-sonnet-5-5`, override with `RADAR_MODEL`.

## Use it from an agent (MCP)

```bash
pip install -e ".[mcp]"
claude mcp add -s user dependency-radar -- "$PWD/.venv/bin/python" -m radar.mcp_server
```

Then ask Claude things like "What are the High risks this week, and who
decides each one?" or "What breaks if CORE-127 slips another 5 business
days?". Four tools: `program_status`, `list_risks`, `issue_detail`,
`what_if_slip`. Read-only, local, synthetic data. Claude Desktop config,
design decisions, what testing with an agent changed, and what a write
version would need: [docs/MCP.md](docs/MCP.md).

## Weekly run

[`.github/workflows/weekly.yml`](.github/workflows/weekly.yml) runs every
Monday at 08:00 UTC, on every push to main, and by hand:

1. installs, runs `pytest`
2. picks the simulated week: the scenario has four weekly snapshots, so the
   Monday run advances one week per real week and wraps; a push or manual run
   publishes week 4, the full story (or the week you pick)
3. builds the site with `python -m radar.site`, which also reruns the eval
4. deploys `site/` to GitHub Pages

Setup: Settings > Pages > Source "GitHub Actions"; add `ANTHROPIC_API_KEY` as
a repository secret for Claude digests (optional; without it the template
writes the digest and the page says so). Optional repository variable
`RADAR_MODEL`.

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
radar/tools.py      agent-facing queries: program status, risks, issue detail, what-if slip
radar/mcp_server.py MCP server (stdio) exposing those four tools, read-only
radar/templates/    Jinja2 page template
radar/static/       site CSS and JS (map uses Cytoscape.js from a CDN)
data/               generated snapshots (committed so the site can build from them)
docs/DATA.md        data contract: which Jira fields the radar reads, and the planted problems
docs/RULES.md       what each rule checks, the forecast model, knock-on grouping
docs/STATUS.md      the AI part: what the model sees, what the validator rejects, the eval
docs/SITE.md        the report site: each tab and what it is built from
docs/SCALE.md       the scale simulation: model, assumptions, what it does and doesn't show
docs/MCP.md         the MCP server: tools, design decisions, agent testing, what a write version needs
docs/img/           screenshot for this README
tests/              generator, rule unit tests, planted scenario, status pipeline, site, export, scale, MCP tools
.github/workflows/  weekly test, build and Pages deploy
```

## How it maps to a real Jira

The radar never sees the generator. It reads files shaped exactly like the
response of `GET /rest/api/3/search/jql?expand=names,changelog`, and
`radar/model.py` is the only module that knows Jira's shape.

| The radar needs | Where it comes from in Jira |
| --- | --- |
| Dependencies | issue links of type "Blocks" (`outwardIssue` on the blocker, `inwardIssue` on the blocked issue) |
| When a dependency appeared | the changelog's `Link` items (the link object itself has no timestamp) |
| Planned dates | Start date custom field and `duedate`; their changelog items show slips |
| Size, type, priority | story points custom field, `issuetype`, `priority`; changelog shows re-estimates |
| Progress | `status.statusCategory` (`new` / `indeterminate` / `done`) and `updated` |
| Sprint | the sprint custom field, with each sprint's state and start date |
| Squad, domain, program | three custom fields (site-specific ids) |
| Acknowledged handoff | a `dep-ack` label on the blocker (stand-in for the org's own convention) |

To run it on a real site you would replace `generate.py` with an adapter that
pages the same query through `nextPageToken` and writes the same file, map
the custom field ids and the ack convention in config, put the Jira API token
in a secret next to the Anthropic key, and set the holiday calendar. Rules,
site and status writer stay as they are. Full contract:
[docs/DATA.md](docs/DATA.md).
