"""Optional US job search for the employer matcher. No clinician records are sent."""

import hashlib
import os
import re
import time
from urllib.parse import urlsplit

import requests

from .prefs import parse_city
from .tools_jobs import _PROFESSION_TITLE_PATTERNS

_cache = {}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _pay(salary):
    if not isinstance(salary, dict) or salary.get("currency") != "USD":
        return ""
    period = _text(salary.get("period")).lower()
    lo, hi = salary.get("min"), salary.get("max")
    if period not in {"year", "month", "week", "day", "hour"} or not (lo or hi):
        return _text(salary.get("text"))
    if lo and hi and lo != hi:
        return f"${lo:,}–${hi:,} per {period}"
    prefix = "Up to " if not lo else "From " if not hi else ""
    return f"{prefix}${lo or hi:,} per {period}"


def _listing(row, city, state):
    if not isinstance(row, dict):
        return None
    url = _text(row.get("url"))
    try:
        link = urlsplit(url)
        if link.scheme not in ("https", "http") or not link.hostname or link.username is not None:
            return None
    except ValueError:
        return None
    locations = row.get("locations")
    if not isinstance(locations, list):
        return None
    for loc in locations:
        if not isinstance(loc, dict) or loc.get("country") != "US" or loc.get("state") != state:
            continue
        place = _text(loc.get("city"))
        if not place or (city and city.casefold() != place.casefold()):
            continue
        types = row.get("employment_types")
        schedule = ", ".join(t.replace("_", " ").title() for t in (types if isinstance(types, list) else [])
                             if isinstance(t, str))
        salary = row.get("salary")
        pay = _pay(salary)
        return {
            "title": _text(row.get("title")), "company_name": _text(row.get("organization")),
            "location": f"{place}, {state}", "share_link": url,
            "description": _text(row.get("description_text"))[:3000],
            "detected_extensions": {"salary": pay or None, "schedule_type": schedule or None,
                                    "work_from_home": row.get("remote") is True},
        }
    return None


def listings(city, state, profession, notes, *, preview):
    """One page per area. Return None for failure and [] for a successful empty search."""
    if profession not in _PROFESSION_TITLE_PATTERNS or not re.fullmatch(r"[A-Z]{2}", state):
        return None
    if city and not parse_city(f"{city}, {state}"):
        return None
    key = "" if preview else os.environ.get("THEJOBSAPI_KEY", "").strip()
    if not preview and not key:
        notes.append("THEJOBSAPI_KEY is not set")
        return None
    now = time.time()
    cache_key = (hashlib.sha256(key.encode()).digest(), city.casefold(), state, profession)
    cached = _cache.get(cache_key)
    if cached and now < cached[0]:
        return cached[1]
    path = "demo/jobs" if preview else "jobs"
    params = {"title": profession, "state": state, "limit": 50}
    if city:
        params["city"] = city
    if not preview:
        params["country"] = "US"
    try:
        response = requests.get(f"https://api.thejobsapi.com/v1/{path}", params=params,
                                headers={"Authorization": f"Bearer {key}"} if key else {},
                                allow_redirects=False, timeout=15)
        if response.status_code != 200:
            notes.append(f"The Jobs API returned HTTP {response.status_code}")
            return None
        data = response.json()
    except (requests.RequestException, ValueError):
        notes.append("The Jobs API search failed")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        notes.append("Invalid response from The Jobs API")
        return None
    jobs = [job for row in data["jobs"] if (job := _listing(row, city, state))]
    notes.append(f"The Jobs API: {len(jobs)} listings in {city or state}")
    # The shared US preview changes at midnight UTC.
    _cache[cache_key] = ((now // 86400 + 1) * 86400 if preview else now + 86400, jobs)
    return jobs
