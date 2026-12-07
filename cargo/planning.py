"""Route planning, vehicle load planning and tracking-number generation (pure functions)."""
from __future__ import annotations

import heapq
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal


# ----------------------------------------------------------------- routing
@dataclass(frozen=True)
class Edge:
    origin: int
    dest: int
    distance_km: int
    transit_hours: int


@dataclass(frozen=True)
class Route:
    hubs: list[int]
    distance_km: int
    transit_hours: int


def shortest_route(edges: Iterable[Edge], origin: int, dest: int, metric: str = "distance") -> Route | None:
    """Dijkstra over the lane network. metric: 'distance' (km) or 'time' (hours).

    Ties are broken by the other metric, then by fewer hops, so results are deterministic.
    """
    if metric not in ("distance", "time"):
        raise ValueError("metric must be 'distance' or 'time'")
    graph: dict[int, list[Edge]] = {}
    for e in edges:
        graph.setdefault(e.origin, []).append(e)
    if origin == dest:
        return Route([origin], 0, 0)

    def cost(e: Edge) -> tuple[int, int]:
        return (e.distance_km, e.transit_hours) if metric == "distance" else (e.transit_hours, e.distance_km)

    best: dict[int, tuple] = {origin: (0, 0, 0)}
    prev: dict[int, Edge] = {}
    heap = [(0, 0, 0, origin)]
    while heap:
        c1, c2, hops, node = heapq.heappop(heap)
        if (c1, c2, hops) > best.get(node, (float("inf"),)):
            continue
        if node == dest:
            break
        for e in graph.get(node, []):
            a, b = cost(e)
            cand = (c1 + a, c2 + b, hops + 1)
            if cand < best.get(e.dest, (float("inf"),)):
                best[e.dest] = cand
                prev[e.dest] = e
                heapq.heappush(heap, (*cand, e.dest))
    if dest not in prev:
        return None
    path, dist, hours, node = [dest], 0, 0, dest
    while node != origin:
        e = prev[node]
        dist += e.distance_km
        hours += e.transit_hours
        node = e.origin
        path.append(node)
    return Route(list(reversed(path)), dist, hours)


# ------------------------------------------------------------- load planning
@dataclass(frozen=True)
class Parcel:
    id: int
    weight_kg: Decimal
    volume_m3: Decimal
    priority: int = 0  # higher loads first (e.g. express = 1)


@dataclass(frozen=True)
class LoadPlan:
    loaded: list[int]
    left_behind: list[int]
    weight_kg: Decimal
    volume_m3: Decimal
    weight_utilisation: float
    volume_utilisation: float


def plan_load(parcels: Iterable[Parcel], capacity_kg: Decimal, capacity_m3: Decimal,
              used_kg: Decimal = Decimal(0), used_m3: Decimal = Decimal(0)) -> LoadPlan:
    """Greedy two-dimensional knapsack: priority first, then 'first fit decreasing' by how much
    of the scarcer resource each parcel uses. Never exceeds either capacity."""
    parcels = list(parcels)

    def size(p: Parcel) -> float:
        return max(float(p.weight_kg / capacity_kg), float(p.volume_m3 / capacity_m3))

    order = sorted(parcels, key=lambda p: (-p.priority, -size(p), p.id))
    kg, m3 = Decimal(used_kg), Decimal(used_m3)
    loaded, left = [], []
    for p in order:
        if kg + p.weight_kg <= capacity_kg and m3 + p.volume_m3 <= capacity_m3:
            kg += p.weight_kg
            m3 += p.volume_m3
            loaded.append(p.id)
        else:
            left.append(p.id)
    return LoadPlan(loaded, left, kg, m3, round(float(kg / capacity_kg), 4), round(float(m3 / capacity_m3), 4))


# ----------------------------------------------------------- tracking numbers
def luhn_check_digit(digits: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return str((10 - total % 10) % 10)


def new_tracking_number(prefix: str = "CG") -> str:
    """e.g. CG4821937065 - 9 random digits plus a Luhn check digit, so typos are caught."""
    body = "".join(secrets.choice("0123456789") for _ in range(9))
    return f"{prefix}{body}{luhn_check_digit(body)}"


def valid_tracking_number(value: str, prefix: str = "CG") -> bool:
    if not value.startswith(prefix):
        return False
    digits = value[len(prefix):]
    return len(digits) == 10 and digits.isdigit() and luhn_check_digit(digits[:-1]) == digits[-1]
