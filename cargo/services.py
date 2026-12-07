"""Application services: booking, lifecycle, dispatch, warehousing, billing, manifests."""
from __future__ import annotations

import csv
import datetime as dt
import io
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import planning, pricing
from .models import (
    AuditLog,
    BinAllocation,
    Customer,
    Hub,
    Invoice,
    Lane,
    Mode,
    Notification,
    Service,
    Shipment,
    Status,
    TrackingEvent,
    Trip,
    TripStatus,
    Vehicle,
    VehicleStatus,
    Warehouse,
    now,
)


class DomainError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _get(db: Session, model, pk: int, label: str):
    obj = db.get(model, pk)
    if obj is None:
        raise DomainError(f"{label} {pk} not found", 404)
    return obj


def audit(db: Session, actor: str, action: str, entity: str, entity_id: int, detail: str | None = None) -> None:
    db.add(AuditLog(actor=actor, action=action, entity=entity, entity_id=entity_id, detail=detail))


# ------------------------------------------------------------------ network
def edges(db: Session, mode: Mode | None = None) -> list[planning.Edge]:
    q = select(Lane)
    if mode is not None:
        q = q.where(Lane.mode == mode)
    return [planning.Edge(lane.origin_id, lane.dest_id, lane.distance_km, lane.transit_hours) for lane in db.scalars(q)]


def plan_route(db: Session, origin_id: int, dest_id: int, mode: Mode | None, metric: str = "distance"):
    _get(db, Hub, origin_id, "Hub")
    _get(db, Hub, dest_id, "Hub")
    route = planning.shortest_route(edges(db, mode), origin_id, dest_id, metric)
    if route is None:
        kind = f"{mode.value} " if mode else ""
        raise DomainError(f"No {kind}route between hubs {origin_id} and {dest_id}", 422)
    return route


# ---------------------------------------------------------------- quotation
def quote(db: Session, origin_id: int, dest_id: int, mode: Mode, service: Service, weight_kg, length_cm,
          width_cm, height_cm, pieces: int = 1, declared_value=Decimal(0)) -> tuple[pricing.Quote, planning.Route]:
    route = plan_route(db, origin_id, dest_id, mode)
    try:
        q = pricing.quote(mode, service, route.distance_km, weight_kg, length_cm, width_cm, height_cm,
                          pieces, declared_value)
    except ValueError as exc:
        raise DomainError(str(exc), 422) from exc
    return q, route


# ------------------------------------------------------------------ booking
def _next_invoice_number(db: Session) -> str:
    n = (db.scalar(select(func.count(Invoice.id))) or 0) + 1
    return f"INV-{dt.date.today().year}-{n:06d}"


def book_shipment(db: Session, actor: str, customer_id: int, origin_id: int, dest_id: int, mode: Mode,
                  service: Service, description: str, weight_kg, length_cm, width_cm, height_cm,
                  pieces: int = 1, declared_value=Decimal(0)) -> Shipment:
    _get(db, Customer, customer_id, "Customer")
    if origin_id == dest_id:
        raise DomainError("Origin and destination must differ", 422)
    q, route = quote(db, origin_id, dest_id, mode, service, weight_kg, length_cm, width_cm, height_cm,
                     pieces, declared_value)
    tracking = planning.new_tracking_number()
    while db.scalar(select(Shipment.id).where(Shipment.tracking_no == tracking)) is not None:
        tracking = planning.new_tracking_number()
    s = Shipment(
        tracking_no=tracking, customer_id=customer_id, origin_hub_id=origin_id, dest_hub_id=dest_id,
        mode=mode, service=service, description=description, pieces=pieces, weight_kg=Decimal(weight_kg),
        length_cm=Decimal(length_cm), width_cm=Decimal(width_cm), height_cm=Decimal(height_cm),
        declared_value=Decimal(declared_value), chargeable_kg=q.chargeable_kg, route=route.hubs,
        status=Status.BOOKED,
    )
    db.add(s)
    db.flush()
    db.add(TrackingEvent(shipment_id=s.id, status=Status.BOOKED, hub_id=origin_id, actor=actor,
                         note=f"Booked {mode.value}/{service.value}, route {len(route.hubs) - 1} leg(s)"))
    db.add(Invoice(number=_next_invoice_number(db), shipment_id=s.id, lines=q.lines,
                   subtotal=q.subtotal, tax=q.tax, total=q.total))
    _notify(db, s, f"Shipment {s.tracking_no} booked. Total charges {q.total}.")
    audit(db, actor, "book", "shipment", s.id, s.tracking_no)
    db.commit()
    return s


# ---------------------------------------------------------------- lifecycle
TRANSITIONS: dict[Status, set[Status]] = {
    Status.BOOKED: {Status.PICKED_UP, Status.CANCELLED},
    Status.PICKED_UP: {Status.AT_HUB, Status.EXCEPTION},
    Status.AT_HUB: {Status.IN_TRANSIT, Status.CUSTOMS_HOLD, Status.OUT_FOR_DELIVERY, Status.EXCEPTION},
    Status.IN_TRANSIT: {Status.AT_HUB, Status.EXCEPTION},
    Status.CUSTOMS_HOLD: {Status.CUSTOMS_CLEARED, Status.RETURNED},
    Status.CUSTOMS_CLEARED: {Status.IN_TRANSIT, Status.OUT_FOR_DELIVERY, Status.EXCEPTION},
    Status.OUT_FOR_DELIVERY: {Status.DELIVERED, Status.EXCEPTION},
    Status.EXCEPTION: {Status.AT_HUB, Status.RETURNED},
    Status.DELIVERED: set(),
    Status.RETURNED: set(),
    Status.CANCELLED: set(),
}
# Moves that only the dispatch module performs (a vehicle must carry the shipment)
DISPATCH_ONLY = {(Status.AT_HUB, Status.IN_TRANSIT), (Status.CUSTOMS_CLEARED, Status.IN_TRANSIT),
                 (Status.IN_TRANSIT, Status.AT_HUB)}
DISPATCHABLE = {Status.AT_HUB, Status.CUSTOMS_CLEARED}

_MESSAGES = {
    Status.PICKED_UP: "has been picked up",
    Status.AT_HUB: "arrived at {hub}",
    Status.IN_TRANSIT: "is in transit from {hub}",
    Status.CUSTOMS_HOLD: "is held for customs inspection at {hub}",
    Status.CUSTOMS_CLEARED: "cleared customs at {hub}",
    Status.OUT_FOR_DELIVERY: "is out for delivery",
    Status.DELIVERED: "was delivered",
    Status.EXCEPTION: "has a delivery exception",
    Status.RETURNED: "is being returned to the shipper",
    Status.CANCELLED: "was cancelled",
}


def _notify(db: Session, s: Shipment, message: str) -> None:
    db.add(Notification(customer_id=s.customer_id, shipment_id=s.id, message=message))


def _record(db: Session, s: Shipment, status: Status, actor: str, hub_id: int | None, note: str | None) -> None:
    s.status = status
    db.add(TrackingEvent(shipment_id=s.id, status=status, hub_id=hub_id, actor=actor, note=note))
    hub = db.get(Hub, hub_id) if hub_id else None
    msg = _MESSAGES.get(status, status.value).format(hub=hub.name if hub else "hub")
    _notify(db, s, f"Shipment {s.tracking_no} {msg}." + (f" {note}" if note else ""))


def update_status(db: Session, actor: str, shipment_id: int, new: Status, note: str | None = None,
                  _internal: bool = False) -> Shipment:
    s = _get(db, Shipment, shipment_id, "Shipment")
    if new not in TRANSITIONS[s.status]:
        raise DomainError(f"Cannot move shipment from {s.status.value} to {new.value}", 409)
    if (s.status, new) in DISPATCH_ONLY and not _internal:
        raise DomainError("Use trip departure/arrival to move shipments between hubs", 409)

    hub_id = s.current_hub_id
    if new == Status.AT_HUB and s.status == Status.PICKED_UP:
        hub_id = s.origin_hub_id
    if new == Status.OUT_FOR_DELIVERY and s.current_hub_id != s.dest_hub_id:
        raise DomainError("Shipment is not at its destination hub yet", 409)
    if new == Status.CUSTOMS_HOLD and not (s.current_hub and s.current_hub.customs_point):
        raise DomainError("Customs holds only apply at customs points", 409)
    if new == Status.CANCELLED:
        inv = db.scalar(select(Invoice).where(Invoice.shipment_id == s.id))
        if inv is not None and inv.paid:
            raise DomainError("Paid shipments cannot be cancelled; raise a return instead", 409)
    if new in (Status.OUT_FOR_DELIVERY, Status.RETURNED, Status.IN_TRANSIT):
        _release_bin(db, s)
    s.current_hub_id = hub_id
    if new == Status.DELIVERED:
        s.delivered_at = now()
        s.current_hub_id = None
    _record(db, s, new, actor, hub_id, note)
    audit(db, actor, "status", "shipment", s.id, new.value)
    db.commit()
    return s


# ----------------------------------------------------------------- dispatch
def _next_trip_code(db: Session) -> str:
    n = (db.scalar(select(func.count(Trip.id))) or 0) + 1
    return f"TRP-{n:05d}"


def create_trip(db: Session, actor: str, vehicle_id: int, dest_id: int, metric: str = "distance") -> Trip:
    v = _get(db, Vehicle, vehicle_id, "Vehicle")
    if v.status != VehicleStatus.AVAILABLE:
        raise DomainError(f"Vehicle {v.reg_no} is {v.status.value}", 409)
    if db.scalar(select(Trip.id).where(Trip.vehicle_id == v.id, Trip.status == TripStatus.PLANNED)):
        raise DomainError(f"Vehicle {v.reg_no} already has a planned trip", 409)
    route = plan_route(db, v.current_hub_id, dest_id, v.mode)
    trip = Trip(code=_next_trip_code(db), vehicle_id=v.id, origin_hub_id=v.current_hub_id, dest_hub_id=dest_id,
                route=route.hubs, distance_km=route.distance_km, planned_hours=route.transit_hours)
    db.add(trip)
    db.flush()
    audit(db, actor, "create", "trip", trip.id, f"{trip.code} via {route.hubs}")
    db.commit()
    return trip


def _trip_load(trip: Trip) -> tuple[Decimal, Decimal]:
    kg = sum((s.weight_kg for s in trip.shipments), Decimal(0))
    m3 = sum((s.volume_m3 for s in trip.shipments), Decimal(0))
    return kg, m3


def _eligible(s: Shipment, trip: Trip) -> str | None:
    """None if the shipment can ride on this trip, else the reason it cannot."""
    if s.status not in DISPATCHABLE:
        return f"status is {s.status.value}"
    if s.trip_id is not None:
        return "already assigned to a trip"
    if s.mode != trip.vehicle.mode:
        return f"booked for {s.mode.value}, vehicle is {trip.vehicle.mode.value}"
    if s.current_hub_id != trip.origin_hub_id:
        return "not at the trip's origin hub"
    route = s.route or []
    if s.current_hub_id not in route or trip.dest_hub_id not in route[route.index(s.current_hub_id) + 1:]:
        return "trip does not move it along its route"
    return None


def candidate_shipments(db: Session, trip: Trip) -> list[Shipment]:
    q = select(Shipment).where(Shipment.current_hub_id == trip.origin_hub_id, Shipment.trip_id.is_(None),
                               Shipment.status.in_(DISPATCHABLE))
    return [s for s in db.scalars(q.order_by(Shipment.id)) if _eligible(s, trip) is None]


def suggest_load(db: Session, trip_id: int) -> planning.LoadPlan:
    trip = _get(db, Trip, trip_id, "Trip")
    kg, m3 = _trip_load(trip)
    parcels = [planning.Parcel(s.id, s.weight_kg, s.volume_m3, 1 if s.service == Service.EXPRESS else 0)
               for s in candidate_shipments(db, trip)]
    return planning.plan_load(parcels, trip.vehicle.capacity_kg, trip.vehicle.capacity_m3, kg, m3)


def assign_to_trip(db: Session, actor: str, trip_id: int, shipment_ids: list[int]) -> Trip:
    trip = _get(db, Trip, trip_id, "Trip")
    if trip.status != TripStatus.PLANNED:
        raise DomainError("Shipments can only be added to planned trips", 409)
    kg, m3 = _trip_load(trip)
    for sid in shipment_ids:
        s = _get(db, Shipment, sid, "Shipment")
        reason = _eligible(s, trip)
        if reason:
            raise DomainError(f"{s.tracking_no}: {reason}", 409)
        kg += s.weight_kg
        m3 += s.volume_m3
        if kg > trip.vehicle.capacity_kg or m3 > trip.vehicle.capacity_m3:
            raise DomainError(f"{s.tracking_no}: exceeds vehicle capacity "
                              f"({trip.vehicle.capacity_kg} kg / {trip.vehicle.capacity_m3} m3)", 409)
        s.trip_id = trip.id
    audit(db, actor, "assign", "trip", trip.id, ",".join(map(str, shipment_ids)))
    db.commit()
    db.refresh(trip)
    return trip


def unassign_from_trip(db: Session, actor: str, trip_id: int, shipment_id: int) -> Trip:
    trip = _get(db, Trip, trip_id, "Trip")
    s = _get(db, Shipment, shipment_id, "Shipment")
    if trip.status != TripStatus.PLANNED or s.trip_id != trip.id:
        raise DomainError("Shipment is not on this planned trip", 409)
    s.trip_id = None
    audit(db, actor, "unassign", "trip", trip.id, str(shipment_id))
    db.commit()
    db.refresh(trip)
    return trip


def depart_trip(db: Session, actor: str, trip_id: int) -> Trip:
    trip = _get(db, Trip, trip_id, "Trip")
    if trip.status != TripStatus.PLANNED:
        raise DomainError(f"Trip is {trip.status.value}", 409)
    if not trip.shipments:
        raise DomainError("Trip has no shipments", 409)
    trip.status = TripStatus.DEPARTED
    trip.departed_at = now()
    trip.vehicle.status = VehicleStatus.IN_SERVICE
    for s in trip.shipments:
        _release_bin(db, s)
        _record(db, s, Status.IN_TRANSIT, actor, trip.origin_hub_id, f"On {trip.code} ({trip.vehicle.reg_no})")
    audit(db, actor, "depart", "trip", trip.id)
    db.commit()
    return trip


def arrive_trip(db: Session, actor: str, trip_id: int) -> Trip:
    trip = _get(db, Trip, trip_id, "Trip")
    if trip.status != TripStatus.DEPARTED:
        raise DomainError(f"Trip is {trip.status.value}", 409)
    trip.status = TripStatus.ARRIVED
    trip.arrived_at = now()
    trip.vehicle.status = VehicleStatus.AVAILABLE
    trip.vehicle.current_hub_id = trip.dest_hub_id
    for s in list(trip.shipments):
        s.current_hub_id = trip.dest_hub_id
        s.trip_id = None
        _record(db, s, Status.AT_HUB, actor, trip.dest_hub_id, f"Unloaded from {trip.code}")
    audit(db, actor, "arrive", "trip", trip.id)
    db.commit()
    return trip


def cancel_trip(db: Session, actor: str, trip_id: int) -> Trip:
    trip = _get(db, Trip, trip_id, "Trip")
    if trip.status != TripStatus.PLANNED:
        raise DomainError("Only planned trips can be cancelled", 409)
    for s in list(trip.shipments):
        s.trip_id = None
    trip.status = TripStatus.CANCELLED
    audit(db, actor, "cancel", "trip", trip.id)
    db.commit()
    return trip


def manifest(db: Session, trip_id: int) -> dict:
    trip = _get(db, Trip, trip_id, "Trip")
    hubs = {h.id: h for h in db.scalars(select(Hub))}
    rows = [{
        "tracking_no": s.tracking_no, "shipper": s.customer.name, "description": s.description,
        "pieces": s.pieces, "weight_kg": str(s.weight_kg), "volume_m3": str(s.volume_m3),
        "origin": hubs[s.origin_hub_id].code, "destination": hubs[s.dest_hub_id].code,
        "service": s.service.value, "declared_value": str(s.declared_value),
    } for s in sorted(trip.shipments, key=lambda x: x.tracking_no)]
    kg, m3 = _trip_load(trip)
    return {
        "trip": trip.code, "vehicle": trip.vehicle.reg_no, "mode": trip.vehicle.mode.value,
        "status": trip.status.value, "route": [hubs[h].code for h in trip.route],
        "distance_km": trip.distance_km, "planned_hours": trip.planned_hours,
        "totals": {"shipments": len(rows), "pieces": sum(r["pieces"] for r in rows), "weight_kg": str(kg),
                   "volume_m3": str(m3),
                   "weight_utilisation_pct": round(float(kg / trip.vehicle.capacity_kg) * 100, 1),
                   "volume_utilisation_pct": round(float(m3 / trip.vehicle.capacity_m3) * 100, 1)},
        "shipments": rows,
    }


def manifest_csv(db: Session, trip_id: int) -> str:
    m = manifest(db, trip_id)
    out = io.StringIO()
    out.write(f"# Freight manifest {m['trip']} | vehicle {m['vehicle']} | {' > '.join(m['route'])}\n")
    fields = ["tracking_no", "shipper", "description", "pieces", "weight_kg", "volume_m3",
              "origin", "destination", "service", "declared_value"]
    w = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    w.writerows(m["shipments"])
    t = m["totals"]
    out.write(f"# TOTAL,{t['shipments']} shipments,,{t['pieces']},{t['weight_kg']},{t['volume_m3']}\n")
    return out.getvalue()


# ---------------------------------------------------------------- warehouse
def _bin_usage(db: Session, bin_id: int) -> tuple[Decimal, Decimal]:
    allocs = db.scalars(select(BinAllocation).where(BinAllocation.bin_id == bin_id,
                                                    BinAllocation.checked_out_at.is_(None)))
    kg, m3 = Decimal(0), Decimal(0)
    for a in allocs:
        kg += a.shipment.weight_kg
        m3 += a.shipment.volume_m3
    return kg, m3


def _open_allocation(db: Session, shipment_id: int) -> BinAllocation | None:
    return db.scalar(select(BinAllocation).where(BinAllocation.shipment_id == shipment_id,
                                                 BinAllocation.checked_out_at.is_(None)))


def _release_bin(db: Session, s: Shipment) -> None:
    alloc = _open_allocation(db, s.id)
    if alloc is not None:
        alloc.checked_out_at = now()


def check_in(db: Session, actor: str, warehouse_id: int, shipment_id: int, zone: str | None = None) -> BinAllocation:
    """Best-fit allocation: the bin with the least free volume that still fits the shipment."""
    wh = _get(db, Warehouse, warehouse_id, "Warehouse")
    s = _get(db, Shipment, shipment_id, "Shipment")
    if s.current_hub_id != wh.hub_id or s.status not in (Status.AT_HUB, Status.CUSTOMS_HOLD,
                                                         Status.CUSTOMS_CLEARED, Status.EXCEPTION):
        raise DomainError("Shipment is not at this warehouse's hub", 409)
    if _open_allocation(db, s.id):
        raise DomainError("Shipment is already in a bin", 409)
    best, best_free = None, None
    for b in wh.bins:
        if zone and b.zone != zone:
            continue
        kg, m3 = _bin_usage(db, b.id)
        free_m3, free_kg = b.capacity_m3 - m3, b.capacity_kg - kg
        if free_m3 >= s.volume_m3 and free_kg >= s.weight_kg and (best_free is None or free_m3 < best_free):
            best, best_free = b, free_m3
    if best is None:
        raise DomainError("No bin with enough free capacity" + (f" in zone '{zone}'" if zone else ""), 409)
    alloc = BinAllocation(bin_id=best.id, shipment_id=s.id)
    db.add(alloc)
    audit(db, actor, "check_in", "shipment", s.id, f"{wh.name}/{best.code}")
    db.commit()
    return alloc


def check_out(db: Session, actor: str, shipment_id: int) -> BinAllocation:
    alloc = _open_allocation(db, shipment_id)
    if alloc is None:
        raise DomainError("Shipment is not in any bin", 409)
    alloc.checked_out_at = now()
    audit(db, actor, "check_out", "shipment", shipment_id, alloc.bin.code)
    db.commit()
    return alloc


def warehouse_occupancy(db: Session, warehouse_id: int) -> dict:
    wh = _get(db, Warehouse, warehouse_id, "Warehouse")
    bins = []
    for b in wh.bins:
        kg, m3 = _bin_usage(db, b.id)
        items = db.scalars(select(BinAllocation).where(BinAllocation.bin_id == b.id,
                                                       BinAllocation.checked_out_at.is_(None))).all()
        bins.append({"bin": b.code, "zone": b.zone, "capacity_kg": str(b.capacity_kg),
                     "capacity_m3": str(b.capacity_m3), "used_kg": str(kg.quantize(Decimal("0.01"))),
                     "used_m3": str(m3.quantize(Decimal("0.001"))),
                     "utilisation_pct": round(float(m3 / b.capacity_m3) * 100, 1),
                     "shipments": [a.shipment.tracking_no for a in items]})
    cap = sum((b.capacity_m3 for b in wh.bins), Decimal(0))
    used = sum((Decimal(b["used_m3"]) for b in bins), Decimal(0))
    return {"warehouse": wh.name, "hub": wh.hub.code, "bins": bins,
            "utilisation_pct": round(float(used / cap) * 100, 1) if cap else 0.0}


# ------------------------------------------------------------------ billing
def pay_invoice(db: Session, actor: str, invoice_id: int) -> Invoice:
    inv = _get(db, Invoice, invoice_id, "Invoice")
    if inv.paid:
        raise DomainError("Invoice already paid", 409)
    if inv.shipment.status == Status.CANCELLED:
        raise DomainError("Shipment was cancelled", 409)
    inv.paid = True
    inv.paid_at = now()
    audit(db, actor, "pay", "invoice", inv.id, inv.number)
    db.commit()
    return inv


# ------------------------------------------------------------------ reports
def dashboard(db: Session) -> dict:
    by_status = dict(db.execute(select(Shipment.status, func.count()).group_by(Shipment.status)).all())
    paid = db.scalar(select(func.coalesce(func.sum(Invoice.total), 0)).where(Invoice.paid.is_(True)))
    outstanding = db.scalar(select(func.coalesce(func.sum(Invoice.total), 0)).join(Shipment)
                            .where(Invoice.paid.is_(False), Shipment.status != Status.CANCELLED))
    delivered = db.scalars(select(Shipment).where(Shipment.status == Status.DELIVERED)).all()
    return {
        "shipments_by_status": {k.value: v for k, v in by_status.items()},
        "active_trips": db.scalar(select(func.count(Trip.id)).where(Trip.status == TripStatus.DEPARTED)),
        "vehicles_available": db.scalar(select(func.count(Vehicle.id))
                                        .where(Vehicle.status == VehicleStatus.AVAILABLE)),
        "revenue_collected": str(Decimal(str(paid)).quantize(Decimal("0.01"))),
        "revenue_outstanding": str(Decimal(str(outstanding)).quantize(Decimal("0.01"))),
        "delivered": len(delivered),
    }

