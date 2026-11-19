"""Solar position (NOAA-style approximation, accurate to ~0.5 degrees)."""
from __future__ import annotations

import math
from datetime import datetime, timezone


def solar_position(lat: float, lon: float, when: datetime) -> tuple[float, float]:
    """Return (elevation_deg, azimuth_deg_from_north_clockwise) for a timezone-aware datetime."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    utc = when.astimezone(timezone.utc)
    day_of_year = utc.timetuple().tm_yday
    hours = utc.hour + utc.minute / 60 + utc.second / 3600

    g = 2 * math.pi / 365 * (day_of_year - 1 + (hours - 12) / 24)
    eqtime = 229.18 * (
        0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
        - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g)
    )
    decl = (
        0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
        - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
        - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g)
    )
    true_solar_min = (hours * 60 + eqtime + 4 * lon) % 1440
    hour_angle = math.radians(true_solar_min / 4 - 180)
    phi = math.radians(lat)

    cos_zenith = math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl) * math.cos(hour_angle)
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    zenith = math.acos(cos_zenith)
    elevation = 90 - math.degrees(zenith)

    sin_z = math.sin(zenith)
    if sin_z < 1e-6:
        return elevation, 180.0
    cos_az = (math.sin(decl) - math.sin(phi) * cos_zenith) / (math.cos(phi) * sin_z)
    cos_az = max(-1.0, min(1.0, cos_az))
    azimuth = math.degrees(math.acos(cos_az))
    if hour_angle > 0:  # afternoon: sun is in the west
        azimuth = 360 - azimuth
    return elevation, azimuth
