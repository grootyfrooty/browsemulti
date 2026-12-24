"""Shared test setup: a throwaway database, a local mail catcher, and a fake payment gateway.

Nothing here talks to the internet. The environment is set before the server module is imported,
because the server reads its settings when it loads.
"""
import email
import json
import os
import re
import sys
import tempfile
import time

import pytest

SERVER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SERVER_DIR)

os.environ.update(
    MB_DB=os.path.join(tempfile.mkdtemp(), "test.db"),
    ADMIN_TOKEN="test-admin-token",
    BASE_URL="http://testserver",
    NOWPAYMENTS_API_KEY="np_test_key",
    NOWPAYMENTS_IPN_SECRET="ipn_test_secret",
    NOWPAYMENTS_SANDBOX="1",
    PAYMENT_PROVIDER="nowpayments",
    SMTP_HOST="127.0.0.1",
    SMTP_PORT="8031",
)

from aiosmtpd.controller import Controller  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app as server  # noqa: E402


class Inbox:
    """Collects every email the server sends."""

    def __init__(self):
        self.messages = []

    async def handle_DATA(self, srv, session, envelope):
        self.messages.append(email.message_from_bytes(envelope.content))
        return "250 OK"

    def last_body(self):
        return self.messages[-1].get_payload(decode=True).decode()

    def last_code(self):
        return re.search(r"\b(\d{6})\b", self.last_body()).group(1)

    def wait_for(self, count, seconds=5):
        end = time.time() + seconds
        while len(self.messages) < count and time.time() < end:
            time.sleep(0.05)
        return len(self.messages) >= count


@pytest.fixture(scope="session")
def inbox():
    box = Inbox()
    controller = Controller(box, hostname="127.0.0.1", port=8031)
    controller.start()
    yield box
    controller.stop()


@pytest.fixture()
def client(inbox):
    server.code_mail_times.clear()
    server.checkout_times.clear()
    server.failures.clear()
    return TestClient(server.app)


@pytest.fixture()
def admin():
    return {"Authorization": "Bearer test-admin-token"}


class FakeGateway:
    """Stands in for NOWPayments: records invoice requests and answers payment look-ups."""

    def __init__(self):
        self.requests = []
        self.payment = {}

    def urlopen(self, req, timeout=0):
        self.requests.append((req.full_url, req.get_method(), req.data))
        if req.full_url.endswith("/invoice"):
            order_id = json.loads(req.data)["order_id"]
            answer = {"id": "inv-" + order_id, "invoice_url": "https://pay.example/" + order_id}
        else:
            answer = self.payment
        return _Response(answer)


class _Response:
    def __init__(self, data):
        self.data = data

    def read(self):
        return json.dumps(self.data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture()
def gateway(monkeypatch):
    fake = FakeGateway()
    monkeypatch.setattr(server.urllib.request, "urlopen", fake.urlopen)
    return fake
