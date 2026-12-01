"""The MCP server over the protocol, using the SDK's in-memory client."""
import anyio
import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from radar.mcp_server import mcp  # noqa: E402


def _run(fn):
    async def go():
        async with Client(mcp) as client:
            return await fn(client)
    return anyio.run(go)


def test_lists_four_read_only_tools_and_instructions():
    async def fn(c):
        return c.instructions, (await c.list_tools()).tools
    instructions, listed = _run(fn)
    assert {t.name for t in listed} == {"program_status", "list_risks", "issue_detail", "what_if_slip"}
    assert all(t.annotations.read_only_hint and not t.annotations.destructive_hint for t in listed)
    assert all(t.description for t in listed)
    assert "synthetic" in instructions.lower() and "read-only" in instructions.lower()
    slip = next(t for t in listed if t.name == "what_if_slip").input_schema["properties"]["business_days"]
    assert (slip["minimum"], slip["maximum"]) == (1, 30)


def test_program_status_returns_structured_json():
    async def fn(c):
        return await c.call_tool("program_status", {"week": 4})
    r = _run(fn)
    assert not r.is_error
    p1 = next(p for p in r.structured_content["programs"] if p["id"] == "P1")
    assert p1["slack_bdays"] == -3 and p1["critical_path"][0] == "ENG-268"


def test_what_if_slip_over_the_protocol():
    async def fn(c):
        return await c.call_tool("what_if_slip", {"key": "CORE-127", "business_days": 5})
    r = _run(fn)
    p2 = next(p for p in r.structured_content["programs"] if p["id"] == "P2")
    assert p2["after"]["slack_bdays"] == 0


@pytest.mark.parametrize("name, args, msg", [
    ("issue_detail", {"key": "NOPE-1"}, "unknown issue key"),
    ("what_if_slip", {"key": "CORE-127", "business_days": 0}, "greater than or equal to 1"),
    ("program_status", {"week": 9}, "less than or equal to 4"),
    ("list_risks", {"program": "P9"}, "unknown program"),
])
def test_bad_input_is_a_readable_tool_error(name, args, msg):
    async def fn(c):
        return await c.call_tool(name, args)
    r = _run(fn)
    assert r.is_error
    assert msg in r.content[0].text
