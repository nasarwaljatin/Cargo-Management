"""Domain model (see sql/schema.sql for the equivalent PostgreSQL DDL)."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

Money = Numeric(12, 2)


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


class Role(StrEnum):
    ADMIN = "admin"
    AGENT = "agent"              # cargo agent: bookings, dispatch, status updates
    WAREHOUSE = "warehouse"      # warehouse manager: bins, check-in/out
    SHIPPER = "shipper"          # customer portal


class Mode(StrEnum):
    ROAD = "road"
    RAIL = "rail"
    AIR = "air"
    SEA = "sea"


class Service(StrEnum):
    STANDARD = "standard"
    EXPRESS = "express"


class Status(StrEnum):
    BOOKED = "booked"
    PICKED_UP = "picked_up"
    AT_HUB = "at_hub"
    IN_TRANSIT = "in_transit"
    CUSTOMS_HOLD = "customs_hold"
    CUSTOMS_CLEARED = "customs_cleared"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED = "delivered"
    EXCEPTION = "exception"
    RETURNED = "returned"
    CANCELLED = "cancelled"


class VehicleStatus(StrEnum):
    AVAILABLE = "available"
    IN_SERVICE = "in_service"
    MAINTENANCE = "maintenance"


class TripStatus(StrEnum):
    PLANNED = "planned"
    DEPARTED = "departed"
    ARRIVED = "arrived"
    CANCELLED = "cancelled"


def _enum(e):
    return Enum(e, values_callable=lambda x: [m.value for m in x], native_enum=False, length=20)


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(120), unique=True)
    phone: Mapped[str | None] = mapped_column(String(30))
    address: Mapped[str | None] = mapped_column(String(250))


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(_enum(Role))
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id"))


class Hub(Base):
    __tablename__ = "hubs"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(80))
    country: Mapped[str] = mapped_column(String(2), default="IN")
    customs_point: Mapped[bool] = mapped_column(default=False)


class Lane(Base):
    """A directed transport link between two hubs."""
    __tablename__ = "lanes"
    id: Mapped[int] = mapped_column(primary_key=True)
    origin_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"))
    dest_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"))
    mode: Mapped[Mode] = mapped_column(_enum(Mode))
    distance_km: Mapped[int] = mapped_column(Integer)
    transit_hours: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint("origin_id", "dest_id", "mode"),
        CheckConstraint("origin_id <> dest_id"),
        CheckConstraint("distance_km > 0 AND transit_hours > 0"),
    )


class Vehicle(Base):
    __tablename__ = "vehicles"
    id: Mapped[int] = mapped_column(primary_key=True)
    reg_no: Mapped[str] = mapped_column(String(20), unique=True)
    mode: Mapped[Mode] = mapped_column(_enum(Mode))
    capacity_kg: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    capacity_m3: Mapped[Decimal] = mapped_column(Numeric(8, 3))
    status: Mapped[VehicleStatus] = mapped_column(_enum(VehicleStatus), default=VehicleStatus.AVAILABLE)
    current_hub_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"))
    current_hub: Mapped[Hub] = relationship()


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    tracking_no: Mapped[str] = mapped_column(String(16), unique=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    origin_hub_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"))
    dest_hub_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"))
    current_hub_id: Mapped[int | None] = mapped_column(ForeignKey("hubs.id"))
    mode: Mapped[Mode] = mapped_column(_enum(Mode))
    service: Mapped[Service] = mapped_column(_enum(Service), default=Service.STANDARD)
    description: Mapped[str] = mapped_column(String(200))
    pieces: Mapped[int] = mapped_column(Integer, default=1)
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    length_cm: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    width_cm: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    height_cm: Mapped[Decimal] = mapped_column(Numeric(8, 1))
    declared_value: Mapped[Decimal] = mapped_column(Money, default=Decimal("0"))
    chargeable_kg: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    route: Mapped[list] = mapped_column(JSON, default=list)  # planned hub ids, origin -> destination
    status: Mapped[Status] = mapped_column(_enum(Status), default=Status.BOOKED)
    trip_id: Mapped[int | None] = mapped_column(ForeignKey("trips.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    delivered_at: Mapped[dt.datetime | None] = mapped_column(DateTime)

    customer: Mapped[Customer] = relationship()
    origin: Mapped[Hub] = relationship(foreign_keys=[origin_hub_id])
    destination: Mapped[Hub] = relationship(foreign_keys=[dest_hub_id])
    current_hub: Mapped[Hub | None] = relationship(foreign_keys=[current_hub_id])
    events: Mapped[list[TrackingEvent]] = relationship(
        back_populates="shipment", order_by="TrackingEvent.id", cascade="all, delete-orphan"
    )
    __table_args__ = (
        CheckConstraint("weight_kg > 0 AND length_cm > 0 AND width_cm > 0 AND height_cm > 0"),
        CheckConstraint("pieces > 0"),
        CheckConstraint("origin_hub_id <> dest_hub_id"),
    )

    @property
    def volume_m3(self) -> Decimal:
        """Total volume: dimensions are per piece, weight_kg is the total actual weight."""
        per_piece = Decimal(self.length_cm) * Decimal(self.width_cm) * Decimal(self.height_cm) / Decimal(1_000_000)
        return (per_piece * self.pieces).quantize(Decimal("0.001"))


class TrackingEvent(Base):
    __tablename__ = "tracking_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    status: Mapped[Status] = mapped_column(_enum(Status))
    hub_id: Mapped[int | None] = mapped_column(ForeignKey("hubs.id"))
    note: Mapped[str | None] = mapped_column(String(250))
    actor: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    shipment: Mapped[Shipment] = relationship(back_populates="events")
    hub: Mapped[Hub | None] = relationship()


class Trip(Base):
    __tablename__ = "trips"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"))
    origin_hub_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"))
    dest_hub_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"))
    route: Mapped[list] = mapped_column(JSON, default=list)
    distance_km: Mapped[int] = mapped_column(Integer)
    planned_hours: Mapped[int] = mapped_column(Integer)
    status: Mapped[TripStatus] = mapped_column(_enum(TripStatus), default=TripStatus.PLANNED)
    departed_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    arrived_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    vehicle: Mapped[Vehicle] = relationship()
    origin: Mapped[Hub] = relationship(foreign_keys=[origin_hub_id])
    destination: Mapped[Hub] = relationship(foreign_keys=[dest_hub_id])
    shipments: Mapped[list[Shipment]] = relationship(foreign_keys=[Shipment.trip_id])


class Warehouse(Base):
    __tablename__ = "warehouses"
    id: Mapped[int] = mapped_column(primary_key=True)
    hub_id: Mapped[int] = mapped_column(ForeignKey("hubs.id"), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    hub: Mapped[Hub] = relationship()
    bins: Mapped[list[Bin]] = relationship(back_populates="warehouse", order_by="Bin.code")


class Bin(Base):
    __tablename__ = "bins"
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    code: Mapped[str] = mapped_column(String(20))
    zone: Mapped[str] = mapped_column(String(20))  # e.g. general, cold, hazmat, bulk
    capacity_kg: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    capacity_m3: Mapped[Decimal] = mapped_column(Numeric(8, 3))
    warehouse: Mapped[Warehouse] = relationship(back_populates="bins")
    __table_args__ = (UniqueConstraint("warehouse_id", "code"),)


class BinAllocation(Base):
    __tablename__ = "bin_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    bin_id: Mapped[int] = mapped_column(ForeignKey("bins.id"))
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"))
    checked_in_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    checked_out_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    bin: Mapped[Bin] = relationship()
    shipment: Mapped[Shipment] = relationship()


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(20), unique=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"), unique=True)
    lines: Mapped[list] = mapped_column(JSON)
    subtotal: Mapped[Decimal] = mapped_column(Money)
    tax: Mapped[Decimal] = mapped_column(Money)
    total: Mapped[Decimal] = mapped_column(Money)
    paid: Mapped[bool] = mapped_column(default=False)
    issued_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    paid_at: Mapped[dt.datetime | None] = mapped_column(DateTime)
    shipment: Mapped[Shipment] = relationship()


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"))
    message: Mapped[str] = mapped_column(String(300))
    read: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(50))
    action: Mapped[str] = mapped_column(String(50))
    entity: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[int] = mapped_column(Integer)
    detail: Mapped[str | None] = mapped_column(String(300))
    at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())
