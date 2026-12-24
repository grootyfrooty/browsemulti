"""Checkout, the payment notification, and license delivery. The payment gateway is faked."""
import hashlib
import hmac
import json

import conftest

server = conftest.server


def buy(client, plan="pro", address="buyer@example.com"):
    r = client.post("/api/checkout", json={"plan": plan, "email": address})
    assert r.status_code == 200, r.text
    return r.json()["order_id"], r.json()["payment_url"]


def sign(data, secret="ipn_test_secret"):
    return hmac.new(secret.encode(), json.dumps(data, sort_keys=True, separators=(",", ":")).encode(), hashlib.sha512).hexdigest()


def notify(client, data, signature=None):
    return client.post(
        "/api/nowpayments-ipn",
        content=json.dumps(data).encode(),
        headers={"x-nowpayments-sig": sign(data) if signature is None else signature},
    )


def order(client, admin, order_id):
    return next(o for o in client.get("/admin/orders", headers=admin).json() if o["id"] == order_id)


def finished(order_id, amount):
    return {"payment_id": 1, "payment_status": "finished", "price_amount": amount, "price_currency": "usd", "order_id": order_id}


def test_price_comes_from_the_server_only(client, gateway):
    r = client.post("/api/checkout", json={"plan": "pro", "email": "a@b.com", "price": 0.01, "usd": 0.01})
    assert r.status_code == 200
    sent = json.loads(gateway.requests[0][2])
    assert sent["price_amount"] == server.PRICES["pro"]["usd"] and sent["price_currency"] == "usd"
    assert client.post("/api/checkout", json={"plan": "nope", "email": "a@b.com"}).status_code == 400


def test_waiting_and_partial_payments_do_not_pay_the_order(client, gateway, admin, inbox):
    order_id, _ = buy(client)
    for status in ("waiting", "confirming", "partially_paid", "failed", "expired"):
        r = notify(client, {**finished(order_id, 9), "payment_status": status})
        assert r.status_code == 200
    assert order(client, admin, order_id)["status"] == "pending"


def test_a_forged_notification_is_rejected(client, gateway, admin):
    order_id, _ = buy(client)
    gateway.payment = {"payment_status": "waiting", "order_id": order_id}  # the gateway says: not paid
    assert notify(client, finished(order_id, 9), signature="ab" * 64).status_code == 403
    gateway.payment = {"payment_status": "finished", "order_id": "BM-SOMEONE-ELSE", "price_amount": 9, "price_currency": "usd"}
    assert notify(client, finished(order_id, 9), signature="").status_code == 403
    assert order(client, admin, order_id)["status"] == "pending"


def test_too_small_an_amount_does_not_pay_the_order(client, gateway, admin):
    order_id, _ = buy(client, "pro")
    assert notify(client, finished(order_id, 1)).status_code == 200
    assert order(client, admin, order_id)["status"] == "pending"


def test_paid_order_makes_one_code_and_one_email_even_if_notified_twice(client, gateway, admin, inbox):
    order_id, _ = buy(client, "pro", "code@example.com")
    before = len(inbox.messages)
    assert notify(client, finished(order_id, 9)).text == "ok"
    assert inbox.wait_for(before + 1)
    paid = order(client, admin, order_id)
    assert paid["status"] == "paid" and paid["plan"] == "pro" and paid["code"].startswith("MB-")
    assert paid["code"] in inbox.last_body()
    assert notify(client, finished(order_id, 9)).text == "ok"
    assert len(inbox.messages) == before + 1
    assert order(client, admin, order_id)["code"] == paid["code"]


def test_signature_mismatch_is_accepted_when_the_gateway_confirms(client, gateway, admin, inbox):
    order_id, _ = buy(client, "pro", "confirm@example.com")
    gateway.payment = {"payment_status": "finished", "order_id": order_id, "price_amount": 9, "price_currency": "usd", "payment_id": 1}
    before = len(inbox.messages)
    assert notify(client, finished(order_id, 9), signature="00" * 64).status_code == 200
    assert inbox.wait_for(before + 1)
    assert order(client, admin, order_id)["status"] == "paid"


def test_a_code_upgrades_an_account_once(client, gateway, admin, inbox):
    order_id, _ = buy(client, "pro", "redeem@example.com")
    notify(client, finished(order_id, 9))
    code = order(client, admin, order_id)["code"]
    device = "c" * 64
    client.post("/api/signup", json={"email": "owner@example.com", "password": "password123", "device_id": device})
    token = client.post("/api/verify", json={"email": "owner@example.com", "code": inbox.last_code(), "device_id": device}).json()["token"]
    headers = {"Authorization": "Bearer " + token}
    r = client.post("/api/redeem", json={"code": code.lower().replace("-", " ")}, headers=headers)  # messy typing is accepted
    assert r.status_code == 200
    assert r.json()["plan"] == "pro" and r.json()["max_profiles"] == 100 and r.json()["bulk_actions"] is True
    assert client.post("/api/redeem", json={"code": code}, headers=headers).status_code in (400, 404, 409)


def test_checkout_is_rate_limited(client, gateway):
    statuses = [client.post("/api/checkout", json={"plan": "starter", "email": f"r{i}@example.com"}).status_code for i in range(12)]
    assert statuses[:10] == [200] * 10
    assert 429 in statuses[10:]


def test_gateway_failure_is_reported_not_hidden(client, monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("gateway down")

    monkeypatch.setattr(server, "create_invoice", boom)
    assert client.post("/api/checkout", json={"plan": "starter", "email": "x@example.com"}).status_code == 502
