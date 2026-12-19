"""Live Garmin Connect backend: trimmed rows, disk cache, rate-limit cooldown.

Rows use the same keys as the export backend. Only trimmed rows are cached, so
GPS tracks and account details are never written to disk.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from . import catalog, client

COOLDOWN_SECONDS = 15 * 60
SHORT_TTL = 15 * 60  # recent days still change as the watch syncs
LONG_TTL = 30 * 24 * 3600
REQUEST_GAP = 0.25


class LiveUnavailable(RuntimeError):
    """Live data can't be had right now; the caller should fall back."""


def clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None and v != {} and v != []}


def div(v, by, n=1):
    return None if v is None else round(v / by, n)


def kmh(v):
    return None if not v else round(v * 3.6, 2)


def gmt(ms):
    return None if ms is None else datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M")


class LiveSource:
    def __init__(self, token_dir: Path | None = None, connect=None):
        self.token_dir = token_dir or client.TOKEN_DIR
        self.cache_dir = self.token_dir / "cache"
        self._connect = connect or (lambda: client.connect(self.token_dir))
        self._garmin = None
        self._last = 0.0

    # ---------- plumbing ----------

    def status(self) -> str:
        if not (self.token_dir / client.TOKEN_FILE).is_file():
            return "not logged in (run scripts/login.py)"
        left = self._cooldown_left()
        return f"rate limited, retrying in {left // 60 + 1} min" if left else "ready"

    def _cooldown_left(self) -> int:
        try:
            return max(0, int(float((self.cache_dir / "cooldown").read_text()) - time.time()))
        except (OSError, ValueError):
            return 0

    def _write(self, name: str, text: str) -> None:
        self.cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.cache_dir / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)

    def _call(self, method: str, *args, **kwargs):
        """One request to Garmin, with the errors turned into LiveUnavailable."""
        if self._cooldown_left():
            raise LiveUnavailable("Garmin rate limited recently; not calling it for a while")
        try:
            if self._garmin is None:
                self._garmin = self._connect()
            time.sleep(max(0.0, self._last + REQUEST_GAP - time.monotonic()))
            self._last = time.monotonic()
            call = getattr(self._garmin, method)
            fn = catalog.methods().get(method)
            if fn and "userProfileNumber" in {p.name for p in catalog.params(fn)}:
                kwargs["userProfileNumber"] = self._garmin.profile_id
            return call(*args, **kwargs)
        except client.NotLoggedIn as e:
            raise LiveUnavailable(str(e)) from None
        except GarminConnectAuthenticationError:
            self._garmin = None
            raise LiveUnavailable("The saved Garmin session no longer works; run scripts/login.py") from None
        except GarminConnectTooManyRequestsError:
            self._write("cooldown", str(time.time() + COOLDOWN_SECONDS))
            raise LiveUnavailable("Garmin is rate limiting (HTTP 429)") from None
        except GarminConnectConnectionError as e:
            code = re.search(r"\((\d{3})\)", str(e))  # keep the status, drop the URL and body
            why = f"HTTP {code.group(1)}" if code else "network or server error"
            raise LiveUnavailable(f"Could not get this from Garmin ({why})") from None
        except RuntimeError as e:  # connect() reports a 429 this way
            if "429" not in str(e):
                raise
            self._write("cooldown", str(time.time() + COOLDOWN_SECONDS))
            raise LiveUnavailable(str(e)) from None

    def _cached(self, key: tuple, newest_day: str | None, build):
        """build() result, reused while fresh. Data for days well past is kept longer."""
        name = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:32] + ".json"
        settled = bool(newest_day) and newest_day < (date.today() - timedelta(days=2)).isoformat()
        try:
            entry = json.loads((self.cache_dir / name).read_text())
            # An entry saved while its day was still recent keeps the short life.
            if time.time() - entry["at"] < (LONG_TTL if entry["settled"] else SHORT_TTL):
                return entry["value"]
        except (OSError, ValueError, KeyError):
            pass
        value = build()
        self._write(name, json.dumps({"at": time.time(), "settled": settled, "value": value}))
        return value

    def _per_day(self, kind: str, days: list[str], method: str, row) -> dict[str, dict]:
        out = {}
        for day in days:
            value = self._cached((kind, day), day, lambda: clean(row(self._call(method, day) or {})))
            if value:
                out[day] = value
        return out

    # ---------- data ----------

    def days(self, days: list[str]) -> dict[str, dict]:
        def row(s):
            return {
                "steps": s.get("totalSteps"),
                "step_goal": s.get("dailyStepGoal"),
                "distance_km": div(s.get("totalDistanceMeters"), 1000, 2),
                "total_kcal": s.get("totalKilocalories"),
                "active_kcal": s.get("activeKilocalories"),
                "moderate_min": s.get("moderateIntensityMinutes"),
                "vigorous_min": s.get("vigorousIntensityMinutes"),
                "floors_up": div(s.get("floorsAscendedInMeters"), 3.048, 0),
                "resting_hr": s.get("restingHeartRate"),
                "resting_hr_7d_avg": s.get("lastSevenDaysAvgRestingHeartRate"),
                "min_hr": s.get("minHeartRate"),
                "max_hr": s.get("maxHeartRate"),
                "avg_spo2": s.get("averageSpo2"),
                "avg_waking_respiration": s.get("avgWakingRespirationValue"),
                "stress_avg": None if (s.get("averageStressLevel") or 0) < 0 else s.get("averageStressLevel"),
                "stress_max": None if (s.get("maxStressLevel") or 0) < 0 else s.get("maxStressLevel"),
                "rest_stress_min": div(s.get("restStressDuration"), 60, 0),
                "low_stress_min": div(s.get("lowStressDuration"), 60, 0),
                "medium_stress_min": div(s.get("mediumStressDuration"), 60, 0),
                "high_stress_min": div(s.get("highStressDuration"), 60, 0),
                "bb_high": s.get("bodyBatteryHighestValue"),
                "bb_low": s.get("bodyBatteryLowestValue"),
                "bb_charged": s.get("bodyBatteryChargedValue"),
                "bb_drained": s.get("bodyBatteryDrainedValue"),
                "bb_at_wake": s.get("bodyBatteryAtWakeTime"),
            }
        return self._per_day("day", days, "get_stats", row)

    def sleep(self, days: list[str]) -> dict[str, dict]:
        def row(data):
            s = data.get("dailySleepDTO") or {}
            stages = {k: s.get(f"{k}SleepSeconds") for k in ("deep", "light", "rem")}
            asleep = sum(v or 0 for v in stages.values())
            if not asleep:
                return {}
            return {
                "score": ((s.get("sleepScores") or {}).get("overall") or {}).get("value"),
                "asleep_h": div(asleep, 3600, 2),
                **{f"{k}_min": div(v, 60, 0) for k, v in stages.items()},
                "awake_min": div(s.get("awakeSleepSeconds"), 60, 0),
                "start_gmt": gmt(s.get("sleepStartTimestampGMT")),
                "end_gmt": gmt(s.get("sleepEndTimestampGMT")),
                "avg_sleep_stress": s.get("avgSleepStress"),
                "avg_respiration": s.get("averageRespirationValue"),
                "avg_spo2": s.get("averageSpO2Value"),
            }
        return self._per_day("sleep", days, "get_sleep_data", row)

    def hrv(self, days: list[str]) -> dict[str, dict]:
        def row(data):
            h = data.get("hrvSummary") or {}
            return {
                "last_night_avg": h.get("lastNightAvg"), "weekly_avg": h.get("weeklyAvg"),
                "status": h.get("status"), "baseline": h.get("baseline"),
            }
        return self._per_day("hrv", days, "get_hrv_data", row)

    def activities(self, start: str, end: str) -> list[dict]:
        def build():
            rows = []
            for a in self._call("get_activities_by_date", start, end) or []:
                meters = a.get("distance")
                rows.append(clean({
                    "id": a.get("activityId"),
                    "start": (a.get("startTimeLocal") or "").replace(" ", "T") or None,
                    "type": (a.get("activityType") or {}).get("typeKey"),
                    "name": a.get("activityName"),
                    "duration_min": div(a.get("duration"), 60),
                    "distance_km": div(meters, 1000, 2) if meters else None,
                    "avg_hr": a.get("averageHR"),
                    "max_hr": a.get("maxHR"),
                    "kcal": div(a.get("calories"), 1, 0),
                }))
            return sorted(rows, key=lambda r: r.get("start") or "", reverse=True)
        return self._cached(("activities", start, end), end, build)

    def activity(self, activity_id: int) -> dict:
        def build():
            a = self._call("get_activity", activity_id)
            s = a.get("summaryDTO") or {}
            meters = s.get("distance")
            zones = self._call("get_activity_hr_in_timezones", activity_id) or []
            laps = (self._call("get_activity_splits", activity_id) or {}).get("lapDTOs") or []
            return clean({
                "id": a.get("activityId"),
                "start": (s.get("startTimeLocal") or "")[:19] or None,
                "type": (a.get("activityTypeDTO") or {}).get("typeKey"),
                "name": a.get("activityName"),
                "duration_min": div(s.get("duration"), 60),
                "distance_km": div(meters, 1000, 2) if meters else None,
                "avg_hr": s.get("averageHR"),
                "max_hr": s.get("maxHR"),
                "min_hr": s.get("minHR"),
                "kcal": div(s.get("calories"), 1, 0),
                "moving_min": div(s.get("movingDuration"), 60),
                "elapsed_min": div(s.get("elapsedDuration"), 60),
                "avg_speed_kmh": kmh(s.get("averageSpeed")),
                "max_speed_kmh": kmh(s.get("maxSpeed")),
                "elevation_gain_m": div(s.get("elevationGain"), 1, 0),
                "elevation_loss_m": div(s.get("elevationLoss"), 1, 0),
                "avg_cadence_spm": div(s.get("averageRunCadence"), 1, 0),
                "hr_zone_min": {f"zone_{z.get('zoneNumber')}": div(z.get("secsInZone"), 60)
                                for z in zones if z.get("secsInZone")},
                "aerobic_training_effect": div(s.get("trainingEffect"), 1),
                "anaerobic_training_effect": div(s.get("anaerobicTrainingEffect"), 1),
                "training_load": div(s.get("activityTrainingLoad"), 1),
                "laps": [clean({
                    "lap": lap.get("lapIndex"), "duration_min": div(lap.get("duration"), 60),
                    "distance_m": div(lap.get("distance"), 1, 0) or None,
                    "avg_hr": lap.get("averageHR"), "max_hr": lap.get("maxHR"),
                }) for lap in laps],
            })
        return self._cached(("activity", activity_id), None, build)

    def training_status(self, day: str) -> dict:
        def build():
            t = self._call("get_training_status", day) or {}
            keys = ("mostRecentVO2Max", "mostRecentTrainingStatus", "mostRecentTrainingLoadBalance")
            return clean({k: t.get(k) for k in keys})
        return self._cached(("training", day), day, build)

    def weights(self, start: str, end: str) -> list[dict]:
        def build():
            data = self._call("get_body_composition", start, end) or {}
            rows = [clean({"date": w.get("calendarDate"), "weight_kg": div(w.get("weight"), 1000),
                           "source": w.get("sourceType")})
                    for w in data.get("dateWeightList") or [] if w.get("weight")]
            return sorted(rows, key=lambda r: r.get("date") or "", reverse=True)
        return self._cached(("weights", start, end), end, build)

    # ---------- anything else ----------

    def metric(self, name: str, args: dict):
        """Any catalog call, with location and identity removed before it is cached or returned."""
        args = catalog.check_args(name, args)
        days = [v for v in args.values() if isinstance(v, str) and len(v) == 10 and v[:2] == "20"]
        return self._cached(("metric", name, args), max(days, default=None),
                            lambda: catalog.scrub(self._call(name, **args)))
