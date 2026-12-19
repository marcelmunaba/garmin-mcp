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
