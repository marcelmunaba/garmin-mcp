"""Unit tests on a made-up export. No real data."""
import json
import zipfile

import pytest

from garmin_mcp import server
from garmin_mcp.source import ExportSource

FILES = {
    "DI_CONNECT/DI-Connect-Fitness/x_0_summarizedActivities.json": [{"summarizedActivitiesExport": [
        {"activityId": 1, "activityType": "running", "startTimeLocal": 1767258000000.0,
         "duration": 600000.0, "distance": 200000.0, "avgSpeed": 0.3333, "calories": 418.4,
         "startLatitude": 1.23}]}],
    "DI_CONNECT/DI-Connect-Aggregator/UDSFile_a.json": [
        {"calendarDate": f"2026-01-{d:02d}", "currentDayRestingHeartRate": 50 + d, "restingHeartRate": 50,
         "totalSteps": 1000 * d}
        for d in range(1, 31)],
    "DI_CONNECT/DI-Connect-Wellness/1_sleepData.json": [
        {"calendarDate": "2026-01-02", "deepSleepSeconds": 3600, "lightSleepSeconds": 7200}],
    "customer_data/customer.json": {"secret": True},
}


@pytest.fixture(params=["zip", "folder"])
def export(request, tmp_path, monkeypatch):
    if request.param == "zip":
        path = tmp_path / "e.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name, data in FILES.items():
                z.writestr(name, json.dumps(data))
    else:
        path = tmp_path / "e"
        for name, data in FILES.items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(json.dumps(data))
    src = ExportSource(path)
    monkeypatch.setattr(server, "_source", src)
    monkeypatch.setattr(server, "_live", None)
    return src


def test_units_and_no_gps(export):
    a = server.get_activity(1)
    assert (a["duration_min"], a["distance_km"], a["kcal"], a["avg_speed_kmh"]) == (10.0, 2.0, 100, 12.0)
    assert a["start"] == "2026-01-01T09:00:00"
    assert "1.23" not in json.dumps(a)


def test_only_data_folders_are_read(export):
    assert not any("customer" in name for name in export._files)


def test_default_window_and_paging(export):
    r = server.get_resting_hr()
    assert (r["start"], r["end"], r["total"]) == ("2026-01-17", "2026-01-30", 14)
    assert r["rows"][0] == {"date": "2026-01-30", "resting_hr": 80, "resting_hr_7d_avg": 50}
    everything = server.get_daily_summary(start_date="2026-01-01", offset=28)
    assert everything["total"] == 30 and len(everything["rows"]) == 2


def test_sleep_trend_and_bad_date(export):
    assert server.get_sleep(date="2026-01-02")["rows"][0]["asleep_h"] == 3.0
    assert server.get_trend("steps", "year")["rows"][0]["avg"] == 15500
    with pytest.raises(ValueError):
        server.get_sleep(date="yesterday")


def test_missing_export(tmp_path):
    with pytest.raises(FileNotFoundError):
        ExportSource(tmp_path / "nope.zip")


def test_weekly_overview(export):
    week = server.get_weekly_overview("2026-01-01")
    assert (week["end"], len(week["rows"])) == ("2026-01-07", 7)
    assert week["averages"]["steps"] == 4000 and week["averages"]["sleep_h"] == 3.0
    assert week["activities"]["by_type"] == {"running": 1} and week["rows"][0]["activity_min"] == 10


def test_vo2max_shows_only_changes(export):
    export.__dict__["max_met"] = [
        {"calendarDate": f"2026-01-0{d}", "vo2MaxValue": v}
        for d, v in ((1, 60), (1, 61), (2, 61), (3, 61), (4, 62), (5, 62))]
    result = server.get_training_status()
    assert result["rows"] == [{"date": "2026-01-04", "vo2max": 62}, {"date": "2026-01-01", "vo2max": 61}]
    assert result["latest_reading"] == {"date": "2026-01-05", "vo2max": 62}


def test_hrv_readings_are_tagged():
    night = {"2026-01-02": {"start_gmt": "2026-01-01T22:00", "end_gmt": "2026-01-02T06:00"}}
    rows = [{"time": "2026-01-01T23:30", "gmt": "2026-01-01T22:30"},
            {"time": "2026-01-02T13:00", "gmt": "2026-01-02T12:00"},
            {"time": "2026-01-09T13:00", "gmt": "2026-01-09T12:00"}]
    assert [r["during"] for r in server.tag_sleep(rows, night)] == ["sleep_window", "awake", "unknown"]
