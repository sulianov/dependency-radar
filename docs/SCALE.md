# Scale simulation

```bash
python -m radar.scale        # -> out/scale.json and a table; the site's Scale tab runs the same code
```

**This is a synthetic simulation, not a measurement.** It asks one question:
if one TPM keeps cross-squad work visible, what happens to their week as the
org grows from 6 to 12 to 18 squads?

## How it works

`radar/scale.py` builds seeded orgs (5 seeds per size) directly as the radar's
issue and link objects:

- each squad works one stream of back-to-back stories across the quarter
- a squad's upcoming work waits on any given other squad with a fixed
  probability, so cross-squad handoffs grow with the number of squad pairs,
  n(n-1), not with headcount
- problems are planted on handoffs at fixed rates: stalled blocker, date
  conflict, unacknowledged cross-domain handoff, link added mid-sprint, big
  blocker

Then the real rules (R1-R8, `config/rules.toml`) run on each org, unchanged.
Every planted problem is checked against the flags (the tab shows caught /
planted per size).

Two weekly costs are compared:

| | Model |
| --- | --- |
| Manual chase | a TPM checks every open cross-squad handoff with both sides: 2 check-ins per handoff |
| Radar | one conversation with the decider per alert |

and set against one TPM's week, about 40 ten-minute check-ins.

All of these numbers live in `config/scale.toml`, and the tab prints them.

## What it shows (current config)

| Squads | Open handoffs | Alerts | Manual check-ins / week | Radar check-ins / week |
| --- | --- | --- | --- | --- |
| 6 | 4.8 | 1.6 | 9.6 | 1.6 |
| 12 | 26.4 | 10 | 52.8 | 10 |
| 18 | 61.4 | 23 | 122.8 | 23 |

Manual chasing passes one TPM's week at 12 squads; alerts stay under it at 18.
Alerts grow too (more handoffs, more problems), but a TPM spends time only
where a rule fired, and each alert arrives with its reason, keys, warning
days and decider. Median warning days hold at roughly 11-13 business days
across sizes.

## What it does not show

- Real problem rates. The planted rates are guesses; change them in the config.
- The cost of a missed problem. Manual chasing that skips handoffs to fit the
  week would miss some; the simulation doesn't model which.
- Meetings, written status, or the time to resolve an alert, only to find it.
