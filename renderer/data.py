"""Fetch the weather and calendar data shown on the dashboard."""

import json
import math
import os
import re
import time as time_module
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
METOFFICE_URL = "https://data.hub.api.metoffice.gov.uk/sitespecific/v0/point/"
USER_AGENT = "kindle-fridge-dashboard/1.0"


def _get(url, attempts=4, headers=None):
    """Download url, retrying network hiccups (GitHub's runners sometimes
    time out on the first try)."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except (OSError, urllib.error.URLError):
            if attempt == attempts:
                raise
            time_module.sleep(5 * attempt)


# ---------------------------------------------------------------- weather


@dataclass
class Hour:
    time: datetime
    temp: float
    code: int
    rain: int
    is_day: bool


@dataclass
class Day:
    date: date
    code: int
    t_max: float
    t_min: float
    rain: int
    sunrise: datetime
    sunset: datetime


@dataclass
class Weather:
    temp: float
    feels: float
    humidity: int
    wind: float
    code: int
    is_day: bool
    hours: list
    days: list
    source: str = "Open-Meteo"


RAIN_CODE, DRIZZLE_CODE = 61, 51  # WMO "slight rain", "light drizzle"


def _with_rain(code, chance, mm, min_mm, cfg):
    """Show rain in the icon when rain is likely, even if the forecast code is
    only cloudy (Open-Meteo's code describes the sky, so a cloudy hour with a
    60% chance of rain would otherwise show plain clouds).

    - rain icon: chance >= "rain_icon_percent" (default 60) or at least
      min_mm of rain forecast
    - light-rain (drizzle) icon: chance >= "drizzle_icon_percent" (default 30)
    """
    if code >= 51:  # already drizzle, rain, snow, showers or thunder
        return code
    chance, mm = chance or 0, mm or 0
    if chance >= cfg.get("rain_icon_percent", 60) or mm >= min_mm:
        return RAIN_CODE
    if chance >= cfg.get("drizzle_icon_percent", 30):
        return DRIZZLE_CODE
    return code


def fetch_weather(cfg, now):
    """Met Office (Weather DataHub) when METOFFICE_API_KEY is set, with
    Open-Meteo as the fallback if the Met Office fails or there is no key."""
    key = os.environ.get("METOFFICE_API_KEY", "").strip()
    if key and cfg.get("weather_source", "metoffice") == "metoffice":
        try:
            return fetch_metoffice(cfg, now, key)
        except Exception as error:  # fall back rather than lose the whole image
            status = getattr(error, "code", "")
            print(f"Met Office failed ({type(error).__name__} {status}), using Open-Meteo")
    return fetch_open_meteo(cfg, now)


def fetch_open_meteo(cfg, now):
    params = {
        "latitude": cfg["latitude"],
        "longitude": cfg["longitude"],
        "timezone": cfg["timezone"],
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
        "weather_code,wind_speed_10m,is_day,precipitation",
        "hourly": "temperature_2m,weather_code,precipitation_probability,precipitation,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
        "precipitation_probability_max,precipitation_sum,sunrise,sunset",
        "forecast_days": 4,
        "wind_speed_unit": "kmh",
    }
    raw = json.loads(_get(OPEN_METEO_URL + "?" + urllib.parse.urlencode(params)))
    tz = ZoneInfo(cfg["timezone"])

    def local(text):
        return datetime.fromisoformat(text).replace(tzinfo=tz)

    current = raw["current"]
    hourly = raw["hourly"]
    daily = raw["daily"]

    # Every third hour after now, for the strip under the current weather.
    hours = []
    for i, stamp in enumerate(hourly["time"]):
        t = local(stamp)
        if t <= now or (t - now).total_seconds() % (3 * 3600) >= 3600:
            continue
        hours.append(
            Hour(
                time=t,
                temp=hourly["temperature_2m"][i],
                code=_with_rain(hourly["weather_code"][i],
                                hourly["precipitation_probability"][i],
                                hourly["precipitation"][i], 0.2, cfg),
                rain=hourly["precipitation_probability"][i] or 0,
                is_day=bool(hourly["is_day"][i]),
            )
        )
        if len(hours) == 5:
            break

    days = [
        Day(
            date=date.fromisoformat(daily["time"][i]),
            # A whole day needs more than a passing drop (1 mm) to count as rainy.
            code=_with_rain(daily["weather_code"][i],
                            daily["precipitation_probability_max"][i],
                            daily["precipitation_sum"][i], 1.0, cfg),
            t_max=daily["temperature_2m_max"][i],
            t_min=daily["temperature_2m_min"][i],
            rain=daily["precipitation_probability_max"][i] or 0,
            sunrise=local(daily["sunrise"][i]),
            sunset=local(daily["sunset"][i]),
        )
        for i in range(len(daily["time"]))
    ]

    return Weather(
        temp=current["temperature_2m"],
        feels=current["apparent_temperature"],
        humidity=current["relative_humidity_2m"],
        wind=current["wind_speed_10m"],
        # Raining right now (any measurable rain) beats the sky description.
        code=_with_rain(current["weather_code"], 0, current["precipitation"], 0.1, cfg),
        is_day=bool(current["is_day"]),
        hours=hours,
        days=days,
    )


# ------------------------------------------------------------ Met Office

# Met Office "significant weather" codes -> the WMO codes the icons use.
# 68 (sleet) and 89 (hail) are WMO codes Open-Meteo never sends; icons.py
# knows them. Day/night pairs map to the same code.
METOFFICE_TO_WMO = {
    -1: 51,  # trace rain
    0: 0, 1: 0,  # clear night / sunny day
    2: 2, 3: 2,  # partly cloudy
    5: 45, 6: 45,  # mist, fog
    7: 3, 8: 3,  # cloudy, overcast
    9: 80, 10: 80,  # light rain shower
    11: 51,  # drizzle
    12: 61,  # light rain
    13: 82, 14: 82,  # heavy rain shower
    15: 65,  # heavy rain
    16: 68, 17: 68, 18: 68,  # sleet
    19: 89, 20: 89, 21: 89,  # hail
    22: 85, 23: 85,  # light snow shower
    24: 71,  # light snow
    25: 86, 26: 86,  # heavy snow shower
    27: 75,  # heavy snow
    28: 95, 29: 95, 30: 95,  # thunder
}


def _wmo(code):
    return METOFFICE_TO_WMO.get(code, 3) if code is not None else 3


def sun_times(day, lat, lon, tz):
    """Sunrise and sunset (NOAA's formula, good to a minute or two). The Met
    Office site-specific API doesn't give them."""
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1 + 0.5)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    phi = math.radians(lat)
    cos_ha = (math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl))
              - math.tan(phi) * math.tan(decl))
    ha = math.degrees(math.acos(max(-1.0, min(1.0, cos_ha))))
    midnight = datetime.combine(day, time.min, ZoneInfo("UTC"))

    def at(minutes):
        return (midnight + timedelta(minutes=minutes)).astimezone(tz)

    return at(720 - 4 * (lon + ha) - eqtime), at(720 - 4 * (lon - ha) - eqtime)


def fetch_metoffice(cfg, now, key):
    tz = ZoneInfo(cfg["timezone"])
    lat, lon = cfg["latitude"], cfg["longitude"]
    query = urllib.parse.urlencode({"latitude": lat, "longitude": lon,
                                    "excludeParameterMetadata": "true"})

    def series(kind):
        raw = json.loads(_get(f"{METOFFICE_URL}{kind}?{query}", attempts=2,
                              headers={"apikey": key, "accept": "application/json"}))
        return raw["features"][0]["properties"]["timeSeries"]

    def when(text):  # "2026-12-01T09:00Z"
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(tz)

    hourly, daily = series("hourly"), series("daily")
    if not any("dayMaxScreenTemperature" in d for d in daily):
        # Field names only, to spot an API change in the Actions log.
        print("Met Office daily fields:", sorted(daily[-1].keys()))
    suns = {}

    def is_day(t):
        if t.date() not in suns:
            suns[t.date()] = sun_times(t.date(), lat, lon, tz)
        rise, sett = suns[t.date()]
        return rise <= t < sett

    # "Now" is the latest hour that has started.
    past = [h for h in hourly if when(h["time"]) <= now]
    cur = past[-1] if past else hourly[0]

    hours = []
    for h in hourly:
        t = when(h["time"])
        if t <= now or (t - now).total_seconds() % (3 * 3600) >= 3600:
            continue
        chance = round(h.get("probOfPrecipitation") or 0)
        hours.append(Hour(time=t, temp=h["screenTemperature"],
                          code=_with_rain(_wmo(h.get("significantWeatherCode")), chance,
                                          h.get("totalPrecipAmount"), 0.2, cfg),
                          rain=chance, is_day=is_day(t)))
        if len(hours) == 5:
            break

    days = []
    for d in daily:
        day = date.fromisoformat(d["time"][:10])
        if day < now.date():
            continue
        code = d.get("daySignificantWeatherCode")
        if code is None:  # today's daytime can drop out of the feed late on
            code = d.get("nightSignificantWeatherCode")
        chance = round(max(d.get("dayProbabilityOfPrecipitation") or 0,
                           d.get("nightProbabilityOfPrecipitation") or 0))
        t_max = d.get("dayMaxScreenTemperature")
        t_min = d.get("nightMinScreenTemperature")
        if t_max is None or t_min is None:
            # Late in the day the day/night values for today can be missing;
            # use the hourly temperatures for that date instead.
            temps = [h["screenTemperature"] for h in hourly if when(h["time"]).date() == day]
            t_max = t_max if t_max is not None else max(temps)
            t_min = t_min if t_min is not None else min(temps)
        rise, sett = sun_times(day, lat, lon, tz)
        days.append(Day(date=day, code=_with_rain(_wmo(code), chance, 0, 1.0, cfg),
                        t_max=t_max, t_min=t_min, rain=chance, sunrise=rise, sunset=sett))
    if not days:
        raise ValueError("no daily forecast")

    current_rain = cur.get("precipitationRate") or 0
    return Weather(
        temp=cur["screenTemperature"],
        feels=cur["feelsLikeTemperature"],
        humidity=round(cur["screenRelativeHumidity"]),
        wind=cur["windSpeed10m"] * 3.6,  # m/s -> km/h
        code=_with_rain(_wmo(cur.get("significantWeatherCode")), 0, current_rain, 0.1, cfg),
        is_day=is_day(now),
        hours=hours,
        days=days,
        source="Met Office",
    )


# --------------------------------------------------------------- calendar


@dataclass
class Event:
    day: date
    title: str
    start: datetime = None  # None for all-day events


def fetch_events(urls, tz, now, days):
    """Return events from today up to `days` days ahead, sorted for display.

    Each URL is a Google Calendar "secret address in iCal format".
    Returns (events, number_of_calendars_that_failed).
    """
    today = now.date()
    last_day = today + timedelta(days=days - 1)
    window_start = datetime.combine(today, time.min, tz)
    window_end = window_start + timedelta(days=days)

    events, failed, seen = [], 0, set()
    for url in urls:
        try:
            calendar = icalendar.Calendar.from_ical(_get(url))
            occurrences = recurring_ical_events.of(calendar).between(window_start, window_end)
        except Exception as error:  # one broken calendar shouldn't blank the screen
            print(f"Calendar failed: {error}")
            failed += 1
            continue

        for item in occurrences:
            if str(item.get("STATUS", "")).upper() == "CANCELLED":
                continue
            title = str(item.get("SUMMARY", "")).strip() or "（無標題）"
            start = item.decoded("DTSTART")

            if isinstance(start, datetime):
                start = start.astimezone(tz) if start.tzinfo else start.replace(tzinfo=tz)
                found = [Event(day=max(start.date(), today), title=title, start=start)]
            else:
                # All-day events end on the day *after* their last day.
                end = item.decoded("DTEND") if "DTEND" in item else start + timedelta(days=1)
                found = []
                day = max(start, today)
                while day < end and day <= last_day:
                    found.append(Event(day=day, title=title))
                    day += timedelta(days=1)

            for event in found:
                key = (event.day, event.title, event.start)
                if key not in seen:
                    seen.add(key)
                    events.append(event)

    events.sort(key=lambda e: (e.day, e.start is not None, e.start or window_start))
    return events, failed


def demo_events(tz, now):
    """Sample events for previewing the layout without a real calendar."""
    today = now.date()
    tomorrow = today + timedelta(days=1)

    def at(day, hh, mm):
        return datetime.combine(day, time(hh, mm), tz)

    return [
        Event(day=today, title="倒垃圾日"),
        Event(day=today, title="團隊會議", start=at(today, 9, 30)),
        Event(day=today, title="同朋友食晏", start=at(today, 13, 0)),
        Event(day=today, title="接小朋友放學", start=at(today, 15, 30)),
        Event(day=today, title="超級市場買嘢", start=at(today, 18, 0)),
        Event(day=tomorrow, title="睇牙醫", start=at(tomorrow, 10, 0)),
        Event(day=tomorrow, title="游水班", start=at(tomorrow, 17, 30)),
    ]


# ------------------------------------------------------------ school lunch


@dataclass
class Lunch:
    day: date
    main: str
    dessert: str


def load_lunches(path, today):
    """School lunches for today and tomorrow from the Fire dashboard's menus.json.

    The file holds {"menus": [{"weekOf": "<Monday>", "days": [5 x {main, sides,
    dessert}]}]}. Days with no menu (weekends, missing weeks) are left out, and
    a missing or unreadable file simply gives no lunches.
    """
    if not path:
        return []
    try:
        with open(path, encoding="utf-8") as f:
            menus = json.load(f)["menus"]
    except (OSError, ValueError, KeyError, TypeError):
        return []

    by_day = {}
    for menu in menus:  # later entries for the same week win
        try:
            monday = date.fromisoformat(menu["weekOf"])
            for i, item in enumerate(menu["days"][:5]):
                by_day[monday + timedelta(days=i)] = item
        except (KeyError, TypeError, ValueError):
            continue

    lunches = []
    for day in (today, today + timedelta(days=1)):
        item = by_day.get(day)
        if isinstance(item, dict) and str(item.get("main", "")).strip():
            lunches.append(Lunch(day, str(item["main"]).strip(),
                                 str(item.get("dessert", "")).strip()))
    return lunches


def load_week(path, monday):
    """The five school days from `monday`: a list of (day, Lunch or None)."""
    by_day = {}
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                menus = json.load(f)["menus"]
            for menu in menus:  # later entries for the same week win
                week = date.fromisoformat(menu["weekOf"])
                for i, item in enumerate(menu["days"][:5]):
                    by_day[week + timedelta(days=i)] = item
        except (OSError, ValueError, KeyError, TypeError):
            pass
    week = []
    for i in range(5):
        day = monday + timedelta(days=i)
        item = by_day.get(day)
        if isinstance(item, dict) and str(item.get("main", "")).strip():
            week.append((day, Lunch(day, str(item["main"]).strip(),
                                    str(item.get("dessert", "")).strip())))
        else:
            week.append((day, None))
    return week


# ------------------------------------------------------------- bin collection

BIN_PATTERN = re.compile(r"\b(green|black)\s+bin\b", re.IGNORECASE)


@dataclass
class Bin:
    day: date
    colour: str  # "green" or "black"


def bin_calendar_url(value):
    """Accept a public Google Calendar ID or a full iCal link."""
    value = value.strip()
    if not value or value.startswith("https://"):
        return value
    return ("https://calendar.google.com/calendar/ical/"
            + urllib.parse.quote(value, safe="") + "/public/basic.ics")


def fetch_next_bin(calendar, tz, today, days=7):
    """Next bin collection within `days` days, from the same public calendar the
    Fire dashboard uses: all-day events titled "... Green bin ..." or
    "... Black bin ...". Returns None if there is none, or on any error."""
    url = bin_calendar_url(calendar)
    if not url:
        return None
    start = datetime.combine(today, time.min, tz)
    try:
        cal = icalendar.Calendar.from_ical(_get(url))
        items = recurring_ical_events.of(cal).between(start, start + timedelta(days=days))
    except Exception as error:
        print(f"Bin calendar failed: {type(error).__name__}")
        return None

    found = []
    for item in items:
        if str(item.get("STATUS", "")).upper() == "CANCELLED":
            continue
        match = BIN_PATTERN.search(str(item.get("SUMMARY", "")))
        if not match:
            continue
        day = item.decoded("DTSTART")
        day = day.astimezone(tz).date() if isinstance(day, datetime) else day
        if day >= today:
            found.append(Bin(day, match.group(1).lower()))
    found.sort(key=lambda b: (b.day, b.colour))
    return found[0] if found else None


# ------------------------------------------------------- Met Office warnings

WARNINGS_URL = "https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/"
LEVELS = {"yellow": 1, "amber": 2, "red": 3}
# "Yellow warning of rain affecting East Midlands: Derby, Derbyshire,
#  Nottingham valid from 2100 Mon 30 Nov to 1200 Wed 02 Dec"
WARNING_PATTERN = re.compile(
    r"^(yellow|amber|red) warning of (.+?) affecting [^:]*:\s*(.*?)\s+valid from "
    r"(\d{4}) \w+ (\d{1,2}) (\w{3}) to (\d{4}) \w+ (\d{1,2}) (\w{3})",
    re.IGNORECASE | re.DOTALL)
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


@dataclass
class WeatherWarning:
    level: str  # "yellow", "amber" or "red"
    kind: str  # "rain", "wind", "snow, ice", "thunderstorms", ...
    start: datetime
    end: datetime


def _warning_time(hhmm, day, month, tz, now):
    """The feed gives no year: pick the one that puts the date nearest now."""
    month = MONTHS.index(month.lower()[:3]) + 1
    best = None
    for year in (now.year - 1, now.year, now.year + 1):
        try:
            t = datetime(year, month, int(day), int(hhmm[:2]), int(hhmm[2:]), tzinfo=tz)
        except ValueError:
            continue
        if best is None or abs(t - now) < abs(best - now):
            best = t
    return best


def parse_warnings(xml_bytes, areas, tz, now):
    """Warnings from the Met Office regional RSS feed that cover one of
    `areas` (council areas as the feed names them; empty = the whole region)
    and haven't ended. Most severe first, then soonest."""
    wanted = {a.strip().lower() for a in areas if a.strip()}
    found, seen = [], set()
    for item in ET.fromstring(xml_bytes).iter("item"):
        match = WARNING_PATTERN.search((item.findtext("description") or "").strip())
        if not match:
            continue
        level, kind, where, h1, d1, m1, h2, d2, m2 = match.groups()
        places = {p.strip().lower() for p in where.split(",")}
        if wanted and not wanted & places:
            continue
        start = _warning_time(h1, d1, m1, tz, now)
        end = _warning_time(h2, d2, m2, tz, now)
        if not start or not end or end <= now:
            continue
        key = (level.lower(), kind.lower(), start, end)
        if key not in seen:
            seen.add(key)
            found.append(WeatherWarning(level.lower(), kind.lower(), start, end))
    found.sort(key=lambda w: (-LEVELS[w.level], w.start))
    return found


def fetch_warnings(region, areas, tz, now):
    """Never fails the render: on any error there are simply no warnings."""
    if not region:
        return []
    try:
        return parse_warnings(_get(WARNINGS_URL + region, attempts=2), areas, tz, now)
    except Exception as error:
        print(f"Warnings feed failed: {type(error).__name__}")
        return []
