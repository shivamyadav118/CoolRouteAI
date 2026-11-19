"""Heat model: per-edge sun exposure, effective temperature, worker heat dose and risk levels."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from .graph import Edge, Graph
from .solar import solar_position
from .weather import Weather, get_weather

# Edge-cost weights (see the plan doc: c_e = d * (1 + lambda * m * [ws*S + wl*L + wc*(1-C)]))
W_SUN, W_LST, W_CANOPY = 0.6, 0.2, 0.2

WORKLOAD_ADD_C = {"light": 0.0, "moderate": 2.0, "heavy": 4.0}   # metabolic heat, deg C equivalent
WORKLOAD_SPEED = {"light": 1.4, "moderate": 1.2, "heavy": 1.0}   # walking speed m/s with load
DOSE_THRESHOLD_C = 28.0   # effective temperature above which heat dose accumulates


@dataclass
class WorkerProfile:
    workload: str = "moderate"        # light | moderate | heavy
    acclimatized: bool = True
    max_detour: float = 0.3           # coolest route may be at most this much longer than fastest
    comfort: float = 1.0              # lambda multiplier: how much shade is worth in extra metres

    @property
    def speed(self) -> float:
        return WORKLOAD_SPEED.get(self.workload, 1.2)

    @property
    def offset_c(self) -> float:
        return WORKLOAD_ADD_C.get(self.workload, 2.0) + (0.0 if self.acclimatized else 2.0)


@dataclass
class EdgeState:
    shade_b: float     # fraction of the street shaded by buildings
    sun: float         # sun-exposed fraction after buildings and trees (S)
    load: float        # weighted heat load, 0..1 (bracket of the cost formula)
    teff: float        # effective temperature on this edge, deg C


def building_shade(e: Edge, sun_elev: float, sun_az: float) -> float:
    """Fraction of the street cross-section shaded by buildings on either side."""
    if sun_elev <= 2:
        return 1.0
    shadow_len_factor = 1 / math.tan(math.radians(sun_elev))
    shadow_dir = (sun_az + 180) % 360
    total = 0.0
    # A building on the right of a->b pushes shadow toward the left (bearing - 90), and vice versa.
    for height, toward in ((e.bldg_right, e.bearing - 90), (e.bldg_left, e.bearing + 90)):
        if height <= 0:
            continue
        reach = height * shadow_len_factor * max(0.0, math.cos(math.radians(shadow_dir - toward)))
        total += max(0.0, min(1.0, (reach - 2.0) / e.width))   # 2 m setback
    return min(1.0, total)


class HeatField:
    """Edge heat states for a place and moment; recomputed per 10-minute bucket as the sun moves."""

    def __init__(self, graph: Graph, weather_override: dict | None = None):
        self.g = graph
        self.override = weather_override
        self._cache: dict[tuple[int, int], tuple[dict[int, EdgeState], Weather, float]] = {}

    def at(self, when: datetime):
        bucket = int(when.timestamp() // 600)
        key = (bucket, 0)
        if key not in self._cache:
            self._cache[key] = self._compute(when)
        return self._cache[key]

    def _compute(self, when: datetime):
        lat, lon = self.g.center
        elev, az = solar_position(lat, lon, when)
        weather = get_weather(lat, lon, when, self.override)
        intensity = max(0.0, math.sin(math.radians(elev)))            # 0 at night, 1 overhead
        m = max(0.2, min(2.5, 0.2 + (weather.feels_c - 24) / 12))     # weather multiplier m(t)
        states: dict[int, EdgeState] = {}
        for e in self.g.edges:
            shade_b = building_shade(e, elev, az)
            sun = (1 - shade_b) * (1 - e.canopy) if elev > 2 else 0.0
            load = W_SUN * sun * intensity + W_LST * e.lst * max(0.3, intensity) + W_CANOPY * (1 - e.canopy) * max(0.3, intensity)
            teff = weather.feels_c + 7.0 * sun * intensity + 2.5 * (e.lst - 0.5) - 1.5 * e.canopy
            states[e.id] = EdgeState(round(shade_b, 3), round(sun, 3), round(load, 4), round(teff, 2))
        return states, weather, m


def risk_level(peak_teff: float, dose: float) -> str:
    if peak_teff >= 45 or dose >= 240:
        return "extreme"
    if peak_teff >= 38 or dose >= 120:
        return "high"
    if peak_teff >= 32 or dose >= 40:
        return "moderate"
    return "low"


RISK_ADVICE = {
    "low": "Normal precautions. Drink water regularly.",
    "moderate": "Drink 250 ml of water every 20 minutes and take shade breaks when you can.",
    "high": "Take a 10 minute shade break every 30 minutes, drink water often, and avoid heavy loads in the open.",
    "extreme": "Avoid this walk now if possible. Move it to early morning or evening, or take a vehicle.",
}
