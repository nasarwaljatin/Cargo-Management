from decimal import Decimal as D

import pytest

from cargo import planning, pricing
from cargo.models import Mode, Service


def test_chargeable_weight_uses_volumetric_when_bulky():
    # 100x100x100 cm air = 166.67 kg volumetric > 50 kg actual, rounded up to 0.5 kg
    assert pricing.volumetric_kg(Mode.AIR, 100, 100, 100) == D("166.67")
    assert pricing.chargeable_kg(Mode.AIR, 50, 100, 100, 100) == D("167.0")
    # dense cargo: actual weight wins
    assert pricing.chargeable_kg(Mode.ROAD, 500, 50, 50, 50) == D("500")
    # sea: 1 m3 = 1000 kg, per-piece dims x pieces
    assert pricing.volumetric_kg(Mode.SEA, 100, 100, 100, pieces=2) == D("2000.00")


def test_quote_breakdown_adds_up():
    q = pricing.quote(Mode.ROAD, Service.STANDARD, 950, 420, 120, 80, 90, 2, 250000)
    amounts = sum(D(line["amount"]) for line in q.lines)
    assert amounts == q.total
    assert q.total == q.subtotal + q.tax
    assert q.tax == (q.subtotal * D("0.18")).quantize(D("0.01"))


def test_express_and_distance_cost_more():
    base = pricing.quote(Mode.AIR, Service.STANDARD, 500, 100, 30, 30, 30)  # above the minimum charge
    express = pricing.quote(Mode.AIR, Service.EXPRESS, 500, 100, 30, 30, 30)
    far = pricing.quote(Mode.AIR, Service.STANDARD, 2500, 100, 30, 30, 30)
    assert express.total > base.total and far.total > base.total


def test_minimum_charge():
    q = pricing.quote(Mode.SEA, Service.STANDARD, 100, 1, 10, 10, 10)
    assert D(q.lines[0]["amount"]) == pricing.RATE_CARDS[Mode.SEA].minimum


def test_quote_rejects_bad_input():
    with pytest.raises(ValueError):
        pricing.quote(Mode.ROAD, Service.STANDARD, 100, 0, 10, 10, 10)


EDGES = [planning.Edge(a, b, km, h) for a, b, km, h in [
    (1, 2, 100, 10), (2, 3, 100, 10), (1, 3, 250, 5), (3, 4, 50, 1), (2, 4, 400, 2),
]]


def test_shortest_route_by_distance_and_time():
    by_km = planning.shortest_route(EDGES, 1, 4, "distance")
    assert by_km.hubs == [1, 2, 3, 4] and by_km.distance_km == 250
    by_time = planning.shortest_route(EDGES, 1, 4, "time")
    assert by_time.hubs == [1, 3, 4] and by_time.transit_hours == 6
    assert planning.shortest_route(EDGES, 4, 1) is None
    assert planning.shortest_route(EDGES, 2, 2).hubs == [2]


def test_load_plan_respects_both_capacities_and_priority():
    parcels = [planning.Parcel(1, D(600), D(1)), planning.Parcel(2, D(100), D(8)),
               planning.Parcel(3, D(300), D(2), priority=1), planning.Parcel(4, D(200), D(1))]
    plan = planning.plan_load(parcels, D(1000), D(10))
    assert plan.weight_kg <= 1000 and plan.volume_m3 <= 10
    assert plan.loaded[0] == 3  # express first
    assert set(plan.loaded) | set(plan.left_behind) == {1, 2, 3, 4}


def test_tracking_numbers_have_valid_check_digit():
    for _ in range(200):
        t = planning.new_tracking_number()
        assert planning.valid_tracking_number(t)
        bad = t[:-1] + str((int(t[-1]) + 1) % 10)
        assert not planning.valid_tracking_number(bad)


def test_committed_ddl_matches_models():
    from cargo.ddl import SQL_DIR, ddl

    for name in ("postgresql", "mysql"):
        assert (SQL_DIR / f"schema.{name}.sql").read_text(encoding="utf-8") == ddl(name), \
            "run `python -m cargo.ddl` to regenerate the SQL schema"
