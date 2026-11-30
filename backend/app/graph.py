"""Walking graph with per-edge heat-relevant attributes."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

M_PER_DEG_LAT = 111_320.0


@dataclass
class Edge:
    id: int
    a: int
    b: int
    length: float
    bearing: float
    width: float
    bldg_left: float
    bldg_right: float
    canopy: float
    lst: float
    name: str = ""


@dataclass
class Graph:
    center: tuple[float, float]
    coords: dict[int, tuple[float, float]] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    adj: dict[int, list[tuple[int, int]]] = field(default_factory=dict)

    def add_edge(self, e: Edge) -> None:
        self.edges.append(e)
        self.adj.setdefault(e.a, []).append((e.b, e.id))
        self.adj.setdefault(e.b, []).append((e.a, e.id))

    def nearest_node(self, lat: float, lon: float) -> int:
        best, best_d = -1, float("inf")
        for n, (la, lo) in self.coords.items():
            d = haversine(lat, lon, la, lo)
            if d < best_d:
                best, best_d = n, d
        return best

    def bbox(self) -> tuple[float, float, float, float]:
        lats = [c[0] for c in self.coords.values()]
        lons = [c[1] for c in self.coords.values()]
        return min(lats), min(lons), max(lats), max(lons)


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def build_demo_graph(center=(28.6315, 77.2167), n=16, spacing=85.0, seed=7) -> Graph:
    rng = random.Random(seed)
    g = Graph(center=center)
    m_per_deg_lon = M_PER_DEG_LAT * math.cos(math.radians(center[0]))
    half = (n - 1) / 2

    def node_id(i, j): return i * n + j

    for i in range(n):
        for j in range(n):
            lat = center[0] + (i - half) * spacing / M_PER_DEG_LAT
            lon = center[1] + (j - half) * spacing / m_per_deg_lon
            g.coords[node_id(i, j)] = (lat, lon)

    park        = (n * 0.15, n * 0.15, n * 0.42, n * 0.45)
    plaza       = (n * 0.55, n * 0.55, n * 0.85, n * 0.85)
    towers_rows = {int(n * 0.5)}
    wide_road_col = int(n * 0.3)

    def zone(i, j, box): return box[0] <= i <= box[2] and box[1] <= j <= box[3]

    eid = 0
    for i in range(n):
        for j in range(n):
            for di, dj in ((0, 1), (1, 0)):
                ni, nj = i + di, j + dj
                if ni >= n or nj >= n:
                    continue
                interior = 0 < i < n - 1 and 0 < j < n - 1
                if interior and rng.random() < 0.06:
                    continue
                a, b = node_id(i, j), node_id(ni, nj)
                (la, lo), (lb, lob) = g.coords[a], g.coords[b]
                mi, mj = i + di / 2, j + dj / 2

                width  = rng.choice([8, 10, 12, 14])
                bl     = rng.choice([0, 0, 6, 9, 12])
                br     = rng.choice([0, 0, 6, 9, 12])
                canopy = max(0.0, min(0.35, rng.gauss(0.12, 0.08)))
                lst    = max(0.0, min(1.0,  rng.gauss(0.5,  0.1)))
                name   = f"Street {i}-{j}" + ("E" if dj else "N")

                if zone(mi, mj, park):
                    canopy = min(0.95, rng.gauss(0.75, 0.1)); bl = br = 0
                    lst = max(0.0, rng.gauss(0.2, 0.06)); name = "Park path"
                if zone(mi, mj, plaza):
                    canopy = max(0.0, rng.gauss(0.03, 0.02)); bl = br = 0
                    width = 25; lst = min(1.0, rng.gauss(0.9, 0.05)); name = "Paved plaza"
                if di == 0 and i in towers_rows:
                    bl, br, width, name = 40, 40, 14, "Tower canyon"
                if di == 1 and j == wide_road_col:
                    bl = br = 0; width, canopy, lst, name = 30, 0.02, 0.95, "Wide avenue"

                g.add_edge(Edge(
                    id=eid, a=a, b=b, length=haversine(la, lo, lb, lob),
                    bearing=bearing(la, lo, lb, lob), width=float(width),
                    bldg_left=float(bl), bldg_right=float(br),
                    canopy=round(canopy, 3), lst=round(lst, 3), name=name,
                ))
                eid += 1
    return g


def load_osm_graph(place_bbox: tuple[float, float, float, float]) -> Graph:
    try:
        import osmnx as ox
    except ImportError as exc:
        raise RuntimeError("Install osmnx: pip install osmnx") from exc
    north, east, south, west = place_bbox[2], place_bbox[3], place_bbox[0], place_bbox[1]
    G = ox.graph_from_bbox((west, south, east, north), network_type="walk")
    center = ((south + north) / 2, (west + east) / 2)
    g = Graph(center=center)
    ids = {n: k for k, n in enumerate(G.nodes)}
    for n, data in G.nodes(data=True):
        g.coords[ids[n]] = (data["y"], data["x"])
    eid = 0
    for u, v, data in G.edges(data=True):
        if ids[u] > ids[v]:
            continue
        (la, lo), (lb, lob) = g.coords[ids[u]], g.coords[ids[v]]
        g.add_edge(Edge(eid, ids[u], ids[v], float(data.get("length", haversine(la, lo, lb, lob))),
                        bearing(la, lo, lb, lob), 10.0, 0.0, 0.0, 0.1, 0.5, str(data.get("name", ""))))
        eid += 1
    return g
