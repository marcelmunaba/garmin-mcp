# garmin-mcp

A local, read-only MCP server for your own Garmin data, so an assistant such as Claude can
answer questions about your health and training. What the tools return is sent to the
assistant as part of the chat.

## Setup

In the commands below, `/path/to/garmin-mcp` means the folder that holds this README.
Needs [uv](https://docs.astral.sh/uv/); it installs Python 3.12+ if needed.

Log in once:

    cd /path/to/garmin-mcp
    uv run python scripts/login.py

Type your password only into that prompt. Session tokens go to `~/.garmin-mcp/`.

Then add the server in the Claude desktop app (Settings > Developer > Edit Config):

    {
      "mcpServers": {
        "garmin": {
          "command": "uv",
          "args": ["run", "--directory", "/path/to/garmin-mcp", "garmin-mcp",
                   "--export", "/path/to/your-garmin-export.zip"]
        }
      }
    }

`--export` is optional: it is the zip from Garmin's data export, used as a fallback and for
long history. If the app cannot find `uv`, use the full path from `which uv`.

`get_weekly_overview` gives seven days of steps, resting HR, stress, body battery, sleep and
activity in one call.

## Where data comes from

| Request | Source |
|---|---|
| Daily values, sleep, HRV over 31 days or less | Live |
| Activities and weight over 366 days or less | Live |
| Longer ranges, and trends or totals with no dates | Export |
| Live fails (logged out, rate limited, network) | Export, with a note |
| Personal records, gear, health log | Export (live via `read_metric`) |

Each result says which source it used. The export stops at the day you requested it.

## Every metric

`list_metrics` lists the Garmin Connect read calls the library offers and `read_metric` runs
one. Only `get_` and `count_` calls are reachable. Account identity and settings, consent
records, device configuration, photos, courses and GPS tracks are blocked or stripped.
Metrics your watch does not record come back empty.

## Being gentle with Garmin

This uses the unofficial `garminconnect` library, which can break when Garmin changes things
and is a terms-of-service grey area. Results are cached in `~/.garmin-mcp/cache/` (15 minutes
for recent days, 30 days for older ones), requests are spaced out, and after an HTTP 429 the
server stops calling Garmin for 15 minutes. The first 14-day request makes 14 calls.

## Tests

    uv run pytest
    uv run python tests/smoke.py /path/to/export.zip
