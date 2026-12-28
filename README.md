# garmin-mcp

A read-only [MCP](https://modelcontextprotocol.io) server for your own Garmin data. It lets
Claude, or another AI app that supports MCP, answer questions like "How did I sleep this week?" or "Is my resting
heart rate going down?"

- **Live data** from Garmin Connect: sleep, HRV, resting heart rate, stress, body battery,
  steps, activities, training status and more.
- **Long history** from Garmin's data export, if you have one.
- **Strength sets** from other apps' CSV exports, matched with your Garmin activities.
- **Read-only:** no tool can change or delete anything in your Garmin account.

What the tools return is sent to the assistant as part of the chat. This is an unofficial
project, not connected with Garmin.

[![Add to Cursor](https://cursor.com/deeplink/mcp-install-dark.svg)](https://cursor.com/install-mcp?name=garmin&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJnaXQraHR0cHM6Ly9naXRodWIuY29tL21hcmNlbG11bmFiYS9nYXJtaW4tbWNwIiwiZ2FybWluLW1jcCJdfQ%3D%3D)
[![Add to VS Code](https://img.shields.io/badge/Add_to-VS_Code-0098FF)](https://vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522garmin%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522git%252Bhttps%253A%252F%252Fgithub.com%252Fmarcelmunaba%252Fgarmin-mcp%2522%252C%2522garmin-mcp%2522%255D%257D)
[![Add to LM Studio](https://files.lmstudio.ai/deeplink/mcp-install-light.svg)](https://lmstudio.ai/install-mcp?name=garmin&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJnaXQraHR0cHM6Ly9naXRodWIuY29tL21hcmNlbG11bmFiYS9nYXJtaW4tbWNwIiwiZ2FybWluLW1jcCJdfQ%3D%3D)
[![Add to Claude](https://img.shields.io/badge/Add_to-Claude-D97757?logo=claude&logoColor=white)](https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=Garmin)

- **Cursor, VS Code and LM Studio** run the server on your computer. Do step 1 below first, so it
  can reach your Garmin account.
- **Claude** on the web, desktop and phone needs [your own deployed server](docs/deploy.md), whose
  address you enter after clicking. To run it locally in the desktop app, use step 2 instead.

## Quick start

You need a Garmin account and [uv](https://docs.astral.sh/uv/), which installs Python 3.12+ if
needed. `/path/to/garmin-mcp` below is wherever you put this repository.

1. Get the code and log in once:

       git clone https://github.com/marcelmunaba/garmin-mcp.git
       cd garmin-mcp
       uv run python scripts/login.py

   Type your password only into that prompt. It isn't saved; the session tokens go to
   `~/.garmin-mcp/`.

2. Add the server to your AI app, with a button above or by hand. The buttons run the code from
   GitHub; use the settings below if you want this folder's `data/` included. For the Claude desktop app, open Settings > Developer >
   Edit Config:

       {
         "mcpServers": {
           "garmin": {
             "command": "uv",
             "args": ["run", "--directory", "/path/to/garmin-mcp", "garmin-mcp"]
           }
         }
       }

   For Claude Code:

       claude mcp add garmin -- uv run --directory /path/to/garmin-mcp garmin-mcp

   Other apps that run local MCP servers take the same command and arguments.

   If the app can't find `uv`, use the full path from `which uv`.

3. Restart the app and ask about your week.

## Options

| Option | What it does |
|---|---|
| `--export PATH` | Reads Garmin's data export (zip or folder), for long history and as a fallback. `GARMIN_EXPORT` does the same |
| `--no-live` | Uses only the export and never contacts Garmin |
| `--http`, `--port` | Serves over HTTP on 127.0.0.1, protected by a key, instead of stdio. Used by the deployment below |
| `GARMIN_MCP_DATA` | Folder for other apps' exports; default `data/` |

## Tools

| Area | Tools |
|---|---|
| Start here | `get_data_overview`, `get_weekly_overview` |
| Health | `get_sleep`, `get_hrv`, `get_resting_hr`, `get_stress`, `get_body_battery`, `get_body_composition`, `get_daily_summary`, `get_health_log` |
| Activities and training | `get_activities`, `get_activity`, `get_activity_stats`, `get_training_status`, `get_personal_records`, `get_gear` |
| Long-term trends | `get_trend` |
| Strength | `get_strength_workouts`, `get_exercise_progress`, `get_weekly_strength_summary`, `get_import_overview` |
| Anything else | `list_metrics` and `read_metric` reach most other Garmin readings, with location and identity removed |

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

This uses the unofficial [garminconnect](https://pypi.org/project/garminconnect/) library, which can break when Garmin changes things
and is a terms-of-service grey area. Results are cached in `~/.garmin-mcp/cache/` (15 minutes
for recent days, 30 days for older ones), requests are spaced out, and after an HTTP 429 the
server stops calling Garmin for 15 minutes. The first 14-day request makes 14 calls.

## Going further

- **[Deploy it to your own server](docs/deploy.md):** run it on an always-on Ubuntu machine and
  use it from Claude on the web, desktop and phone, even when your own computer is off. Sign-in
  goes through GitHub and lets in one account only. Other AI apps, such as ChatGPT, can be allowed
  too.
- **[Add complementary data sources](docs/import-data.md):** combine your Garmin data with
  exports from other apps. A short definition file tells the server which column is which, so
  you don't need to write code. A definition for Hevy is included as a ready-made example. For
  now this covers strength training exports in CSV format.

## Development

    uv run pytest
    uv run python tests/smoke.py /path/to/export.zip   # optional, against a real export

The sign-in proxy used for deployment has its own project and tests in `deploy/proxy`.
