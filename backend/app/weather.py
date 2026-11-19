"""Weather inputs: Google Maps Platform Weather API when a key is set, otherwise a simulated hot day.

Google caching terms allow current/hourly values to be cached for 1 hour only, so the in-memory
cache below expires after 55 minutes. NOTE: the REST path and JSON field names for the Google call
were written from the public docs' structure, not tested against a live key; verify them before
relying on this in production. Any failure falls back to the simulated model.
"""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from .solar import solar_position


@dataclass
class Weather:
    temp_c: float
    humidity: float      # percent
    feels_c: float       # heat index / apparent temperature, deg C
    uv: float
    source: str          # "google" | "simulated" | "override"


def heat_index_c(temp_c: float, rh: float) -> float:
    """Rothfusz regression (NWS). Below ~27 C the heat index is just the air temperature."""
    if temp_c < 27:
        return temp_c
    t = temp_c * 9 / 5 + 32
    hi = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh
          - 0.00683783 * t * t - 0.05481717 * rh * rh + 0.00122874 * t * t * rh
          + 0.00085282 * t * rh * rh - 0.00000199 * t * t * rh * rh)
    return max(temp_c, (hi - 32) * 5 / 9)


def simulated(lat: float, lon: float, when: datetime, mean_c: float = 36.0, amp_c: float = 6.0) -> Weather:
    """A hot-day diurnal curve: minimum ~05:00 local solar time, peak ~15:00."""
    utc = when.astimezone(timezone.utc)
    local_hour = (utc.hour + utc.minute / 60 + lon / 15) % 24
    temp = mean_c + amp_c * math.sin((local_hour - 9) / 24 * 2 * math.pi)
    rh = max(15.0, min(90.0, 55 - (temp - mean_c) * 3.2))
    elev, _ = solar_position(lat, lon, when)
    uv = max(0.0, 11.5 * math.sin(math.radians(max(0.0, elev))))
    return Weather(round(temp, 1), round(rh), round(heat_index_c(temp, rh), 1), round(uv, 1), "simulated")


_cache: dict[tuple[int, int, int], tuple[float, Weather]] = {}


def get_weather(lat: float, lon: float, when: datetime, override: dict | None = None) -> Weather:
    if override and override.get("temp_c") is not None:
        t = float(override["temp_c"])
        rh = float(override.get("humidity", 50))
        sim = simulated(lat, lon, when)
        return Weather(t, rh, round(heat_index_c(t, rh), 1), float(override.get("uv", sim.uv)), "override")

    key = os.environ.get("GOOGLE_MAPS_API_KEY")
    now = datetime.now(timezone.utc)
    within_hour = abs((when.astimezone(timezone.utc) - now).total_seconds()) < 3600
    if key and within_hour:
        ck = (round(lat * 20), round(lon * 20), int(time.time() // 3300))
        hit = _cache.get(ck)
        if hit and time.time() - hit[0] < 3300:
            return hit[1]
        try:
            r = httpx.get(
                "https://weather.googleapis.com/v1/currentConditions:lookup",
                params={"key": key, "location.latitude": lat, "location.longitude": lon},
                timeout=4.0,
            )
            r.raise_for_status()
            j = r.json()
            t = float(j["temperature"]["degrees"])
            rh = float(j.get("relativeHumidity", 50))
            feels = float(j.get("feelsLikeTemperature", {}).get("degrees", heat_index_c(t, rh)))
            w = Weather(t, rh, feels, float(j.get("uvIndex", 0)), "google")
            _cache[ck] = (time.time(), w)
            return w
        except Exception:
            pass  # fall through to the simulation
    return simulated(lat, lon, when)
