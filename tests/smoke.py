"""Drives the server over stdio against a real export, as a client would.
Usage: uv run python tests/smoke.py /path/to/export.zip"""
import asyncio, json, sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main(export) -> int:
    params = StdioServerParameters(command=sys.executable, args=["-m", "garmin_mcp.server", "--no-live", "--export", export])
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = (await s.list_tools()).tools
        assert all(t.annotations.readOnlyHint for t in tools)
        calls = [(t.name, {}) for t in tools if not t.inputSchema.get("required")]
        calls += [("get_health_log", {"kind": k}) for k in
                  ("blood_pressure", "hydration", "lifestyle", "abnormal_hr", "hr_zones", "fitness_age")]
        calls += [("get_trend", {"metric": m}) for m in
                  ("resting_hr", "steps", "stress", "body_battery_high", "sleep_hours", "sleep_score")]
        calls += [("get_activity_stats", {"group_by": g}) for g in ("week", "year", "type")]
        calls += [("get_activities", {"activity_type": t, "limit": 2}) for t in ("running", "strength", "cycling")]
        failed = 0
        ids = []
        i = 0
        while i < len(calls):
            name, args = calls[i]
            i += 1
            res = await s.call_tool(name, args)
            text = res.content[0].text
            bad = res.isError or len(text.encode()) > 5120
            failed += bad
            print("FAIL" if bad else "ok  ", name, args, len(text), text[:200] if bad else "")
            if name == "get_activities" and args and not res.isError:
                ids += [row["id"] for row in json.loads(text)["rows"]]
                if i == len(calls):
                    calls += [("get_activity", {"activity_id": x}) for x in ids]
        print(len(tools), "tools,", i, "calls,", failed, "failed")
    return 1 if failed else 0


sys.exit(asyncio.run(main(sys.argv[1])))
