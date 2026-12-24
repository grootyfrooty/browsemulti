"""Multibrowser license server (Step 2): accounts, devices, plans and license codes.

Run:   uvicorn app:app --host 0.0.0.0 --port 8000
Needs: environment variable ADMIN_TOKEN (a long secret that only you know).
Data:  one SQLite file, multibrowser.db (set MB_DB to change where it lives).
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

DB_PATH = os.environ.get("MB_DB", "multibrowser.db")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "")
DAY = 86400

# What each plan allows. Change prices and limits here, not in the app.
PLANS = {
    "free": {"max_profiles": 3, "bulk_actions": False},      # bulk_actions = Delete all / Quit all
    "starter": {"max_profiles": 20, "bulk_actions": True},
    "pro": {"max_profiles": 100, "bulk_actions": True},
    "unlimited": {"max_profiles": 65535, "bulk_actions": True},
}

app = FastAPI(title="BrowseMulti server", docs_url=None, redoc_url=None, openapi_url=None)


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def setup():
    con = db()
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            salt BLOB NOT NULL,
            pw_hash BLOB NOT NULL,
            plan TEXT NOT NULL DEFAULT 'free',
            plan_expires INTEGER,              -- unix time, NULL = never
            created_at INTEGER NOT NULL,
            signup_ip TEXT,
            signup_device TEXT
        );
        CREATE TABLE IF NOT EXISTS devices (   -- every PC a user has logged in from
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            device_hash TEXT NOT NULL,
            first_seen INTEGER NOT NULL,
            last_seen INTEGER NOT NULL,
            UNIQUE(user_id, device_hash)
        );
        CREATE INDEX IF NOT EXISTS devices_by_hash ON devices(device_hash);
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            device_hash TEXT NOT NULL,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,               -- our order number, e.g. BM-1A2B3C4D5E
            email TEXT NOT NULL,
            plan TEXT NOT NULL,
            days INTEGER NOT NULL,
            amount REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',   -- pending / paid / failed
            track_id TEXT,
            payment_url TEXT,
            code TEXT,
            emailed INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            paid_at INTEGER,
            ip TEXT
        );
        CREATE INDEX IF NOT EXISTS orders_by_track ON orders(track_id);
        CREATE TABLE IF NOT EXISTS pending_signups (   -- accounts waiting for the emailed code
            email TEXT PRIMARY KEY,
            salt BLOB NOT NULL,
            pw_hash BLOB NOT NULL,
            device_hash TEXT NOT NULL,
            ip TEXT,
            code_hash TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            resends INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL,
            last_sent INTEGER NOT NULL,
            expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS license_codes (
            code TEXT PRIMARY KEY,
            plan TEXT NOT NULL,
            days INTEGER NOT NULL,             -- 0 = lifetime
            note TEXT,
            created_at INTEGER NOT NULL,
            redeemed_by INTEGER REFERENCES users(id),
            redeemed_at INTEGER
        );
        """
    )
    con.commit()
    con.close()


setup()

# ---------- helpers ----------
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
DEVICE_RE = re.compile(r"^[0-9a-f]{64}$")
failures = {}  # (ip, email) -> list of times, for slowing down password guessing
code_mail_times = {}  # ip -> times verification emails were sent (stops people using us to spam addresses)
CODE_LIFETIME = 15 * 60   # seconds a verification code works
CODE_TRIES = 5            # wrong guesses allowed per code
CODE_COOLDOWN = 60        # seconds between emails to the same address
CODE_RESENDS = 5          # extra emails allowed per signup
CODE_EMAILS_PER_IP_HOUR = 10


def hash_password(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def client_ip(request):
    """The visitor's real IP. Requests arrive through the Cloudflare tunnel from this same PC, so
    the direct address is local; in that case Cloudflare's header holds the real one."""
    direct = request.client.host if request.client else ""
    if direct in ("127.0.0.1", "::1"):
        return request.headers.get("cf-connecting-ip", direct)
    return direct


def check_device(device_id):
    device_id = (device_id or "").strip().lower()
    if not DEVICE_RE.match(device_id):
        raise HTTPException(400, "Bad device id.")
    return device_id


def too_many_failures(ip, email):
    now = time.time()
    recent = [t for t in failures.get((ip, email), []) if now - t < 600]
    failures[(ip, email)] = recent
    return len(recent) >= 5


def effective_plan(user):
    """The plan that counts today. An expired plan falls back to free (nothing is deleted)."""
    if user["plan"] != "free" and user["plan_expires"] and user["plan_expires"] < time.time():
        return "free"
    return user["plan"]


def entitlements(user):
    plan = effective_plan(user)
    info = PLANS[plan]
    return {
        "email": user["email"],
        "plan": plan,
        "max_profiles": info["max_profiles"],
        "bulk_actions": info["bulk_actions"],
        "expires": user["plan_expires"] if plan != "free" else None,
    }


def remember_device(con, user_id, device_hash):
    now = int(time.time())
    con.execute(
        "INSERT INTO devices(user_id, device_hash, first_seen, last_seen) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id, device_hash) DO UPDATE SET last_seen=excluded.last_seen",
        (user_id, device_hash, now, now),
    )


def new_session(con, user_id, device_hash):
    token = secrets.token_urlsafe(32)
    con.execute(
        "INSERT INTO sessions(token_hash, user_id, device_hash, created_at) VALUES(?,?,?,?)",
        (token_hash(token), user_id, device_hash, int(time.time())),
    )
    return token


def current_user(con, authorization):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Please log in.")
    row = con.execute(
        "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
        (token_hash(authorization[7:].strip()),),
    ).fetchone()
    if not row:
        raise HTTPException(401, "Please log in again.")
    return row


def need_admin(authorization):
    supplied = (authorization or "")[7:].strip() if (authorization or "").lower().startswith("bearer ") else ""
    if not ADMIN_TOKEN or not hmac.compare_digest(supplied, ADMIN_TOKEN):
        raise HTTPException(403, "Not allowed.")


# ---------- requests ----------
class Credentials(BaseModel):
    email: str
    password: str
    device_id: str  # sha256 of this PC's id, made by the app


class Redeem(BaseModel):
    code: str


class NewCode(BaseModel):
    plan: str
    days: int = 30  # 0 = lifetime
    count: int = 1
    note: str = ""


class GrantPlan(BaseModel):
    email: str
    plan: str
    days: int = 30


# ---------- public API (used by the app) ----------
@app.get("/api/health")
def health():
    return {"ok": True}


def code_hash(email, code):
    return hashlib.sha256(f"{email}|{code}".encode()).hexdigest()


def send_signup_code(email, code):
    text = (
        f"Your BrowseMulti verification code is:\n\n    {code}\n\n"
        f"Type it into the BrowseMulti app. It works for {CODE_LIFETIME // 60} minutes.\n\n"
        "If you did not try to create an account, you can ignore this email.\n"
    )
    return send_email(email, "Your BrowseMulti verification code", text)


def too_many_code_emails(ip):
    now = time.time()
    recent = [t for t in code_mail_times.get(ip, []) if now - t < 3600]
    code_mail_times[ip] = recent
    if len(recent) >= CODE_EMAILS_PER_IP_HOUR:
        return True
    recent.append(now)
    return False


@app.post("/api/signup")
def signup(body: Credentials, request: Request):
    """Step 1 of 2: check the details and email a 6-digit code. The account is made when the code is entered."""
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 200:
        raise HTTPException(400, "Please enter a real email address.")
    if len(body.password) < 8 or len(body.password) > 200:
        raise HTTPException(400, "The password must be at least 8 characters.")
    device = check_device(body.device_id)
    ip = client_ip(request)
    con = db()
    if con.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
        con.close()
        raise HTTPException(409, "This email already has an account. Please log in.")
    now = int(time.time())
    old = con.execute("SELECT last_sent FROM pending_signups WHERE email = ?", (email,)).fetchone()
    if old and now - old["last_sent"] < CODE_COOLDOWN:
        con.close()
        raise HTTPException(429, f"A code was just sent. Wait {CODE_COOLDOWN - (now - old['last_sent'])} seconds, then try again.")
    if too_many_code_emails(ip):
        con.close()
        raise HTTPException(429, "Too many sign-up attempts from this network. Try again in an hour.")
    code = f"{secrets.randbelow(10**6):06d}"
    salt = secrets.token_bytes(16)
    con.execute(
        "INSERT OR REPLACE INTO pending_signups(email, salt, pw_hash, device_hash, ip, code_hash, attempts, resends, created_at, last_sent, expires_at) "
        "VALUES(?,?,?,?,?,?,0,0,?,?,?)",
        (email, salt, hash_password(body.password, salt), device, ip, code_hash(email, code), now, now, now + CODE_LIFETIME),
    )
    con.commit()
    if not send_signup_code(email, code):
        con.execute("DELETE FROM pending_signups WHERE email = ?", (email,))
        con.commit()
        con.close()
        raise HTTPException(503, "We could not send the email. Check the address, or try again in a minute.")
    con.close()
    return {"need_code": True, "email": email, "minutes": CODE_LIFETIME // 60}


class VerifyCode(BaseModel):
    email: str
    code: str
    device_id: str


class ResendCode(BaseModel):
    email: str
    device_id: str


@app.post("/api/verify")
def verify(body: VerifyCode, request: Request):
    """Step 2 of 2: the right code makes the account and signs the customer in."""
    email = body.email.strip().lower()
    device = check_device(body.device_id)
    code = re.sub(r"\D", "", body.code)
    con = db()
    pending = con.execute("SELECT * FROM pending_signups WHERE email = ?", (email,)).fetchone()
    now = int(time.time())
    if not pending or pending["device_hash"] != device:
        con.close()
        raise HTTPException(400, "No sign-up is waiting for this email. Please create the account again.")
    if pending["expires_at"] < now:
        con.execute("DELETE FROM pending_signups WHERE email = ?", (email,))
        con.commit()
        con.close()
        raise HTTPException(400, "This code has expired. Please create the account again.")
    if not hmac.compare_digest(code_hash(email, code), pending["code_hash"]):
        left = CODE_TRIES - pending["attempts"] - 1
        if left <= 0:
            con.execute("DELETE FROM pending_signups WHERE email = ?", (email,))
            con.commit()
            con.close()
            raise HTTPException(429, "Too many wrong codes. Please create the account again.")
        con.execute("UPDATE pending_signups SET attempts = attempts + 1 WHERE email = ?", (email,))
        con.commit()
        con.close()
        raise HTTPException(400, f"That code is not right. {left} {'try' if left == 1 else 'tries'} left.")
    try:
        cursor = con.execute(
            "INSERT INTO users(email, salt, pw_hash, created_at, signup_ip, signup_device) VALUES(?,?,?,?,?,?)",
            (email, pending["salt"], pending["pw_hash"], now, pending["ip"], pending["device_hash"]),
        )
    except sqlite3.IntegrityError:
        con.execute("DELETE FROM pending_signups WHERE email = ?", (email,))
        con.commit()
        con.close()
        raise HTTPException(409, "This email already has an account. Please log in.")
    user_id = cursor.lastrowid
    con.execute("DELETE FROM pending_signups WHERE email = ?", (email,))
    remember_device(con, user_id, device)
    token = new_session(con, user_id, device)
    con.commit()
    user = con.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    result = {"token": token, **entitlements(user)}
    con.close()
    return result


@app.post("/api/resend-code")
def resend_code(body: ResendCode, request: Request):
    email = body.email.strip().lower()
    device = check_device(body.device_id)
    con = db()
    pending = con.execute("SELECT * FROM pending_signups WHERE email = ?", (email,)).fetchone()
    now = int(time.time())
    if not pending or pending["device_hash"] != device or pending["expires_at"] < now:
        con.close()
        raise HTTPException(400, "This sign-up has expired. Please create the account again.")
    if now - pending["last_sent"] < CODE_COOLDOWN:
        con.close()
        raise HTTPException(429, f"Wait {CODE_COOLDOWN - (now - pending['last_sent'])} seconds before asking for another code.")
    if pending["resends"] >= CODE_RESENDS or too_many_code_emails(client_ip(request)):
        con.close()
        raise HTTPException(429, "Too many codes requested. Please try again later.")
    code = f"{secrets.randbelow(10**6):06d}"
    con.execute(
        "UPDATE pending_signups SET code_hash = ?, attempts = 0, resends = resends + 1, last_sent = ?, expires_at = ? WHERE email = ?",
        (code_hash(email, code), now, now + CODE_LIFETIME, email),
    )
    con.commit()
    con.close()
    if not send_signup_code(email, code):
        raise HTTPException(503, "We could not send the email. Try again in a minute.")
    return {"ok": True, "minutes": CODE_LIFETIME // 60}


@app.post("/api/login")
def login(body: Credentials, request: Request):
    email = body.email.strip().lower()
    ip = client_ip(request)
    if too_many_failures(ip, email):
        raise HTTPException(429, "Too many wrong tries. Wait 10 minutes.")
    device = check_device(body.device_id)
    con = db()
    user = con.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    good = user is not None and hmac.compare_digest(hash_password(body.password, user["salt"]), user["pw_hash"])
    if not good:
        failures.setdefault((ip, email), []).append(time.time())
        con.close()
        raise HTTPException(401, "Wrong email or password.")
    remember_device(con, user["id"], device)
    token = new_session(con, user["id"], device)
    con.commit()
    result = {"token": token, **entitlements(user)}
    con.close()
    return result


@app.get("/api/me")
def me(authorization: str = Header(default="")):
    con = db()
    result = entitlements(current_user(con, authorization))
    con.close()
    return result


@app.post("/api/logout")
def logout(authorization: str = Header(default="")):
    con = db()
    current_user(con, authorization)
    con.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(authorization[7:].strip()),))
    con.commit()
    con.close()
    return {"ok": True}


@app.post("/api/redeem")
def redeem(body: Redeem, authorization: str = Header(default="")):
    code = re.sub(r"[^A-Z0-9]", "", body.code.upper())
    con = db()
    user = current_user(con, authorization)
    row = con.execute("SELECT * FROM license_codes WHERE REPLACE(code,'-','') = ?", (code,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "This license code is not valid.")
    # Only the first person to use a code gets it. This update succeeds for exactly one caller.
    claimed = con.execute(
        "UPDATE license_codes SET redeemed_by = ?, redeemed_at = ? WHERE code = ? AND redeemed_by IS NULL",
        (user["id"], int(time.time()), row["code"]),
    ).rowcount
    if not claimed:
        con.close()
        raise HTTPException(409, "This license code was already used.")
    now = time.time()
    # If they already have time left on the same plan, add to it instead of losing it.
    start = max(now, user["plan_expires"] or 0) if (user["plan"] == row["plan"] and user["plan_expires"]) else now
    expires = None if row["days"] == 0 else int(start + row["days"] * DAY)
    con.execute("UPDATE users SET plan = ?, plan_expires = ? WHERE id = ?", (row["plan"], expires, user["id"]))
    con.commit()
    updated = con.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    result = entitlements(updated)
    con.close()
    return result


# ---------- admin API (only you; Step 4 will call this after a payment) ----------
def make_code():
    raw = secrets.token_hex(8).upper()
    return "MB-" + "-".join(raw[i : i + 4] for i in range(0, 16, 4))


@app.post("/admin/codes")
def admin_new_codes(body: NewCode, authorization: str = Header(default="")):
    need_admin(authorization)
    if body.plan not in PLANS or body.plan == "free":
        raise HTTPException(400, "Plan must be starter, pro or unlimited.")
    if not 0 <= body.days <= 3650 or not 1 <= body.count <= 100:
        raise HTTPException(400, "Bad days or count.")
    con = db()
    codes = []
    for _ in range(body.count):
        code = make_code()
        con.execute(
            "INSERT INTO license_codes(code, plan, days, note, created_at) VALUES(?,?,?,?,?)",
            (code, body.plan, body.days, body.note, int(time.time())),
        )
        codes.append(code)
    con.commit()
    con.close()
    return {"codes": codes}


@app.post("/admin/grant")
def admin_grant(body: GrantPlan, authorization: str = Header(default="")):
    need_admin(authorization)
    if body.plan not in PLANS:
        raise HTTPException(400, "Unknown plan.")
    con = db()
    user = con.execute("SELECT * FROM users WHERE email = ?", (body.email.strip().lower(),)).fetchone()
    if not user:
        con.close()
        raise HTTPException(404, "No account with that email.")
    expires = None if body.days == 0 or body.plan == "free" else int(time.time() + body.days * DAY)
    con.execute("UPDATE users SET plan = ?, plan_expires = ? WHERE id = ?", (body.plan, expires, user["id"]))
    con.commit()
    con.close()
    return {"ok": True}


@app.get("/admin/users")
def admin_users(authorization: str = Header(default="")):
    need_admin(authorization)
    con = db()
    rows = con.execute(
        "SELECT u.email, u.plan, u.plan_expires, u.created_at, u.signup_ip, "
        "(SELECT COUNT(*) FROM devices d WHERE d.user_id = u.id) AS devices FROM users u ORDER BY u.id DESC LIMIT 500"
    ).fetchall()
    con.close()
    return [dict(r) for r in rows]


# ---------- payment: OxaPay crypto invoices ----------
import json
import smtplib
import threading
import urllib.error
import urllib.request
from email.message import EmailMessage

OXAPAY_KEY = os.environ.get("OXAPAY_MERCHANT_KEY", "")
OXAPAY_SANDBOX = os.environ.get("OXAPAY_SANDBOX", "0") == "1"   # 1 = test mode, no real money
BASE_URL = os.environ.get("BASE_URL", "https://browsemulti.com").rstrip("/")
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
MAIL_FROM = os.environ.get("MAIL_FROM", "BrowseMulti <support@browsemulti.com>")
NOW_KEY = os.environ.get("NOWPAYMENTS_API_KEY", "")
NOW_IPN_SECRET = os.environ.get("NOWPAYMENTS_IPN_SECRET", "")
NOW_SANDBOX = os.environ.get("NOWPAYMENTS_SANDBOX", "0") == "1"
NOW_API = "https://api-sandbox.nowpayments.io/v1" if NOW_SANDBOX else "https://api.nowpayments.io/v1"
# Which gateway makes new invoices: "oxapay" or "nowpayments". Empty = whichever has a key (OxaPay first).
NOW_FIXED_RATE = os.environ.get("NOWPAYMENTS_FIXED_RATE", "0") == "1"
NOW_UA = "BrowseMulti/1.0 (+https://browsemulti.com)"
PAYMENT_PROVIDER = os.environ.get("PAYMENT_PROVIDER", "").strip().lower()

# Prices live HERE, on the server. The website can't change what a customer pays.
PRICES = {
    "starter": {"usd": 4, "days": 30, "label": "Starter (30 days)"},
    "pro": {"usd": 9, "days": 30, "label": "Pro (30 days)"},
    "unlimited": {"usd": 49, "days": 0, "label": "Lifetime"},
}
checkout_times = {}  # ip -> recent invoice times, to stop invoice spam


class Checkout(BaseModel):
    plan: str
    email: str


def oxapay_create_invoice(order_id, email, plan, usd):
    """Ask OxaPay for a payment page. Returns (track_id, payment_url)."""
    body = {
        "amount": usd,
        "currency": "USD",
        "lifetime": 60,
        "under_paid_coverage": 0,           # the full price must be paid
        "callback_url": BASE_URL + "/api/oxapay-webhook",
        "return_url": f"{BASE_URL}/thanks.html?o={order_id}",
        "email": email,
        "order_id": order_id,
        "description": f"BrowseMulti {PRICES[plan]['label']}",
        "sandbox": OXAPAY_SANDBOX,
    }
    request = urllib.request.Request(
        "https://api.oxapay.com/v1/payment/invoice",
        data=json.dumps(body).encode(),
        headers={"merchant_api_key": OXAPAY_KEY, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read())["data"]
    return str(data["track_id"]), data["payment_url"]


def nowpayments_create_invoice(order_id, email, plan, usd):
    """Ask NOWPayments for a payment page. Returns (invoice id, payment url)."""
    body = {
        "price_amount": usd,
        "price_currency": "usd",
        "order_id": order_id,
        "order_description": f"BrowseMulti {PRICES[plan]['label']}",
        "ipn_callback_url": BASE_URL + "/api/nowpayments-ipn",
        "success_url": f"{BASE_URL}/thanks.html?o={order_id}",
        "cancel_url": BASE_URL + "/buy.html",
        "is_fixed_rate": NOW_FIXED_RATE,    # off by default: a locked rate can raise the minimum amount
        "is_fee_paid_by_user": False,
    }
    request = urllib.request.Request(
        NOW_API + "/invoice", data=json.dumps(body).encode(), method="POST",
        headers={"x-api-key": NOW_KEY, "Content-Type": "application/json", "Accept": "application/json", "User-Agent": NOW_UA},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as error:
        # Show what NOWPayments said (never our key), so the cause is visible in the server window.
        print(f"NOWPAYMENTS said HTTP {error.code} for {NOW_API} (sandbox={NOW_SANDBOX}):", error.read()[:300])
        raise
    return str(data["id"]), data["invoice_url"]


def nowpayments_get_payment(payment_id):
    """Ask NOWPayments directly about a payment. This is the answer we trust most."""
    request = urllib.request.Request(NOW_API + f"/payment/{payment_id}", headers={"x-api-key": NOW_KEY, "Accept": "application/json", "User-Agent": NOW_UA})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def active_provider():
    if PAYMENT_PROVIDER in ("oxapay", "nowpayments"):
        key = OXAPAY_KEY if PAYMENT_PROVIDER == "oxapay" else NOW_KEY
        return PAYMENT_PROVIDER if key else ""
    return "oxapay" if OXAPAY_KEY else ("nowpayments" if NOW_KEY else "")


def create_invoice(order_id, email, plan, usd):
    if active_provider() == "nowpayments":
        return nowpayments_create_invoice(order_id, email, plan, usd)
    return oxapay_create_invoice(order_id, email, plan, usd)


def js_dumps(value):
    """JSON the way JavaScript writes it (sorted keys, no spaces). NOWPayments signs its messages this way."""
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + js_dumps(value[k]) for k in sorted(value)) + "}"
    if isinstance(value, list):
        return "[" + ",".join(js_dumps(v) for v in value) + "]"
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e21:
            return str(int(value))
        return repr(value).replace("e-0", "e-").replace("e+0", "e+")
    return json.dumps(value, ensure_ascii=False)


def send_email(to, subject, text):
    """Send through any SMTP service (Brevo, Resend, your own mailbox...). Returns True if sent."""
    if not SMTP_HOST:
        return False
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = MAIL_FROM, to, subject
    message.set_content(text)
    try:
        if SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20)
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20)
            server.ehlo()
            if server.has_extn("starttls"):
                server.starttls()
                server.ehlo()
        if SMTP_USER:
            server.login(SMTP_USER, SMTP_PASS)
        server.send_message(message)
        server.quit()
        return True
    except Exception as error:  # keep the order; the admin can resend
        print("EMAIL FAILED:", error)
        return False


def deliver_code(order_id):
    """Email the license code of a paid order and remember that it was sent."""
    con = db()
    order = con.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not order or not order["code"]:
        con.close()
        return False
    plan = PRICES[order["plan"]]
    how_long = "It has no end date." if plan["days"] == 0 else f"It works for {plan['days']} days from the day you enter it."
    text = (
        f"Thank you for your purchase.\n\nYour BrowseMulti license code:\n\n    {order['code']}\n\n"
        f"Plan: {plan['label']}. {how_long}\n\n"
        "How to use it:\n1. Open BrowseMulti and sign in.\n2. Click Account.\n3. Paste the code and click Redeem.\n\n"
        f"Order number: {order['id']}\nNeed help? Reply to this email or write to support@browsemulti.com.\n"
    )
    sent = send_email(order["email"], "Your BrowseMulti license code", text)
    if sent:
        con.execute("UPDATE orders SET emailed = 1 WHERE id = ?", (order_id,))
        con.commit()
    con.close()
    return sent


@app.post("/api/checkout")
def checkout(body: Checkout, request: Request):
    if not active_provider():
        raise HTTPException(503, "Payments are not switched on yet. Please check back soon.")
    if body.plan not in PRICES:
        raise HTTPException(400, "Please choose a plan.")
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email) or len(email) > 200:
        raise HTTPException(400, "Please enter a real email address.")
    ip = client_ip(request)
    now = time.time()
    recent = [t for t in checkout_times.get(ip, []) if now - t < 3600]
    if len(recent) >= 10:
        raise HTTPException(429, "Too many tries. Please wait a while and try again.")
    checkout_times[ip] = recent + [now]
    plan = PRICES[body.plan]
    order_id = "BM-" + secrets.token_hex(5).upper()
    con = db()
    con.execute(
        "INSERT INTO orders(id, email, plan, days, amount, created_at, ip) VALUES(?,?,?,?,?,?,?)",
        (order_id, email, body.plan, plan["days"], plan["usd"], int(now), ip),
    )
    con.commit()
    try:
        track_id, payment_url = create_invoice(order_id, email, body.plan, plan["usd"])
    except Exception as error:
        print("PAYMENT INVOICE FAILED:", error)
        con.execute("UPDATE orders SET status = 'failed' WHERE id = ?", (order_id,))
        con.commit()
        con.close()
        raise HTTPException(502, "We could not start the payment. Please try again in a minute.")
    con.execute("UPDATE orders SET track_id = ?, payment_url = ? WHERE id = ?", (track_id, payment_url, order_id))
    con.commit()
    con.close()
    return {"payment_url": payment_url, "order_id": order_id}


def settle(order, note=""):
    """An order is paid: make the license code once, then email it. Safe to call again for the same order."""
    con = db()
    claimed = con.execute(
        "UPDATE orders SET status = 'paid', paid_at = ? WHERE id = ? AND status = 'pending'",
        (int(time.time()), order["id"]),
    ).rowcount
    if claimed:
        code = make_code()
        con.execute(
            "INSERT INTO license_codes(code, plan, days, note, created_at) VALUES(?,?,?,?,?)",
            (code, order["plan"], order["days"], f"order {order['id']}", int(time.time())),
        )
        con.execute("UPDATE orders SET code = ? WHERE id = ?", (code, order["id"]))
        print(f"PAID order {order['id']} {order['plan']} {note}")
    con.commit()
    con.close()
    if claimed or not order["emailed"]:
        threading.Thread(target=deliver_code, args=(order["id"],), daemon=True).start()


@app.post("/api/oxapay-webhook")
async def oxapay_webhook(request: Request):
    """OxaPay calls this when a payment changes. The call is checked with an HMAC signature."""
    raw = await request.body()
    given = request.headers.get("hmac", "").strip().lower()
    expected = hmac.new(OXAPAY_KEY.encode(), raw, hashlib.sha512).hexdigest() if OXAPAY_KEY else ""
    if not expected or not hmac.compare_digest(given, expected):
        raise HTTPException(403, "Bad signature.")
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Bad body.")
    plain_ok = lambda: __import__("fastapi").Response("ok", media_type="text/plain")
    if str(data.get("type", "")).lower() != "invoice" or str(data.get("status", "")).lower() != "paid":
        return plain_ok()          # "Paying", "Expired" and so on: nothing to do yet
    track_id = str(data.get("track_id", ""))
    con = db()
    order = con.execute("SELECT * FROM orders WHERE track_id = ?", (track_id,)).fetchone()
    con.close()
    if not order:
        print("WEBHOOK for unknown track_id", track_id)
        return plain_ok()
    settle(order, f"webhook amount={data.get('amount')} {data.get('currency')}")
    return plain_ok()


@app.post("/api/nowpayments-ipn")
async def nowpayments_ipn(request: Request):
    """NOWPayments calls this when a payment changes. A payment only counts when NOWPayments itself says 'finished'."""
    from fastapi import Response
    raw = await request.body()
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Bad body.")
    order_id = str(data.get("order_id", ""))
    con = db()
    order = con.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    con.close()
    if not order:
        print("IPN for unknown order", order_id)
        return Response("ok", media_type="text/plain")
    if str(data.get("payment_status", "")).lower() != "finished":
        return Response("ok", media_type="text/plain")   # waiting, confirming, partially_paid... not paid yet
    given = request.headers.get("x-nowpayments-sig", "").strip().lower()
    expected = hmac.new(NOW_IPN_SECRET.encode(), js_dumps(data).encode(), hashlib.sha512).hexdigest() if NOW_IPN_SECRET else ""
    verified = bool(expected) and hmac.compare_digest(given, expected)
    if not verified:
        # The signature did not match (or no secret is set). Ask NOWPayments directly instead of believing the message.
        try:
            truth = nowpayments_get_payment(data.get("payment_id"))
        except Exception as error:
            print("IPN signature bad and payment lookup failed:", error)
            raise HTTPException(403, "Could not verify.")
        if str(truth.get("payment_status", "")).lower() != "finished" or str(truth.get("order_id", "")) != order_id:
            print("IPN rejected for", order_id)
            raise HTTPException(403, "Could not verify.")
        data = truth
    try:
        paid_ok = float(data.get("price_amount", order["amount"])) + 0.001 >= float(order["amount"])
    except (TypeError, ValueError):
        paid_ok = False
    if not paid_ok or str(data.get("price_currency", "usd")).lower() != "usd":
        print("IPN amount mismatch for", order_id, data.get("price_amount"), data.get("price_currency"))
        return Response("ok", media_type="text/plain")      # needs a human look; see /admin/orders
    settle(order, f"nowpayments payment_id={data.get('payment_id')}")
    return Response("ok", media_type="text/plain")


class OrderRef(BaseModel):
    order_id: str


@app.get("/admin/orders")
def admin_orders(authorization: str = Header(default="")):
    need_admin(authorization)
    con = db()
    rows = con.execute("SELECT id, email, plan, amount, status, code, emailed, created_at, paid_at FROM orders ORDER BY created_at DESC LIMIT 200").fetchall()
    con.close()
    return [dict(r) for r in rows]


@app.post("/admin/resend")
def admin_resend(body: OrderRef, authorization: str = Header(default="")):
    need_admin(authorization)
    con = db()
    order = con.execute("SELECT status, code FROM orders WHERE id = ?", (body.order_id,)).fetchone()
    con.close()
    if not order or order["status"] != "paid" or not order["code"]:
        raise HTTPException(404, "No paid order with that number.")
    return {"sent": deliver_code(body.order_id)}


# ---------- the website (must stay LAST so it never hides the API) ----------
SITE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site")
app.mount("/", StaticFiles(directory=SITE_DIR, html=True), name="site")
