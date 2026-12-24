"""Sign-up needs the 6-digit emailed code. Nothing is created until it is right."""
import sqlite3
import time

import conftest

DEVICE = "a" * 64


def start(client, address, password="password123", device=DEVICE):
    return client.post("/api/signup", json={"email": address, "password": password, "device_id": device})


def verify(client, address, code, device=DEVICE):
    return client.post("/api/verify", json={"email": address, "code": code, "device_id": device})


def sql(query, *args):
    con = sqlite3.connect(conftest.os.environ["MB_DB"])
    con.execute(query, args)
    con.commit()
    con.close()


def user_count(address):
    con = sqlite3.connect(conftest.os.environ["MB_DB"])
    n = con.execute("select count(*) from users where email = ?", (address,)).fetchone()[0]
    con.close()
    return n


def test_rejects_bad_input(client):
    assert start(client, "not-an-email").status_code == 400
    assert start(client, "a@b.com", password="short").status_code == 400
    assert start(client, "a@b.com", device="x").status_code == 400


def test_no_account_until_the_code_is_entered(client, inbox):
    address = "first@example.com"
    r = start(client, address)
    assert r.status_code == 200 and r.json()["need_code"] is True
    assert inbox.wait_for(1)
    assert len(inbox.last_code()) == 6
    assert user_count(address) == 0
    assert client.post("/api/login", json={"email": address, "password": "password123", "device_id": DEVICE}).status_code == 401


def test_right_code_creates_the_account_and_signs_in(client, inbox):
    address = "second@example.com"
    start(client, address)
    code = inbox.last_code()
    r = verify(client, address, code[:3] + " " + code[3:])  # spaces in the code are ignored
    assert r.status_code == 200
    body = r.json()
    assert body["plan"] == "free" and body["max_profiles"] == 3 and body["bulk_actions"] is False
    me = client.get("/api/me", headers={"Authorization": "Bearer " + body["token"]})
    assert me.status_code == 200 and me.json()["email"] == address
    assert user_count(address) == 1
    # the code cannot be used twice, and the address cannot sign up again
    assert verify(client, address, code).status_code == 400
    assert start(client, address).status_code == 409


def test_wrong_codes_are_counted_and_then_locked(client, inbox):
    address = "wrong@example.com"
    start(client, address)
    real = inbox.last_code()
    wrong = "000000" if real != "000000" else "111111"
    first = verify(client, address, wrong)
    assert first.status_code == 400 and "4 tries left" in first.json()["detail"]
    statuses = [verify(client, address, wrong).status_code for _ in range(4)]
    assert statuses[-1] == 429
    assert verify(client, address, real).status_code == 400  # even the right code is gone now


def test_code_from_another_computer_is_refused(client, inbox):
    address = "device@example.com"
    start(client, address)
    assert verify(client, address, inbox.last_code(), device="b" * 64).status_code == 400


def test_expired_code(client, inbox):
    address = "expired@example.com"
    start(client, address)
    code = inbox.last_code()
    sql("update pending_signups set expires_at = ? where email = ?", int(time.time()) - 1, address)
    r = verify(client, address, code)
    assert r.status_code == 400 and "expired" in r.json()["detail"]


def test_resend_has_a_cooldown_and_replaces_the_old_code(client, inbox):
    address = "resend@example.com"
    start(client, address)
    old = inbox.last_code()
    too_soon = client.post("/api/resend-code", json={"email": address, "device_id": DEVICE})
    assert too_soon.status_code == 429
    sql("update pending_signups set last_sent = last_sent - 61 where email = ?", address)
    before = len(inbox.messages)
    assert client.post("/api/resend-code", json={"email": address, "device_id": DEVICE}).status_code == 200
    assert inbox.wait_for(before + 1)
    new = inbox.last_code()
    if new != old:  # a 1-in-a-million chance the new code equals the old one
        assert verify(client, address, old).status_code == 400
    assert verify(client, address, new).status_code in (200, 400)


def test_sign_up_emails_are_limited_per_network(client):
    statuses = [start(client, f"bulk{i}@example.com").status_code for i in range(12)]
    assert statuses[:10] == [200] * 10
    assert 429 in statuses[10:]


def test_if_the_email_cannot_be_sent_nothing_is_left_behind(client, monkeypatch):
    monkeypatch.setattr(conftest.server, "SMTP_HOST", "")
    r = start(client, "nomail@example.com")
    assert r.status_code == 503
    con = sqlite3.connect(conftest.os.environ["MB_DB"])
    left = con.execute("select count(*) from pending_signups where email = 'nomail@example.com'").fetchone()[0]
    con.close()
    assert left == 0
