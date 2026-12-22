"""Hevy import on a small made-up CSV."""
import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from garmin_mcp import imports, server
from garmin_mcp.source import ExportSource

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def csv(tmp_path, monkeypatch):
    """The fixture in the default place, data/hevy/, with its own muscle map."""
    folder = tmp_path / "data" / "hevy"
    folder.mkdir(parents=True)
    path = folder / "workouts.csv"
    shutil.copy(FIXTURES / "hevy.csv", path)
    shutil.copy(FIXTURES / "hevy_muscle_map.json", folder / "muscle_map.json")
    monkeypatch.setattr(server, "_live", None)
    monkeypatch.setattr(server, "_source", None)
    monkeypatch.delenv("GARMIN_EXPORT", raising=False)
    return path


def garmin(tmp_path, monkeypatch, *activities):
    folder = tmp_path / "export" / "DI_CONNECT" / "DI-Connect-Fitness"
    folder.mkdir(parents=True)
    (folder / "x_0_summarizedActivities.json").write_text(json.dumps(
        [{"summarizedActivitiesExport": list(activities)}]))
    monkeypatch.setattr(server, "_source", ExportSource(tmp_path / "export"))


def activity(minute, kind="strength_training"):
    # 2026-12-16T14:00 as Garmin's local epoch, plus `minute`
    return {"activityId": minute + 1, "activityType": kind, "duration": 3_000_000.0,
            "startTimeLocal": 1797429600000.0 + minute * 60_000}


def test_workouts_volume_sets_and_cardio(csv):
    push = server.get_strength_workouts("2026-12-01", "2026-12-31")["rows"][0]
    assert (push["duration_min"], push["sets"], push["volume_kg"]) == (60.0, 3, 550.0)
    assert "Treadmill (cardio) x1" in push["exercises"]


def test_blank_values_and_implausible_end(csv):
    old = server.get_strength_workouts("2026-01-01", "2026-01-31")["rows"][0]
    assert old["duration_min"] is None and old["volume_kg"] == 0 and old["sets"] == 2
    knee = server.strength_workouts()[0][1]["sets"][0]
    assert knee["weight_kg"] is None and knee["reps"] == 12
    info = server.get_import_overview("hevy")
    assert (info["rows"], info["workouts"], info["from"]) == (8, 2, "2026-01-04")
    assert (info["kind"], info["timezone"]) == ("strength", "Europe/Berlin")
    assert info["unmapped"] == ["Knee Raise"] and "implausible" in info["warnings"][0]


def test_progress_normal_and_assisted(csv):
    bench = server.get_exercise_progress("bench")["rows"][0]
    assert bench["top_set"] == {"weight_kg": 50.0, "reps": 3}
    assert bench["best_e1rm_kg"] == 55.0 and bench["volume_kg"] == 550.0
    pull = server.get_exercise_progress("pull up")
    assert pull["assisted"] and [r["min_assistance_kg"] for r in pull["rows"]] == [20.0, 25.0]
    assert "volume_kg" not in pull["rows"][0] and "best_e1rm_kg" not in pull["rows"][0]
    with pytest.raises(ValueError, match="No exercise"):
        server.get_exercise_progress("squat")


def test_weekly_summary(csv):
    rows = server.strength.weekly(server.strength_workouts()[0], 2, server.date(2026, 12, 20))
    assert rows[0] == {"week": "2026-W51", "sessions": 1, "sets": 3, "volume_kg": 550.0,
                       "sets_by_muscle": {"back": 1, "chest": 2}}
    assert rows[1]["sessions"] == 0


def test_reloads_when_the_file_changes(csv):
    assert server.get_import_overview("hevy")["workouts"] == 2
    csv.write_text("".join(csv.read_text().splitlines(keepends=True)[:6]))
    os.utime(csv, ns=(1, 1))
    assert server.get_import_overview("hevy")["workouts"] == 1
    (csv.parent / "muscle_map.json").write_text('{"Knee Raise": "core"}')
    assert server.get_import_overview("hevy")["unmapped"] == ["Bench Press (Barbell)", "Pull Up (Assisted)",
                                                                "Treadmill"]


@pytest.mark.parametrize("minute, matched", [(20, True), (59, True), (60, False), (-5, False)])
def test_overview_counts_a_session_once(csv, tmp_path, monkeypatch, minute, matched):
    # Hevy starts 14:29, so activities from 13:59 to 14:59 are the same session.
    garmin(tmp_path, monkeypatch, activity(minute))
    week = server.get_weekly_overview("2026-12-13")
    day = next(r for r in week["rows"] if r["date"] == "2026-12-16")
    assert (day["strength_sessions"], day["strength_sets"], day["strength_volume_kg"]) == (1, 3, 550.0)
    assert day["activity_min"] == (50 if matched else 110)
    assert week["activities"]["count"] == (1 if matched else 2)
    assert week["activities"]["by_type"] == (
        {"hevy_strength": 1} if matched else {"strength_training": 1, "hevy_strength": 1})
    assert "strength_sessions" not in week["rows"][0]
    assert set(week["source"]) == {"daily", "sleep", "activities"}


def test_data_overview_and_missing_file(csv, tmp_path, monkeypatch):
    assert server.get_data_overview()["hevy"] == {"workouts": 2, "from": "2026-01-04", "to": "2026-12-16"}
    monkeypatch.setenv("HEVY_CSV", str(tmp_path / "gone.csv"))
    assert "hevy" not in server.get_data_overview()
    with pytest.raises(RuntimeError, match="No Hevy export"):
        server.get_strength_workouts()
    with pytest.raises(ValueError, match="Unknown"):
        server.get_import_overview("strava")


def test_csv_env_var_and_your_own_definition(csv, tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere.csv"
    shutil.copy(csv, elsewhere)
    csv.unlink()
    monkeypatch.setenv("HEVY_CSV", str(elsewhere))
    assert server.get_import_overview("hevy")["path"] == str(elsewhere)
    # A data/hevy/source.toml replaces the built-in definition, and edits apply without a restart.
    mine = (imports.BUILT_IN / "hevy.toml").read_text().replace("Europe/Berlin", "America/New_York")
    (csv.parent / "source.toml").write_text(mine)
    info = server.get_import_overview("hevy")
    assert info["timezone"] == "America/New_York" and info["definition"].endswith("data/hevy/source.toml")


GYMLOG = """\
label = "Gym Log"
file = "export.csv"
timezone = "Europe/Berlin"
weight_unit = "lb"
delimiter = ";"

[columns]
workout_id = "Session"
title = "Workout"
start = "Date"
workout_duration = "Minutes"
exercise = "Exercise"
set_type = "Kind"
weight = "Weight"
reps = "Reps"

[set_types]
W = "warmup"
S = "normal"
"""
GYMLOG_CSV = """\
Session;Date;Workout;Minutes;Exercise;Kind;Weight;Reps
7;2026-12-17T17:00:00Z;Legs;45;Squat;W;135;5
7;2026-12-17T17:00:00Z;Legs;45;Squat;S;225;5
7;2026-12-17T17:00:00Z;Legs;45;Squat;X;225;3
"""


def gymlog(tmp_path, definition=GYMLOG, rows=GYMLOG_CSV):
    folder = tmp_path / "data" / "gymlog"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "source.toml").write_text(definition)
    (folder / "export.csv").write_text(rows)


def test_a_source_you_define_joins_every_tool(csv, tmp_path, monkeypatch):
    gymlog(tmp_path)
    rows = server.get_strength_workouts("2026-12-01", "2026-12-31")
    assert rows["source"] == "gymlog,hevy" and [r["source"] for r in rows["rows"]] == ["gymlog", "hevy"]
    legs = rows["rows"][0]
    assert (legs["title"], legs["duration_min"], legs["sets"]) == ("Legs", 45.0, 1)
    workout = server.strength_workouts("gymlog")[0][0]
    assert workout["start"] == datetime(2026, 12, 17, 18, 0)  # UTC read as Berlin clock time
    assert [s["weight_kg"] for s in workout["sets"]] == [61.23, 102.06, 102.06]  # from lb
    assert server.get_exercise_progress("squat", source="gymlog")["rows"][0]["best_e1rm_kg"] == 119.1
    info = server.get_import_overview("gymlog")
    assert info["unmapped_set_types"] == ["X"] and info["unmapped"] == ["Squat"]
    assert server.get_data_overview()["gymlog"] == {"workouts": 1, "from": "2026-12-17", "to": "2026-12-17"}
    garmin(tmp_path, monkeypatch)
    week = server.get_weekly_overview("2026-12-13")
    assert week["activities"]["by_type"] == {"hevy_strength": 1, "gymlog_strength": 1}
    with pytest.raises(ValueError, match="Unknown strength source"):
        server.get_strength_workouts(source="nope")


@pytest.mark.parametrize("change, message", [
    (('timezone = "Europe/Berlin"', 'timezone = "Mars/Olympus"'), "unknown timezone"),
    (('label = "Gym Log"', 'label = "Gym Log"\ncolour = "red"'), "unknown setting colour"),
    (('weight_unit = "lb"', 'weight_unit = "stone"'), "weight_unit must be"),
    (('exercise = "Exercise"', ''), "columns.exercise is missing"),
    (('S = "normal"', 'S = "working"'), "set_types values"),
    (('[columns]', '[columns'), "cannot read it"),
    (('delimiter = ";"', 'delimiter = ";"\nencoding = "utf9"'), "unknown encoding"),
    (('S = "normal"', 'S = ["normal"]'), "set_types values"),
    (('timezone = "Europe/Berlin"', 'timezone = "America"'), "unknown timezone"),
])
def test_a_broken_definition_is_reported_not_fatal(csv, tmp_path, change, message):
    gymlog(tmp_path, GYMLOG.replace(*change))
    assert message in server.get_data_overview()["import_problems"]["gymlog"]
    assert server.get_data_overview()["hevy"]["workouts"] == 2
    assert server.get_strength_workouts("2026-12-01", "2026-12-31")["source"] == "hevy"
    with pytest.raises(ValueError, match=message):
        server.get_import_overview("gymlog")


def test_unreadable_times_and_reserved_names(csv, tmp_path):
    gymlog(tmp_path, GYMLOG.replace('label', 'time_format = "%d/%m/%Y"\nlabel'))
    with pytest.raises(ValueError, match="does not match time_format"):
        server.get_import_overview("gymlog")
    (tmp_path / "data" / "import_problems").mkdir()
    (tmp_path / "data" / "import_problems" / "source.toml").write_text(GYMLOG)
    (tmp_path / "data" / "live").mkdir()
    (tmp_path / "data" / "live" / "source.toml").write_text(GYMLOG)
    overview = server.get_data_overview()
    assert "cannot be a source name" in overview["import_problems"]["live"] and overview["live"] == "off"
    assert "cannot be a source name" in overview["import_problems"]["import_problems"]


def test_a_bad_export_file_leaves_the_others_working(csv, tmp_path):
    gymlog(tmp_path, rows="Date;Something;Else\n2026-12-17;1;2\n")
    result = server.get_strength_workouts("2026-12-01", "2026-12-31")
    assert result["source"] == "hevy" and result["rows"][0]["title"] == "Push"
    assert "Gym Log left out" in result["note"] and "The file has: Date, Something, Else" in result["note"]
    assert "note" not in server.get_strength_workouts("2026-12-01", "2026-12-31", source="hevy")
    with pytest.raises(ValueError, match="missing columns"):
        server.get_strength_workouts(source="gymlog")
    assert "missing columns" in server.get_data_overview()["gymlog"]["error"]
