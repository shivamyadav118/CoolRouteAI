"""Heat-aware routing: Dijkstra on a heat-weighted cost, detour cap, multi-stop ordering, best departure time."""
from __future__ import annotations

import heapq
import itertools
from datetime import datetime, timedelta

from .graph import Graph
from .heat import (DOSE_THRESHOLD_C, RISK_ADVICE, EdgeState, HeatField, WorkerProfile, risk_level)

LAMBDAS = [0.0, 0.5, 1, 2, 4, 8, 16, 32]


def dijkstra(g: Graph, src: int, cost) -> tuple[dict[int, float], dict[int, tuple[int, int]]]:
    dist = {src: 0.0}
    prev: dict[int, tuple[int, int]] = {}
    pq = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist.get(u, float("inf")):
            continue
        for v, eid in g.adj.get(u, []):
            nd = d + cost(g.edges[eid])
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                prev[v] = (u, eid)
                heapq.heappush(pq, (nd, v))
    return dist, prev


def path_to(prev, src: int, dst: int) -> list[tuple[int, int]]:
    """List of (node_from, edge_id) steps from src to dst, empty if unreachable or src == dst."""
    steps: list[tuple[int, int]] = []
    cur = dst
    while cur != src:
        if cur not in prev:
            return []
        u, eid = prev[cur]
        steps.append((u, eid))
        cur = u
    steps.reverse()
    return steps


def make_cost(states: dict[int, EdgeState], lam: float, m: float):
    return lambda e: e.length * (1 + lam * m * states[e.id].load * 4)


def evaluate(g: Graph, steps, start_node: int, field: HeatField, depart: datetime, prof: WorkerProfile) -> dict:
    """Walk the path, advancing the clock, and accumulate length, time, heat dose and geometry."""
    t = depart
    coords = [g.coords[start_node]]
    dist = secs = dose = peak = sun_m = shade_m = 0.0
    segments = []
    node = start_node
    for _, eid in steps:
        e = g.edges[eid]
        nxt = e.b if e.a == node else e.a
        states, weather, _ = field.at(t)
        st = states[eid]
        dt = e.length / prof.speed
        teff = st.teff + prof.offset_c
        dose += max(0.0, teff - DOSE_THRESHOLD_C) * dt / 60
        peak = max(peak, teff)
        sun_m += e.length * st.sun
        shade_m += e.length * (1 - st.sun)
        dist += e.length
        secs += dt
        coords.append(g.coords[nxt])
        segments.append({"from": list(g.coords[node]), "to": list(g.coords[nxt]), "sun": st.sun,
                         "teff": round(teff, 1), "name": e.name, "length": round(e.length, 1)})
        t += timedelta(seconds=dt)
        node = nxt
    level = risk_level(peak, dose)
    return {
        "distance_m": round(dist), "duration_min": round(secs / 60, 1), "heat_dose": round(dose, 1),
        "peak_teff_c": round(peak, 1), "sun_exposed_pct": round(100 * sun_m / dist) if dist else 0,
        "risk": level, "advice": RISK_ADVICE[level], "coords": coords, "segments": segments,
        "arrival": t, "rest_stops": rest_stops(g, segments, dose),
    }


def rest_stops(g: Graph, segments: list[dict], total_dose: float, every: float = 60.0) -> list[dict]:
    """Suggest a shade break each time another `every` units of dose accumulate, at the shadiest nearby point."""
    stops, acc, next_mark = [], 0.0, every
    for i, s in enumerate(segments):
        acc += max(0.0, s["teff"] - DOSE_THRESHOLD_C) * s["length"] / 1.2 / 60
        if acc >= next_mark:
            window = segments[max(0, i - 3): i + 2]
            best = min(window, key=lambda w: w["sun"])
            stops.append({"lat": best["to"][0], "lon": best["to"][1], "sun": best["sun"]})
            next_mark += every
    return stops[:4]


def plan_leg(g: Graph, field: HeatField, a: int, b: int, depart: datetime, prof: WorkerProfile) -> dict:
    states, _, m = field.at(depart)
    d0, p0 = dijkstra(g, a, lambda e: e.length)
    if b not in d0:
        raise ValueError("No walkable path between these stops")
    fast_steps = path_to(p0, a, b)
    fast = evaluate(g, fast_steps, a, field, depart, prof)
    cap = fast["distance_m"] * (1 + prof.max_detour)

    best, best_lam = fast, 0.0
    for lam in LAMBDAS[1:]:
        _, p = dijkstra(g, a, make_cost(states, lam * prof.comfort, m))
        steps = path_to(p, a, b)
        cand = evaluate(g, steps, a, field, depart, prof)
        if cand["distance_m"] <= cap and (cand["heat_dose"], cand["distance_m"]) < (best["heat_dose"], best["distance_m"]):
            best, best_lam = cand, lam
    return {"fastest": fast, "coolest": best, "lambda": best_lam}


def order_stops(g: Graph, field: HeatField, nodes: list[int], depart: datetime, prof: WorkerProfile,
                round_trip: bool = False) -> list[int]:
    """Best visiting order (first stop fixed) by heat-weighted cost; exhaustive search up to 7 stops."""
    if len(nodes) <= 2 or len(nodes) > 7:
        return list(range(len(nodes)))
    states, _, m = field.at(depart)
    cost = make_cost(states, 2.0 * prof.comfort, m)
    mat = {}
    for i, n in enumerate(nodes):
        dist, _ = dijkstra(g, n, cost)
        for j, k in enumerate(nodes):
            mat[(i, j)] = dist.get(k, float("inf"))
    best, best_cost = list(range(len(nodes))), float("inf")
    for perm in itertools.permutations(range(1, len(nodes))):
        order = [0, *perm] + ([0] if round_trip else [])
        c = sum(mat[(order[i], order[i + 1])] for i in range(len(order) - 1))
        if c < best_cost:
            best, best_cost = order, c
    return best


def plan_trip(g: Graph, field: HeatField, stops: list[tuple[float, float]], depart: datetime,
              prof: WorkerProfile, optimize: bool = False, round_trip: bool = False) -> dict:
    nodes = [g.nearest_node(la, lo) for la, lo in stops]
    order = order_stops(g, field, nodes, depart, prof, round_trip) if optimize else list(range(len(nodes)))
    if optimize and round_trip and order[-1] != order[0]:
        order.append(order[0])
    seq = [nodes[i] for i in order]
    t_fast = t_cool = depart
    fast_legs, cool_legs = [], []
    for a, b in zip(seq, seq[1:]):
        if a == b:
            continue
        # both plans advance their own clock so later legs see the right sun position
        leg_f = plan_leg(g, field, a, b, t_fast, prof)["fastest"]
        leg_c = plan_leg(g, field, a, b, t_cool, prof)
        fast_legs.append(leg_f)
        cool_legs.append(leg_c["coolest"])
        t_fast, t_cool = leg_f["arrival"], leg_c["coolest"]["arrival"]
    return {"order": order, "fastest": _merge(fast_legs), "coolest": _merge(cool_legs)}


def _merge(legs: list[dict]) -> dict:
    if not legs:
        return {"distance_m": 0, "duration_min": 0, "heat_dose": 0, "peak_teff_c": 0, "sun_exposed_pct": 0,
                "risk": "low", "advice": RISK_ADVICE["low"], "coords": [], "segments": [], "rest_stops": [], "legs": 0}
    dist = sum(l["distance_m"] for l in legs)
    dose = sum(l["heat_dose"] for l in legs)
    peak = max(l["peak_teff_c"] for l in legs)
    sun = sum(l["sun_exposed_pct"] * l["distance_m"] for l in legs) / dist if dist else 0
    level = risk_level(peak, dose)
    coords = []
    for l in legs:
        coords.extend(l["coords"] if not coords else l["coords"][1:])
    return {
        "distance_m": dist, "duration_min": round(sum(l["duration_min"] for l in legs), 1),
        "heat_dose": round(dose, 1), "peak_teff_c": peak, "sun_exposed_pct": round(sun), "risk": level,
        "advice": RISK_ADVICE[level], "coords": coords, "segments": [s for l in legs for s in l["segments"]],
        "rest_stops": [r for l in legs for r in l["rest_stops"]][:4], "legs": len(legs),
        "arrival": legs[-1]["arrival"],
    }


def best_departure(g: Graph, field: HeatField, stops, day_start: datetime, hours: int, prof: WorkerProfile) -> list[dict]:
    """Coolest-route heat dose for each half hour in a window, so a worker can pick when to go."""
    out = []
    for k in range(hours * 2):
        t = day_start + timedelta(minutes=30 * k)
        trip = plan_trip(g, field, stops, t, prof)
        c = trip["coolest"]
        out.append({"depart": t.isoformat(), "heat_dose": c["heat_dose"], "risk": c["risk"],
                    "peak_teff_c": c["peak_teff_c"], "duration_min": c["duration_min"]})
    return out
