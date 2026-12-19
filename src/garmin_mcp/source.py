"""Reads a Garmin data export (zip or extracted folder). Never writes anything."""

from __future__ import annotations

import json
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from functools import cached_property
from pathlib import Path

# Only these folders are ever opened. Account, consent, payment, inReach, image
# and device data elsewhere in the export is never read.
FOLDERS = tuple(f"DI_CONNECT/DI-Connect-{n}/" for n in ("Aggregator", "Fitness", "Metrics", "Wellness"))


class ExportSource:
    """One export. A live Garmin backend would offer the same public methods."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        if not self.path.exists():
            raise FileNotFoundError(f"Garmin export not found: {self.path}")
        self._zip = zipfile.ZipFile(self.path) if self.path.is_file() else None
        if self._zip:
            names = self._zip.namelist()
        else:
            names = [p.relative_to(self.path).as_posix() for p in self.path.rglob("*.json")]
        # Accept exports that were re-zipped inside a parent folder.
        self._files = {}
        for name in names:
            at = name.find("DI_CONNECT/")
            if at >= 0 and name.endswith(".json") and name[at:].startswith(FOLDERS):
                self._files[name[at:]] = name
        if not self._files:
            raise ValueError(f"No DI_CONNECT data in {self.path}. Point at the export zip or its folder.")

    def _load(self, pattern: str) -> list:
        """Parsed contents of every file whose name matches, in name order."""
        out = []
        for key in sorted(self._files):
            if re.search(pattern, key.rsplit("/", 1)[-1]):
                name = self._files[key]
                raw = self._zip.read(name) if self._zip else (self.path / name).read_bytes()
                out.append(json.loads(raw))
        return out

    def _rows(self, pattern: str) -> list[dict]:
        rows = []
        for doc in self._load(pattern):
            rows.extend(doc if isinstance(doc, list) else [doc])
        return [r for r in rows if isinstance(r, dict)]

    def _by_date(self, pattern: str) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for row in self._rows(pattern):
            day = to_date(row.get("calendarDate"))
            # Parts can overlap: keep the fuller record.
            if day and len(row) >= len(out.get(day, {})):
                out[day] = row
        return dict(sorted(out.items()))

    @cached_property
    def activities(self) -> list[dict]:
        found = {}
        for doc in self._rows(r"summarizedActivities\.json$"):
            for a in doc.get("summarizedActivitiesExport", []):
                found[a["activityId"]] = a
        return sorted(found.values(), key=lambda a: a.get("startTimeLocal") or 0, reverse=True)

    @cached_property
    def days(self) -> dict[str, dict]:
        return self._by_date(r"^UDSFile")

    @cached_property
    def sleep(self) -> dict[str, dict]:
        return self._by_date(r"sleepData\.json$")

    @cached_property
    def health_snapshots(self) -> list[dict]:
        return sorted(self._rows(r"wellnessActivities\.json$"), key=lambda r: r.get("startTimestampLocal") or "")

    @cached_property
    def max_met(self) -> list[dict]:
        return sorted(self._rows(r"^MetricsMaxMetData"), key=lambda r: str(r.get("updateTimestamp")))

    @cached_property
    def biometrics(self) -> list[dict]:
        return self._rows(r"_userBioMetrics\.json$")

    @cached_property
    def fitness_age(self) -> list[dict]:
        return self._rows(r"fitnessAgeData\.json$")

    @cached_property
    def personal_records(self) -> list[dict]:
        return [r for d in self._rows(r"personalRecord\.json$") for r in d.get("personalRecords", [])]

    @cached_property
    def gear(self) -> list[dict]:
        out = []
        for doc in self._rows(r"_gear\.json$"):
            uses = doc.get("gearActivityDTOs", {})
            for g in doc.get("gearDTOS", []):
                out.append({**g, "activityCount": len(uses.get(str(g.get("gearPk")), []))})
        return out

    @cached_property
    def hydration(self) -> list[dict]:
        return self._rows(r"^HydrationLog")

    @cached_property
    def blood_pressure(self) -> list[dict]:
        return self._rows(r"^BloodPressure")

    @cached_property
    def lifestyle(self) -> list[dict]:
        return [r for d in self._rows(r"LifestyleLogging\.json$") for r in d.get("dailyLogList", [])]

    @cached_property
    def abnormal_hr(self) -> list[dict]:
        return self._rows(r"AbnormalHrEvents\.json$")

    @cached_property
    def hr_zones(self) -> list[dict]:
        return self._rows(r"heartRateZones\.json$")


def to_date(value) -> str | None:
    """ISO date from the several shapes the export uses."""
    if isinstance(value, str):
        if re.match(r"\d{4}-\d\d-\d\d", value):
            return value[:10]
        try:  # Java Date.toString(), e.g. "Fri Apr 17 15:00:00 GMT 2026"
            return datetime.strptime(value, "%a %b %d %H:%M:%S GMT %Y").date().isoformat()
        except ValueError:
            return None
    if isinstance(value, list) and len(value) >= 3:
        return date(*value[:3]).isoformat()
    return None


def local_time(ms) -> str | None:
    """Garmin's *Local epochs already include the offset, so format them as UTC."""
    if ms is None:
        return None
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)).strftime("%Y-%m-%dT%H:%M:%S")
