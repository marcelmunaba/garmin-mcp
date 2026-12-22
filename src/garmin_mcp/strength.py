"""Strength workouts from any export source: tool rows, and merging with Garmin activities.

Works on the "strength" record shape described in imports/base.py, whatever app it came from.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta

MATCH_MINUTES = 30


def working_sets(workout: dict) -> list[dict]:
    """Normal strength sets: no cardio, warm-ups or other set types."""
    return [s for s in workout["sets"] if s["type"] == "normal" and not s["cardio"]]


def volume(sets: list[dict]) -> float:
    return round(sum(s["weight_kg"] * s["reps"] for s in sets
                     if not s["assisted"] and s["weight_kg"] is not None and s["reps"] is not None), 1)


def workout_row(w: dict) -> dict:
    counts: dict[str, int] = defaultdict(int)
    for s in w["sets"]:
        label = f"{s['exercise']} (cardio)" if s["cardio"] else s["exercise"]
        counts[label] += s["type"] == "normal"
    sets = working_sets(w)
    return {
        "date": w["date"], "source": w.get("source"), "title": w["title"], "duration_min": w["duration_min"],
        "sets": len(sets), "volume_kg": volume(sets),
        "exercises": [f"{name} x{n}" for name, n in counts.items()],
    }


def find_exercise(workouts: list[dict], wanted: str) -> str:
    names = sorted({s["exercise"] for w in workouts for s in w["sets"]})
    needle = wanted.strip().lower()
    for name in names:
        if name.lower() == needle:
            return name
    matches = [n for n in names if needle and needle in n.lower()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValueError(f"Several exercises match {wanted!r}: {', '.join(matches)}.")
    raise ValueError(f"No exercise matches {wanted!r}. Known: {', '.join(names)}.")


def progress_row(w: dict, name: str) -> dict | None:
    sets = [s for s in w["sets"] if s["exercise"] == name and s["type"] == "normal"]
    if not sets:
        return None
    row = {"date": w["date"], "source": w.get("source"), "title": w["title"], "sets": len(sets)}
    if sets[0]["cardio"]:
        return row | {"cardio": [{k: s[k] for k in ("duration_seconds", "distance_km")} for s in sets]}
    if sets[0]["assisted"]:  # weight_kg is help, so less of it is progress
        known = [s["weight_kg"] for s in sets if s["weight_kg"] is not None]
        return row | {"min_assistance_kg": min(known) if known else None,
                      "assistance": [{"assistance_kg": s["weight_kg"], "reps": s["reps"]} for s in sets]}
    top = max(sets, key=lambda s: (s["weight_kg"] or 0, s["reps"] or 0))
    estimates = [s["weight_kg"] * (1 + s["reps"] / 30) for s in sets
                 if s["weight_kg"] and s["reps"]]
    return row | {
        "top_set": {"weight_kg": top["weight_kg"], "reps": top["reps"]},
        "best_e1rm_kg": round(max(estimates), 1) if estimates else None,
        "volume_kg": volume(sets),
    }


def weekly(workouts: list[dict], weeks: int, last_day: date) -> list[dict]:
    """ISO weeks ending with last_day's, newest first, quiet weeks included."""
    monday = last_day - timedelta(days=last_day.weekday())
    rows = []
    for n in range(weeks):
        first = monday - timedelta(weeks=n)
        inside = [w for w in workouts if first.isoformat() <= w["date"] <= (first + timedelta(6)).isoformat()]
        sets = [s for w in inside for s in working_sets(w)]
        muscles: dict[str, int] = defaultdict(int)
        for s in sets:
            muscles[s["muscle"]] += 1
        year, week, _ = first.isocalendar()
        rows.append({"week": f"{year}-W{week:02d}", "sessions": len(inside), "sets": len(sets),
                     "volume_kg": volume(sets), "sets_by_muscle": dict(sorted(muscles.items()))})
    return rows


def merge_week(rows: list[dict], activities: list[dict], workouts: list[dict]) -> dict:
    """Add imported strength sessions to the overview's day rows.

    Returns how the activity totals change, with sessions counted per source. A Garmin
    strength activity starting within 30 minutes of an imported session is the same session:
    Garmin keeps its time, HR and calories, the import supplies sets and volume. Sessions from
    two apps are not matched with each other.
    """
    by_day = {r["date"]: r for r in rows}
    garmin = [a for a in activities if a.get("type") == "strength_training" and a.get("start")]
    change = {"added": 0, "matched": 0, "added_minutes": 0.0, "sessions": defaultdict(int)}
    for w in sorted(workouts, key=lambda w: w["start"]):
        row = by_day.get(w["date"])
        if row is None:
            continue
        gap = lambda a: abs((datetime.fromisoformat(a["start"]) - w["start"]).total_seconds())
        near = [a for a in garmin if gap(a) <= MATCH_MINUTES * 60]
        if near:
            garmin.remove(min(near, key=gap))  # each activity matches once
            change["matched"] += 1
        else:
            change["added"] += 1
            if w["duration_min"] is not None:
                change["added_minutes"] += w["duration_min"]
                row["activity_min"] = round((row.get("activity_min") or 0) + w["duration_min"])
        change["sessions"][w.get("source", "import")] += 1
        sets = working_sets(w)
        row["strength_sessions"] = row.get("strength_sessions", 0) + 1
        row["strength_sets"] = row.get("strength_sets", 0) + len(sets)
        row["strength_volume_kg"] = round(row.get("strength_volume_kg", 0) + volume(sets), 1)
    return change
