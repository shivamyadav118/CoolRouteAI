"""CoolRoute API — heat-aware routing + real-time updates + traffic + persistence.

Run: uvicorn app.main:app --reload   (from the backend/ folder)
Optional: export GOOGLE_MAPS_API_KEY=...
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field  # Field used in request models

from .database import (
    get_analytics,
    get_live_snapshots,
    get_prediction_data,
    get_route_history,
    init_db,
    save_route,
)
from .graph import build_demo_graph
from .heat import HeatField, WorkerProfile
from .realtime import sse_stream, ticker
from .routing import best_departure, plan_trip
from .traffic import get_directions, get_nearby_pois, get_traffic_conditions

# ── App setup ────────────────────────────────────────────────────────────────

app = FastAPI(title="CoolRoute", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

GRAPH = build_demo_graph()
FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


# ── Startup / shutdown ───────────────────────────────────────────────────────

@app.on_event("startup")
async def startup():
    init_db()
    asyncio.create_task(ticker(GRAPH, interval=60))


# ── Request models ───────────────────────────────────────────────────────────

class LatLon(BaseModel):
    lat: float
    lon: float


class WeatherOverride(BaseModel):
    temp_c: float | None = None
    humidity: float | None = None
    uv: float | None = None


class Profile(BaseModel):
    workload: str = Field("moderate", pattern="^(light|moderate|heavy)$")
    acclimatized: bool = True
    max_detour: float = Field(0.3, ge=0, le=1.5)
    comfort: float = Field(1.0, ge=0, le=5)


class RouteRequest(BaseModel):
    stops: list[LatLon] = Field(min_length=2, max_length=8)
    depart: datetime | None = None
    optimize_order: bool = False
    round_trip: bool = False
    profile: Profile = Profile()
    weather: WeatherOverride | None = None


class TimeRequest(BaseModel):
    stops: list[LatLon] = Field(min_length=2, max_length=2)
    day: datetime | None = None
    start_hour: int = Field(6, ge=0, le=22)
    hours: int = Field(14, ge=1, le=18)
    profile: Profile = Profile()
    weather: WeatherOverride | None = None


class DirectionsRequest(BaseModel):
    origin: LatLon
    destination: LatLon
    waypoints: list[LatLon] = []


# ── Helpers ──────────────────────────────────────────────────────────────────

def _depart(d: datetime | None) -> datetime:
    d = d or datetime.now(timezone.utc)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _clean(route: dict) -> dict:
    route = {k: v for k, v in route.items() if k != "arrival"}
    route["coords"] = [list(c) for c in route["coords"]]
    return route


def _field(w: WeatherOverride | None) -> HeatField:
    return HeatField(GRAPH, w.model_dump(exclude_none=True) if w else None)


# ── Core API ─────────────────────────────────────────────────────────────────

@app.get("/api/config")
def config():
    lat0, lon0, lat1, lon1 = GRAPH.bbox()
    return {
        "center": list(GRAPH.center),
        "bbox": [lat0, lon0, lat1, lon1],
        "google_maps_key": os.environ.get("GOOGLE_MAPS_API_KEY", ""),
        "weather_source": "google" if os.environ.get("GOOGLE_MAPS_API_KEY") else "simulated",
        "version": "2.0.0",
    }


@app.post("/api/route")
def route(req: RouteRequest):
    when = _depart(req.depart)
    field = _field(req.weather)
    try:
        trip = plan_trip(
            GRAPH, field,
            [(s.lat, s.lon) for s in req.stops],
            when,
            WorkerProfile(**req.profile.model_dump()),
            req.optimize_order,
            req.round_trip,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    _, weather, _ = field.at(when)
    fast, cool = _clean(trip["fastest"]), _clean(trip["coolest"])

    heat_saved = round(100 * (1 - cool["heat_dose"] / fast["heat_dose"])) if fast["heat_dose"] else 0

    # Persist route for future prediction
    try:
        save_route(
            stops=[s.model_dump() for s in req.stops],
            depart=when.isoformat(),
            workload=req.profile.workload,
            acclimatized=req.profile.acclimatized,
            max_detour=req.profile.max_detour,
            weather=weather.__dict__,
            fastest=fast,
            coolest=cool,
            heat_saved_pct=heat_saved,
        )
    except Exception:
        pass  # never fail a route request due to persistence error

    return {
        "order": trip["order"],
        "fastest": fast,
        "coolest": cool,
        "weather": weather.__dict__,
        "depart": when.isoformat(),
        "savings": {
            "heat_dose_pct": heat_saved,
            "extra_distance_m": cool["distance_m"] - fast["distance_m"],
            "extra_minutes": round(cool["duration_min"] - fast["duration_min"], 1),
        },
    }


@app.post("/api/best-time")
def best_time(req: TimeRequest):
    day = _depart(req.day).replace(hour=req.start_hour, minute=0, second=0, microsecond=0)
    try:
        rows = best_departure(
            GRAPH, _field(req.weather),
            [(s.lat, s.lon) for s in req.stops],
            day, req.hours,
            WorkerProfile(**req.profile.model_dump()),
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"slots": rows, "best": min(rows, key=lambda r: r["heat_dose"])}


@app.get("/api/heat-map")
def heat_map(when: datetime | None = None):
    t = _depart(when)
    states, weather, _ = _field(None).at(t)
    return {
        "weather": weather.__dict__,
        "edges": [
            {
                "from": list(GRAPH.coords[e.a]),
                "to": list(GRAPH.coords[e.b]),
                "sun": states[e.id].sun,
                "load": states[e.id].load,
                "teff": states[e.id].teff,
                "name": e.name,
            }
            for e in GRAPH.edges
        ],
    }


# ── Real-time SSE ─────────────────────────────────────────────────────────────

@app.get("/api/live")
async def live_stream():
    """Server-sent events: pushes a heat/weather snapshot every 60 seconds."""
    return StreamingResponse(
        sse_stream(GRAPH),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.get("/api/live/snapshot")
def live_snapshot():
    """Single current snapshot (for clients that prefer polling over SSE)."""
    from .realtime import _build_snapshot
    return _build_snapshot(GRAPH)


# ── Traffic & navigation ──────────────────────────────────────────────────────

@app.get("/api/traffic")
def traffic(lat: float | None = None, lon: float | None = None):
    la, lo = (lat, lon) if lat and lon else GRAPH.center
    return get_traffic_conditions(la, lo)


@app.get("/api/pois")
def pois(lat: float | None = None, lon: float | None = None, radius: int = 500):
    la, lo = (lat, lon) if lat and lon else GRAPH.center
    return {"pois": get_nearby_pois(la, lo, radius)}


@app.post("/api/directions")
def directions(req: DirectionsRequest):
    wps = [(w.lat, w.lon) for w in req.waypoints] if req.waypoints else None
    return get_directions((req.origin.lat, req.origin.lon),
                          (req.destination.lat, req.destination.lon), wps)


# ── Persistence & analytics ───────────────────────────────────────────────────

@app.get("/api/history")
def history(limit: int = 50):
    rows = get_route_history(limit)
    # parse json fields back to objects for the client
    import json
    for r in rows:
        for f in ("stops_json", "coords_json", "segments_json"):
            if r.get(f):
                try:
                    r[f] = json.loads(r[f])
                except Exception:
                    pass
    return {"routes": rows, "total": len(rows)}


@app.get("/api/analytics")
def analytics():
    return get_analytics()


@app.get("/api/predict")
def predict(hour: int | None = None):
    if hour is None:
        hour = datetime.now(timezone.utc).hour
    hour = max(0, min(23, hour))
    return get_prediction_data(hour)


@app.get("/api/live/history")
def live_history(hours: int = 24):
    snaps = get_live_snapshots(hours)
    return {"snapshots": snaps, "count": len(snaps)}


# ── Frontend serving ──────────────────────────────────────────────────────────

@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


if FRONTEND.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
