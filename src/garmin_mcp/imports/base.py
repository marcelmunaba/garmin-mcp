"""What every export-file source shares: where its file is, reloading, and its overview.

A source reads one app's export and returns records in the shape its `kind` agrees on.
For kind "strength" that is a list of workouts, newest first:

    {"title": str, "start": datetime (naive, local clock), "date": "YYYY-MM-DD",
     "duration_min": float | None, "sets": [set, ...]}

and each set is

    {"exercise": str, "muscle": str ("unmapped" if unknown), "type": "normal" | "warmup" | ...,
     "weight_kg": float | None, "reps": int | None, "distance_km": float | None,
     "duration_seconds": float | None, "rpe": float | None, "cardio": bool, "assisted": bool}

Blank values are None, never 0. Each record also gets "source" (the source's name).
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[3] / "data"


def data_root() -> Path:
    """Where each source's folder lives: data/ in the repo, or GARMIN_MCP_DATA."""
    return Path(os.environ.get("GARMIN_MCP_DATA") or DEFAULT_DATA_DIR).expanduser()


class FileSource:
    """One exported file, reparsed only when it (or a file from `extra_files`) changes."""

    def __init__(self, name: str, label: str, kind: str, path: Path, unit: str = "records"):
        self.name = name    # short id: the folder under data/ and the result's "source"
        self.label = label  # how people call the app, for messages
        self.kind = kind    # the record shape it returns, e.g. "strength"
        self.path = path
        self.unit = unit    # what the overview counts, e.g. "workouts"
        self._stamp = None
        self._data: tuple = ([], {})

    def extra_files(self) -> list[Path]:
        """Other files the parse reads, such as a mapping; a change to them reloads too."""
        return []

    def parse(self) -> tuple[list[dict], dict]:
        """(records newest first, details for the overview). Details may hold "warnings"."""
        raise NotImplementedError

    def _load(self) -> tuple[list[dict], dict]:
        stamp = tuple(p.stat().st_mtime_ns if p.is_file() else None
                      for p in [self.path, *self.extra_files()])
        if stamp != self._stamp:
            records, details = self.parse()
            for r in records:
                r["source"] = self.name
            self._data = (records, details)
            self._stamp = stamp
        return self._data

    @property
    def records(self) -> list[dict]:
        return self._load()[0]

    def info(self) -> dict:
        """What the file covers. Records are expected to carry "date"."""
        records, details = self._load()
        dates = sorted(r["date"] for r in records if r.get("date"))
        return {self.unit: len(records), "from": dates[0] if dates else None,
                "to": dates[-1] if dates else None, **details}
