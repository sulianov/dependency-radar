# Risk rules

Rules decide risk; nothing in `radar/rules.py` calls a model. Thresholds and
severities live in `config/rules.toml`. Time is business days.

A **blocker** is any open issue that blocks another open issue, whatever its
status. **Warning days** = business days left before the blocked work needs to
start (R3: before the program target). Negative means the need date has passed.

| Rule | Fires when | Severity |
| --- | --- | --- |
| R1 stalled blocker | In Progress / In Review blocker with no update for its limit: Bug 3; 0.5 / 1 / 2 / 3 / 5 / 8 pts = 3 / 4 / 7 / 10 / 15 / 20; unestimated 7 | High |
| R1 blocker not started | To Do blocker whose start date passed 1+ business days ago | High |
| R2 date conflict | Blocker due after the blocked issue's start date (or its active sprint's start) | High |
| R3 negative slack | Forecast program end after the program target | High |
| R4 cycle | Any cycle in the blocks graph with an open issue in it | High |
| R5 unowned interface | Cross-domain link, blocker has no `dep-ack` label | Medium |
| R6 late dependency | Link created after the blocked issue's active sprint started | Medium |
| R7 hub squad | One squad's active-sprint blockers hold up 4+ other squads | Info |
| R8 big blocker | Open blocker of 5+ pts (Medium), or 3+ pts under High/Highest work (High). Fires when the link exists, not after a stall. | Medium / High |

## Forecast (R3 and the critical path)

Each program's end is forecast from the graph, not just from due dates:

- Done: finished on its resolution date.
- In progress: finishes on its due date, or today if already overdue.
- Not started: starts at the latest of its planned start, today, and the day
  after each blocker's forecast finish; keeps its planned duration.

A slipping blocker therefore pushes everything behind it, even before anyone
updates those dates. The critical path is the remaining chain of open work
that drives the forecast end. R3 also names the first issue on that path
whose due date moved later without its start moving (a re-estimate, not a
replan).

## Knock-ons

A late start whose blocker (directly or further up) already carries a flag is
a knock-on, not a new risk. It gets `caused_by` = that root and is shown
under it, so one stalled hub reads as one problem with four squads waiting,
not five rows.

## What the scenario produces

`python -m radar data/issues_week4.json`:

| Week | Flags | Knock-ons |
| --- | --- | --- |
| 1 | R8 CORE-127 (+10d), R5 INFRA-231, R7 Data Platform | 0 |
| 2 | + R2 CORE-127 -> API-316, R4 EVT-218 <-> IAM-366 | 0 |
| 3 | + R3 P1 (-3 business days, root ENG-268), R8 ENG-268 | 0 |
| 4 | + R1 DATA-377 stalled 7/7, R6 CORE-129 -> API-318 | 6 late starts |

`tests/test_planted.py` checks this: each planted problem from its first
week, no unexpected flags, every knock-on traced to a planted root, and the
early-warning claim (R8 raised in week 1 with 10 days' warning; the date
conflict it predicts shows up in week 2 with 5).
