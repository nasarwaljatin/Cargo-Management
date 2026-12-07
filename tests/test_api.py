def _book(client, headers, **kw):
    body = {"origin_hub_id": 1, "dest_hub_id": 3, "mode": "road", "service": "standard", "weight_kg": 120,
            "length_cm": 80, "width_cm": 60, "height_cm": 50, "pieces": 2, "declared_value": 50000,
            "description": "Spare parts"} | kw
    return client.post("/shipments", headers=headers, json=body)


def test_public_quote_and_route(client):
    r = client.get("/routes", params={"origin_hub_id": 1, "dest_hub_id": 2, "mode": "road"})
    assert r.status_code == 200 and r.json()["path"] == ["DEL", "AMD", "BOM"]
    q = client.post("/quotes", json={"origin_hub_id": 1, "dest_hub_id": 2, "mode": "air", "weight_kg": 10,
                                     "length_cm": 50, "width_cm": 50, "height_cm": 50})
    assert q.status_code == 200 and q.json()["chargeable_kg"] == "21.0"


def test_shipper_books_and_tracks(client, shipper):
    r = _book(client, shipper)
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["customer_id"] == 1
    t = client.get(f"/track/{s['tracking_no']}")
    assert t.status_code == 200 and t.json()["status"] == "booked"
    assert "customer_id" not in t.json() and "declared_value" not in t.json()
    bad = s["tracking_no"][:-1] + str((int(s["tracking_no"][-1]) + 1) % 10)
    assert client.get(f"/track/{bad}").status_code == 400
    inv = client.get(f"/shipments/{s['id']}/invoice", headers=shipper)
    assert inv.status_code == 200 and float(inv.json()["total"]) > 0
    notes = client.get("/notifications", headers=shipper).json()
    assert any(s["tracking_no"] in n["message"] for n in notes)


def test_shipper_isolation(client, shipper, agent):
    other = _book(client, agent, customer_id=2).json()
    assert client.get(f"/shipments/{other['id']}", headers=shipper).status_code == 404
    assert all(x["customer_id"] == 1 for x in client.get("/shipments", headers=shipper).json())
    assert client.get("/vehicles", headers=shipper).status_code == 403
    r = client.post(f"/shipments/{other['id']}/status", headers=shipper, json={"status": "cancelled"})
    assert r.status_code == 404


def test_shipper_can_only_cancel(client, shipper):
    s = _book(client, shipper).json()
    r = client.post(f"/shipments/{s['id']}/status", headers=shipper, json={"status": "picked_up"})
    assert r.status_code == 403
    r = client.post(f"/shipments/{s['id']}/status", headers=shipper, json={"status": "cancelled"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"


def test_agent_dispatch_flow(client, agent, wh):
    s = _book(client, agent, customer_id=3, origin_hub_id=1, dest_hub_id=8).json()  # DEL -> AMD
    for st in ("picked_up", "at_hub"):
        assert client.post(f"/shipments/{s['id']}/status", headers=agent, json={"status": st}).status_code == 200
    assert client.post("/warehouses/1/check-in", headers=wh, json={"shipment_id": s["id"]}).status_code == 200
    trip = client.post("/trips", headers=agent, json={"vehicle_id": 1, "dest_hub_id": 8}).json()
    plan = client.get(f"/trips/{trip['id']}/load-plan", headers=agent).json()
    assert s["id"] in plan["loaded"]
    assert client.post(f"/trips/{trip['id']}/shipments", headers=agent,
                       json={"shipment_ids": plan["loaded"]}).status_code == 200
    csv = client.get(f"/trips/{trip['id']}/manifest", params={"format": "csv"}, headers=agent)
    assert csv.status_code == 200 and s["tracking_no"] in csv.text
    assert client.post(f"/trips/{trip['id']}/depart", headers=agent).json()["status"] == "departed"
    assert client.post(f"/trips/{trip['id']}/arrive", headers=agent).json()["status"] == "arrived"
    t = client.get(f"/track/{s['tracking_no']}").json()
    assert t["current_location"] == "Ahmedabad" and t["status"] == "at_hub"


def test_roles(client, wh, agent, admin):
    assert client.post("/trips", headers=wh, json={"vehicle_id": 1, "dest_hub_id": 8}).status_code == 403
    assert client.get("/warehouses", headers=wh).status_code == 200
    assert client.get("/audit", headers=agent).status_code == 403
    assert client.get("/audit", headers=admin).status_code == 200


def test_domain_errors_map_to_http(client, agent):
    s = _book(client, agent, customer_id=1).json()
    r = client.post(f"/shipments/{s['id']}/status", headers=agent, json={"status": "delivered"})
    assert r.status_code == 409 and "Cannot move" in r.json()["detail"]


def test_index(client):
    assert "Cargo" in client.get("/").text
