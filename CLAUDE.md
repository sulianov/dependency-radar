# Dependency Radar: context for Claude Code

Portfolio demo for cross-squad TPM roles, by Viacheslav Ulianov. One TPM keeps
16 squads' cross-team work visible without chasing anyone: Jira "blocks" links
in, then a dependency map, risk flags with reasons, and a weekly status a VP
reads without asking.

`BUILD_PLAN.md` and `BUILD_PLAN_MCP.md` (gitignored, local only) are the plans. This file
records where the build stands and the decisions made since.

## Hard rules

- Synthetic data only. No real employer names, tools, field names, screenshots
  or workflows. No target-company branding or logos; the org stays generic.
- Never push. Commit locally only when asked, one step per commit, and stop
  after each step for review. Viacheslav pushes himself.
- API key only in env vars (`ANTHROPIC_API_KEY`) and GitHub Actions secrets. Never in the repo.
- Don't commit `BUILD_PLAN.md` or `BUILD_PLAN_MCP.md` (they name the target employer and a past employer).
- Use the full name "Viacheslav Ulianov" wherever an author name appears.

## Status

| Step | What | State |
| --- | --- | --- |
| 1 / 1b | Org config, seeded Jira-shaped generator, planted problems | done |
| 2 | Graph, forecast + critical path, rules R1-R8 | done |
| 3 | Weekly diff, Claude status writer, validator, template fallback, mini eval | done; eval run with Claude: 70/70 caught, 30/30 High, 0 invented keys, 7 first drafts rejected (all length), all fixed on retry |
| 4 | Static report site (`radar/site.py`), PMO export (`radar/export.py`), eval tab | done |
| 5 | Scale simulation (6 / 12 / 18 squads) + chart | done (`radar/scale.py`, `config/scale.toml`, docs/SCALE.md) |
| 6 | GitHub Actions weekly cron, Pages, README, screenshot | done; pushed, Pages live |
| MCP 0-3 | `radar/tools.py`, `radar/mcp_server.py`, tested in Claude Code inside and outside the repo | done |
| MCP 4 | docs/MCP.md, README section | done |
| MCP 5 | 2-minute Loom | Viacheslav |

Tests: 206 passing (`pytest`). Requires Python 3.12+ (uses `tomllib`). System
`python3` here is 3.10: use `.venv` (made with `uv venv --python 3.12 .venv`).

## Commands

```bash
pip install -e ".[dev,ai,mcp]"
python generate.py                      # data/issues_week1..4.json + data/expected_flags.json
python -m radar data/issues_week4.json  # flags, knock-ons, forecast per program
python -m radar.status --week 4         # digest -> out/ (Claude if ANTHROPIC_API_KEY set, else template)
python -m radar.status --week 4 --no-model
python -m radar.eval                    # 10 scenarios; exits 1 if any check fails
python -m radar.site --no-model         # site/ (index.html, pmo_rollup.csv/.json, eval.json)
python -m radar.export --week 4         # out/pmo_rollup.csv / .json
python -m radar.mcp_server              # MCP server, stdio (normally started by the client)
pytest
```

`out/` and `site/` are gitignored. `data/` is committed and must match the generator
exactly (`test_committed_data_is_current`): after any generator or
`config/org.toml` change, rerun `python generate.py` and commit the data.

## Layout

```
config/org.toml     5 domains, 16 squads + leads, 3 programs with targets, work packages, prerequisite tasks/bugs
config/rules.toml   every threshold and severity (policy lives in config, not code)
generate.py         event timeline -> weekly snapshots shaped like Jira Cloud GET /rest/api/3/search/jql (expand=names,changelog)
radar/model.py      the only Jira-aware module: snapshot -> Issue / Link (link creation time comes from the changelog)
radar/calendar.py   business-day arithmetic
radar/graph.py      networkx graph, cycles, forecast schedule, critical path, slack
radar/rules.py      R1-R8 -> Flag(rule, severity, reason, issue_keys, warning_days, kind, caused_by, detail); knock-on grouping
radar/diff.py       week-over-week changes
radar/status.py     risk groups, deciders, Red/Amber/Green; Claude via forced tool use; template fallback
radar/validate.py   rejects drafts with anything not traceable to the input
radar/render.py     markdown for the digest (shared with the validator's word count)
radar/eval.py       mini eval, 10 fixed scenarios
radar/export.py     PMO rollup per program (CSV + JSON)
radar/site.py       static site builder; radar/templates/index.html.j2, radar/static/site.{css,js}
radar/tools.py      agent queries: program_status, list_risks, issue_detail, what_if_slip (JSON-safe dicts)
radar/mcp_server.py MCP SDK v2 MCPServer, stdio, thin wrappers over tools.py
docs/DATA.md        data contract + planted-problem table with keys
docs/RULES.md       each rule's exact trigger, forecast model, grouping
docs/STATUS.md      the AI part: what the model sees, validator checks, eval, the stance
docs/SITE.md        each tab and what it is built from
docs/MCP.md         MCP server: tools, design decisions, agent-testing findings, write-version needs
tests/              generator, rule units (jira_fixture.py builds tiny snapshots), planted scenario, status pipeline (FakeClient)
```

## Decisions made (Viacheslav's calls; don't revert without asking)

- **Business days everywhere.** "Quiet N days" = full business days strictly
  between the last update and the run (Fri update, Mon check = 0).
- **A blocker** = any open issue that blocks another open issue, whatever its status.
- **R1 stall limits depend on type and size**, configurable: Bug 3;
  0.5 / 1 / 2 / 3 / 5 / 8 pts = 3 / 4 / 7 / 10 / 15 / 20; unestimated 7.
  Between bands -> next band up. **Late start** = To Do blocker 1+ business day past its start date.
- **R8 big blocker**, raised as soon as the link exists: open blocker >= 5 pts
  (Medium), or >= 3 pts under High/Highest work (High). Big blockers must be
  **surfaced and highlighted separately** in the report, not buried in the list.
- **Knock-ons:** a late start behind an already-flagged issue gets
  `caused_by` = that root and is shown nested under it, not as its own row.
- **Forecast** uses actuals: in progress finishes at max(due, today); not
  started waits for blockers. R3 names the re-estimated issue (due moved later, start didn't).
- **Warning days** = business days from the run to the blocked work's start
  (R3: to program target). Negative once passed.
- **Rules decide, the model narrates.** Severity, ranking, top 3, decider
  (lead of the root issue's squad; both leads for a cycle) and program
  Red/Amber/Green are set in code. The model gets only `status.build_input`
  (no ticket text). Validator: no invented keys/dates/numbers/squads/people,
  every risk cites its keys, every High risk mentioned, no softening words,
  digest <= 150 words. One retry with errors, then the template.
- Default model `claude-sonnet-5-5` (override with `RADAR_MODEL`).

## The scenario (seed 42)

Snapshots are Mondays 08:00 UTC: Feb 1, 8, 15, 22 2027 (weeks 1-4). Nine
planted problems, all live in week 4 (full table in docs/DATA.md):

1. R1 DATA-377 stalled (2 pts, 7/7 quiet days), week 4
2. R2 CORE-127 due Feb 24 after API-316 starts Feb 15, week 2
3. R4 EVT-218 <-> IAM-366 cycle, week 2
4. R5 INFRA-231 -> RPT-387 never acknowledged, week 1
5. R6 CORE-129 -> API-318 added mid-sprint, week 4
6. R3 P1 forecast Mar 23 vs Mar 18 target, root ENG-268, week 3
7. R7 Data Platform hub via DATA-377, week 1
8. R8 CORE-127 (3 pts) under High API-316, week 1 (10 days before #2 appears)
9. R8 ENG-268 re-estimated 3 -> 8 pts, week 3

Week 4 also has 6 late-start knock-ons (API-316, API-317 under CORE-127;
ING-117, ENG-270, PRT-278, RPT-385 under DATA-377). Issue keys change if the
generator's random draw order changes; then update docs/DATA.md and the tests.

## Step 4 decisions (the report site)

- Six tabs: Map, Risks, Weekly status, PMO export, Scale (placeholder), Eval
  (eval got its own tab). One `index.html`, data embedded as JSON, tabs by URL hash.
- Map: swimlanes by domain, columns by dependency depth, positions computed in
  Python (deterministic). Two layouts: all linked issues, and open work only
  ("Hide done", on by default). Red edge = link a flag is about (R3: only
  consecutive critical-path hops). Cytoscape.js 3.30.2 from jsDelivr.
- Risks: R8 big blockers only in their highlighted section (not repeated
  below; rows sharing the root get a "big blocker" tag). Knock-ons nest under
  the first row for their root (main list, else the big-blocker row). Each row
  shows the week first raised and its warning days then.
- `python -m radar.site` runs the eval itself (with Claude if a key is set);
  `--eval-from out/eval.json` reuses a saved one. Status tab says model vs template and why.
- Domain colours: validated categorical palette for adjacent lanes, light and
  dark; plus a shape per domain. Severity/RAG use the status palette with labels.

## Step 5-6 decisions

- Model call: Sonnet 5.5 rejects forced tool_choice, so `tool_choice: auto`
  with a `strict` tool, server-side fallback beta, effort medium. Credentials:
  `ANTHROPIC_API_KEY`, else `ANTHROPIC_AUTH_TOKEN`, else the `ant auth login` profile.
- Scale: synthetic orgs built directly as model objects, real rules; manual =
  2 check-ins per open cross-squad handoff, radar = 1 per alert, TPM week = 40.
- Weekly workflow: the Monday run publishes week ((ISO week mod 4) + 1); push
  and manual runs publish week 4 by default. Pages source must be "GitHub Actions".
- Program slack is shown in words ("N business days past target" / "to spare"),
  never as a bare signed number.

## MCP decisions

- MCP Python SDK v2 (`mcp>=2.3,<3`): `MCPServer`, not v1's `FastMCP`.
- Four coarse read-only tools; no writes to Jira or `data/`. `what_if_slip`
  deep-copies the snapshot, moves due (and start if not started) by N bdays,
  re-runs the rules, reports new / cleared / changed flags.
- v2 hides non-`ToolError` exception text, so wrappers turn `ValueError` into
  `ToolError`: the agent sees why a call failed.
- Bounds live in the JSON schema too (week 1-4, slip 1-30, severity enum).
- Agent testing rule: when the agent states a fact the tools didn't return,
  make the tool return it rather than tighten the prompt. That added
  `first_raised` on flags, `history` on issues, and `shift_bdays` on date changes.
- Test the agent from outside the repo (`claude mcp add -s user`), or it reads
  facts from CLAUDE.md and docs instead of the tools.

## Next

- Viacheslav: add the live Pages link (https://sulianov.github.io/dependency-radar/) to the README;
  `ANTHROPIC_API_KEY` repository secret if not added.
- Viacheslav's to-dos: AI essay paragraph (eval numbers above), 2-minute Loom
  covering the site and the MCP server.
