import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient

from app.graph import build_demo_graph
from app.heat import HeatField, WorkerProfile
from app.main import app
from app.routing import plan_trip
from app.solar import solar_position
from app.weather import heat_index_c

NOON_IST = datetime(2026, 6, 10, 6, 30, tzinfo=timezone.utc)  # ~12:00 local at 77E
G = build_demo_graph()
F = HeatField(G, {"temp_c": 40, "humidity": 35})


def test_solar_equinox_noon_on_equator():
    elev, _ = solar_position(0.0, 0.0, datetime(2026, 3, 20, 12, 0, tzinfo=timezone.utc))
    assert 85 < elev <= 90


def test_sun_is_down_at_night():
    elev, _ = solar_position(28.6, 77.2, datetime(2026, 6, 10, 20, 0, tzinfo=timezone.utc))
    assert elev < 0


def test_heat_index_rises_with_humidity():
    assert heat_index_c(35, 80) > heat_index_c(35, 30) > 34


def test_coolest_route_respects_detour_cap_and_reduces_dose():
    s = [(G.coords[0][0], G.coords[0][1]), (G.coords[255][0], G.coords[255][1])]
    prof = WorkerProfile(max_detour=0.3)
    trip = plan_trip(G, F, s, NOON_IST, prof)
    f, c = trip["fastest"], trip["coolest"]
    assert c["distance_m"] <= f["distance_m"] * 1.3 + 1
    assert c["heat_dose"] <= f["heat_dose"]


def test_zero_detour_matches_fastest_length():
    s = [(G.coords[5][0], G.coords[5][1]), (G.coords[250][0], G.coords[250][1])]
    trip = plan_trip(G, F, s, NOON_IST, WorkerProfile(max_detour=0.0))
    assert trip["coolest"]["distance_m"] <= trip["fastest"]["distance_m"]


def test_multi_stop_optimisation_keeps_all_stops():
    pts = [G.coords[k] for k in (0, 200, 37, 120)]
    trip = plan_trip(G, F, pts, NOON_IST, WorkerProfile(), optimize=True)
    assert sorted(trip["order"]) == [0, 1, 2, 3]


def test_api_route_and_best_time():
    c = TestClient(app)
    a, b = G.coords[3], G.coords[240]
    body = {"stops": [{"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]}],
            "depart": NOON_IST.isoformat(), "weather": {"temp_c": 41, "humidity": 30}}
    r = c.post("/api/route", json=body)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["coolest"]["heat_dose"] <= j["fastest"]["heat_dose"]
    assert len(j["coolest"]["coords"]) > 2
    t = c.post("/api/best-time", json={**body, "hours": 12})
    assert t.status_code == 200 and t.json()["best"]["heat_dose"] <= max(s["heat_dose"] for s in t.json()["slots"])
    assert c.get("/api/config").json()["weather_source"] in ("simulated", "google")
