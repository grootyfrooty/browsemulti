"""BrowseMulti account: sign up, log in, and remember the plan.

The app asks the BrowseMulti server who you are and what your plan allows.
The answer is saved in account.json next to your profiles, so the app still starts
for a few days without internet. Nothing here ever shows the password again after login.
"""
import datetime as dt
import hashlib
import json
import os
import time
import urllib.error
import urllib.request

import licensing

SERVER = os.environ.get("BROWSEMULTI_SERVER", "https://browsemulti.com").rstrip("/")
PRICING_URL = SERVER + "/pricing.html"
TERMS_URL = SERVER + "/terms.html"
PRIVACY_URL = SERVER + "/privacy.html"
OFFLINE_DAYS = 7  # how long the app keeps working without reaching the server

FREE = {"plan": "free", "max_profiles": licensing.FREE_PROFILES, "bulk_actions": False, "expires": None, "email": ""}

_base = None  # folder where account.json lives (set once by init)


class AccountError(Exception):
    """Something to tell the customer. The message is safe to show."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class OfflineError(AccountError):
    """The server could not be reached."""


def init(base):
    global _base
    _base = base


def device_id():
    """A fixed 64-letter code for this computer. It does not reveal anything about the computer."""
    raw = licensing._raw_machine_id().lower().encode()
    return hashlib.sha256(b"BrowseMulti-device|" + raw).hexdigest()


# ---------- the saved login ----------

def _path():
    return os.path.join(_base, "account.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data.get("token") else None
    except (OSError, ValueError):
        return None


def _save(data):
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, _path())


def clear():
    try:
        os.remove(_path())
    except OSError:
        pass


def _store(result, token=None):
    old = load() or {}
    data = {
        "token": token or old.get("token", ""),
        "email": result.get("email", old.get("email", "")),
        "plan": result.get("plan", "free"),
        "max_profiles": int(result.get("max_profiles", licensing.FREE_PROFILES)),
        "bulk_actions": bool(result.get("bulk_actions", False)),
        "expires": result.get("expires"),
        "checked_at": int(time.time()),
    }
    _save(data)
    return data


# ---------- talking to the server ----------

def request(method, path, body=None, token=None, timeout=15):
    headers = {"Accept": "application/json", "User-Agent": "BrowseMulti-app/1.4"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(SERVER + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        message = ""
        try:
            detail = json.loads(error.read()).get("detail", "")
            message = detail if isinstance(detail, str) else ""
        except Exception:
            pass
        if not message:
            message = "Please check what you typed." if error.code == 422 else f"The server had a problem (code {error.code}). Try again soon."
        raise AccountError(message, error.code)
    except (urllib.error.URLError, OSError, ValueError):
        raise OfflineError("Can't reach BrowseMulti. Check your internet connection and try again.")


def signup(email, password):
    """Step 1: the server emails a 6-digit code. Nothing is saved on this PC until the code is checked."""
    return request("POST", "/api/signup", {"email": email, "password": password, "device_id": device_id()})


def verify(email, code):
    """Step 2: the right code makes the account and signs in."""
    result = request("POST", "/api/verify", {"email": email, "code": code, "device_id": device_id()})
    return _store(result, token=result["token"])


def resend_code(email):
    return request("POST", "/api/resend-code", {"email": email, "device_id": device_id()})


def login(email, password):
    result = request("POST", "/api/login", {"email": email, "password": password, "device_id": device_id()})
    return _store(result, token=result["token"])


def refresh():
    """Ask the server for the current plan. Works from the saved copy if the server can't be reached for a while."""
    saved = load()
    if not saved:
        raise AccountError("Please log in.", 401)
    try:
        result = request("GET", "/api/me", token=saved["token"])
    except OfflineError:
        if time.time() - saved.get("checked_at", 0) > OFFLINE_DAYS * 86400:
            raise OfflineError(f"BrowseMulti needs an internet connection at least once every {OFFLINE_DAYS} days. Connect and try again.")
        return saved
    except AccountError as error:
        if error.status == 401:
            clear()  # the login is no longer valid
        raise
    return _store(result)


def redeem(code):
    saved = load()
    if not saved:
        raise AccountError("Please log in.", 401)
    result = request("POST", "/api/redeem", {"code": code}, token=saved["token"])
    return _store(result)


def logout():
    saved = load()
    if saved:
        try:
            request("POST", "/api/logout", token=saved["token"], timeout=5)
        except AccountError:
            pass  # even if the server can't be reached, forget the login here
    clear()


# ---------- what the plan allows right now ----------

def entitlement():
    """The plan used by the rest of the app. Reads the saved copy only (never the network)."""
    saved = load()
    if not saved:
        return dict(FREE)
    stale = time.time() - saved.get("checked_at", 0) > OFFLINE_DAYS * 86400
    expired = saved.get("expires") and saved["expires"] < time.time()
    if saved.get("plan", "free") == "free" or stale or expired:
        return {**FREE, "email": saved.get("email", "")}
    return {
        "plan": saved["plan"],
        "max_profiles": int(saved["max_profiles"]),
        "bulk_actions": bool(saved["bulk_actions"]),
        "expires": saved.get("expires"),
        "email": saved.get("email", ""),
    }


def license():
    """The same information in the shape the profile code already understands."""
    info = entitlement()
    expires = dt.date.fromtimestamp(info["expires"]) if info["expires"] else None
    return licensing.License(plan=info["plan"].capitalize(), max_profiles=info["max_profiles"], expires=expires, note=info["email"])


def bulk_allowed():
    return entitlement()["bulk_actions"]
