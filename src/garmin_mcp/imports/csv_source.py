"""Any app's CSV export of strength sets, read the way its definition file says.

A definition is a TOML file (see definitions/hevy.toml and the README). It only maps
columns and formats: nothing in it is run as code.
"""

from __future__ import annotations

import codecs
import csv
import json
import os
import tomllib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .base import FileSource

KINDS = {"strength"}
SET_TYPES = {"normal", "warmup", "dropset", "failure"}
WEIGHT = {"kg": 1.0, "lb": 0.45359237}
DISTANCE = {"km": 1.0, "mi": 1.609344, "m": 0.001}
WORKOUT_MINUTES = {"min": 1.0, "s": 1 / 60, "h": 60.0}
COLUMNS = {
    "start": True, "exercise": True,  # True: must be mapped
    "workout_id": False, "title": False, "end": False, "workout_duration": False,
    "set_type": False, "weight": False, "reps": False, "distance": False,
    "duration_seconds": False, "rpe": False,
}
SETTINGS = {
    "label": str, "kind": str, "file": str, "env_var": str, "timezone": str, "time_format": str,
    "delimiter": str, "encoding": str, "weight_unit": str, "distance_unit": str,
    "workout_duration_unit": str, "assisted_suffix": str, "muscle_map": str,
    "max_hours": (int, float), "columns": dict, "set_types": dict,
}


def number(text, where: str, warnings: list[str]) -> float | None:
    """Blank is None, never 0."""
    if text is None or not text.strip():
        return None
    try:
        return float(text)
    except ValueError:
        warnings.append(f"{where}: ignored non-numeric value {text.strip()[:20]!r}")
        return None


def read_definition(path: Path) -> dict:
    """The definition, checked. Every problem is a ValueError that names the key."""
    where = str(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"{where}: cannot read it ({e})") from None
    unknown = set(raw) - set(SETTINGS)
    if unknown:
        raise ValueError(f"{where}: unknown setting {', '.join(sorted(unknown))}")
    for key, kind in SETTINGS.items():
        if key in raw and not isinstance(raw[key], kind):
            raise ValueError(f"{where}: {key} has the wrong type")
    d = {"kind": "strength", "delimiter": ",", "encoding": "utf-8-sig", "timezone": "UTC",
         "time_format": "iso", "weight_unit": "kg", "distance_unit": "km",
         "workout_duration_unit": "min", "max_hours": 6, "set_types": {}} | raw
    for key in ("label", "file", "columns"):
        if key not in d:
            raise ValueError(f"{where}: {key} is missing")
    if d["kind"] not in KINDS:
        raise ValueError(f"{where}: kind must be one of {', '.join(sorted(KINDS))}")
    try:
        codecs.lookup(d["encoding"])
    except LookupError:
        raise ValueError(f"{where}: unknown encoding {d['encoding']!r}") from None
    if len(d["delimiter"]) != 1:
        raise ValueError(f"{where}: delimiter must be one character")
    for key, table in (("weight_unit", WEIGHT), ("distance_unit", DISTANCE),
                       ("workout_duration_unit", WORKOUT_MINUTES)):
        if d[key] not in table:
            raise ValueError(f"{where}: {key} must be one of {', '.join(table)}")
    try:
        d["zone"] = ZoneInfo(d["timezone"])
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError(f"{where}: unknown timezone {d['timezone']!r}") from None
    columns = d["columns"]
    unknown = set(columns) - set(COLUMNS)
    if unknown:
        raise ValueError(f"{where}: unknown column field {', '.join(sorted(unknown))}; "
                         f"known: {', '.join(COLUMNS)}")
    for field, needed in COLUMNS.items():
        if needed and field not in columns:
            raise ValueError(f"{where}: columns.{field} is missing")
        if field in columns and not (isinstance(columns[field], str) and columns[field]):
            raise ValueError(f"{where}: columns.{field} must be a column name")
    bad = {k: v for k, v in d["set_types"].items() if not isinstance(v, str) or v not in SET_TYPES}
    if bad:
        raise ValueError(f"{where}: set_types values must be one of {', '.join(sorted(SET_TYPES))}")
    return d


class CSVSource(FileSource):
    def __init__(self, name: str, definition_path: Path, folder: Path):
        d = read_definition(definition_path)
        self.d = d
        self.definition_path = definition_path
        self.folder = folder
        super().__init__(name, d["label"], d["kind"], self.file_path(), unit="workouts")
        self.zone: ZoneInfo = d["zone"]
        self.map_path = folder / Path(d["muscle_map"]).expanduser() if d.get("muscle_map") else None

    def file_path(self) -> Path:
        """The export: env_var if set, else file (relative to the source's folder)."""
        given = os.environ.get(self.d["env_var"]) if self.d.get("env_var") else None
        return Path(given).expanduser() if given else self.folder / Path(self.d["file"]).expanduser()

    def extra_files(self) -> list[Path]:
        return [self.definition_path] + ([self.map_path] if self.map_path else [])

    def _time(self, text: str | None) -> datetime | None:
        """Naive local time in the definition's timezone, or None if unreadable."""
        text = (text or "").strip()
        try:
            t = datetime.fromisoformat(text) if self.d["time_format"] == "iso" \
                else datetime.strptime(text, self.d["time_format"])
        except ValueError:
            return None
        return t.astimezone(self.zone).replace(tzinfo=None) if t.tzinfo else t

    def parse(self) -> tuple[list[dict], dict]:
        d, cols = self.d, self.d["columns"]
        warnings: list[str] = []
        muscles = {}
        if self.map_path and self.map_path.is_file():
            try:
                raw = json.loads(self.map_path.read_text(encoding="utf-8"))
                muscles = {k.strip(): str(v) for k, v in raw.items()}
            except (ValueError, AttributeError):
                warnings.append(f"{self.map_path.name} is not a JSON object of exercise: group; ignored")
        with open(self.path, newline="", encoding=d["encoding"]) as f:
            reader = csv.DictReader(f, delimiter=d["delimiter"])
            missing = set(cols.values()) - set(reader.fieldnames or [])
            if missing:
                raise ValueError(f"Not a {self.label} export: missing columns {', '.join(sorted(missing))}. "
                                 f"The file has: {', '.join(reader.fieldnames or [])[:300]}.")
            rows = list(reader)
        get = lambda row, field: row.get(cols[field]) if field in cols else None
        workouts: dict[tuple, dict] = {}
        odd_types: set[str] = set()
        unreadable = None
        for n, row in enumerate(rows, start=2):
            title = (get(row, "title") or "").strip() or self.label
            key = (get(row, "workout_id"),) if "workout_id" in cols else (title, get(row, "start"))
            workout = workouts.get(key)
            if workout is None:
                start = self._time(get(row, "start"))
                if start is None:
                    unreadable = unreadable or get(row, "start")
                    warnings.append(f"row {n}: unreadable start time, row skipped")
                    continue
                workout = workouts[key] = {
                    "title": title, "start": start, "date": start.date().isoformat(),
                    "duration_min": self._duration(start, row, f"{title} on {start.date()}", warnings),
                    "sets": [],
                }
            name = (get(row, "exercise") or "").strip()
            workout["sets"].append(self._set(row, get, name, muscles, odd_types, f"row {n}", warnings))
        if rows and not workouts:
            raise ValueError(f"No start time could be read: {unreadable!r} does not match "
                             f"time_format {d['time_format']!r}.")
        ordered = sorted(workouts.values(), key=lambda w: w["start"], reverse=True)
        names = {s["exercise"] for w in ordered for s in w["sets"]}
        details = {"rows": len(rows), "timezone": self.zone.key, "definition": str(self.definition_path),
                   "unmapped": sorted(n for n in names if n not in muscles), "warnings": warnings}
        if odd_types:
            details["unmapped_set_types"] = sorted(odd_types)
        return ordered, details

    def _duration(self, start: datetime, row: dict, label: str, warnings: list[str]) -> float | None:
        cols = self.d["columns"]
        if "end" in cols:
            end = self._time(row.get(cols["end"]))
            if end is None:
                warnings.append(f"{label}: no readable end time, duration unknown")
                return None
            seconds = end.replace(tzinfo=self.zone).timestamp() - start.replace(tzinfo=self.zone).timestamp()
        elif "workout_duration" in cols:
            value = number(row.get(cols["workout_duration"]), label, warnings)
            if value is None:
                return None
            seconds = value * WORKOUT_MINUTES[self.d["workout_duration_unit"]] * 60
        else:
            return None
        if seconds < 0 or seconds > self.d["max_hours"] * 3600:
            warnings.append(f"{label}: duration of {seconds / 3600:.1f} h is implausible, set to null")
            return None
        return round(seconds / 60, 1)

    def _set(self, row, get, name, muscles, odd_types, where, warnings) -> dict:
        d = self.d
        weight = number(get(row, "weight"), where, warnings)
        reps = number(get(row, "reps"), where, warnings)
        distance = number(get(row, "distance"), where, warnings)
        seconds = number(get(row, "duration_seconds"), where, warnings)
        if weight is not None:
            weight = round(weight * WEIGHT[d["weight_unit"]], 2)
        if distance is not None:
            distance = round(distance * DISTANCE[d["distance_unit"]], 3)
        raw_type = (get(row, "set_type") or "").strip()
        kind = d["set_types"].get(raw_type) or (raw_type.lower() if raw_type else "normal")
        if kind not in SET_TYPES:
            odd_types.add(raw_type)
        group = muscles.get(name)
        cardio = group == "cardio" or (
            group is None and weight is None and reps is None and (distance is not None or seconds is not None))
        suffix = d.get("assisted_suffix")
        return {
            "exercise": name, "muscle": "cardio" if cardio else group or "unmapped", "type": kind,
            "weight_kg": weight, "reps": None if reps is None else int(reps), "distance_km": distance,
            "duration_seconds": seconds, "rpe": number(get(row, "rpe"), where, warnings),
            "cardio": cardio, "assisted": bool(suffix) and name.endswith(suffix),
        }
