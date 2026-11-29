# Data contract

All data is synthetic. `generate.py` builds one fictional org from
`config/org.toml` and writes one snapshot per simulated week.

## Files

| File | What it is |
| --- | --- |
| `data/issues_weekN.json` | Snapshot of every issue as of Monday 08:00 UTC of week N |
| `data/expected_flags.json` | Ground truth for the eval: the planted problems and the keys they involve. Never sent to the model. |
| `config/org.toml` | Domains, squads, leads, programs, target dates, the calendar, and prerequisite Tasks/Bugs |
| `config/rules.toml` | Rule thresholds (stall limits by type and points, late start, big blocker). Policy, so it's config. |

Week 1 is Mon 2027-02-01, five weeks into the programs. Sprints are two weeks,
shared cadence, Sprint 1 starts Mon 2027-01-04. Weeks 1-2 sit in Sprint 3,
weeks 3-4 in Sprint 4.

## Shape

Each snapshot is the response of
`GET /rest/api/3/search/jql?jql=...&expand=names,changelog` (the
endpoint that replaced the removed `/rest/api/3/search`), as one page with
`isLast: true`. A live adapter that pages through `nextPageToken` and writes
the same top-level object can replace the generator without touching the
radar. The only non-Jira key is `_radar` (source, week, `as_of`, seed).

## Fields the radar reads

| Need | Jira field |
| --- | --- |
| Squad / domain / program | `customfield_10101` / `customfield_10102` / `customfield_10103` (`.value`; squad and program also carry `.id`) |
| Blocks graph | `fields.issuelinks[]` with `type.name == "Blocks"`. On the blocker the link has `outwardIssue`; on the blocked issue, `inwardIssue`. Every link appears on both sides with the same `id`. |
| When a link was added | `changelog.histories[].items[]` with `field == "Link"`, `toString` "This issue blocks X" / "This issue is blocked by X". Jira's link object has no timestamp; the changelog does. |
| Planned dates | `customfield_10015` (Start date), `duedate` |
| Size and type | `customfield_10016` (story points: 0.5, 1, 2, 3, 5, 8; Bugs unestimated), `issuetype.name` (Story, Task, Bug), `priority.name` |
| Re-estimates | changelog items `Story point estimate` |
| Date changes (slips) | changelog items `duedate` and `Start date` |
| Status and last status change | `fields.status.statusCategory.key` (`new`, `indeterminate`, `done`); changelog items `field == "status"` |
| Last touched | `fields.updated` (any change, comment or commit activity) |
| Sprint | `customfield_10020[]`: every sprint the issue has been in, with `state` (`closed`/`active`) and `startDate`. Unplanned work has `null`. |
| Acknowledgement | label `dep-ack` on the blocking issue = its squad has accepted a cross-domain commitment |

In a real Jira the three org fields are site-specific custom field ids, and
"ack" is whatever convention the org uses (label, a field, a linked
agreement). Those are config in a real adapter, not code.

## Conventions the rules rely on

- A blocker is any issue that blocks another, whatever its status. Done blockers can't stall, conflict or be big.
- "In progress" means status category `indeterminate` (In Progress and In Review).
- Time is business days. "Quiet N days" = N full business days since `updated`
  (updated Friday, checked Monday morning = 0). "Late start by N" = N full
  business days from the Start date to the run.
- An issue with no Start date and no sprint is backlog; date rules skip it.
- Cross-domain = blocker's domain differs from the blocked issue's domain.
- The generator touches every in-flight issue each business day, so any
  silence is real signal.

## Planted problems

| # | Rule | What happens | Keys (seed 42) | First week |
| --- | --- | --- | --- | --- |
| 1 | R1 stalled blocker | Data Platform's storage roll-out task (2 points, so stalled after 7 quiet days) goes In Progress Wed Feb 10 and nothing happens after that day. 7 business days quiet at week 4. | DATA-377 | 4 |
| 2 | R2 date conflict | Core Services re-estimates its last rate-limiting story by +8 business days (Fri Feb 5). Public API keeps its Feb 15 start. | CORE-127 blocks API-316 | 2 |
| 3 | R4 cycle | Two backlog stories; Events and Webhooks adds the reverse link on Feb 4. | IAM-366, EVT-218 | 2 |
| 4 | R5 unowned interface | Infrastructure owes Reports regional export storage. Linked since planning, never acked. | INFRA-231 blocks RPT-387 | 1 |
| 5 | R6 late dependency | Two days into Sprint 4, Public API adds a new Core Services story as a blocker. | CORE-129 blocks API-318 | 4 |
| 6 | R3 negative slack | Scoring Engine re-estimates a v2 scoring story by +6 business days (Feb 10); every downstream squad replans honestly. No date conflicts, but P1 now ends Mar 23 against a Mar 18 target. | ENG-268 (root) ... ONB-300 (chain end) | 3 |
| 7 | R7 hub (info) | DATA-377 blocks Ingestion, Scoring Engine, Partner Connectors and Reports in the active sprint. | DATA-377 | 1 |
| 8 | R8 big blocker, urgent | API-316 is High priority and waits on a 3-point Core story. Raised in week 1, a week before the date conflict (#2) shows up. | CORE-127 blocks API-316 | 1 |
| 9 | R8 big blocker | The same re-estimate as #6 takes ENG-268 from 3 to 8 points. Raised the week it is resized. | ENG-268 blocks ENG-269 | 3 |

Problems 1 and 7 are the same story on purpose: the squad everyone waits on
is the one that went quiet. #8 and #9 show early warning: the big-blocker flag
lands before (or with) the problem it predicts. All nine are live in week 4.

Knock-on effects in week 4, not separately planted: six To Do blockers start
late (R1 late start). API-316 is 5 business days late behind CORE-127;
API-317 waits on API-316; ING-117, ENG-270, PRT-278 and RPT-385 wait on the
stalled DATA-377. The report should group these under their root cause.

Besides that, three standalone stories slip by two days
(movement for the weekly diff, not risks), and work that waits on a late
blocker starts late, so some downstream stories run past their due dates.

`tests/test_generate.py` checks each planted problem with a deliberately
naive version of its rule, and checks that nothing else in the scenario trips
the same conditions.
