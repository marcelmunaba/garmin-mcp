"""Every read call in the garminconnect library, minus private ones, with location and identity stripped."""

from __future__ import annotations

import inspect
import re
from datetime import date

from garminconnect import Garmin

MAX_SPAN_DAYS = 366
MAX_LIMIT = 100

# Not health or training metrics: account identity and settings, consent, device
# configuration, photos, and location tracks.
BLOCKED = {
    "get_full_name", "get_user_profile", "get_user_profile_base", "get_userprofile_settings",
    "get_personal_information", "get_privacy_settings", "get_consent_feature", "get_consent_text",
    "get_upload_consent", "get_report_status", "get_device_settings", "get_device_messages",
    "get_device_alarms", "get_activity_images", "get_activity_polyline",
    "get_activity_polyline_full_resolution", "get_activity_map_details", "get_course", "get_courses",
    "get_course_favorites",
}

PRIVATE_KEY = re.compile(
    r"latitude|longitude|polyline|geopoint|^(lat|lon|lng)$|^owner|userprofile(pk|id|number)|^userid$|"
    r"^profileid$|displayname$|^fullname$|^username$|email|imageurl|^userroles$|^userinfo|birthdate|"
    r"^locationname$|^userdailysummaryid$|^requesturl$|^serialnumber$|^unitid$|macaddress",
    re.IGNORECASE,
)
# A label is only private when it names a person.
KEEP_KEY = re.compile(r"^(typedisplayname|categorydisplayname|productdisplayname)$", re.IGNORECASE)


def methods() -> dict:
    return {
        name: fn
        for name, fn in inspect.getmembers(Garmin, inspect.isfunction)
        if name.startswith(("get_", "count_")) and name not in BLOCKED
    }


def params(fn) -> list[inspect.Parameter]:
    return [p for p in inspect.signature(fn).parameters.values() if p.name != "self"]


def describe(search: str | None = None) -> list[dict]:
    rows = []
    for name, fn in sorted(methods().items()):
        about = (inspect.getdoc(fn) or "").split("\n")[0][:90]
        if search and search.lower() not in f"{name} {about}".lower():
            continue
        args = [p.name if p.default is p.empty else p.name + "?"
                for p in params(fn) if p.name != "userProfileNumber"]
        rows.append({"metric": name, "args": ", ".join(args), "about": about})
    return rows


def check_args(name: str, args: dict) -> dict:
    """Validated keyword arguments for one catalog call."""
    fn = methods().get(name)
    if fn is None:
        raise ValueError(f"Unknown metric {name!r}. Use list_metrics to see what can be read.")
    allowed = {p.name: p for p in params(fn) if p.name != "userProfileNumber"}
    unknown = set(args) - set(allowed)
    missing = [n for n, p in allowed.items() if p.default is p.empty and n not in args]
    if unknown or missing:
        raise ValueError(f"{name} takes: {', '.join(allowed) or 'no arguments'}."
                         + (f" Missing: {', '.join(missing)}." if missing else ""))
    out = dict(args)
    days = []
    for key, value in out.items():
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value):
            days.append(date.fromisoformat(value))
        if key in ("limit", "page_size", "weeks", "months", "days") and value is not None:
            out[key] = min(int(value), MAX_LIMIT)
    if len(days) > 1 and (max(days) - min(days)).days > MAX_SPAN_DAYS:
        raise ValueError(f"Ask for at most {MAX_SPAN_DAYS} days at a time.")
    return out


def scrub(value):
    """Drop location, identity and empty fields at any depth."""
    if isinstance(value, dict):
        if "metricDescriptors" in value:
            value = drop_columns(value)
        out = {}
        for key, item in value.items():
            if PRIVATE_KEY.search(str(key)) and not KEEP_KEY.match(str(key)):
                continue
            item = scrub(item)
            if item is not None and item != {} and item != []:
                out[key] = item
        return out
    if isinstance(value, list):
        return [scrub(item) for item in value]
    return value


def drop_columns(details: dict) -> dict:
    """Activity samples are rows of bare numbers, so GPS has to be removed by column."""
    hidden = {d.get("metricsIndex") for d in details.get("metricDescriptors") or []
              if PRIVATE_KEY.search(str(d.get("key")))}
    if not hidden:
        return details
    keep = [d for d in details["metricDescriptors"] if d.get("metricsIndex") not in hidden]
    order = [d["metricsIndex"] for d in keep]
    rows = [{**row, "metrics": [row["metrics"][i] for i in order]}
            for row in details.get("activityDetailMetrics") or []]
    return {**details, "activityDetailMetrics": rows,
            "metricDescriptors": [{**d, "metricsIndex": n} for n, d in enumerate(keep)]}
