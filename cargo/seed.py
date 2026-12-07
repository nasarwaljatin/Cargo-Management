"""Demo network, fleet, warehouses, customers and logins.  Run: python -m cargo.seed"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import services
from .db import Base, SessionLocal, engine
from .models import Bin, Customer, Hub, Invoice, Lane, Mode, Role, Service, Status, User, Vehicle, Warehouse
from .security import hash_password

HUBS = [  # code, name, city, country, customs point
    ("DEL", "Delhi Air Cargo Complex", "New Delhi", "IN", True),
    ("BOM", "Mumbai Port & Air Cargo", "Mumbai", "IN", True),
    ("BLR", "Bengaluru Logistics Park", "Bengaluru", "IN", False),
    ("MAA", "Chennai Port Hub", "Chennai", "IN", True),
    ("CCU", "Kolkata Freight Terminal", "Kolkata", "IN", False),
    ("HYD", "Hyderabad Cargo Hub", "Hyderabad", "IN", False),
    ("NAG", "Nagpur Central Hub", "Nagpur", "IN", False),
    ("AMD", "Ahmedabad ICD", "Ahmedabad", "IN", False),
    ("DXB", "Jebel Ali Logistics", "Dubai", "AE", True),
    ("SIN", "Singapore Cargo Gateway", "Singapore", "SG", True),
]

LANES = [  # origin, dest, mode, km, hours   (each is added in both directions)
    ("DEL", "AMD", Mode.ROAD, 950, 18), ("AMD", "BOM", Mode.ROAD, 530, 10), ("DEL", "NAG", Mode.ROAD, 1090, 20),
    ("NAG", "HYD", Mode.ROAD, 500, 9), ("HYD", "BLR", Mode.ROAD, 570, 10), ("BLR", "MAA", Mode.ROAD, 350, 7),
    ("BOM", "BLR", Mode.ROAD, 980, 18), ("NAG", "CCU", Mode.ROAD, 1140, 22), ("CCU", "MAA", Mode.ROAD, 1660, 30),
    ("DEL", "CCU", Mode.ROAD, 1530, 28), ("BOM", "HYD", Mode.ROAD, 710, 13), ("NAG", "BOM", Mode.ROAD, 830, 15),
    ("DEL", "BOM", Mode.RAIL, 1385, 17), ("DEL", "CCU", Mode.RAIL, 1450, 18), ("BOM", "MAA", Mode.RAIL, 1280, 22),
    ("MAA", "CCU", Mode.RAIL, 1660, 27),
    ("DEL", "BOM", Mode.AIR, 1150, 2), ("DEL", "BLR", Mode.AIR, 1740, 3), ("BOM", "BLR", Mode.AIR, 840, 2),
    ("DEL", "CCU", Mode.AIR, 1305, 2), ("BOM", "DXB", Mode.AIR, 1930, 3), ("DEL", "DXB", Mode.AIR, 2190, 4),
    ("MAA", "SIN", Mode.AIR, 2900, 4), ("BOM", "SIN", Mode.AIR, 3900, 6),
    ("BOM", "DXB", Mode.SEA, 1950, 96), ("MAA", "SIN", Mode.SEA, 2900, 120),
]

VEHICLES = [  # reg, mode, kg, m3, hub
    ("DL01-TRK-1001", Mode.ROAD, 9000, 45, "DEL"), ("DL01-TRK-1002", Mode.ROAD, 9000, 45, "DEL"),
    ("MH02-TRK-2001", Mode.ROAD, 16000, 70, "BOM"), ("KA03-TRK-3001", Mode.ROAD, 7500, 38, "BLR"),
    ("NR-WAGON-501", Mode.RAIL, 60000, 120, "DEL"),
    ("AI-FRT-737A", Mode.AIR, 20000, 110, "BOM"), ("AI-FRT-737B", Mode.AIR, 20000, 110, "DEL"),
    ("MV-INDIGO-STAR", Mode.SEA, 2_000_000, 4000, "BOM"),
]

WAREHOUSES = {  # hub: [(bin code, zone, kg, m3)]
    "DEL": [("A-01", "general", 2000, 12), ("A-02", "general", 2000, 12), ("B-01", "bulk", 10000, 60),
            ("C-01", "cold", 800, 4), ("H-01", "hazmat", 500, 3)],
    "BOM": [("A-01", "general", 3000, 15), ("A-02", "general", 3000, 15), ("B-01", "bulk", 20000, 100),
            ("C-01", "cold", 1000, 5)],
    "BLR": [("A-01", "general", 1500, 10), ("B-01", "bulk", 6000, 40)],
}

CUSTOMERS = [
    ("Acme Exports Pvt Ltd", "logistics@acme-exports.example", "+91 98100 00001", "Okhla Phase II, New Delhi"),
    ("Sunrise Pharma", "dispatch@sunrise-pharma.example", "+91 98200 00002", "Andheri East, Mumbai"),
    ("Kaveri Textiles", "orders@kaveri-tex.example", "+91 98450 00003", "Peenya, Bengaluru"),
]

# Demo accounts for local use only - change or remove them for any real deployment.
USERS = [("admin", "admin123", Role.ADMIN, None), ("agent", "agent123", Role.AGENT, None),
         ("warehouse", "warehouse123", Role.WAREHOUSE, None), ("acme", "shipper123", Role.SHIPPER, 1),
         ("sunrise", "shipper123", Role.SHIPPER, 2)]


def seed(db: Session, with_shipments: bool = True) -> bool:
    if db.scalar(select(Hub.id).limit(1)) is not None:
        return False
    hubs = {}
    for code, name, city, country, customs in HUBS:
        hubs[code] = Hub(code=code, name=name, city=city, country=country, customs_point=customs)
        db.add(hubs[code])
    db.flush()
    for a, b, mode, km, hrs in LANES:
        db.add(Lane(origin_id=hubs[a].id, dest_id=hubs[b].id, mode=mode, distance_km=km, transit_hours=hrs))
        db.add(Lane(origin_id=hubs[b].id, dest_id=hubs[a].id, mode=mode, distance_km=km, transit_hours=hrs))
    for reg, mode, kg, m3, hub in VEHICLES:
        db.add(Vehicle(reg_no=reg, mode=mode, capacity_kg=Decimal(kg), capacity_m3=Decimal(m3),
                       current_hub_id=hubs[hub].id))
    for hub, bins in WAREHOUSES.items():
        wh = Warehouse(hub_id=hubs[hub].id, name=f"{hubs[hub].city} Warehouse")
        db.add(wh)
        db.flush()
        for code, zone, kg, m3 in bins:
            db.add(Bin(warehouse_id=wh.id, code=code, zone=zone, capacity_kg=Decimal(kg), capacity_m3=Decimal(m3)))
    for name, email, phone, address in CUSTOMERS:
        db.add(Customer(name=name, email=email, phone=phone, address=address))
    db.flush()
    for username, pw, role, cust in USERS:
        db.add(User(username=username, password_hash=hash_password(pw), role=role, customer_id=cust))
    db.commit()

    if with_shipments:
        _demo_shipments(db, hubs)
    return True


def _demo_shipments(db: Session, hubs: dict[str, Hub]) -> None:
    """A few shipments at different lifecycle stages, so the dashboard has something to show."""
    h = {k: v.id for k, v in hubs.items()}
    book = services.book_shipment
    std, exp = Service.STANDARD, Service.EXPRESS
    s1 = book(db, "seed", 1, h["DEL"], h["BLR"], Mode.ROAD, std, "Machine parts", 420, 120, 80, 90, 2, 250000)
    s2 = book(db, "seed", 1, h["DEL"], h["BOM"], Mode.ROAD, exp, "Garments", 180, 60, 50, 40, 6, 90000)
    s3 = book(db, "seed", 2, h["BOM"], h["DXB"], Mode.AIR, exp, "Vaccines (2-8 C)", 95, 60, 40, 40, 3, 600000)
    book(db, "seed", 3, h["BLR"], h["MAA"], Mode.ROAD, std, "Silk sarees", 60, 50, 40, 30, 4, 150000)
    for s in (s1, s2):
        services.update_status(db, "seed", s.id, Status.PICKED_UP)
        services.update_status(db, "seed", s.id, Status.AT_HUB, "Received at origin hub")
    services.update_status(db, "seed", s3.id, Status.PICKED_UP)
    services.update_status(db, "seed", s3.id, Status.AT_HUB)
    services.check_in(db, "seed", 2, s3.id, zone="cold")
    services.pay_invoice(db, "seed", db.scalar(select(Invoice.id).where(Invoice.shipment_id == s1.id)))


def main() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        print("Seeded demo data." if seed(db) else "Database already has data; nothing to do.")


if __name__ == "__main__":
    main()
