"""Real-time background ticker and SSE stream.

Every 60 seconds a background task:
  - Recomputes current heat/weather snapshot for the graph centre
  - Saves it to the live_snapshots table
  - Broadcasts it to all connected SSE clients

Clients connect to GET /api/live and receive a text/event-stream.
"""
from __future__ import annotations

import asyncio
import json
import math
from datetime import datetime, timezone
from typing import AsyncGenerator

from .database import save_live_snapshot
from .graph import Graph
from .heat import HeatField
from .solar import solar_position
from .weather import get_weather

# Active SSE queues — one per connected client
_queues: list[asyncio.Queue] = []

# Latest snapshot so a new client gets data immediately on connect
_latest: dict = {}


def _build_snapshot(graph: Graph) -> dict:
    now = datetime.now(timezone.utc)
    lat, lon = graph.center
    weather = get_weather(lat, lon, now, None)
    elev, az = solar_position(lat, lon, now)

    field = HeatField(graph)
    states, _, _ = field.at(now)

    loads = [s.load for s in states.values()]
    avg_load = sum(loads) / len(loads) if loads else 0.0
    hot_pct = 100.0 * sum(1 for l in loads if l > 0.6) / len(loads) if loads else 0.0

    # Hottest and coolest edges (top 5 each)
    edge_loads = sorted(
        [{"id": eid, "load": round(s.load, 3), "sun": round(s.sun, 3),
          "teff": round(s.teff, 1)} for eid, s in states.items()],
        key=lambda x: x["load"],
    )
    hottest = edge_loads[-5:][::-1]
    coolest = edge_loads[:5]

    snap = {
        "timestamp": now.isoformat(),
        "lat": lat,
        "lon": lon,
        "weather": {
            "temp_c": weather.temp_c,
            "feels_c": weather.feels_c,
            "humidity": weather.humidity,
            "uv": weather.uv,
            "source": weather.source,
        },
        "solar": {
            "elevation": round(elev, 2),
            "azimuth": round(az, 2),
            "intensity": round(max(0.0, math.sin(math.radians(elev))), 3),
        },
        "heat": {
            "avg_load": round(avg_load, 4),
            "hot_edges_pct": round(hot_pct, 1),
            "hottest_edges": hottest,
            "coolest_edges": coolest,
        },
    }

    # Persist to DB
    save_live_snapshot(lat, lon, snap["weather"], elev, az, avg_load, hot_pct)

    return snap


async def ticker(graph: Graph, interval: int = 60):
    """Background coroutine — runs forever, fires every `interval` seconds."""
    global _latest
    while True:
        try:
            loop = asyncio.get_running_loop()
            snap = await loop.run_in_executor(None, _build_snapshot, graph)
            _latest = snap
            msg = json.dumps(snap)
            dead = []
            for q in _queues:
                try:
                    q.put_nowait(msg)
                except asyncio.QueueFull:
                    dead.append(q)
            for q in dead:
                _queues.remove(q)
        except Exception as exc:
            print(f"[realtime] ticker error: {exc}")
        await asyncio.sleep(interval)


async def sse_stream(graph: Graph) -> AsyncGenerator[str, None]:
    """Yield SSE-formatted lines for one client connection."""
    global _latest
    q: asyncio.Queue = asyncio.Queue(maxsize=10)
    _queues.append(q)

    # Send the latest snapshot immediately so the client doesn't wait up to 60 s
    if not _latest:
        loop = asyncio.get_running_loop()
        _latest = await loop.run_in_executor(None, _build_snapshot, graph)

    yield f"data: {json.dumps(_latest)}\n\n"

    try:
        while True:
            msg = await asyncio.wait_for(q.get(), timeout=30)
            yield f"data: {msg}\n\n"
    except asyncio.TimeoutError:
        # Keep-alive ping so proxies don't close the connection
        yield ": ping\n\n"
    except asyncio.CancelledError:
        pass
    finally:
        if q in _queues:
            _queues.remove(q)
