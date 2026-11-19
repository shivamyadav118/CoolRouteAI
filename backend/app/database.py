"""SQLite persistence layer for route history, real-time snapshots, and prediction data."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[1] / "coolroute.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def db():
    conn = get_conn()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS route_history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at  TEXT    NOT NULL,
            stops_json  TEXT    NOT NULL,
            depart      TEXT    NOT NULL,
            workload    TEXT    NOT NULL,
            acclimatized INTEGER NOT NULL,
            max_detour  REAL    NOT NULL,
            temp_c      REAL,
            humidity    REAL,
            uv          REAL,
            weather_source TEXT,
            fast_dist_m     INTEGER,
            fast_dur_min    REAL,
            fast_heat_dose  REAL,
            fast_risk       TEXT,
            cool_dist_m     INTEGER,
            cool_dur_min    REAL,
            cool_heat_dose  REAL,
            cool_risk       TEXT,
            cool_peak_teff  REAL,
            cool_sun_pct    INTEGER,
            heat_saved_pct  INTEGER,
            coords_json     TEXT,
            segments_json   TEXT
        );

        CREATE TABLE IF NOT EXISTS live_snapshots (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            captured_at TEXT    NOT NULL,
            lat         REAL    NOT NULL,
            lon         REAL    NOT NULL,
            temp_c      REAL,
            feels_c     REAL,
            humidity    REAL,
            uv          REAL,
            weather_source TEXT,
            sun_elev    REAL,
            sun_az      REAL,
            avg_heat_load REAL,
            hot_edges_pct REAL
        );

        CREATE TABLE IF NOT EXISTS traffic_snapshots (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            captured_at TEXT    NOT NULL,
            lat         REAL    NOT NULL,
            lon         REAL    NOT NULL,
            congestion_level TEXT,
            incidents_json   TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_rh_created ON route_history(created_at);
        CREATE INDEX IF NOT EXISTS idx_ls_captured ON live_snapshots(captured_at);
        """)


def save_route(
    stops: list,
    depart: str,
    workload: str,
    acclimatized: bool,
    max_detour: float,
    weather: dict,
    fastest: dict,
    coolest: dict,
    heat_saved_pct: int,
):
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute(
            """INSERT INTO route_history
            (created_at, stops_json, depart, workload, acclimatized, max_detour,
             temp_c, humidity, uv, weather_source,
             fast_dist_m, fast_dur_min, fast_heat_dose, fast_risk,
             cool_dist_m, cool_dur_min, cool_heat_dose, cool_risk,
             cool_peak_teff, cool_sun_pct, heat_saved_pct, coords_json, segments_json)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                now,
                json.dumps(stops),
                depart,
                workload,
                int(acclimatized),
                max_detour,
                weather.get("temp_c"),
                weather.get("humidity"),
                weather.get("uv"),
                weather.get("source"),
                fastest.get("distance_m"),
                fastest.get("duration_min"),
                fastest.get("heat_dose"),
                fastest.get("risk"),
                coolest.get("distance_m"),
                coolest.get("duration_min"),
                coolest.get("heat_dose"),
                coolest.get("risk"),
                coolest.get("peak_teff_c"),
                coolest.get("sun_exposed_pct"),
                heat_saved_pct,
                json.dumps(coolest.get("coords", [])),
                json.dumps(coolest.get("segments", [])[:20]),  # keep lightweight
            ),
        )


def save_live_snapshot(lat: float, lon: float, weather: dict, sun_elev: float, sun_az: float,
                       avg_heat_load: float, hot_edges_pct: float):
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute(
            """INSERT INTO live_snapshots
            (captured_at, lat, lon, temp_c, feels_c, humidity, uv, weather_source, sun_elev, sun_az, avg_heat_load, hot_edges_pct)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (now, lat, lon,
             weather.get("temp_c"), weather.get("feels_c"), weather.get("humidity"),
             weather.get("uv"), weather.get("source"),
             round(sun_elev, 2), round(sun_az, 2),
             round(avg_heat_load, 4), round(hot_edges_pct, 2)),
        )


def get_route_history(limit: int = 50) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM route_history ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_live_snapshots(hours: int = 24) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """SELECT * FROM live_snapshots
               WHERE captured_at >= datetime('now', ?)
               ORDER BY captured_at DESC""",
            (f"-{hours} hours",),
        ).fetchall()
    return [dict(r) for r in rows]


def get_prediction_data(hour_of_day: int) -> dict:
    """Aggregate historical heat snapshots for a given hour to predict conditions."""
    with db() as conn:
        row = conn.execute(
            """SELECT
                AVG(temp_c)       AS avg_temp,
                AVG(feels_c)      AS avg_feels,
                AVG(humidity)     AS avg_humidity,
                AVG(uv)           AS avg_uv,
                AVG(avg_heat_load) AS avg_heat_load,
                AVG(hot_edges_pct) AS avg_hot_pct,
                COUNT(*)          AS samples
               FROM live_snapshots
               WHERE CAST(strftime('%H', captured_at) AS INTEGER) = ?""",
            (hour_of_day,),
        ).fetchone()
        hourly = []
        for h in range(24):
            r2 = conn.execute(
                """SELECT AVG(avg_heat_load) AS load, AVG(temp_c) AS temp, COUNT(*) AS n
                   FROM live_snapshots
                   WHERE CAST(strftime('%H', captured_at) AS INTEGER) = ?""",
                (h,),
            ).fetchone()
            hourly.append({
                "hour": h,
                "avg_heat_load": round(r2["load"] or 0, 4),
                "avg_temp_c": round(r2["temp"] or 0, 1),
                "samples": r2["n"],
            })
    return {
        "current_hour": hour_of_day,
        "avg_temp_c": round(row["avg_temp"] or 0, 1),
        "avg_feels_c": round(row["avg_feels"] or 0, 1),
        "avg_humidity": round(row["avg_humidity"] or 0, 1),
        "avg_uv": round(row["avg_uv"] or 0, 1),
        "avg_heat_load": round(row["avg_heat_load"] or 0, 4),
        "avg_hot_pct": round(row["avg_hot_pct"] or 0, 1),
        "samples": row["samples"],
        "hourly_profile": hourly,
    }


def get_analytics() -> dict:
    """Summary analytics from all saved route data."""
    with db() as conn:
        totals = conn.execute("""
            SELECT COUNT(*) as total_routes,
                   AVG(cool_heat_dose) as avg_heat_dose,
                   AVG(heat_saved_pct) as avg_savings,
                   AVG(cool_dist_m) as avg_dist,
                   AVG(cool_dur_min) as avg_dur
            FROM route_history
        """).fetchone()
        risk_dist = conn.execute("""
            SELECT cool_risk, COUNT(*) as cnt
            FROM route_history GROUP BY cool_risk
        """).fetchall()
        hourly = conn.execute("""
            SELECT strftime('%H', depart) as hr, AVG(cool_heat_dose) as dose, COUNT(*) as cnt
            FROM route_history GROUP BY hr ORDER BY hr
        """).fetchall()
    return {
        "total_routes": totals["total_routes"],
        "avg_heat_dose": round(totals["avg_heat_dose"] or 0, 1),
        "avg_savings_pct": round(totals["avg_savings"] or 0, 1),
        "avg_distance_m": round(totals["avg_dist"] or 0),
        "avg_duration_min": round(totals["avg_dur"] or 0, 1),
        "risk_distribution": [{"risk": r["cool_risk"], "count": r["cnt"]} for r in risk_dist],
        "hourly_heat_profile": [{"hour": int(r["hr"]), "avg_dose": round(r["dose"], 1), "count": r["cnt"]} for r in hourly],
    }
