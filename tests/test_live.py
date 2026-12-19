"""Live backend with a fake Garmin client. No network."""
from datetime import date, timedelta

import pytest
from garminconnect import GarminConnectConnectionError, GarminConnectTooManyRequestsError

from garmin_mcp import catalog, client, server
from garmin_mcp.live import LiveSource, LiveUnavailable


class Fake:
    profile_id = 42

    def __init__(self):
        self.calls, self.error = [], None

    def _hit(self, *call):
        self.calls.append(call)
        if self.error:
            raise self.error

    def get_stats(self, day):
        self._hit("stats", day)
        return {"totalSteps": 10, "restingHeartRate": 55, "bodyBatteryHighestValue": 90}

    def get_hrv_data(self, day):
        self._hit("hrv", day)
        return None

    def get_sleep_data(self, day):
        self._hit("sleep", day)
        return {}

    def get_health_snapshots_range(self, start, end):
        self._hit("snapshots", start, end)
        return [{"startTimestampLocal": f"{end}T07:00:00.0",
                 "summaryTypeDataList": [{"summaryType": "RMSSD_HRV", "avgValue": 80}]}]

    def get_gear(self, userProfileNumber):
        self._hit("gear", userProfileNumber)
        return [{"uuid": "abc", "userProfilePk": 1, "displayName": "Me", "startLatitude": 1.5}]


@pytest.fixture
def live(tmp_path, monkeypatch):
    (tmp_path / client.TOKEN_FILE).write_text("{}")
    fake = Fake()
    src = LiveSource(tmp_path, connect=lambda: fake)
    monkeypatch.setattr("garmin_mcp.live.REQUEST_GAP", 0)
    monkeypatch.setattr(server, "_live", src)
    monkeypatch.setattr(server, "_source", None)
    monkeypatch.delenv("GARMIN_EXPORT", raising=False)
    src.fake = fake
    return src


def test_default_window_is_live_and_cached(live):
    first = server.get_resting_hr()
    assert first["source"] == "live" and first["end"] == date.today().isoformat() and first["total"] == 14
    assert server.get_body_battery()["rows"][0]["bb_high"] == 90
    assert len(live.fake.calls) == 14  # second tool was answered from the cache
    assert (live.cache_dir.stat().st_mode & 0o777) == 0o700


def test_hrv_falls_back_to_live_snapshots(live):
    result = server.get_hrv()
    assert result["source"] == "live" and "snapshot" in result["kind"]
    assert result["rows"][0]["rmssd"] == 80


def test_rate_limit_stops_further_calls(live):
    live.fake.error = GarminConnectTooManyRequestsError("x")
    for _ in range(2):
        with pytest.raises(RuntimeError, match="429|rate limited"):
            server.get_resting_hr()
    assert len(live.fake.calls) == 1
    assert "rate limited" in live.status()


def test_errors_are_not_cached(live):
    live.fake.error = GarminConnectConnectionError("secret url")
    with pytest.raises(LiveUnavailable, match="network or server"):
        live.days(["2026-01-01"])
    live.fake.error = None
    assert live.days(["2026-01-01"])["2026-01-01"]["steps"] == 10


def test_long_ranges_do_not_go_live(live):
    with pytest.raises(RuntimeError, match="over 31 days"):
        server.get_resting_hr(start_date=(date.today() - timedelta(90)).isoformat())
    assert live.fake.calls == []


def test_any_metric_is_scrubbed_and_gets_profile_number(live):
    result = server.read_metric("get_gear")
    assert result["rows"] == [{"uuid": "abc"}]
    assert live.fake.calls == [("gear", 42)]


def test_catalog_is_read_only_and_private_calls_are_blocked():
    names = set(catalog.methods())
    assert len(names) > 200 and all(n.startswith(("get_", "count_")) for n in names)
    assert not names & catalog.BLOCKED
    for bad in ("delete_activity", "get_userprofile_settings", "upload_activity", "__init__"):
        with pytest.raises(ValueError):
            catalog.check_args(bad, {})
    with pytest.raises(ValueError, match="366"):
        catalog.check_args("get_daily_steps", {"start": "2020-01-01", "end": "2026-01-01"})


def test_gps_columns_and_fields_removed():
    cleaned = catalog.scrub({
        "metricDescriptors": [{"metricsIndex": 0, "key": "directLatitude"},
                              {"metricsIndex": 1, "key": "directHeartRate"}],
        "activityDetailMetrics": [{"metrics": [48.1, 120]}],
        "geoPolylineDTO": {"polyline": [1]}, "ownerFullName": "Me", "latestSpo2": 96,
    })
    assert cleaned["activityDetailMetrics"] == [{"metrics": [120]}]
    assert "48.1" not in str(cleaned) and "ownerFullName" not in cleaned and cleaned["latestSpo2"] == 96
    assert "geoPolylineDTO" not in cleaned
