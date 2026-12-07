"""REST API.  Run: uvicorn cargo.main:app --reload   then open http://127.0.0.1:8000"""
from __future__ import annotations

import datetime as dt
import os
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import planning, services
from .db import Base, SessionLocal, engine, get_db
from .models import (
    AuditLog,
    Customer,
    Hub,
    Invoice,
    Lane,
    Mode,
    Notification,
    Role,
    Service,
    Shipment,
    Status,
    Trip,
    TripStatus,
    User,
    Vehicle,
    Warehouse,
)
from .security import create_token, current_user, require_roles, verify_password

STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    if os.getenv("CARGO_SEED", "1") == "1":
        from .seed import seed

        with SessionLocal() as db:
            seed(db)
    yield


app = FastAPI(title="Cargo Logistics & Freight Management", version="1.0.0", lifespan=lifespan)


@app.exception_handler(services.DomainError)
async def domain_error(_: Request, exc: services.DomainError):
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


ops = require_roles(Role.AGENT)
warehouse_staff = require_roles(Role.WAREHOUSE, Role.AGENT)
admin_only = require_roles()


def actor(user: User) -> str:
    return user.username


def _own(user: User, s: Shipment) -> None:
    if user.role == Role.SHIPPER and s.customer_id != user.customer_id:
        raise HTTPException(404, "Shipment not found")


# ----------------------------------------------------------------- schemas
class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginIn(BaseModel):
    username: str
    password: str


class QuoteIn(BaseModel):
    origin_hub_id: int
    dest_hub_id: int
    mode: Mode
    service: Service = Service.STANDARD
    weight_kg: Decimal = Field(gt=0, description="total actual weight of all pieces")
    length_cm: Decimal = Field(gt=0, description="per piece")
    width_cm: Decimal = Field(gt=0)
    height_cm: Decimal = Field(gt=0)
    pieces: int = Field(1, gt=0)
    declared_value: Decimal = Field(Decimal(0), ge=0)


class BookingIn(QuoteIn):
    description: str = Field(min_length=2, max_length=200)
    customer_id: int | None = None  # staff book on behalf of a customer; shippers book for themselves


class StatusIn(BaseModel):
    status: Status
    note: str | None = Field(None, max_length=250)


class TripIn(BaseModel):
    vehicle_id: int
    dest_hub_id: int
    metric: str = Field("distance", pattern="^(distance|time)$")


class AssignIn(BaseModel):
    shipment_ids: list[int] = Field(min_length=1)


class CheckInIn(BaseModel):
    shipment_id: int
    zone: str | None = None


class ShipmentOut(ORM):
    id: int
    tracking_no: str
    customer_id: int
    origin_hub_id: int
    dest_hub_id: int
    current_hub_id: int | None
    mode: Mode
    service: Service
    description: str
    pieces: int
    weight_kg: Decimal
    volume_m3: Decimal
    chargeable_kg: Decimal
    declared_value: Decimal
    route: list[int]
    status: Status
    trip_id: int | None
    created_at: dt.datetime
    delivered_at: dt.datetime | None


class TripOut(ORM):
    id: int
    code: str
    vehicle_id: int
    origin_hub_id: int
    dest_hub_id: int
    route: list[int]
    distance_km: int
    planned_hours: int
    status: TripStatus
    departed_at: dt.datetime | None
    arrived_at: dt.datetime | None


class InvoiceOut(ORM):
    id: int
    number: str
    shipment_id: int
    lines: list[dict]
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    paid: bool
    issued_at: dt.datetime
    paid_at: dt.datetime | None


# -------------------------------------------------------------- auth / ui
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/auth/login", tags=["auth"])
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == body.username))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid username or password")
    return {"access_token": create_token(user), "token_type": "bearer", "role": user.role.value}


@app.get("/auth/me", tags=["auth"])
def me(user: User = Depends(current_user)):
    return {"id": user.id, "username": user.username, "role": user.role.value, "customer_id": user.customer_id}


# ------------------------------------------------------- public tracking
@app.get("/track/{tracking_no}", tags=["public"])
def track(tracking_no: str, db: Session = Depends(get_db)):
    """Public tracking: no login, no customer or value details."""
    if not planning.valid_tracking_number(tracking_no):
        raise HTTPException(400, "Invalid tracking number (check digit mismatch)")
    s = db.scalar(select(Shipment).where(Shipment.tracking_no == tracking_no))
    if s is None:
        raise HTTPException(404, "Shipment not found")
    return {
        "tracking_no": s.tracking_no, "status": s.status.value, "mode": s.mode.value, "service": s.service.value,
        "origin": s.origin.city, "destination": s.destination.city,
        "current_location": s.current_hub.city if s.current_hub else None, "pieces": s.pieces,
        "events": [{"at": e.created_at.isoformat(timespec="minutes"), "status": e.status.value,
                    "location": e.hub.city if e.hub else None, "note": e.note} for e in reversed(s.events)],
    }


# ----------------------------------------------------------------- network
@app.get("/hubs", tags=["network"])
def list_hubs(db: Session = Depends(get_db)):
    return [{"id": h.id, "code": h.code, "name": h.name, "city": h.city, "country": h.country,
             "customs_point": h.customs_point} for h in db.scalars(select(Hub).order_by(Hub.id))]


@app.get("/lanes", tags=["network"])
def list_lanes(mode: Mode | None = None, db: Session = Depends(get_db)):
    q = select(Lane).order_by(Lane.id)
    if mode:
        q = q.where(Lane.mode == mode)
    return [{"id": lane.id, "origin_hub_id": lane.origin_id, "dest_hub_id": lane.dest_id, "mode": lane.mode.value,
             "distance_km": lane.distance_km, "transit_hours": lane.transit_hours} for lane in db.scalars(q)]


@app.get("/routes", tags=["network"])
def route(origin_hub_id: int, dest_hub_id: int, mode: Mode | None = None, metric: str = "distance",
          db: Session = Depends(get_db)):
    if metric not in ("distance", "time"):
        raise HTTPException(422, "metric must be distance or time")
    r = services.plan_route(db, origin_hub_id, dest_hub_id, mode, metric)
    codes = {h.id: h.code for h in db.scalars(select(Hub))}
    return {"hubs": r.hubs, "path": [codes[h] for h in r.hubs], "distance_km": r.distance_km,
            "transit_hours": r.transit_hours}


@app.post("/quotes", tags=["shipments"])
def get_quote(body: QuoteIn, db: Session = Depends(get_db)):
    q, r = services.quote(db, body.origin_hub_id, body.dest_hub_id, body.mode, body.service, body.weight_kg,
                          body.length_cm, body.width_cm, body.height_cm, body.pieces, body.declared_value)
    return {**q.as_dict(), "route": r.hubs, "transit_hours": r.transit_hours}


# --------------------------------------------------------------- shipments
@app.post("/shipments", response_model=ShipmentOut, status_code=201, tags=["shipments"])
def book(body: BookingIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if user.role == Role.SHIPPER:
        customer_id = user.customer_id
    elif user.role in (Role.ADMIN, Role.AGENT):
        if body.customer_id is None:
            raise HTTPException(422, "customer_id is required when booking on behalf of a customer")
        customer_id = body.customer_id
    else:
        raise HTTPException(403, "Role not allowed to book")
    return services.book_shipment(db, actor(user), customer_id, body.origin_hub_id, body.dest_hub_id, body.mode,
                                  body.service, body.description, body.weight_kg, body.length_cm, body.width_cm,
                                  body.height_cm, body.pieces, body.declared_value)


@app.get("/shipments", response_model=list[ShipmentOut], tags=["shipments"])
def list_shipments(status: Status | None = None, hub_id: int | None = None, db: Session = Depends(get_db),
                   user: User = Depends(current_user)):
    q = select(Shipment).order_by(Shipment.id.desc())
    if user.role == Role.SHIPPER:
        q = q.where(Shipment.customer_id == user.customer_id)
    if status:
        q = q.where(Shipment.status == status)
    if hub_id:
        q = q.where(Shipment.current_hub_id == hub_id)
    return db.scalars(q).all()


@app.get("/shipments/{shipment_id}", response_model=ShipmentOut, tags=["shipments"])
def get_shipment(shipment_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = db.get(Shipment, shipment_id)
    if s is None:
        raise HTTPException(404, "Shipment not found")
    _own(user, s)
    return s


@app.post("/shipments/{shipment_id}/status", response_model=ShipmentOut, tags=["shipments"])
def set_status(shipment_id: int, body: StatusIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = db.get(Shipment, shipment_id)
    if s is None:
        raise HTTPException(404, "Shipment not found")
    if user.role == Role.SHIPPER:
        _own(user, s)
        if body.status != Status.CANCELLED:
            raise HTTPException(403, "Shippers can only cancel their bookings")
    elif user.role == Role.WAREHOUSE:
        raise HTTPException(403, "Warehouse staff cannot change shipment status")
    return services.update_status(db, actor(user), shipment_id, body.status, body.note)


@app.get("/shipments/{shipment_id}/invoice", response_model=InvoiceOut, tags=["billing"])
def shipment_invoice(shipment_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    s = db.get(Shipment, shipment_id)
    if s is None:
        raise HTTPException(404, "Shipment not found")
    _own(user, s)
    if user.role == Role.WAREHOUSE:
        raise HTTPException(403, "Warehouse staff do not access billing")
    return db.scalar(select(Invoice).where(Invoice.shipment_id == shipment_id))


@app.post("/invoices/{invoice_id}/pay", response_model=InvoiceOut, tags=["billing"])
def pay(invoice_id: int, db: Session = Depends(get_db), user: User = Depends(ops)):
    return services.pay_invoice(db, actor(user), invoice_id)


@app.get("/notifications", tags=["shipments"])
def notifications(unread_only: bool = False, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if user.customer_id is None:
        raise HTTPException(403, "Notifications are for customer accounts")
    q = select(Notification).where(Notification.customer_id == user.customer_id).order_by(Notification.id.desc())
    if unread_only:
        q = q.where(Notification.read.is_(False))
    items = db.scalars(q).all()
    out = [{"id": n.id, "shipment_id": n.shipment_id, "message": n.message, "read": n.read,
            "at": n.created_at.isoformat(timespec="minutes")} for n in items]
    for n in items:
        n.read = True
    db.commit()
    return out


# ------------------------------------------------------------- fleet/trips
@app.get("/vehicles", tags=["fleet"])
def list_vehicles(db: Session = Depends(get_db), _: User = Depends(ops)):
    return [{"id": v.id, "reg_no": v.reg_no, "mode": v.mode.value, "capacity_kg": str(v.capacity_kg),
             "capacity_m3": str(v.capacity_m3), "status": v.status.value, "current_hub": v.current_hub.code}
            for v in db.scalars(select(Vehicle).order_by(Vehicle.id))]


@app.post("/trips", response_model=TripOut, status_code=201, tags=["fleet"])
def create_trip(body: TripIn, db: Session = Depends(get_db), user: User = Depends(ops)):
    return services.create_trip(db, actor(user), body.vehicle_id, body.dest_hub_id, body.metric)


@app.get("/trips", response_model=list[TripOut], tags=["fleet"])
def list_trips(status: TripStatus | None = None, db: Session = Depends(get_db), _: User = Depends(ops)):
    q = select(Trip).order_by(Trip.id.desc())
    if status:
        q = q.where(Trip.status == status)
    return db.scalars(q).all()


@app.get("/trips/{trip_id}/load-plan", tags=["fleet"])
def load_plan(trip_id: int, db: Session = Depends(get_db), _: User = Depends(ops)):
    return services.suggest_load(db, trip_id).__dict__


@app.post("/trips/{trip_id}/shipments", response_model=TripOut, tags=["fleet"])
def assign(trip_id: int, body: AssignIn, db: Session = Depends(get_db), user: User = Depends(ops)):
    return services.assign_to_trip(db, actor(user), trip_id, body.shipment_ids)


@app.delete("/trips/{trip_id}/shipments/{shipment_id}", response_model=TripOut, tags=["fleet"])
def unassign(trip_id: int, shipment_id: int, db: Session = Depends(get_db), user: User = Depends(ops)):
    return services.unassign_from_trip(db, actor(user), trip_id, shipment_id)


@app.post("/trips/{trip_id}/depart", response_model=TripOut, tags=["fleet"])
def depart(trip_id: int, db: Session = Depends(get_db), user: User = Depends(ops)):
    return services.depart_trip(db, actor(user), trip_id)


@app.post("/trips/{trip_id}/arrive", response_model=TripOut, tags=["fleet"])
def arrive(trip_id: int, db: Session = Depends(get_db), user: User = Depends(ops)):
    return services.arrive_trip(db, actor(user), trip_id)


@app.post("/trips/{trip_id}/cancel", response_model=TripOut, tags=["fleet"])
def cancel(trip_id: int, db: Session = Depends(get_db), user: User = Depends(ops)):
    return services.cancel_trip(db, actor(user), trip_id)


@app.get("/trips/{trip_id}/manifest", tags=["fleet"])
def trip_manifest(trip_id: int, format: str = "json", db: Session = Depends(get_db), _: User = Depends(ops)):
    if format == "csv":
        return PlainTextResponse(services.manifest_csv(db, trip_id), media_type="text/csv")
    return services.manifest(db, trip_id)


# --------------------------------------------------------------- warehouse
@app.get("/warehouses", tags=["warehouse"])
def list_warehouses(db: Session = Depends(get_db), _: User = Depends(warehouse_staff)):
    return [services.warehouse_occupancy(db, w.id) | {"id": w.id}
            for w in db.scalars(select(Warehouse).order_by(Warehouse.id))]


@app.post("/warehouses/{warehouse_id}/check-in", tags=["warehouse"])
def check_in(warehouse_id: int, body: CheckInIn, db: Session = Depends(get_db),
             user: User = Depends(warehouse_staff)):
    a = services.check_in(db, actor(user), warehouse_id, body.shipment_id, body.zone)
    return {"allocation_id": a.id, "bin": a.bin.code, "zone": a.bin.zone}


@app.post("/shipments/{shipment_id}/check-out", tags=["warehouse"])
def check_out(shipment_id: int, db: Session = Depends(get_db), user: User = Depends(warehouse_staff)):
    a = services.check_out(db, actor(user), shipment_id)
    return {"allocation_id": a.id, "bin": a.bin.code, "checked_out_at": a.checked_out_at}


# ----------------------------------------------------------------- admin
@app.get("/customers", tags=["admin"])
def list_customers(db: Session = Depends(get_db), _: User = Depends(ops)):
    return [{"id": c.id, "name": c.name, "email": c.email} for c in db.scalars(select(Customer).order_by(Customer.id))]


@app.get("/reports/dashboard", tags=["admin"])
def dashboard(db: Session = Depends(get_db), _: User = Depends(warehouse_staff)):
    return services.dashboard(db)


@app.get("/audit", tags=["admin"])
def audit_log(limit: int = 100, db: Session = Depends(get_db), _: User = Depends(admin_only)):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(min(limit, 1000)))
    return [{"at": r.at, "actor": r.actor, "action": r.action, "entity": r.entity, "entity_id": r.entity_id,
             "detail": r.detail} for r in rows]
