# Report site

```bash
python -m radar.site                         # latest week in data/ -> site/ (Claude digest + eval if ANTHROPIC_API_KEY is set)
python -m radar.site --no-model              # template digest, template-only eval, no network
python -m radar.site --eval-from out/eval.json   # reuse a saved eval instead of rerunning it
python -m radar.site --week 2                # any week that has a snapshot
python -m radar.export --week 4              # just the PMO rollup -> out/pmo_rollup.csv / .json
python -m radar.scale                        # just the scale simulation -> out/scale.json
```

One static page (`site/index.html`) plus its downloads, built from `data/` by
`radar/site.py` with Jinja2. No server and no database: open it from any static
host; `.github/workflows/weekly.yml` publishes it to GitHub Pages. `site/` is generated and gitignored. The map
loads Cytoscape.js 3.30.2 from jsDelivr; everything else is local.

The build is deterministic for a given snapshot when the template writes the
digest (a test builds twice and compares bytes).

## Tabs and where each comes from

| Tab | Shows | Built from |
| --- | --- | --- |
| Map | Every linked issue in swimlanes by domain, columns by dependency depth (blockers left of what they block). Red edges are links a flag is about; red ring = flagged issue, double ring = big blocker. Click an issue for its flags, blockers and what it blocks. Filters: program, flagged only, hide done (on by default, with its own compact layout). | `site.map_elements`: `graph.build`, `site.flagged_edges` |
| Risks | **Big blockers (R8) in their own highlighted section first**, then every other flag in rules order (severity, then warning days). Knock-ons (late starts behind a flagged issue) are nested under their root's row, never listed on their own. Each row: reason, keys, warning days and need date, the week it was first raised with the warning it gave then, and who decides. | `site.risk_view`, `site.first_raised`, `status.risk_groups` |
| Weekly status | The digest exactly as validated, with a note saying whether Claude or the template wrote it (and why the template, if the model's drafts were rejected or the call failed). Next to it: what changed since last week. | `status.write_status`, `site.changes_view` (`diff.diff`) |
| PMO export | One row per program: status, target, forecast, slack, critical path, progress, open blockers, flag counts, big blockers, knock-ons, top risk and who decides. Downloads: `pmo_rollup.csv`, `pmo_rollup.json` (the JSON adds each program's flags). | `export.rollup` |
| Scale | Labelled synthetic simulation: weekly TPM check-ins by org size (6 / 12 / 18 squads), manual chase vs radar alerts, against one TPM's week; table with handoffs, alerts, warning days and planted problems caught; the assumptions. See [SCALE.md](SCALE.md). | `scale.run`, `site.scale_view` |
| Eval | The mini eval's three checks, per scenario, and what the validator caught in rejected model drafts. Says plainly when no model was called. | `eval.run` (or `--eval-from`) |

Every issue key on the page links to that issue on the map.

## Decisions

- **Big blockers are not repeated in the main list.** A row whose root is also
  a big blocker carries a "big blocker" tag that links up to the section.
- **Knock-ons nest under the first row for their root**: the main list if the
  root has a row there, otherwise its big-blocker row.
- **Flagged edges**: R3 marks only consecutive hops on the critical path; every
  other rule marks the links among its own issue keys.
- **Colours**: domains use a categorical palette validated for adjacent lanes
  in light and dark mode; each domain also has its own node shape and a lane
  label, so colour is never the only cue. Severity and Red/Amber/Green use a
  separate status palette and always carry a text label.
- Issues with no links (12 in week 4) are counted under the map, not drawn.
