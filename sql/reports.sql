-- Operational reports (PostgreSQL syntax; table names match sql/schema.postgresql.sql)

-- 1. Shipments per status
SELECT status, COUNT(*) AS shipments
FROM shipments
GROUP BY status
ORDER BY shipments DESC;

-- 2. Fleet utilisation: completed trips and kilometres per vehicle
SELECT v.reg_no, v.mode, COUNT(t.id) AS trips, COALESCE(SUM(t.distance_km), 0) AS km,
       ROUND(AVG(EXTRACT(EPOCH FROM (t.arrived_at - t.departed_at)) / 3600)::numeric, 1) AS avg_hours
FROM vehicles v
LEFT JOIN trips t ON t.vehicle_id = v.id AND t.status = 'arrived'
GROUP BY v.reg_no, v.mode
ORDER BY km DESC;

-- 3. Door-to-door time of delivered shipments (booking to delivery), slowest first
SELECT tracking_no, mode, service,
       ROUND((EXTRACT(EPOCH FROM (delivered_at - created_at)) / 3600)::numeric, 1) AS hours
FROM shipments
WHERE status = 'delivered'
ORDER BY hours DESC;

-- 4. Revenue by month and mode (paid invoices)
SELECT DATE_TRUNC('month', i.paid_at) AS month, s.mode, SUM(i.total) AS revenue
FROM invoices i
JOIN shipments s ON s.id = i.shipment_id
WHERE i.paid
GROUP BY 1, 2
ORDER BY 1, 3 DESC;

-- 5. Outstanding receivables per customer
SELECT c.name, COUNT(*) AS unpaid_invoices, SUM(i.total) AS amount_due
FROM invoices i
JOIN shipments s ON s.id = i.shipment_id
JOIN customers c ON c.id = s.customer_id
WHERE NOT i.paid AND s.status <> 'cancelled'
GROUP BY c.name
ORDER BY amount_due DESC;

-- 6. Warehouse dwell time: how long shipments sat in bins
SELECT w.name AS warehouse, b.code AS bin, s.tracking_no,
       a.checked_in_at, a.checked_out_at,
       COALESCE(a.checked_out_at, NOW()) - a.checked_in_at AS dwell
FROM bin_allocations a
JOIN bins b       ON b.id = a.bin_id
JOIN warehouses w ON w.id = b.warehouse_id
JOIN shipments s  ON s.id = a.shipment_id
ORDER BY dwell DESC;
