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

## Use it from claude.ai and your phone

The local setup above stays as it is. Web mode serves the same tools over HTTPS so that
claude.ai can reach them. It runs on your Mac, so the Mac must be on and awake.

This makes your health data reachable from the internet, protected by one secret key. Anyone
who has the key can read everything the tools return.

1. Install [Tailscale](https://tailscale.com/kb/1223/funnel) (Funnel is on the free plan and
   marked beta). Tailscale's docs require the open source variant on macOS for Funnel:

       brew install tailscale
       sudo brew services start tailscale
       tailscale up

2. Publish the port, and note the `https://NAME.TAILNET.ts.net` address it prints:

       tailscale funnel --bg 8765

3. Start the server and leave it running (`caffeinate -i` stops the Mac idling to sleep):

       cd /path/to/garmin-mcp
       caffeinate -i uv run garmin-mcp --http --public-host NAME.TAILNET.ts.net \
         --export /path/to/your-garmin-export.zip

4. Copy the key, without printing it:

       pbcopy < ~/.garmin-mcp/http_token

5. In [Customize > Connectors](https://claude.ai/customize/connectors): **+ Add > Add custom
   connector**, URL `https://NAME.TAILNET.ts.net/mcp`, sign-in **API key**, sent as an
   `Authorization: Bearer` header. Connectors added there also work in the mobile app.

To turn it off: `tailscale funnel reset`, and stop the server. To replace a leaked key: delete
`~/.garmin-mcp/http_token`, restart the server and update the connector.

## Snapshot dashboard for your phone

`dashboard/index.html` is a Claude artifact page. In the Claude desktop app, **Sync** reads 90
days through the local `garmin` server and saves daily numbers in the artifact's private
storage. The same page on your phone shows that copy and lets you ask Claude about it. It
saves no activity names, locations, weight or blood pressure.

## Data from other apps (export files)

Any app that exports its sets as a CSV file can be connected without code: a short definition
file says which column is which. Exports go in `data/<source>/` (git-ignored, apart from
`source.toml` and `muscle_map.json`) and are reread when they change; no network calls are
made. Set `GARMIN_MCP_DATA` to keep the `data` folder somewhere else.

`get_data_overview` lists the sources it found, and any definition it couldn't use under
`import_problems`. `get_import_overview(source)` shows one file's coverage, parse warnings and
anything left unmapped.

Strength tools combine every source found; pass `source` to limit them to one:
`get_strength_workouts`, `get_exercise_progress`, `get_weekly_strength_summary`.
`get_weekly_overview` also shows sessions, sets and volume. A Garmin strength activity starting
within 30 minutes of an imported session counts as one. Sessions from two apps are not matched
with each other, so don't log the same workout in both.

### Hevy (built in)

Export your data from Hevy and save the CSV as `data/hevy/workouts.csv`, or set `HEVY_CSV`.
Its definition is `src/garmin_mcp/imports/definitions/hevy.toml`. To change it (timezone,
say), copy it to `data/hevy/source.toml` and edit the copy: yours replaces the built-in one.
Muscle groups are in `data/hevy/muscle_map.json`; edit it to map new or custom exercises.

Times are read as Europe/Berlin. Sessions are matched to Garmin by clock time, which also
holds when watch and phone are both in another timezone.

### Defining your own source

Make a folder `data/<name>/` (lowercase letters, digits and `_`), put the export in it, and
add `source.toml`. This example is made up; use your app's own column names:

```toml
label = "My Gym App"
file = "export.csv"              # inside data/<name>/
timezone = "Europe/Berlin"       # used when times have no offset; default UTC
time_format = "%Y-%m-%d %H:%M"   # strptime codes, or "iso" (the default)
delimiter = ","                  # default ","
encoding = "utf-8-sig"           # default
weight_unit = "lb"               # kg (default) or lb
distance_unit = "mi"             # km (default), mi or m
muscle_map = "muscle_map.json"   # optional: {"Squat": "legs", "Rowing": "cardio"}
assisted_suffix = "(Assisted)"   # optional: names ending in it record help, not load
max_hours = 6                    # longer sessions get no duration; default 6
env_var = "MYGYM_CSV"            # optional: a variable that points at the file instead

[columns]                        # field = "column name in the CSV"
start = "Date"                   # required
exercise = "Exercise Name"       # required
workout_id = "Workout #"         # optional: groups rows into workouts; else title + start
title = "Workout Name"
end = "End"                      # or: workout_duration = "Duration" (workout_duration_unit = "min", "s" or "h")
set_type = "Set Type"
weight = "Weight"
reps = "Reps"
distance = "Distance"
duration_seconds = "Seconds"
rpe = "RPE"

[set_types]                      # optional: the app's values -> normal, warmup, dropset, failure
W = "warmup"
D = "dropset"
```

Blank set types count as `normal`; values that aren't mapped show in `unmapped_set_types` and
aren't counted as working sets. Mistakes in the file, such as an unknown setting, a missing
column or a bad timezone, are reported instead of loading the source.

Only strength sets can be defined this way for now. Another kind of data (nutrition, say)
needs a reader in `src/garmin_mcp/imports/` and its own tools in `server.py`.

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
