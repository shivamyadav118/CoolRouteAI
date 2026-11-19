# 🌡️ CoolRoute — Heat-Aware Navigation for Outdoor Workers

> Plan walking routes that avoid sun and heat. Built for delivery workers, field teams, and anyone who works outdoors in hot weather.

![Python](https://img.shields.io/badge/Python-3.10+-blue?style=flat-square&logo=python)
![FastAPI](https://img.shields.io/badge/FastAPI-0.110+-green?style=flat-square&logo=fastapi)
![License](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)

---

## What It Does

CoolRoute calculates two routes between your stops — the **fastest** and the **coolest** — and tells you exactly how much heat exposure you save by taking the shaded path. It tracks sun position in real time, models building shadows street by street, and factors in your workload and acclimatization status to give a personalized heat dose and risk level.

**Key features:**

- 🗺️ **Google Maps navigation** — interactive dark-mode map with satellite view, traffic layer, heat overlay, and nearby POI markers
- ❄️ **Coolest vs fastest route** — Dijkstra routing with a heat-weighted cost function; tries multiple shade preferences to find the safest path within your detour limit
- ☀️ **Real solar physics** — NOAA sun position formulas + building shadow geometry per street
- 🌡️ **Live conditions** — weather, UV, heat load, and traffic broadcast to the browser every 60 seconds via Server-Sent Events
- 🚦 **Traffic management** — congestion level, delay factor, and incident alerts (Google Directions API or simulated)
- 📍 **Rest stop suggestions** — shaded parks, water points, and shelters near your route
- ⏰ **Best time to go** — bar chart of heat dose for every half-hour from 06:00 to 20:00
- 📋 **Route history** — every trip saved to SQLite with heat dose, risk level, and savings
- 🔮 **Future predictions** — hourly heat load forecast built from accumulated live snapshots
- 👷 **Worker profiles** — light / moderate / heavy workload, acclimatization, shade preference, detour tolerance

---

## Quick Start

```bash
git clone https://github.com/your-username/coolroute.git
cd coolroute
./run.sh
```

Open **http://localhost:8000**, click the map to add stops, then press **Plan Route**.

Or manually:

```bash
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

---

## Google Maps (Optional)

Set your API key before starting to unlock Google Maps tiles, live weather, real traffic, turn-by-turn directions, and nearby place search:

```bash
export GOOGLE_MAPS_API_KEY=your_key_here
./run.sh
```

**APIs used:**

| API | Purpose |
|-----|---------|
| Maps JavaScript API | Interactive map, satellite view, dark styling |
| Directions API | Turn-by-turn walking navigation with live traffic |
| Weather API | Live temperature, humidity, UV index |
| Places API | Nearby shade, water points, rest stops |
| Roads API | Live congestion level and delay factor |
| Geocoding API | Address search (coming soon) |
| Places Autocomplete | Search-as-you-type (coming soon) |

Without a key, the app uses OpenStreetMap tiles and a simulated hot-day weather model — fully functional for testing.

---

## Project Structure

```
backend/
  app/
    main.py        FastAPI app — all API endpoints
    graph.py       Street network graph (demo grid + OSM loader)
    solar.py       NOAA sun elevation and azimuth
    heat.py        Shadow geometry, edge heat state, worker profile, risk levels
    routing.py     Dijkstra with heat cost, multi-stop optimisation, best departure
    weather.py     Google Weather API client + simulated fallback + heat index
    traffic.py     Traffic conditions, directions, nearby POIs
    realtime.py    SSE ticker — broadcasts live snapshots every 60 seconds
    database.py    SQLite persistence — route history, live snapshots, analytics
  requirements.txt
frontend/
  index.html       Single-page app (Leaflet or Google Maps)
tests/
  test_core.py     Solar, routing, heat dose, and API tests
run.sh             One-command startup
```

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/config` | Map centre, bbox, API key presence |
| `POST` | `/api/route` | Plan fastest + coolest route |
| `POST` | `/api/best-time` | Heat dose per half-hour window |
| `GET` | `/api/heat-map` | Street-level sun exposure overlay |
| `GET` | `/api/live` | SSE stream — heat/weather every 60 s |
| `GET` | `/api/live/snapshot` | Single current snapshot (polling) |
| `GET` | `/api/traffic` | Congestion level + incidents |
| `GET` | `/api/pois` | Nearby shade, water, rest stops |
| `POST` | `/api/directions` | Turn-by-turn walking directions |
| `GET` | `/api/history` | Saved route history |
| `GET` | `/api/analytics` | Aggregate stats from all saved routes |
| `GET` | `/api/predict?hour=13` | Predicted conditions for a given hour |

Interactive docs at **http://localhost:8000/docs**

---

## How the Heat Model Works

```
Effective Temperature =
  Air Temp (heat index)
  + 7°C  × sun exposure × solar intensity    (direct solar load)
  + 2.5° × land surface temperature factor   (hot pavement)
  − 1.5° × tree canopy fraction              (shade cooling)
  + 0–4° workload offset                     (metabolic heat)
  + 2°   if not acclimatized

Heat Dose = Σ max(0, Teff − 28°C) × minutes walked

Risk:  low < 40 · moderate < 120 · high < 240 · extreme ≥ 240
```

Building shadows are computed per street using real solar geometry:
`shadow_length = building_height / tan(sun_elevation)` projected across street width.

---

## Running Tests

```bash
cd backend
python -m pytest ../tests -q
```

---

## Real Data vs Demo

The app ships with a **synthetic 16×16 city grid** so it works out of the box with no data downloads. The routing and heat physics are real; the street data is not.

To use real streets, replace the demo graph with the OSM loader:

```python
from app.graph import load_osm_graph
GRAPH = load_osm_graph((lat_min, lon_min, lat_max, lon_max))  # needs: pip install osmnx
```

Then supply real building heights (OSM/Overture), tree canopy (satellite imagery), and land surface temperature (Landsat 30 m) as edge attributes.

---

## Disclaimer

Heat dose thresholds and risk bands are engineering defaults, **not certified occupational health guidance**. Have a safety professional validate them against your local WBGT or heat stress standards before workers rely on them.

---

## License

MIT — free to use, modify, and deploy.
