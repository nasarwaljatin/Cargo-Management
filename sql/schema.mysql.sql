-- Cargo Logistics & Freight Management: mysql schema.
-- Generated from cargo/models.py by `python -m cargo.ddl`; do not edit by hand.

CREATE TABLE audit_log (
	id INTEGER NOT NULL AUTO_INCREMENT,
	actor VARCHAR(50) NOT NULL,
	action VARCHAR(50) NOT NULL,
	entity VARCHAR(30) NOT NULL,
	entity_id INTEGER NOT NULL,
	detail VARCHAR(300),
	at DATETIME NOT NULL DEFAULT (now()),
	PRIMARY KEY (id)
);

CREATE TABLE customers (
	id INTEGER NOT NULL AUTO_INCREMENT,
	name VARCHAR(120) NOT NULL,
	email VARCHAR(120) NOT NULL,
	phone VARCHAR(30),
	address VARCHAR(250),
	PRIMARY KEY (id),
	UNIQUE (email)
);

CREATE TABLE hubs (
	id INTEGER NOT NULL AUTO_INCREMENT,
	code VARCHAR(10) NOT NULL,
	name VARCHAR(120) NOT NULL,
	city VARCHAR(80) NOT NULL,
	country VARCHAR(2) NOT NULL,
	customs_point BOOL NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (code)
);

CREATE TABLE lanes (
	id INTEGER NOT NULL AUTO_INCREMENT,
	origin_id INTEGER NOT NULL,
	dest_id INTEGER NOT NULL,
	mode VARCHAR(20) NOT NULL,
	distance_km INTEGER NOT NULL,
	transit_hours INTEGER NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (origin_id, dest_id, mode),
	CHECK (origin_id <> dest_id),
	CHECK (distance_km > 0 AND transit_hours > 0),
	FOREIGN KEY(origin_id) REFERENCES hubs (id),
	FOREIGN KEY(dest_id) REFERENCES hubs (id)
);

CREATE TABLE users (
	id INTEGER NOT NULL AUTO_INCREMENT,
	username VARCHAR(50) NOT NULL,
	password_hash VARCHAR(255) NOT NULL,
	`role` VARCHAR(20) NOT NULL,
	customer_id INTEGER,
	PRIMARY KEY (id),
	UNIQUE (username),
	FOREIGN KEY(customer_id) REFERENCES customers (id)
);

CREATE TABLE vehicles (
	id INTEGER NOT NULL AUTO_INCREMENT,
	reg_no VARCHAR(20) NOT NULL,
	mode VARCHAR(20) NOT NULL,
	capacity_kg NUMERIC(10, 2) NOT NULL,
	capacity_m3 NUMERIC(8, 3) NOT NULL,
	status VARCHAR(20) NOT NULL,
	current_hub_id INTEGER NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (reg_no),
	FOREIGN KEY(current_hub_id) REFERENCES hubs (id)
);

CREATE TABLE warehouses (
	id INTEGER NOT NULL AUTO_INCREMENT,
	hub_id INTEGER NOT NULL,
	name VARCHAR(120) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (hub_id),
	FOREIGN KEY(hub_id) REFERENCES hubs (id)
);

CREATE TABLE bins (
	id INTEGER NOT NULL AUTO_INCREMENT,
	warehouse_id INTEGER NOT NULL,
	code VARCHAR(20) NOT NULL,
	zone VARCHAR(20) NOT NULL,
	capacity_kg NUMERIC(10, 2) NOT NULL,
	capacity_m3 NUMERIC(8, 3) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (warehouse_id, code),
	FOREIGN KEY(warehouse_id) REFERENCES warehouses (id)
);

CREATE TABLE trips (
	id INTEGER NOT NULL AUTO_INCREMENT,
	code VARCHAR(20) NOT NULL,
	vehicle_id INTEGER NOT NULL,
	origin_hub_id INTEGER NOT NULL,
	dest_hub_id INTEGER NOT NULL,
	route JSON NOT NULL,
	distance_km INTEGER NOT NULL,
	planned_hours INTEGER NOT NULL,
	status VARCHAR(20) NOT NULL,
	departed_at DATETIME,
	arrived_at DATETIME,
	PRIMARY KEY (id),
	UNIQUE (code),
	FOREIGN KEY(vehicle_id) REFERENCES vehicles (id),
	FOREIGN KEY(origin_hub_id) REFERENCES hubs (id),
	FOREIGN KEY(dest_hub_id) REFERENCES hubs (id)
);

CREATE TABLE shipments (
	id INTEGER NOT NULL AUTO_INCREMENT,
	tracking_no VARCHAR(16) NOT NULL,
	customer_id INTEGER NOT NULL,
	origin_hub_id INTEGER NOT NULL,
	dest_hub_id INTEGER NOT NULL,
	current_hub_id INTEGER,
	mode VARCHAR(20) NOT NULL,
	service VARCHAR(20) NOT NULL,
	description VARCHAR(200) NOT NULL,
	pieces INTEGER NOT NULL,
	weight_kg NUMERIC(10, 2) NOT NULL,
	length_cm NUMERIC(8, 1) NOT NULL,
	width_cm NUMERIC(8, 1) NOT NULL,
	height_cm NUMERIC(8, 1) NOT NULL,
	declared_value NUMERIC(12, 2) NOT NULL,
	chargeable_kg NUMERIC(10, 2) NOT NULL,
	route JSON NOT NULL,
	status VARCHAR(20) NOT NULL,
	trip_id INTEGER,
	created_at DATETIME NOT NULL,
	delivered_at DATETIME,
	PRIMARY KEY (id),
	CHECK (weight_kg > 0 AND length_cm > 0 AND width_cm > 0 AND height_cm > 0),
	CHECK (pieces > 0),
	CHECK (origin_hub_id <> dest_hub_id),
	UNIQUE (tracking_no),
	FOREIGN KEY(customer_id) REFERENCES customers (id),
	FOREIGN KEY(origin_hub_id) REFERENCES hubs (id),
	FOREIGN KEY(dest_hub_id) REFERENCES hubs (id),
	FOREIGN KEY(current_hub_id) REFERENCES hubs (id),
	FOREIGN KEY(trip_id) REFERENCES trips (id)
);

CREATE TABLE bin_allocations (
	id INTEGER NOT NULL AUTO_INCREMENT,
	bin_id INTEGER NOT NULL,
	shipment_id INTEGER NOT NULL,
	checked_in_at DATETIME NOT NULL,
	checked_out_at DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(bin_id) REFERENCES bins (id),
	FOREIGN KEY(shipment_id) REFERENCES shipments (id)
);

CREATE TABLE invoices (
	id INTEGER NOT NULL AUTO_INCREMENT,
	number VARCHAR(20) NOT NULL,
	shipment_id INTEGER NOT NULL,
	`lines` JSON NOT NULL,
	subtotal NUMERIC(12, 2) NOT NULL,
	tax NUMERIC(12, 2) NOT NULL,
	total NUMERIC(12, 2) NOT NULL,
	paid BOOL NOT NULL,
	issued_at DATETIME NOT NULL,
	paid_at DATETIME,
	PRIMARY KEY (id),
	UNIQUE (number),
	UNIQUE (shipment_id),
	FOREIGN KEY(shipment_id) REFERENCES shipments (id)
);

CREATE TABLE notifications (
	id INTEGER NOT NULL AUTO_INCREMENT,
	customer_id INTEGER NOT NULL,
	shipment_id INTEGER NOT NULL,
	message VARCHAR(300) NOT NULL,
	`read` BOOL NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(customer_id) REFERENCES customers (id),
	FOREIGN KEY(shipment_id) REFERENCES shipments (id)
);

CREATE TABLE tracking_events (
	id INTEGER NOT NULL AUTO_INCREMENT,
	shipment_id INTEGER NOT NULL,
	status VARCHAR(20) NOT NULL,
	hub_id INTEGER,
	note VARCHAR(250),
	actor VARCHAR(50) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(shipment_id) REFERENCES shipments (id) ON DELETE CASCADE,
	FOREIGN KEY(hub_id) REFERENCES hubs (id)
);
