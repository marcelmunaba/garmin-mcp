# Import data from other apps

Any app that exports its strength sets as a CSV file can be connected without code: a short
definition file says which column is which. Exports are read from disk and reread when they
change; no network calls are made.

Each source has a folder, `data/<source>/`. Everything in it is git-ignored, apart from
`source.toml` and `muscle_map.json`. Set `GARMIN_MCP_DATA` to keep the `data` folder somewhere
else.

## Check what was found

- `get_data_overview` lists the sources, and any definition it couldn't use under
  `import_problems`.
- `get_import_overview(source)` shows one file's coverage, parse warnings and anything left
  unmapped.

## How sources are combined

`get_strength_workouts`, `get_exercise_progress` and `get_weekly_strength_summary` combine every
source; pass `source` to limit them to one. `get_weekly_overview` also shows sessions, sets and
volume.

A Garmin strength activity starting within 30 minutes of an imported session counts as the same
session. They are compared by local clock time, so this also holds while travelling, as long as
watch and phone are in the same timezone. Sessions from two apps are not matched with each
other, so don't log the same workout in both.

## Built in: Hevy

Export your data from Hevy and save the CSV as `data/hevy/workouts.csv`, or set `HEVY_CSV` to
its path. Nothing else is needed.

- **Muscle groups** are in `data/hevy/muscle_map.json`. It covers a limited set of exercises;
  add your own, or they show as `unmapped`.
- **Other settings** are in `src/garmin_mcp/imports/definitions/hevy.toml`. To change one, copy
  the file to `data/hevy/source.toml` and edit the copy, which replaces the built-in one.
- **Timezone:** the built-in definition says `Europe/Berlin`. Hevy's times have no timezone and
  are kept as they are, so this only affects the length of a session that runs across a clock
  change. Set your own if that matters to you.

## Define your own source

Make a folder `data/<name>/` (lowercase letters, digits and `_`), put the export in it, and
add `source.toml`. This example is made up; use your app's own column names:

```toml
label = "My Gym App"
file = "export.csv"              # inside data/<name>/
timezone = "America/New_York"    # used when times have no offset; default UTC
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
