"""Traffic and satellite data integration.

When GOOGLE_MAPS_API_KEY is set:
  - Routes API for turn-by-turn directions with live traffic durations
  - Places API for nearby points of interest (rest stops, water, shade)
  - Traffic conditions are estimated from duration_in_traffic vs duration

Without a key: realistic simulated traffic based on time of day.
"""
from __future__ import annotations

import math
import os
import random
from datetime import datetime, timezone
from typing import Any

import httpx


# ── Simulated traffic ───────────────────────────────────────────────────────

def _simulated_congestion(hour: float) -> str:
    """Return congestion level based on typical urban traffic patterns."""
    if 7.5 <= hour <= 9.5 or 17 <= hour <= 19.5:
        return "heavy"
    if 6 <= hour <= 10 or 16 <= hour <= 20:
        return "moderate"
    if 22 <= hour or hour <= 6:
        return "light"
    return "moderate"


def _simulated_incidents(lat: float, lon: float, rng_seed: int) -> list[dict]:
    """Generate a small number of plausible random incidents."""
    rng = random.Random(rng_seed)
    if rng.random() > 0.3:
        return []
    types = ["Road work", "Accident", "Flooding", "Event closure"]
    dlat = rng.uniform(-0.003, 0.003)
    dlon = rng.uniform(-0.003, 0.003)
    return [{
        "type": rng.choice(types),
        "lat": round(lat + dlat, 5),
        "lon": round(lon + dlon, 5),
        "severity": rng.choice(["minor", "moderate", "major"]),
        "description": f"{rng.choice(types)} near area — expect delays.",
    }]


def get_traffic_conditions(lat: float, lon: float) -> dict:
    """Return current traffic conditions for a location."""
    now = datetime.now(timezone.utc)
    local_hour = (now.hour + now.minute / 60 + lon / 15) % 24
    seed = int(now.timestamp() // 1800)  # changes every 30 min

    key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if key:
        try:
            return _google_traffic(lat, lon, key, local_hour, seed)
        except Exception:
            pass

    congestion = _simulated_congestion(local_hour)
    delay_factor = {"light": 1.0, "moderate": 1.25, "heavy": 1.65}.get(congestion, 1.0)
    return {
        "congestion_level": congestion,
        "delay_factor": delay_factor,
        "incidents": _simulated_incidents(lat, lon, seed),
        "source": "simulated",
        "local_hour": round(local_hour, 1),
    }


def _google_traffic(lat: float, lon: float, key: str, local_hour: float, seed: int) -> dict:
    """Estimate traffic via a minimal Roads/Directions call."""
    # Probe: short route from centre to a point 200 m north
    dlat = 200 / 111_000
    origin = f"{lat},{lon}"
    dest = f"{lat + dlat},{lon}"
    r = httpx.get(
        "https://maps.googleapis.com/maps/api/directions/json",
        params={
            "origin": origin,
            "destination": dest,
            "key": key,
            "departure_time": "now",
            "traffic_model": "best_guess",
        },
        timeout=4.0,
    )
    r.raise_for_status()
    j = r.json()
    if j.get("status") != "OK":
        raise ValueError(j.get("status"))

    leg = j["routes"][0]["legs"][0]
    dur = leg["duration"]["value"]
    dur_traffic = leg.get("duration_in_traffic", {}).get("value", dur)
    delay_factor = dur_traffic / dur if dur else 1.0

    if delay_factor < 1.1:
        congestion = "light"
    elif delay_factor < 1.4:
        congestion = "moderate"
    else:
        congestion = "heavy"

    return {
        "congestion_level": congestion,
        "delay_factor": round(delay_factor, 2),
        "incidents": _simulated_incidents(lat, lon, seed),
        "source": "google",
        "local_hour": round(local_hour, 1),
    }


# ── Google Places nearby (rest stops, shade, water) ─────────────────────────

def get_nearby_pois(lat: float, lon: float, radius: int = 500) -> list[dict]:
    """Return nearby shade/water/rest locations relevant to hot-weather workers."""
    key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if key:
        try:
            return _google_places(lat, lon, radius, key)
        except Exception:
            pass
    return _simulated_pois(lat, lon)


def _google_places(lat: float, lon: float, radius: int, key: str) -> list[dict]:
    types = ["park", "convenience_store", "mosque", "hospital", "pharmacy"]
    results: list[dict] = []
    for t in types[:3]:
        r = httpx.get(
            "https://maps.googleapis.com/maps/api/place/nearbysearch/json",
            params={"location": f"{lat},{lon}", "radius": radius, "type": t, "key": key},
            timeout=4.0,
        )
        if r.status_code == 200:
            for p in r.json().get("results", [])[:2]:
                loc = p["geometry"]["location"]
                results.append({
                    "name": p.get("name", t),
                    "type": t,
                    "lat": loc["lat"],
                    "lon": loc["lng"],
                    "rating": p.get("rating"),
                    "open_now": p.get("opening_hours", {}).get("open_now"),
                })
    return results[:8]


def _simulated_pois(lat: float, lon: float) -> list[dict]:
    rng = random.Random(int(lat * 1000 + lon * 1000))
    types = [
        ("Park / shade area", "park"),
        ("Public water point", "water"),
        ("Convenience store", "store"),
        ("Covered bus shelter", "shelter"),
        ("Medical post", "medical"),
    ]
    pois = []
    for name, t in rng.sample(types, k=3):
        pois.append({
            "name": name,
            "type": t,
            "lat": round(lat + rng.uniform(-0.002, 0.002), 5),
            "lon": round(lon + rng.uniform(-0.002, 0.002), 5),
            "rating": round(rng.uniform(3.5, 5.0), 1),
            "open_now": True,
        })
    return pois


# ── Google Directions turn-by-turn ──────────────────────────────────────────

def get_directions(origin: tuple[float, float], destination: tuple[float, float],
                   waypoints: list[tuple[float, float]] | None = None) -> dict:
    """Return turn-by-turn navigation steps, using Google Directions if key available."""
    key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if key:
        try:
            return _google_directions(origin, destination, waypoints, key)
        except Exception:
            pass
    return _simulated_directions(origin, destination)


def _google_directions(origin, destination, waypoints, key: str) -> dict:
    params: dict[str, Any] = {
        "origin": f"{origin[0]},{origin[1]}",
        "destination": f"{destination[0]},{destination[1]}",
        "mode": "walking",
        "key": key,
        "departure_time": "now",
    }
    if waypoints:
        params["waypoints"] = "|".join(f"{la},{lo}" for la, lo in waypoints)

    r = httpx.get(
        "https://maps.googleapis.com/maps/api/directions/json",
        params=params,
        timeout=6.0,
    )
    r.raise_for_status()
    j = r.json()
    if j.get("status") != "OK":
        raise ValueError(j.get("status"))

    route = j["routes"][0]
    steps = []
    for leg in route["legs"]:
        for s in leg["steps"]:
            steps.append({
                "instruction": s.get("html_instructions", ""),
                "distance_m": s["distance"]["value"],
                "duration_s": s["duration"]["value"],
                "start": [s["start_location"]["lat"], s["start_location"]["lng"]],
                "end": [s["end_location"]["lat"], s["end_location"]["lng"]],
                "maneuver": s.get("maneuver", ""),
            })

    leg0 = route["legs"][0]
    return {
        "source": "google",
        "total_distance_m": sum(l["distance"]["value"] for l in route["legs"]),
        "total_duration_s": sum(l["duration"]["value"] for l in route["legs"]),
        "steps": steps,
        "polyline": route["overview_polyline"]["points"],
        "warnings": route.get("warnings", []),
    }


def _simulated_directions(origin, destination) -> dict:
    """Return a minimal simulated directions response."""
    lat_diff = destination[0] - origin[0]
    lon_diff = destination[1] - origin[1]
    dist = math.sqrt(lat_diff ** 2 + lon_diff ** 2) * 111_000
    bearing_deg = (math.degrees(math.atan2(lon_diff, lat_diff)) + 360) % 360

    def _dir(deg: float) -> str:
        dirs = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]
        return dirs[round(deg / 45) % 8]

    steps = [
        {"instruction": f"Head {_dir(bearing_deg)}", "distance_m": round(dist * 0.4),
         "duration_s": round(dist * 0.4 / 1.2), "start": list(origin),
         "end": [origin[0] + lat_diff * 0.4, origin[1] + lon_diff * 0.4], "maneuver": ""},
        {"instruction": f"Continue {_dir(bearing_deg)}", "distance_m": round(dist * 0.6),
         "duration_s": round(dist * 0.6 / 1.2), "start": [origin[0] + lat_diff * 0.4, origin[1] + lon_diff * 0.4],
         "end": list(destination), "maneuver": ""},
    ]
    return {
        "source": "simulated",
        "total_distance_m": round(dist),
        "total_duration_s": round(dist / 1.2),
        "steps": steps,
        "polyline": "",
        "warnings": ["Directions are approximate — no API key set."],
    }
