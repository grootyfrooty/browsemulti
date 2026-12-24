"""License checking for Browser Profiles. Works offline.

A license key is a small message that the seller signs with a PRIVATE key (see keygen.py).
This program only contains the matching PUBLIC key. It can check keys, but it cannot make them.

What a key says: plan, how many profiles, when it expires (or never), and
optionally which computer it is for.
"""
import base64
import datetime as dt
import hashlib
import os
import struct
import sys
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

try:
    from license_public_key import PUBLIC_KEY_B64  # made by keygen.py init
except ImportError:
    PUBLIC_KEY_B64 = ""

# ---- settings you can change before you build ----
FREE_PROFILES = 3  # profiles allowed without a key
BUY_URL = "https://browsemulti.com/pricing.html"
SUPPORT = "support@browsemulti.com"
# --------------------------------------------------

UNLIMITED = 65535
PLANS = {0: "Free", 1: "Starter", 2: "Pro", 3: "Unlimited"}
PLAN_CODES = {"starter": 1, "pro": 2, "unlimited": 3}
EPOCH = dt.date(2020, 1, 1)
PREFIX = "BP1-"
DOMAIN = b"BrowserProfiles-license-v1"
FORMAT = ">BBHHHI8s"  # version, plan, max profiles, issued day, expiry day, serial, machine
PAYLOAD_SIZE = struct.calcsize(FORMAT)
SIGNATURE_SIZE = 64
NO_MACHINE = bytes(8)


class LicenseError(Exception):
    """A problem with a key. The message is safe to show to the customer."""


class License:
    def __init__(self, plan="Free", max_profiles=FREE_PROFILES, expires=None, serial=0, bound=False, note=""):
        self.plan = plan
        self.max_profiles = max_profiles
        self.expires = expires
        self.serial = serial
        self.bound = bound
        self.note = note


# ---------- this computer ----------

def _raw_machine_id():
    try:
        if os.name == "nt":
            import winreg

            access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
                return str(winreg.QueryValueEx(key, "MachineGuid")[0])
        if sys.platform == "darwin":
            import subprocess

            out = subprocess.run(
                ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True
            ).stdout
            for line in out.splitlines():
                if "IOPlatformUUID" in line:
                    return line.split('"')[-2]
        for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            if os.path.exists(path):
                with open(path) as f:
                    return f.read().strip()
    except Exception:
        pass
    return str(uuid.getnode())


def machine_hash():
    return hashlib.sha256(b"BrowserProfiles|" + _raw_machine_id().lower().encode()).digest()[:8]


def machine_code_text(value):
    text = value.hex().upper()
    return "-".join(text[i : i + 4] for i in range(0, 16, 4))


def machine_code():
    """The short code a customer sends you if they want a key locked to their PC."""
    return machine_code_text(machine_hash())


def hash_from_code(code):
    cleaned = (code or "").replace("-", "").replace(" ", "").strip()
    try:
        value = bytes.fromhex(cleaned)
    except ValueError:
        value = b""
    if len(value) != 8:
        raise LicenseError("A machine code looks like 1A2B-3C4D-5E6F-7A8B.")
    return value


def _today(base):
    """Today's date. Also notices if the computer's clock was turned back."""
    real = dt.date.today()
    if base is None:
        return real
    path = os.path.join(base, "seen.txt")
    seen = None
    try:
        with open(path) as f:
            seen = dt.date.fromisoformat(f.read().strip())
    except (OSError, ValueError):
        pass
    if seen and real < seen - dt.timedelta(days=1):
        raise LicenseError("The computer's date is earlier than the last time this program ran. Set the correct date and time.")
    if seen is None or real > seen:
        try:
            with open(path, "w") as f:
                f.write(real.isoformat())
        except OSError:
            pass
    return real


# ---------- making and reading keys ----------

def build_payload(plan_code, max_profiles, issued, expires, serial, machine=None):
    return struct.pack(
        FORMAT,
        1,
        plan_code,
        max_profiles,
        (issued - EPOCH).days,
        (expires - EPOCH).days if expires else 0,
        serial,
        machine or NO_MACHINE,
    )


def format_key(payload, signature):
    text = base64.b32encode(payload + signature).decode().rstrip("=")
    return PREFIX + "-".join(text[i : i + 5] for i in range(0, len(text), 5))


def read_key(text):
    """Turn what the customer pasted into (payload, signature)."""
    # Keep only letters and digits, so spaces, line breaks and dashes added by email or chat apps don't matter.
    text = "".join(ch for ch in (text or "").upper() if ch.isalnum())
    if text.startswith("BP1"):  # the prefix. Real key text never contains "1", so this is safe.
        text = text[3:]
    try:
        raw = base64.b32decode(text + "=" * (-len(text) % 8))
    except Exception:
        raw = b""
    if len(raw) != PAYLOAD_SIZE + SIGNATURE_SIZE:
        raise LicenseError("This key is not valid. Copy the whole key, with nothing missing.")
    return raw[:PAYLOAD_SIZE], raw[PAYLOAD_SIZE:]


def check_signature(payload, signature):
    if not PUBLIC_KEY_B64:
        raise LicenseError("This copy of the program was built without a license key set up.")
    public_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY_B64))
    try:
        public_key.verify(signature, DOMAIN + payload)
    except InvalidSignature:
        raise LicenseError("This key is not valid for this program.")


def parse(text, base=None, machine=None):
    """Check a key. Returns a License, or raises LicenseError with a clear reason.

    base: the data folder (used to notice a clock turned back). None skips that check.
    machine: only for tests. Normally this computer's own id is used.
    """
    payload, signature = read_key(text)
    check_signature(payload, signature)
    version, plan_code, max_profiles, issued_day, expiry_day, serial, bound = struct.unpack(FORMAT, payload)
    if version != 1:
        raise LicenseError("This key is for a different version of the program.")
    expires = EPOCH + dt.timedelta(days=expiry_day) if expiry_day else None
    is_bound = bound != NO_MACHINE
    if is_bound and bound != (machine or machine_hash()):
        raise LicenseError("This key was made for a different computer. Send your machine code to the seller for a new key.")
    if expires and _today(base) > expires:
        raise LicenseError(f"This license expired on {expires.isoformat()}.")
    return License(PLANS.get(plan_code, "Pro"), max_profiles, expires, serial, is_bound)


# ---------- the key saved on this computer ----------

def key_file(base):
    return os.path.join(base, "license.key")


def load(base):
    """The license that is active now. Without a valid key this is the Free plan."""
    try:
        with open(key_file(base), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return License()
    try:
        return parse(text, base)
    except LicenseError as error:
        return License(note=str(error))


def activate(base, text):
    lic = parse(text, base)  # raises LicenseError if the key is wrong
    with open(key_file(base), "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")
    return lic


def remove(base):
    try:
        os.remove(key_file(base))
    except OSError:
        pass


def summary(lic):
    size = "unlimited profiles" if lic.max_profiles >= UNLIMITED else f"{lic.max_profiles} profiles"
    text = f"Plan: {lic.plan} ({size})"
    if lic.expires:
        text += f", expires {lic.expires.isoformat()}"
    if lic.note:
        text += f"  |  {lic.note}"
    return text
