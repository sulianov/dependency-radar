# Use it from an agent: the MCP server

```bash
pip install -e ".[mcp]"
python -m radar.mcp_server        # stdio; normally started by the MCP client, not by hand
```

The radar is exposed to agents (Claude Code, Claude Desktop, any MCP client)
as four read-only tools. The agent asks the questions a TPM asks; every key,
date, number, severity and decider in the answer comes from the rules engine.
The server runs locally over the same committed snapshots and rules as the
report site; it calls no network service. All data is synthetic.

## Connect

Claude Code (available in every project):

```bash
claude mcp add -s user dependency-radar -- /full/path/to/dependency-radar/.venv/bin/python -m radar.mcp_server
```

Claude Desktop, in `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "dependency-radar": {
      "command": "/full/path/to/dependency-radar/.venv/bin/python",
      "args": ["-m", "radar.mcp_server"]
    }
  }
}
```

## Tools

| Tool | Args | Returns | Built on |
| --- | --- | --- | --- |
| `program_status` | `week` (1-4, default 4) | per program: Red/Amber/Green, target, forecast end, slack (business days and in words), critical path, top risk with decider | `rules.evaluate`, `status.program_status` |
| `list_risks` | `week`, `program`, `severity`, `include_knock_ons` | ranked flags: rule, severity, reason, keys, warning days, need date, decider, knock-ons, week first raised | `Result.primary`, `status.risk_groups`, `site.first_raised` |
| `issue_detail` | `key`, `week` | fields, forecast finish, critical paths it is on, what it blocks and waits on, dated change history (date moves in business days), flags, knock-ons | `Snapshot`, `Result.flags` |
| `what_if_slip` | `key`, `business_days` (1-30), `week` | per program forecast, slack and critical path before and after; flags new, cleared and changed | deep copy of the snapshot, `calendar.add_bdays`, `rules.evaluate` |

Code: [radar/tools.py](../radar/tools.py) (plain functions, JSON-safe dicts) and
[radar/mcp_server.py](../radar/mcp_server.py) (MCP Python SDK v2, `MCPServer`,
one thin wrapper per tool).

## Design decisions

1. **Thin wrappers over existing functions.** The tools call the same rules,
   forecast and status code as the report. The only new logic is the what-if,
   which re-runs the rules on a copy.
2. **Read-only first.** Nothing writes to Jira or to `data/`. Every tool is
   annotated read-only, non-destructive and idempotent.
3. **Coarse, task-shaped tools.** Four tools that match the questions a TPM
   actually asks, not one per Jira endpoint or field. Fewer tools, fewer wrong
   calls. Each docstring says what comes back and which questions it answers,
   because that is what the agent reads to choose.
4. **Facts in, facts out.** Same stance as the status writer: tools return
   keys, ISO dates, business days and severities; the agent phrases. Slack
   comes with words ("3 business days past target") so the agent never turns a
   signed number into prose itself.
5. **Bounded outputs, clear errors.** Lists cap at 20 with a `truncated` flag.
   Bounds are in the JSON schema (week 1-4, slip 1-30, severity enum), so the
   agent sees them before calling. A bad key or program comes back as a tool
   error with the reason and where to find valid values, not a generic failure.
6. **A write version is a different product** (below), not a flag on this one.

## What testing with a real agent changed

The four goal questions were asked in Claude Code, first inside the repo and
then from an unrelated folder. Every number was right both times, but each
round showed the agent filling a gap the tools left:

- **Facts from the surroundings.** Inside the repo it said ENG-268 was
  "re-estimated from 3 to 8 points" and that the R5 flag dated from week 1.
  Both are true, but neither was in a tool result: it read them from project
  notes. Outside the repo it could not have said them. Fix: flags now carry
  `first_raised`, and `issue_detail` returns the changelog as `history`.
- **Its own arithmetic.** With `history` in hand it called ENG-268's due date
  move "an 8 business day push". It is 6. Fix: every date change carries
  `shift_bdays`.

Each time the fix was to return the fact from the tool, not to tighten the
prompt. The server instructions do add one line: if a fact isn't in a tool
result, say so. On the retest the agent did: asked why ENG-268 slipped, it
gave the re-estimate and dates and said the data records what changed, not
why, and named who to ask.

## Example questions (week 4)

**"What's on the critical path for P1, and how much slack is left?"**
`program_status`. Scoring v2 rollout is Red: forecast Mar 23 against a Mar 18
target, 3 business days past target. Path: ENG-268 → ENG-269 → WEB-150 →
WEB-151 → WEB-152 → ONB-299 → ONB-300.

**"What are the High risks this week, and who decides each one?"**
`list_risks(severity="High")`. Five: the CORE-127 → API-316 date conflict and
big blocker (Aisha Rahman, Core Services), DATA-377 stalled (Marco Bellini,
Data Platform), P1 negative slack (Hana Kobayashi, Scoring Engine), and the
EVT-218 ↔ IAM-366 cycle (both squad leads).

**"What breaks if CORE-127 slips another 5 business days?"**
`what_if_slip("CORE-127", 5)`. Partner API GA moves from Apr 2 to Apr 9, its
target date: from 5 business days to spare to none. The date conflict with
API-316 grows from 7 to 12 business days of overlap. P1 and P3 don't move. At 6
days P2 goes 1 business day past target and a new negative-slack flag appears.

**"Which cross-domain dependencies has nobody acknowledged?"**
`list_risks`, rule R5. One: INFRA-231 (Infrastructure, Platform) blocks
RPT-387 (Reports, Experience), no `dep-ack` label, needed Feb 26 (4 business
days). First raised in week 1 with 19 business days of warning. Decider: Kwame
Mensah.

## What a write version would need

Not built. Before an agent could change Jira (add a `dep-ack` label, move a
due date, comment on a blocker):

- **Scopes per tool.** A separate credential for each write action, least
  privilege, never the reader's token.
- **Dry run by default.** Every write returns the exact change it would make;
  applying it is a second call.
- **Explicit confirmation** from the human for each change, shown with the
  before and after, never inferred from the conversation.
- **Idempotency keys**, so a retried call doesn't comment twice or slip a date
  twice.
- **An audit log** of every agent action: who asked, which tool, the
  arguments, the result, outside the agent's reach to edit.
- **Rules still decide.** An agent may act on a flag; it may not decide what
  counts as a risk or its severity.
