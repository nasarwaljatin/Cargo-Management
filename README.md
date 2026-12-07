# 📦 Cargo Logistics & Freight Management System

A system for cargo logistics operations. It tracks freight movement, controls warehouse inventory and manages the lifecycle of multi-modal (road, rail, air, sea) shipments.

---

## 📌 Key Modules

- **Shipment & consignment tracking**: lifecycle tracking from booking through pickup, hubs, transit, customs clearance and final delivery. Every step is recorded as a tracking event. A public tracking page needs no login and shows no customer details. Tracking numbers carry a Luhn check digit, so mistyped numbers are rejected.
- **Fleet & route management**: a hub-and-lane network with Dijkstra shortest paths by distance or by time, per transport mode. Trips are planned for a vehicle, and a load planner suggests which waiting shipments to put on a trip. It loads express first and never exceeds the vehicle's weight or volume capacity. Departure and arrival move shipments and vehicles between hubs.
- **Warehouse & inventory allocation**: bins per warehouse with zones (general, bulk, cold, hazmat) and capacity in kg and m³. Check-in uses **best-fit** bin allocation; a shipment is checked out automatically when it departs or goes out for delivery. There are occupancy reports and a full audit log.
- **Customer & carrier portals**: role-based access control for admins, cargo agents, warehouse managers and shippers. Shippers see and book only their own shipments. Every status change creates a notification for the customer.
- **Billing & manifest generation**: rates are calculated on **chargeable weight**, the greater of actual and volumetric weight (air ÷6000, road/rail ÷5000, sea 1 m³ = 1000 kg), with distance bands, an express multiplier, fuel surcharge, insurance and GST. An itemised invoice is issued on booking. Freight manifests per trip come as JSON or CSV.

### Shipment lifecycle

```
booked ──► picked_up ──► at_hub ──► in_transit ──► at_hub ──► … ──► out_for_delivery ──► delivered
   │                       │  ▲  (trip depart / arrive)                    │
   ▼                       ▼  │                                            ▼
cancelled            customs_hold ──► customs_cleared                  exception ──► returned
```

The rules are enforced in `cargo/services.py`:
- Only trips move shipments between hubs.
- Customs holds only apply at customs points.
- `out_for_delivery` needs the shipment to be at its destination hub.
- Paid shipments cannot be cancelled.
- A shipment can only board a trip of its own transport mode that moves it along its planned route.

---

## 🚀 Quick start

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
uvicorn cargo.main:app --reload
```

Open <http://127.0.0.1:8000> for tracking, quotes and the portal, and <http://127.0.0.1:8000/docs> for the interactive API docs. On first start the database is created and loaded with a demo network: 10 hubs in India, Dubai and Singapore, 52 lanes, 8 vehicles, 3 warehouses, 3 customers and a few shipments.

| Login | Password | Role |
|---|---|---|
| `agent` | `agent123` | cargo agent: bookings, status, trips, manifests, payments |
| `warehouse` | `warehouse123` | warehouse manager: bins, check-in/out |
| `acme` | `shipper123` | shipper (Acme Exports) customer portal |
| `admin` | `admin123` | everything + audit log |

These are demo accounts for local use; change them before any real deployment.

### A typical flow through the API

```bash
POST /quotes                                   # price + route before booking (no login)
POST /shipments                                # book → tracking number, route, invoice
POST /shipments/{id}/status  {"status":"picked_up"} then {"status":"at_hub"}
POST /warehouses/{id}/check-in {"shipment_id": …}          # best-fit bin
POST /trips {"vehicle_id": 1, "dest_hub_id": 8}            # route planned for the vehicle
GET  /trips/{id}/load-plan                                 # which shipments fit
POST /trips/{id}/shipments {"shipment_ids": [...]}
GET  /trips/{id}/manifest?format=csv
POST /trips/{id}/depart   →  POST /trips/{id}/arrive
POST /shipments/{id}/status {"status":"out_for_delivery"} → {"status":"delivered"}
GET  /track/{tracking_no}                                  # public timeline
```

### Configuration

| Variable | Default | |
|---|---|---|
| `CARGO_DATABASE_URL` | `sqlite:///./cargo.db` | e.g. `postgresql+psycopg://user:pass@host/cargo` |
| `CARGO_SECRET_KEY` | random per process | signs login tokens; set it so tokens survive restarts |
| `CARGO_SEED` | `1` | load demo data into an empty database |

---

## 🗂️ Project structure

```
cargo/
  models.py     relational model (SQLAlchemy): hubs, lanes, vehicles, shipments, events, trips,
                warehouses, bins, allocations, invoices, notifications, audit log
  pricing.py    chargeable weight + rate cards (pure functions)
  planning.py   Dijkstra routing, load planning, tracking numbers (pure functions)
  services.py   lifecycle state machine, dispatch, warehousing, billing, manifests
  security.py   PBKDF2 passwords, signed tokens, role checks
  main.py       REST API
  seed.py       demo data
  ddl.py        exports the schema as SQL DDL
sql/
  schema.postgresql.sql, schema.mysql.sql   generated DDL (a test keeps them in sync with the models)
  reports.sql   operational reports: status mix, fleet utilisation, transit times, revenue, receivables, dwell time
static/index.html   tracking page, quote calculator and portal
tests/              pricing, routing, load planning, lifecycle, dispatch, warehouse, billing, API and RBAC
```

## 🧪 Tests

```bash
pip install -r requirements-dev.txt
ruff check . && pytest -q
```

CI also loads the generated DDL into PostgreSQL 16, seeds the app against PostgreSQL, and runs `sql/reports.sql`.

## 🛠️ Tech Stack
- **Language**: Python 3.11+ (modular, object-oriented domain model with pure-function cores)
- **API**: FastAPI, Pydantic
- **Database**: SQLAlchemy 2 on SQLite (dev) or PostgreSQL / MySQL; relational design with keys, unique and check constraints
- **Quality**: pytest, ruff, GitHub Actions
