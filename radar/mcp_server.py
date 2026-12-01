"""MCP server for Dependency Radar (stdio). Read-only, synthetic data.

  python -m radar.mcp_server

Each tool is a thin wrapper over radar/tools.py. The docstrings are what the
agent reads to pick a tool, so they say exactly what comes back and when to
use it. Bad input comes back as a tool error with the reason, so the agent can
correct its call.
"""
from __future__ import annotations

from functools import wraps
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import tools

INSTRUCTIONS = """Dependency Radar: cross-squad dependency risks for a synthetic 16-squad engineering org \
(5 domains, 3 programs: P1 Scoring v2 rollout, P2 Partner API GA, P3 Tenant data residency).

Data: four weekly Jira-shaped snapshots, Mondays Feb 1, 8, 15 and 22 2027 (weeks 1-4). \
Week 4 is the latest and the default. All data is synthetic.

Every number, date, key, severity and decider comes from a deterministic rules engine. \
Quote them; don't recompute slack, dates or severities yourself. If a fact is not in a tool result, \
say so rather than filling it in from elsewhere. All durations are business days. \
Say slack in words ("3 business days past target"), using the `slack` field.

Read-only: nothing here changes Jira or the data. what_if_slip works on an in-memory copy.

Pick a tool:
- program_status: program health, forecast vs target, slack, critical path.
- list_risks: the ranked risk flags, who decides each, filters by program or severity.
- issue_detail: one issue key: what it blocks, what blocks it, flags on it.
- what_if_slip: what happens to forecasts and flags if one issue's due date slips N business days."""

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

Week = Annotated[int, Field(ge=1, le=4, description="Snapshot week, 1-4 (Mondays Feb 1-22 2027). 4 is the latest.")]
Key = Annotated[str, Field(description="Jira issue key, e.g. CORE-127.")]

mcp = MCPServer("dependency-radar", instructions=INSTRUCTIONS)


def _tool_errors(fn):
    """Show the agent why a call failed instead of a generic error."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ValueError as e:
            raise ToolError(str(e)) from e
    return wrapper


@mcp.tool(title="Program status", annotations=READ_ONLY)
@_tool_errors
def program_status(week: Week = 4) -> dict[str, Any]:
    """Health of every program for one week.

    Per program: status (Red/Amber/Green), target date, forecast end date, slack
    (`slack_bdays`: business days, negative = past target; `slack`: the same in
    words), the critical path (remaining issue keys, first to last), the number of
    open risks, and the top risk with its decider.

    Use for: "is P1 on track?", "what's on the critical path?", "how much slack is left?"
    """
    return tools.program_status(week)


@mcp.tool(title="List risks", annotations=READ_ONLY)
@_tool_errors
def list_risks(
    week: Week = 4,
    program: Annotated[str | None, Field(description="Program id (P1, P2, P3) or name. Omit for all.")] = None,
    severity: Annotated[Literal["High", "Medium", "Info"] | None, Field(description="Only this severity. Omit for all.")] = None,
    include_knock_ons: Annotated[bool, Field(description="Also return late starts caused by an already-flagged issue (each has `caused_by`).")] = False,
) -> dict[str, Any]:
    """Risk flags raised by the rules, ranked by severity, then by fewest warning days.

    Each risk: id, rule (R1-R8), severity, title, reason (one sentence with keys and
    dates), issue_keys (first = root issue), warning_days (business days before the
    blocked work must start; negative = already passed), need_date, program, squads,
    decider (the squad lead who owns the call), knock_ons (keys of late starts it
    causes), and first_raised (week and date the radar first raised it, with the
    warning days it gave then). At most 20 are returned; `truncated` says if there were more.

    Rules: R1 blocker not moving, R2 date conflict, R3 negative program slack,
    R4 circular dependency, R5 cross-domain dependency nobody acknowledged,
    R6 dependency added mid-sprint, R7 hub squad blocking many others, R8 big blocker.

    Use for: "what are the High risks?", "who decides?", "which dependencies has nobody acknowledged?" (R5).
    """
    return tools.list_risks(week, program, severity, include_knock_ons)


@mcp.tool(title="Issue detail", annotations=READ_ONLY)
@_tool_errors
def issue_detail(key: Key, week: Week = 4) -> dict[str, Any]:
    """Everything about one issue in one week.

    Fields (summary, type, priority, status, squad, domain, program, start, due,
    points, assignee), forecast finish, which programs' critical path it is on,
    `blocks` (issues waiting on it) and `blocked_by` (issues it waits on), each
    with squad and dates, `history` (dated changes to status, due date, start date,
    points and labels, oldest first; a date change carries shift_bdays, the business
    days it moved, positive = later), the risk flags that mention it, and the
    knock-on late starts it causes.

    Use for: "tell me about CORE-127", "who is waiting on DATA-377?", "why did ENG-268 slip?"
    """
    return tools.issue_detail(key, week)


@mcp.tool(title="What if an issue slips", annotations=READ_ONLY)
@_tool_errors
def what_if_slip(
    key: Key,
    business_days: Annotated[int, Field(ge=1, le=30, description="How many business days later the issue finishes, 1-30.")],
    week: Week = 4,
) -> dict[str, Any]:
    """Re-run the forecast and rules with one open issue's due date moved later.

    A not-started issue keeps its duration (its start moves too); an in-progress
    issue keeps its start. Returns, per program, forecast end, slack and critical
    path before and after (`changed` says if anything moved), plus flags that would
    be new, flags that would clear, and existing flags whose reason or severity
    would change. Nothing is saved.

    Use for: "what breaks if CORE-127 slips 5 more days?"
    """
    return tools.what_if_slip(key, business_days, week)


def main() -> None:
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
