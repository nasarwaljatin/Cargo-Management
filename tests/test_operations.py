from decimal import Decimal as D

import pytest
from sqlalchemy import select

from cargo import services
from cargo.models import Invoice, Mode, Notification, Service, Status, TripStatus, Vehicle, VehicleStatus
from cargo.services import DomainError


def book(db, hub, origin="DEL", dest="BLR", mode=Mode.ROAD, weight=400, dims=(100, 80, 90), pieces=1,
         service=Service.STANDARD, customer=1):
    return services.book_shipment(db, "test", customer, hub(origin), hub(dest), mode, service, "Parts",
                                  weight, *dims, pieces, 10000)


def receive(db, s):
    services.update_status(db, "test", s.id, Status.PICKED_UP)
    return services.update_status(db, "test", s.id, Status.AT_HUB)


def vehicle(db, reg):
    return db.scalar(select(Vehicle).where(Vehicle.reg_no == reg))


def test_booking_plans_route_and_invoices(db, hub):
    s = book(db, hub)
    assert s.route[0] == hub("DEL") and s.route[-1] == hub("BLR")
    inv = db.scalar(select(Invoice).where(Invoice.shipment_id == s.id))
    assert inv.total > 0 and not inv.paid
    assert s.events[0].status == Status.BOOKED
    assert db.scalar(select(Notification).where(Notification.shipment_id == s.id)) is not None


def test_no_route_for_mode(db, hub):
    with pytest.raises(DomainError, match="No sea route"):
        book(db, hub, "DEL", "BLR", mode=Mode.SEA)


def test_lifecycle_rules(db, hub):
    s = book(db, hub)
    with pytest.raises(DomainError):
        services.update_status(db, "t", s.id, Status.DELIVERED)
    receive(db, s)
    with pytest.raises(DomainError, match="trip departure"):
        services.update_status(db, "t", s.id, Status.IN_TRANSIT)
    with pytest.raises(DomainError, match="destination"):
        services.update_status(db, "t", s.id, Status.OUT_FOR_DELIVERY)
    with pytest.raises(DomainError, match="Customs"):
        b = book(db, hub, "BLR", "MAA")
        receive(db, b)
        services.update_status(db, "t", b.id, Status.CUSTOMS_HOLD)


def test_end_to_end_multi_leg_delivery(db, hub):
    s = book(db, hub, "DEL", "BOM")  # road route DEL -> AMD -> BOM
    assert s.route == [hub("DEL"), hub("AMD"), hub("BOM")]
    receive(db, s)
    truck = vehicle(db, "DL01-TRK-1001")
    leg1 = services.create_trip(db, "t", truck.id, hub("AMD"))
    services.assign_to_trip(db, "t", leg1.id, [s.id])
    services.depart_trip(db, "t", leg1.id)
    assert s.status == Status.IN_TRANSIT and truck.status == VehicleStatus.IN_SERVICE
    services.arrive_trip(db, "t", leg1.id)
    assert s.status == Status.AT_HUB and s.current_hub_id == hub("AMD") and s.trip_id is None
    assert truck.current_hub_id == hub("AMD") and truck.status == VehicleStatus.AVAILABLE
    leg2 = services.create_trip(db, "t", truck.id, hub("BOM"))
    services.assign_to_trip(db, "t", leg2.id, [s.id])
    services.depart_trip(db, "t", leg2.id)
    services.arrive_trip(db, "t", leg2.id)
    services.update_status(db, "t", s.id, Status.OUT_FOR_DELIVERY)
    services.update_status(db, "t", s.id, Status.DELIVERED, "Signed by R. Shah")
    assert s.delivered_at is not None
    assert [e.status for e in s.events][-3:] == [Status.AT_HUB, Status.OUT_FOR_DELIVERY, Status.DELIVERED]


def test_trip_eligibility_and_capacity(db, hub):
    truck = vehicle(db, "KA03-TRK-3001")  # 7500 kg / 38 m3 at BLR
    a = book(db, hub, "BLR", "MAA", weight=5000, dims=(200, 200, 200))
    b = book(db, hub, "BLR", "MAA", weight=3000, dims=(100, 100, 100))
    wrong_dir = book(db, hub, "BLR", "HYD", weight=10)
    for s in (a, b, wrong_dir):
        receive(db, s)
    trip = services.create_trip(db, "t", truck.id, hub("MAA"))
    with pytest.raises(DomainError, match="along its route"):
        services.assign_to_trip(db, "t", trip.id, [wrong_dir.id])
    with pytest.raises(DomainError, match="capacity"):
        services.assign_to_trip(db, "t", trip.id, [a.id, b.id])
    assert trip.shipments == []  # all-or-nothing
    plan = services.suggest_load(db, trip.id)
    assert plan.weight_kg <= D(7500) and len(plan.loaded) == 1
    with pytest.raises(DomainError, match="already has a planned trip"):
        services.create_trip(db, "t", truck.id, hub("MAA"))


def test_mode_mismatch(db, hub):
    s = book(db, hub, "DEL", "BOM", mode=Mode.AIR, weight=50, dims=(50, 50, 50))
    receive(db, s)
    trip = services.create_trip(db, "t", vehicle(db, "DL01-TRK-1001").id, hub("AMD"))
    with pytest.raises(DomainError, match="booked for air"):
        services.assign_to_trip(db, "t", trip.id, [s.id])


def test_customs_hold_and_release(db, hub):
    s = book(db, hub, "BOM", "DXB", mode=Mode.AIR, weight=40, dims=(40, 40, 40), customer=2)
    receive(db, s)
    services.update_status(db, "t", s.id, Status.CUSTOMS_HOLD, "Document check")
    plane = vehicle(db, "AI-FRT-737A")
    trip = services.create_trip(db, "t", plane.id, hub("DXB"))
    with pytest.raises(DomainError, match="status is customs_hold"):
        services.assign_to_trip(db, "t", trip.id, [s.id])
    services.update_status(db, "t", s.id, Status.CUSTOMS_CLEARED)
    services.assign_to_trip(db, "t", trip.id, [s.id])
    m = services.manifest(db, trip.id)
    assert m["totals"]["shipments"] == 1 and m["route"] == ["BOM", "DXB"]
    csv_text = services.manifest_csv(db, trip.id)
    assert s.tracking_no in csv_text and csv_text.startswith("# Freight manifest")


def test_warehouse_best_fit_and_auto_release(db, hub):
    s1 = book(db, hub, "DEL", "BOM", weight=100, dims=(100, 100, 100))      # 1 m3
    s2 = book(db, hub, "DEL", "BOM", weight=1500, dims=(300, 200, 200))     # 12 m3 - fills an A bin
    for s in (s1, s2):
        receive(db, s)
    a1 = services.check_in(db, "t", 1, s1.id, zone="general")
    assert a1.bin.code in ("A-01", "A-02")
    a2 = services.check_in(db, "t", 1, s2.id, zone="general")
    assert a2.bin.code != a1.bin.code  # the bin holding s1 has only 11 m3 left
    with pytest.raises(DomainError, match="already in a bin"):
        services.check_in(db, "t", 1, s1.id)
    occ = services.warehouse_occupancy(db, 1)
    assert sum(len(b["shipments"]) for b in occ["bins"]) == 2
    trip = services.create_trip(db, "t", vehicle(db, "DL01-TRK-1002").id, hub("AMD"))
    services.assign_to_trip(db, "t", trip.id, [s1.id])
    services.depart_trip(db, "t", trip.id)
    occ = services.warehouse_occupancy(db, 1)
    assert sum(len(b["shipments"]) for b in occ["bins"]) == 1  # s1 left the warehouse


def test_check_in_requires_presence_at_hub(db, hub):
    s = book(db, hub, "BOM", "BLR")
    with pytest.raises(DomainError, match="not at this warehouse"):
        services.check_in(db, "t", 1, s.id)


def test_payment_and_cancellation(db, hub):
    s = book(db, hub)
    inv = db.scalar(select(Invoice).where(Invoice.shipment_id == s.id))
    services.pay_invoice(db, "t", inv.id)
    with pytest.raises(DomainError, match="already paid"):
        services.pay_invoice(db, "t", inv.id)
    with pytest.raises(DomainError, match="Paid shipments cannot be cancelled"):
        services.update_status(db, "t", s.id, Status.CANCELLED)
    other = book(db, hub)
    services.update_status(db, "t", other.id, Status.CANCELLED)
    d = services.dashboard(db)
    assert D(d["revenue_collected"]) == inv.total
    assert D(d["revenue_outstanding"]) == 0  # cancelled shipment is not outstanding


def test_cancel_trip_frees_shipments(db, hub):
    s = book(db, hub, "DEL", "BOM")
    receive(db, s)
    trip = services.create_trip(db, "t", vehicle(db, "DL01-TRK-1001").id, hub("AMD"))
    services.assign_to_trip(db, "t", trip.id, [s.id])
    services.cancel_trip(db, "t", trip.id)
    assert s.trip_id is None and trip.status == TripStatus.CANCELLED
