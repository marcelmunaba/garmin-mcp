"""Read-only MCP server over live Garmin Connect, with a data export as fallback."""

from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict
from datetime import date, timedelta
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import catalog, imports, strength, web
from .live import LiveSource, LiveUnavailable
from .source import ExportSource, local_time, to_date

mcp = FastMCP(
    "garmin",
    instructions=(
        "Read-only access to one person's Garmin data. Recent ranges come live from Garmin "
        "Connect; long history, and anything live can't supply, comes from a data export that "
        "stops at its own end date. Each result says its source, and a note when it fell back. "
        "Lists are newest first and paged: pass next_offset back to get more."
    ),
)
_source: ExportSource | None = None
_live: LiveSource | None = None
MAX_BYTES = 4500  # keeps each result under about 5 KB
LIVE_DAYS = 31  # longer day-by-day ranges would mean too many requests
LIVE_RANGE_DAYS = 366  # for data Garmin returns as a range


def export() -> ExportSource | None:
    global _source
    if _source is None and os.environ.get("GARMIN_EXPORT"):
        _source = ExportSource(os.environ["GARMIN_EXPORT"])
    return _source


def source() -> ExportSource:
    """The export, for data only it has."""
    found = export()
    if found is None:
        raise RuntimeError("This needs a Garmin export: set GARMIN_EXPORT or pass --export.")
    return found


def strength_workouts(source_name: str | None = None) -> tuple[list[dict], dict]:
    """Workouts from every strength export that is there, or just source_name, newest first;
    and the result's "source" (and "note" for any export left out)."""
    known = imports.names("strength")
    if source_name:
        broken = imports.problems()
        if source_name in broken:
            raise ValueError(f"The definition of {source_name!r} can't be used: {broken[source_name]}")
        if source_name not in known:
            raise ValueError(f"Unknown strength source {source_name!r}. Known: {', '.join(known)}.")
        found = imports.get(source_name)
        if found is None:
            raise RuntimeError(imports.where(source_name))
        return found.records, {"source": found.name}  # asked for by name: its errors show
    workouts, used, notes = [], [], []
    for src in imports.available("strength"):
        try:
            workouts += src.records
            used.append(src.name)
        except (OSError, ValueError) as e:  # one bad file must not hide the others
            notes.append(f"{src.label} left out: {e}")
    if not used:
        raise RuntimeError(" ".join(notes) or " ".join(imports.where(n) for n in known)
                           or "No strength source is defined.")
    workouts.sort(key=lambda w: w["start"], reverse=True)
    return workouts, {"source": ",".join(used), **({"note": "; ".join(notes)} if notes else {})}


def tool(fn):
    return mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))(fn)


# ---------- helpers ----------

def clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None and v != {} and v != []}


def rnd(v, n=1):
    return None if v is None else round(v, n)


def div(v, by, n=1):
    return None if v is None else round(v / by, n)


def size(obj) -> int:
    return len(json.dumps(obj, indent=2))  # FastMCP sends indented JSON


def page(rows: list[dict], offset: int = 0, **extra) -> dict:
    """As many rows from offset as fit in one result."""
    offset = max(offset, 0)
    out: list[dict] = []
    for row in rows[offset:]:
        if out and size({**extra, "rows": out + [row]}) > MAX_BYTES:
            break
        out.append(row)
    result = {**extra, "total": len(rows), "rows": out}
    if offset + len(out) < len(rows):
        result["next_offset"] = offset + len(out)
    return result


def check(day: str | None) -> str | None:
    return None if day is None else date.fromisoformat(day).isoformat()


def within(day: str | None, start: str | None, end: str | None) -> bool:
    return day is not None and (not start or day >= start) and (not end or day <= end)


def today() -> str:
    return date.today().isoformat()


def shift(day: str, days: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=days)).isoformat()


def live_ready() -> bool:
    return _live is not None and _live.status() == "ready"


def window(export_days, start, end, single=None, default=14) -> tuple[str, str]:
    """Resolve a date range. Open ends run to today when live, else to the export's last date."""
    single, start, end = check(single), check(start), check(end)
    if single:
        return single, single
    if not end:
        have = [] if live_ready() else [d for d in export_days() if d]
        end = max(have) if have else today()
    return start or shift(end, -(default - 1)), end


def dates(start: str, end: str) -> list[str]:
    """Days in the range up to today, newest first."""
    end = min(end, today())
    n = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    return [shift(end, -i) for i in range(max(n, 0))]


def fetch(start: str, end: str, from_live, from_export, limit=LIVE_DAYS):
    """(data, meta). Live when the range is small enough, otherwise or on failure the export."""
    note = None
    span = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    if _live is None:
        note = None
    elif span > limit:
        note = f"ranges over {limit} days come from the export; ask for a shorter range for live data"
    else:
        try:
            return from_live(), {"source": "live"}
        except LiveUnavailable as e:
            note = str(e)
    if export() is None:
        raise RuntimeError(note or "No data source: log in with scripts/login.py or pass --export.")
    meta = {"source": "export"}
    if note:
        meta["note"] = note
    return from_export(), meta


def pick(table: dict[str, dict], start: str, end: str) -> dict[str, dict]:
    return {d: row for d, row in table.items() if within(d, start, end)}


def paged_days(table: dict[str, dict], keys, offset, **meta) -> dict:
    rows = []
    for day in sorted(table, reverse=True):
        values = {k: table[day][k] for k in (keys or table[day]) if k in table[day]}
        if values:
            rows.append({"date": day, **values})
    return page(rows, offset, **meta)


def activity_day(a) -> str | None:
    t = local_time(a.get("startTimeLocal"))
    return t and t[:10]


# ---------- export rows (same keys as the live backend) ----------

def activity_row(a: dict) -> dict:
    meters = div(a.get("distance"), 100)
    return clean({
        "id": a["activityId"],
        "start": local_time(a.get("startTimeLocal")),
        "type": a.get("activityType"),
        "name": a.get("name"),
        "duration_min": div(a.get("duration"), 60000),
        "distance_km": div(meters, 1000, 2) if meters else None,
        "avg_hr": a.get("avgHr"),
        "max_hr": a.get("maxHr"),
        "kcal": div(a.get("calories"), 4.184, 0),  # export stores kilojoules
    })


def exercise_sets(a: dict) -> list[dict]:
    return [clean({
        "category": s.get("category"), "sets": s.get("sets"), "reps": s.get("reps"),
        "volume_kg": div(s.get("volume"), 1000) or None,
        "duration_min": div(s.get("duration"), 60000),
    }) for s in a.get("summarizedExerciseSets") or []]


def export_activity(a: dict) -> dict:
    speed = lambda v: None if not v else round(v * 36, 2)  # stored as m/s / 10
    return activity_row(a) | clean({
        "moving_min": div(a.get("movingDuration"), 60000),
        "elapsed_min": div(a.get("elapsedDuration"), 60000),
        "min_hr": a.get("minHr"),
        "avg_speed_kmh": speed(a.get("avgSpeed")),
        "max_speed_kmh": speed(a.get("maxSpeed")),
        "elevation_gain_m": div(a.get("elevationGain"), 100, 0),
        "elevation_loss_m": div(a.get("elevationLoss"), 100, 0),
        "avg_cadence_spm": rnd(a.get("avgDoubleCadence"), 0),
        "steps": rnd(a.get("steps"), 0),
        "lap_count": a.get("lapCount"),
        "hr_zone_min": {f"zone_{i}": div(a.get(f"hrTimeInZone_{i}"), 60000)
                        for i in range(7) if a.get(f"hrTimeInZone_{i}")},
        "aerobic_training_effect": rnd(a.get("aerobicTrainingEffect")),
        "anaerobic_training_effect": rnd(a.get("anaerobicTrainingEffect")),
        "training_load": rnd(a.get("activityTrainingLoad")),
        "vo2max": a.get("vO2MaxValue"),
        "body_battery_change": a.get("differenceBodyBattery"),
    })


def export_day(d: dict) -> dict:
    items = (d.get("allDayStress") or {}).get("aggregatorList") or []
    stress = next((x for x in items if x.get("type") == "TOTAL"), {})
    bb = d.get("bodyBattery") or {}
    stats = {s.get("bodyBatteryStatType"): s.get("statsValue") for s in bb.get("bodyBatteryStatList") or []}
    level = lambda v: None if v is None or v < 0 else v
    return clean({
        "steps": d.get("totalSteps"),
        "step_goal": d.get("dailyStepGoal"),
        "distance_km": div(d.get("totalDistanceMeters"), 1000, 2),
        "total_kcal": d.get("totalKilocalories"),
        "active_kcal": d.get("activeKilocalories"),
        "moderate_min": d.get("moderateIntensityMinutes"),
        "vigorous_min": d.get("vigorousIntensityMinutes"),
        "floors_up": div(d.get("floorsAscendedInMeters"), 3.048, 0),
        # In the export restingHeartRate is the 7-day average, not that day's value.
        "resting_hr": d.get("currentDayRestingHeartRate"),
        "resting_hr_7d_avg": d.get("restingHeartRate"),
        "min_hr": d.get("minHeartRate"),
        "max_hr": d.get("maxHeartRate"),
        "avg_spo2": d.get("averageSpo2Value"),
        "avg_waking_respiration": (d.get("respiration") or {}).get("avgWakingRespirationValue"),
        "stress_avg": level(stress.get("averageStressLevel")),
        "stress_max": level(stress.get("maxStressLevel")),
        **{f"{k}_stress_min": div(stress.get(f"{k}Duration"), 60, 0) for k in ("rest", "low", "medium", "high")},
        "bb_high": stats.get("HIGHEST"), "bb_low": stats.get("LOWEST"),
        "bb_charged": bb.get("chargedValue"), "bb_drained": bb.get("drainedValue"),
        "bb_at_wake": stats.get("SLEEPEND"),
    })


def export_sleep(s: dict) -> dict:
    scores = s.get("sleepScores") or {}
    stages = {k: s.get(f"{k}SleepSeconds") for k in ("deep", "light", "rem")}
    asleep = sum(v or 0 for v in stages.values())
    return clean({
        "score": scores.get("overallScore"),
        "asleep_h": div(asleep or None, 3600, 2),
        **{f"{k}_min": div(v, 60, 0) for k, v in stages.items()},
        "awake_min": div(s.get("awakeSleepSeconds"), 60, 0),
        "start_gmt": s.get("sleepStartTimestampGMT", "")[:16] or None,
        "end_gmt": s.get("sleepEndTimestampGMT", "")[:16] or None,
        "avg_sleep_stress": rnd(s.get("avgSleepStress")),
        "avg_respiration": rnd(s.get("averageRespiration")),
        "avg_spo2": rnd((s.get("spo2SleepSummary") or {}).get("averageSPO2")),
    })


ROWS = {"days": export_day, "sleep": export_sleep}


def table(kind: str, start: str, end: str) -> tuple[dict, dict]:
    """Daily or sleep rows for a range, from live or the export."""
    return fetch(
        start, end,
        lambda: getattr(_live, kind)(dates(start, end)),
        lambda: {d: ROWS[kind](r) for d, r in getattr(source(), kind).items() if within(d, start, end)},
    )


def daily(kind, keys, date_=None, start=None, end=None, offset=0) -> dict:
    start, end = window(lambda: getattr(source(), kind) if export() else [], start, end, date_)
    rows, meta = table(kind, start, end)
    return paged_days(rows, keys, offset, start=start, end=end, **meta)


# ---------- activities ----------

def activity_list(start_date, end_date, activity_type) -> tuple[list[dict], dict]:
    """Rows newest first. With no dates: the last 90 days."""
    start, end = window(lambda: [activity_day(a) for a in source().activities] if export() else [],
                        start_date, end_date, default=90)
    rows, meta = fetch(
        start, end,
        lambda: _live.activities(start, end),
        lambda: [activity_row(a) for a in source().activities if within(activity_day(a), start, end)],
        limit=LIVE_RANGE_DAYS,
    )
    if activity_type:
        rows = [r for r in rows if activity_type.lower() in (r.get("type") or "").lower()]
    return rows, {"start": start, "end": end, **meta}


@tool
def get_activities(start_date: str | None = None, end_date: str | None = None,
                   activity_type: str | None = None, limit: int = 20, offset: int = 0) -> dict:
    """List activities, newest first; default the last 90 days. Dates are YYYY-MM-DD;
    activity_type is a substring such as 'tennis'. Over 366 days reads the export."""
    rows, meta = activity_list(start_date, end_date, activity_type)
    limit = min(max(limit, 1), 50)
    offset = max(offset, 0)
    result = page(rows[offset:offset + limit], **meta)
    result["total"] = len(rows)
    shown = offset + len(result["rows"])
    result.pop("next_offset", None)
    if shown < len(rows):
        result["next_offset"] = shown
    return result


def fit(base: dict, extras: dict[str, list]) -> dict:
    """Add list rows to base while the result stays small enough."""
    result = dict(base)
    for key, rows in extras.items():
        for row in rows:
            candidate = {**result, key: result.get(key, []) + [row]}
            if size(candidate) > MAX_BYTES:
                result["truncated"] = True
                break
            result = candidate
    return result


@tool
def get_activity(activity_id: int) -> dict:
    """Details of one activity: speed, elevation, HR zones, training effect, laps, exercise sets.
    For more (samples, weather, typed splits) use read_metric with get_activity_* calls."""
    old = next((a for a in export().activities if a["activityId"] == activity_id), None) if export() else None
    note = None
    if _live is not None:
        try:
            row = dict(_live.activity(activity_id))
            laps = row.pop("laps", [])
            sets = exercise_sets(old) if old else []
            return fit(row | {"source": "live"}, {"laps": laps, "exercise_sets": sets})
        except LiveUnavailable as e:
            note = str(e)
    if old is None:
        raise ValueError(f"Activity {activity_id} is not available. {note or ''}".strip())
    meta = {"source": "export", **({"note": note} if note else {})}
    return fit(export_activity(old) | meta, {"exercise_sets": exercise_sets(old)})


def period(day: str | None, group_by: str) -> str:
    if day is None:
        return "unknown"
    if group_by == "week":
        y, w, _ = date.fromisoformat(day).isocalendar()
        return f"{y}-W{w:02d}"
    return day[:7] if group_by == "month" else day[:4]


def all_history(start_date, end_date, days) -> tuple[str, str]:
    """Totals and trends cover everything unless dates narrow them."""
    start, end = check(start_date), check(end_date)
    have = sorted(d for d in days() if d) if export() else []
    end = end or today()
    return start or (have[0] if have else shift(end, -(LIVE_DAYS - 1))), end


@tool
def get_activity_stats(group_by: Literal["week", "month", "year", "type"] = "month",
                       start_date: str | None = None, end_date: str | None = None,
                       activity_type: str | None = None, offset: int = 0) -> dict:
    """Activity totals (count, hours, km, kcal) grouped by week, month, year or type.
    All history by default (from the export); 366 days or less reads live."""
    start, end = all_history(start_date, end_date, lambda: [activity_day(a) for a in source().activities])
    activities, meta = activity_list(start, end, activity_type)
    groups = defaultdict(list)
    for a in activities:
        day = (a.get("start") or "")[:10] or None
        groups[a.get("type") if group_by == "type" else period(day, group_by)].append(a)
    rows = [{
        group_by: key,
        "count": len(g),
        "hours": round(sum(a.get("duration_min") or 0 for a in g) / 60, 1),
        "km": round(sum(a.get("distance_km") or 0 for a in g), 1),
        "kcal": round(sum(a.get("kcal") or 0 for a in g)),
    } for key, g in groups.items()]
    rows.sort(key=(lambda r: r["count"]) if group_by == "type" else (lambda r: r[group_by] or ""), reverse=True)
    return page(rows, offset, **meta)


# ---------- daily wellness ----------

@tool
def get_sleep(date: str | None = None, start_date: str | None = None,
              end_date: str | None = None, offset: int = 0) -> dict:
    """Sleep score, stages, respiration and SpO2 per night. One date or a range; default last 14 days."""
    return daily("sleep", None, date, start_date, end_date, offset)


@tool
def get_daily_summary(date: str | None = None, start_date: str | None = None,
                      end_date: str | None = None, offset: int = 0) -> dict:
    """Steps, distance, calories, intensity minutes, floors, HR and SpO2 per day."""
    keys = ("steps", "step_goal", "distance_km", "total_kcal", "active_kcal", "moderate_min", "vigorous_min",
            "floors_up", "resting_hr", "min_hr", "max_hr", "avg_spo2", "avg_waking_respiration")
    return daily("days", keys, date, start_date, end_date, offset)


@tool
def get_resting_hr(start_date: str | None = None, end_date: str | None = None, offset: int = 0) -> dict:
    """Resting heart rate per day, with the 7-day average."""
    return daily("days", ("resting_hr", "resting_hr_7d_avg"), None, start_date, end_date, offset)


@tool
def get_body_battery(start_date: str | None = None, end_date: str | None = None, offset: int = 0) -> dict:
    """Body battery high, low, charged, drained and value at wake per day."""
    keys = ("bb_high", "bb_low", "bb_charged", "bb_drained", "bb_at_wake")
    return daily("days", keys, None, start_date, end_date, offset)


@tool
def get_stress(date: str | None = None, start_date: str | None = None,
               end_date: str | None = None, offset: int = 0) -> dict:
    """Average and max stress, and minutes at rest/low/medium/high, per day."""
    keys = ("stress_avg", "stress_max", "rest_stress_min", "low_stress_min", "medium_stress_min",
            "high_stress_min")
    return daily("days", keys, date, start_date, end_date, offset)


def snapshot_rows(snapshots, start, end) -> list[dict]:
    rows = []
    for s in sorted(snapshots, key=lambda s: s.get("startTimestampLocal") or "", reverse=True):
        day = to_date(s.get("startTimestampLocal") or s.get("calendarDate"))
        if not within(day, start, end):
            continue
        values = {x.get("summaryType"): x.get("avgValue") for x in s.get("summaryTypeDataList") or []}
        if "RMSSD_HRV" in values:
            rows.append(clean({
                "time": (s.get("startTimestampLocal") or day)[:16],
                "gmt": (s.get("startTimestampGMT") or "")[:16] or None,
                "rmssd": values.get("RMSSD_HRV"), "sdrr": values.get("SDRR_HRV"),
                "hr": values.get("HEART_RATE"), "stress": values.get("STRESS"),
            }))
    return rows


def tag_sleep(rows: list[dict], nights: dict[str, dict]) -> list[dict]:
    """Mark each reading by whether it fell inside a recorded sleep window."""
    for row in rows:
        day, at = row["time"][:10], row.pop("gmt", None)
        near = [nights[d] for d in (day, shift(day, 1)) if d in nights]
        if at and any((n.get("start_gmt") or "~") <= at <= (n.get("end_gmt") or "") for n in near):
            row["during"] = "sleep_window"
        else:  # without that day's night we can't tell
            row["during"] = "awake" if at and day in nights else "unknown"
    return rows


@tool
def get_hrv(start_date: str | None = None, end_date: str | None = None, offset: int = 0) -> dict:
    """Nightly HRV where the watch records it; otherwise HRV from Health Snapshot readings
    (RMSSD, SDRR in ms), live or from the export. Snapshots are started by hand: compare readings
    with the same 'during' value (sleep_window or awake), and treat neither as a nightly average."""
    snap_days = lambda: [to_date(s.get("calendarDate")) for s in source().health_snapshots] if export() else []
    start, end = window(snap_days, start_date, end_date)

    kind = "health snapshot readings, not nightly HRV"

    def from_live():
        nonlocal kind
        nights = _live.hrv(dates(start, end))
        if nights:
            kind = "nightly HRV"
            return [{"date": d, **nights[d]} for d in sorted(nights, reverse=True)]
        found = _live.metric("get_health_snapshots_range", {"start": start, "end": end})
        rows = snapshot_rows(found or [], start, end)
        return tag_sleep(rows, _live.sleep(dates(start, shift(end, 1)))) if rows else rows

    def from_export():
        nights = {d: export_sleep(r) for d, r in source().sleep.items()}
        return tag_sleep(snapshot_rows(source().health_snapshots, start, end), nights)

    rows, meta = fetch(start, end, from_live, from_export)
    meta["kind"] = kind
    return page(rows, offset, start=start, end=end, **meta)


# ---------- fitness and body ----------

@tool
def get_training_status(start_date: str | None = None, end_date: str | None = None, offset: int = 0) -> dict:
    """Live training status where the watch provides one (it says so when not), and the dates the
    VO2max estimate changed, from the export."""
    start, end = check(start_date), check(end_date)
    meta = {}
    if _live is not None:
        try:
            status = _live.training_status(end or today())
            meta["live_status"] = status or (
                f"not available: Garmin returned no training status for {end or today()}. "
                "The watch most likely does not provide it.")
            if status and size(meta) > MAX_BYTES // 2:
                meta["live_status"] = "use read_metric get_training_status for the full status"
        except LiveUnavailable as e:
            meta["live_status"] = "unknown: live Garmin could not be read"
            meta["note"] = str(e)
    by_date = {}  # max_met is in update order, so the last estimate of a day wins
    for m in source().max_met if export() else []:
        day = to_date(m.get("calendarDate"))
        if m.get("vo2MaxValue") is not None and within(day, start, end):
            by_date[day] = m["vo2MaxValue"]
    changes = []
    for day in sorted(by_date):
        if not changes or by_date[day] != changes[-1]["vo2max"]:
            changes.append({"date": day, "vo2max": by_date[day]})
    if by_date:
        meta["latest_reading"] = {"date": max(by_date), "vo2max": by_date[max(by_date)]}
    return page(changes[::-1], offset, rows_are="days the VO2max estimate changed, from the export", **meta)


def export_weights(start, end) -> list[dict]:
    found = {}
    for b in source().biometrics:
        w = b.get("weight")
        if isinstance(w, dict) and w.get("weight"):
            day = to_date(w.get("timestampGMT"))
            if within(day, start, end):
                found[w.get("timestampGMT")] = clean({
                    "date": day, "weight_kg": div(w["weight"], 1000, 1), "source": w.get("sourceType")})
    return [found[k] for k in sorted(found, key=str, reverse=True)]


@tool
def get_body_composition(start_date: str | None = None, end_date: str | None = None, offset: int = 0) -> dict:
    """Weight entries (kg) logged in Garmin Connect; default the last 90 days."""
    days = lambda: [to_date((b.get("weight") or {}).get("timestampGMT"))
                    for b in source().biometrics if isinstance(b.get("weight"), dict)] if export() else []
    start, end = window(days, start_date, end_date, default=90)
    rows, meta = fetch(start, end, lambda: _live.weights(start, end),
                       lambda: export_weights(start, end), limit=LIVE_RANGE_DAYS)
    return page(rows, offset, start=start, end=end, **meta)


TRENDS = {
    "resting_hr": ("days", "resting_hr"),
    "steps": ("days", "steps"),
    "stress": ("days", "stress_avg"),
    "body_battery_high": ("days", "bb_high"),
    "sleep_hours": ("sleep", "asleep_h"),
    "sleep_score": ("sleep", "score"),
}


@tool
def get_trend(metric: Literal["resting_hr", "steps", "stress", "body_battery_high", "sleep_hours", "sleep_score"],
              group_by: Literal["week", "month", "year"] = "month",
              start_date: str | None = None, end_date: str | None = None, offset: int = 0) -> dict:
    """Average, min and max of a daily metric per week, month or year. All history by default
    (from the export); 31 days or less reads live."""
    kind, key = TRENDS[metric]
    start, end = all_history(start_date, end_date, lambda: getattr(source(), kind))
    days, meta = table(kind, start, end)
    groups = defaultdict(list)
    for day, row in days.items():
        partial = day == today() and metric in ("steps", "stress")
        if row.get(key) is not None and not partial:
            groups[period(day, group_by)].append(row[key])
    rows = [{group_by: k, "avg": round(sum(v) / len(v), 1), "min": min(v), "max": max(v), "days": len(v)}
            for k, v in sorted(groups.items(), reverse=True)]
    return page(rows, offset, metric=metric, start=start, end=end, **meta)


def mean(rows, key):
    values = [r[key] for r in rows if r.get(key) is not None]
    return round(sum(values) / len(values), 1) if values else None


@tool
def get_weekly_overview(week_start: str | None = None) -> dict:
    """Seven days in one table: steps, resting HR, stress, body battery, sleep and activity, with
    averages and activity totals. week_start is YYYY-MM-DD; default the last 7 days."""
    if week_start:
        start = check(week_start)
        end = shift(start, 6)
    else:
        start, end = window(lambda: source().days if export() else [], None, None, default=7)
    days, days_meta = table("days", start, end)
    nights, sleep_meta = table("sleep", start, end)
    activities, act_meta = activity_list(start, end, None)
    rows = []
    for day in reversed(dates(start, end)):
        d, s = days.get(day, {}), nights.get(day, {})
        minutes = sum(a.get("duration_min") or 0 for a in activities if (a.get("start") or "")[:10] == day)
        rows.append(clean({
            "date": day, "steps": d.get("steps"), "resting_hr": d.get("resting_hr"),
            "stress_avg": d.get("stress_avg"), "bb_high": d.get("bb_high"), "bb_low": d.get("bb_low"),
            "sleep_h": s.get("asleep_h"), "sleep_score": s.get("score"),
            "activity_min": round(minutes) or None,
        }))
    whole = [r for r in rows if r["date"] != today()]  # today's totals are still building
    types = defaultdict(int)
    for a in activities:
        types[a.get("type")] += 1
    sources = {"daily": days_meta, "sleep": sleep_meta, "activities": act_meta}
    notes = sorted({m["note"] for m in sources.values() if m.get("note")})
    imported = []
    for src in imports.available("strength"):
        try:
            imported += src.records
        except (OSError, ValueError) as e:  # a bad file must not take the other data down
            notes.append(f"{src.label} data left out: {e}")
    change = strength.merge_week(rows, activities, imported)
    for name, sessions in change["sessions"].items():
        types[f"{name}_strength"] += sessions
    types["strength_training"] -= change["matched"]  # counted once, as <source>_strength
    if types["strength_training"] <= 0:
        del types["strength_training"]
    return clean({
        "start": start, "end": end,
        "source": {k: m["source"] for k, m in sources.items()},
        "note": "; ".join(notes) or None,
        "averages": clean({
            **{k: mean(whole, k) for k in ("steps", "resting_hr", "stress_avg", "bb_high", "bb_low")},
            **{k: mean(rows, k) for k in ("sleep_h", "sleep_score")},
        }),
        "averages_exclude_today": "daily values only" if len(whole) < len(rows) else None,
        "activities": {
            "count": len(activities) + change["added"],
            "hours": round((sum(a.get("duration_min") or 0 for a in activities)
                            + change["added_minutes"]) / 60, 1),
            "km": round(sum(a.get("distance_km") or 0 for a in activities), 1),
            "kcal": round(sum(a.get("kcal") or 0 for a in activities)),
            "by_type": dict(types),
        },
        "rows": rows,
    })


# ---------- strength training (export files from gym apps, e.g. Hevy) ----------

@tool
def get_strength_workouts(start_date: str | None = None, end_date: str | None = None,
                          source: str | None = None, offset: int = 0) -> dict:
    """Gym workouts from imported app exports (e.g. Hevy), newest first: duration, working sets,
    volume and exercises. Default the last 90 days. source limits it to one app."""
    workouts, meta = strength_workouts(source)
    end = check(end_date) or today()
    start = check(start_date) or shift(end, -89)
    rows = [strength.workout_row(w) for w in workouts if within(w["date"], start, end)]
    return page(rows, offset, start=start, end=end, **meta)


@tool
def get_exercise_progress(exercise: str, start_date: str | None = None, end_date: str | None = None,
                          source: str | None = None, offset: int = 0) -> dict:
    """One exercise per session, newest first: top set, best estimated 1RM (Epley) and volume. For
    assisted exercises (e.g. Hevy's '(Assisted)') weight is the help given, so less is progress.
    exercise may be a unique part of the name."""
    workouts, meta = strength_workouts(source)
    name = strength.find_exercise(workouts, exercise)
    start, end = check(start_date), check(end_date)
    rows = [r for w in workouts if within(w["date"], start, end) and (r := strength.progress_row(w, name))]
    assisted = any(st["assisted"] for w in workouts for st in w["sets"] if st["exercise"] == name)
    return page(rows, offset, exercise=name, assisted=assisted, **meta)


@tool
def get_weekly_strength_summary(weeks: int = 12, source: str | None = None, offset: int = 0) -> dict:
    """Sessions, working sets, volume and sets per muscle group for each ISO week, newest first."""
    weeks = min(max(weeks, 1), 104)
    workouts, meta = strength_workouts(source)
    rows = strength.weekly(workouts, weeks, date.today())
    return page(rows, offset, **meta)


@tool
def get_import_overview(source: str) -> dict:
    """One imported app export (e.g. "hevy"): which file and definition are used, what it covers,
    parse warnings, and exercises or set types left unmapped. get_data_overview lists the sources."""
    broken = imports.problems()
    if source in broken:
        raise ValueError(f"The definition of {source!r} can't be used: {broken[source]}")
    if source not in imports.names():
        raise ValueError(f"Unknown source {source!r}. Known: {', '.join(imports.names())}.")
    src = imports.get(source)
    if src is None:
        raise RuntimeError(imports.where(source))
    info = src.info()
    warnings = info.pop("warnings", [])
    result = {"path": str(src.path), "kind": src.kind, **info, "warnings": warnings[:15], "source": src.name}
    if len(warnings) > 15:
        result["more_warnings"] = len(warnings) - 15
    return result


# ---------- every other metric ----------

@tool
def list_metrics(search: str | None = None, offset: int = 0) -> dict:
    """Every read call Garmin Connect offers (heart rate, steps, readiness, records, gear, workouts,
    nutrition, golf, badges and more), with its arguments. Search by word, then use read_metric."""
    return page(catalog.describe(search), offset)


def narrow(value, offset: int, path: str) -> dict:
    """Fit any response into one result, saying how to read the rest."""
    if isinstance(value, list):
        rows = []
        for i, item in enumerate(value):
            rows.append(item if size(item) <= MAX_BYTES // 2
                        else summary(item, f"{path}.{i}" if path else str(i)))
        return page(rows, offset)
    if isinstance(value, dict) and size(value) > MAX_BYTES:
        return {"data": summary(value, path)}
    return {"data": value}


def summary(value, path: str):
    """A big object with its large parts replaced by where to find them."""
    if isinstance(value, list):
        return f"list of {len(value)} items: read with path={path!r}"
    if not isinstance(value, dict):
        return str(value)[:200]
    out = {}
    for key, item in value.items():
        here = f"{path}.{key}" if path else str(key)
        if size(item) > 200:
            item = (f"list of {len(item)} items: read with path={here!r}" if isinstance(item, list)
                    else f"large value: read with path={here!r}")
        if size({**out, key: item}) > MAX_BYTES - 500:
            out["more_fields"] = f"{len(value) - len(out)} fields not shown"
            break
        out[key] = item
    return out


@tool
def read_metric(metric: str, args: dict | None = None, path: str | None = None, offset: int = 0) -> dict:
    """Read one live metric from list_metrics, e.g. metric='get_heart_rates', args={'cdate': '2026-01-31'}.
    Large responses are summarised: pass path (such as 'heartRateValues') and offset to read inside."""
    if _live is None:
        raise RuntimeError("Live Garmin is turned off, and the export does not have this call.")
    try:
        value = _live.metric(metric, args or {})
    except LiveUnavailable as e:
        raise RuntimeError(str(e)) from None
    for part in (path or "").split(".") if path else []:
        try:
            value = value[int(part)] if isinstance(value, list) else value[part]
        except (KeyError, IndexError, ValueError, TypeError):
            raise ValueError(f"Nothing at path {path!r}.") from None
    return {"metric": metric, **narrow(value, offset, path or "")}


# ---------- export-only ----------

RECORD_UNITS = {"Farthest": "m", "Longest Ride": "m", "Elevation": "m", "Steps": "steps", "Streak": "days",
                "Fastest": "seconds", "Best": "seconds", "Longest": "raw"}


@tool
def get_personal_records(offset: int = 0) -> dict:
    """Current personal records as of the export. Live: read_metric get_personal_record."""
    rows = []
    for r in source().personal_records:
        if r.get("current"):
            kind = r.get("personalRecordType") or ""
            unit = next((u for k, u in RECORD_UNITS.items() if k in kind), "raw")
            rows.append(clean({"record": kind, "value": r.get("value"), "unit": unit,
                               "date": to_date(r.get("prStartTimeGMT")),
                               "activity_id": r.get("activityId") or None}))
    return page(rows, offset, source="export")


@tool
def get_gear(offset: int = 0) -> dict:
    """Gear and how many activities used each item, as of the export. Live: read_metric get_gear_list."""
    rows = [clean({"name": g.get("displayName") or g.get("customMakeModel"), "type": g.get("gearTypeName"),
                   "status": g.get("gearStatusName"), "since": to_date(g.get("dateBegin")),
                   "activities": g["activityCount"]}) for g in source().gear]
    return page(rows, offset, source="export")


@tool
def get_health_log(kind: Literal["blood_pressure", "hydration", "lifestyle", "abnormal_hr", "hr_zones", "fitness_age"],
                   start_date: str | None = None, end_date: str | None = None, offset: int = 0) -> dict:
    """Export history of blood pressure, hydration, lifestyle habits, abnormal HR alerts, HR zones and
    fitness age. For days after the export use read_metric."""
    src, start, end = source(), check(start_date), check(end_date)
    rows = []
    if kind == "blood_pressure":
        for r in src.blood_pressure:
            bp = r.get("bloodPressure") or {}
            rows.append({"date": to_date((r.get("metaData") or {}).get("calendarDate")),
                         **{k: bp.get(k) for k in ("systolic", "diastolic", "pulse", "notes")}})
    elif kind == "hydration":
        days = defaultdict(lambda: [0.0, 0.0])
        for r in src.hydration:
            day = to_date(r.get("calendarDate"))
            days[day][0] += r.get("valueInML") or 0
            days[day][1] += r.get("estimatedSweatLossInML") or 0
        rows = [{"date": d, "intake_ml": round(i), "sweat_loss_ml": round(s)} for d, (i, s) in days.items()]
    elif kind == "lifestyle":
        rows = [{"date": to_date(r.get("calendarDate")), "behaviour": r.get("behaviourName"),
                 "status": r.get("status")} for r in src.lifestyle]
    elif kind == "abnormal_hr":
        rows = [{"date": to_date(r.get("calendarDate")), "hr": r.get("abnormalHrValue"),
                 "threshold": r.get("abnormalHrThresholdValue")} for r in src.abnormal_hr]
    elif kind == "hr_zones":
        keys = ("sport", "trainingMethod", "maxHeartRateUsed", "restingHeartRateUsed",
                "zone1Floor", "zone2Floor", "zone3Floor", "zone4Floor", "zone5Floor")
        return page([clean({k: r.get(k) for k in keys}) for r in src.hr_zones], offset, source="export")
    else:
        rows = [{"date": to_date(r.get("asOfDateGmt")), "fitness_age": rnd(r.get("currentBioAge")),
                 "chronological_age": r.get("chronologicalAge"), "bmi": rnd(r.get("bmi")),
                 "resting_hr": r.get("rhr")} for r in src.fitness_age]
    if start or end:
        rows = [r for r in rows if within(r.get("date"), start, end)]
    rows.sort(key=lambda r: r.get("date") or "", reverse=True)
    return page([clean(r) for r in rows], offset, source="export")


# ---------- overview ----------

@tool
def get_data_overview() -> dict:
    """Whether live Garmin is ready, what the export covers, and which other apps' exports (e.g.
    hevy) are loaded. Call this first."""
    result = {"today": today(), "live": _live.status() if _live else "off"}
    for src in imports.available():
        try:
            info = src.info()
            result[src.name] = {k: info[k] for k in (src.unit, "from", "to")}
        except (OSError, ValueError) as e:
            result[src.name] = {"error": str(e)}
    if imports.problems():  # kept apart: a broken name must not overwrite another key
        result["import_problems"] = imports.problems()
    src = export()
    if src is None:
        return result | {"export": "none configured"}

    def span(days):
        days = sorted(d for d in days if d)
        return {"count": len(days), "from": days[0], "to": days[-1]} if days else {"count": 0}

    types = defaultdict(int)
    for a in src.activities:
        types[a.get("activityType")] += 1
    return result | {"export": {
        "activities": span(activity_day(a) for a in src.activities),
        "activity_types": dict(sorted(types.items(), key=lambda kv: -kv[1])[:20]),
        "daily_summaries": span(src.days),
        "sleep_nights": span(src.sleep),
        "health_snapshots": span(to_date(s.get("calendarDate")) for s in src.health_snapshots),
    }}


def main() -> None:
    global _live
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", help="Garmin export zip or folder, used as fallback (or set GARMIN_EXPORT)")
    parser.add_argument("--no-live", action="store_true", help="read only the export")
    parser.add_argument("--http", action="store_true",
                        help="web mode: serve over HTTP with a secret key instead of stdio")
    parser.add_argument("--port", type=int, default=8765, help="web mode port (default 8765)")
    parser.add_argument("--public-host", help="web mode: your tunnel's hostname, e.g. mac.example.ts.net")
    args = parser.parse_args()
    if args.public_host and ("/" in args.public_host or "*" in args.public_host):
        parser.error("--public-host is a bare hostname, without https:// or a path")
    if args.export:
        os.environ["GARMIN_EXPORT"] = args.export
    export()  # fail at startup if the export path is wrong
    if not args.no_live:
        _live = LiveSource()
    elif _source is None:
        parser.error("--no-live needs --export (or GARMIN_EXPORT)")
    if args.http:
        web.serve(mcp, args.port, args.public_host)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
