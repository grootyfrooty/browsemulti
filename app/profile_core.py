"""Core of the Browser Profiles app: storing profiles, handling proxies, launching browsers.

Each profile is a separate Chrome or Edge window with its own cookies and its own proxy.
"""
import asyncio
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from urllib.parse import quote, unquote, urlparse

import psutil

import account
import licensing

APP_NAME = "BrowserProfiles"
DEFAULT_URL = "https://api.ipify.org"  # shows the IP address the website sees
TEST_URL = "https://api.ipify.org"


class AppError(Exception):
    """A problem with a message that is safe to show to the user."""


def data_dir():
    custom = os.environ.get("BP_DATA_DIR")  # used by the tests
    if custom:
        return custom
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_NAME)


BASE = data_dir()
account.init(BASE)
PROFILES_DIR = os.path.join(BASE, "profiles")
PIDS_DIR = os.path.join(BASE, "pids")
LOGS_DIR = os.path.join(BASE, "logs")
DB_FILE = os.path.join(BASE, "profiles.json")
for folder in (PROFILES_DIR, PIDS_DIR, LOGS_DIR):
    os.makedirs(folder, exist_ok=True)


# ---------- saved profiles ----------

def load_db():
    try:
        with open(DB_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_db(db):
    temp = DB_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2)
    os.replace(temp, DB_FILE)


def profile_dir(name):
    return os.path.join(PROFILES_DIR, name)


def get_profile(name):
    db = load_db()
    if name not in db:
        raise AppError(f"There is no profile called '{name}'.")
    return db, db[name]


# ---------- plan and license ----------

SELFTEST_PREFIX = "_"  # names that start with _ are only for the built-in self-test


def current_license():
    """What the signed-in account allows. Reads the saved copy, never the network."""
    return account.license()


def bulk_allowed():
    """Delete all, Quit all and Test proxy are for paid plans."""
    return account.bulk_allowed()


def license_summary():
    return licensing.summary(current_license())


def profile_allowed(name):
    """If a plan shrinks (for example a key expires), the oldest profiles stay usable."""
    if name.startswith(SELFTEST_PREFIX):
        return True
    return name in list(load_db())[: current_license().max_profiles]


# ---------- which profiles are running ----------
# Each running profile keeps its process id in its own small file, so profiles
# that start at the same moment can't overwrite each other.

def pid_file(name):
    return os.path.join(PIDS_DIR, name + ".pid")


def get_pid(name):
    try:
        with open(pid_file(name)) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def set_pid(name, pid):
    if pid is None:
        try:
            os.remove(pid_file(name))
        except OSError:
            pass
    else:
        with open(pid_file(name), "w") as f:
            f.write(str(pid))


def is_running(pid):
    if not pid:
        return False
    try:
        return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def profile_running(name):
    return is_running(get_pid(name))


# ---------- proxies ----------

def normalize_proxy(text):
    """Accept the usual proxy formats and return one clean address:
         host:port
         host:port:user:pass
         user:pass:host:port
         user:pass@host:port
         any of the above with http:// or https:// or socks5:// in front
    """
    text = text.strip()
    scheme = "http"
    if "://" in text:
        scheme, text = text.split("://", 1)
    user = password = None
    parts = None
    if "@" in text:
        creds, hostport = text.rsplit("@", 1)
        maybe = hostport.split(":")
        if len(maybe) == 2 and maybe[1].isdigit():  # user:pass@host:port
            user, _, password = creds.partition(":")
            parts = maybe
    if parts is None:
        parts = text.split(":")
        if len(parts) == 4 and parts[1].isdigit():  # host:port:user:pass
            parts, user, password = parts[:2], parts[2], parts[3]
        elif len(parts) == 4 and parts[3].isdigit():  # user:pass:host:port
            parts, user, password = parts[2:], parts[0], parts[1]
    if len(parts) != 2 or not parts[0] or not parts[1].isdigit() or not 0 < int(parts[1]) < 65536:
        raise AppError("Can't read this proxy. Use host:port or host:port:user:pass")
    login = f"{quote(user, safe='')}:{quote(password or '', safe='')}@" if user else ""
    return f"{scheme}://{login}{parts[0]}:{parts[1]}"


def proxy_settings(url):
    """Split a proxy address into server, username and password."""
    p = urlparse(url)
    if p.scheme not in ("http", "https", "socks5") or not p.hostname or not p.port:
        raise AppError("Can't read this proxy. Use host:port or host:port:user:pass")
    if p.username and p.scheme != "http":
        raise AppError("A proxy with a username and password must be an http proxy (not socks5 or https).")
    settings = {"server": f"{p.scheme}://{p.hostname}:{p.port}"}
    if p.username:
        settings["username"] = unquote(p.username)
        settings["password"] = unquote(p.password or "")
    return settings


def proxy_to_text(url):
    """Show a saved proxy the way people usually type it."""
    if not url:
        return ""
    s = proxy_settings(url)
    p = urlparse(s["server"])
    text = f"{p.hostname}:{p.port}"
    if "username" in s:
        text += f":{s['username']}:{s['password']}"
    if p.scheme != "http":
        text = f"{p.scheme}://{text}"
    return text


def check_proxy(name):
    """Make one request through the profile's proxy. Returns the text to show."""
    proxy = get_profile(name)[1]["proxy"]
    if not proxy:
        return "No proxy set"
    if proxy.startswith("socks5"):
        return "SOCKS5 can't be tested here"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    started = time.time()
    try:
        with opener.open(TEST_URL, timeout=15) as response:
            answer = response.read(200).decode("utf-8", "replace").strip()
        return f"OK - IP {answer[:40]} ({int((time.time() - started) * 1000)} ms)"
    except urllib.error.HTTPError as error:
        if error.code == 407:
            return "Failed - wrong username or password"
        return f"Failed - HTTP error {error.code}"
    except Exception as error:
        reason = str(getattr(error, "reason", error))
        if "407" in reason:
            return "Failed - wrong username or password"
        return f"Failed - {reason[:60]}"


class Forwarder:
    """A tiny proxy on this computer that adds the proxy login for the browser.

    Chrome and Edge cannot take a proxy username and password on the command
    line, so the browser talks to this forwarder and the forwarder talks to the
    real proxy and logs in for it.
    """

    def __init__(self, host, port, username, password):
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        self.host = host
        self.port = port
        self.auth = ("Proxy-Authorization: Basic " + token).encode()
        self.local_port = None
        self._ready = threading.Event()

    def start(self):
        threading.Thread(target=self._thread, daemon=True).start()
        if not self._ready.wait(10):
            raise AppError("Could not start the local proxy helper.")
        return self.local_port

    def _thread(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        server = loop.run_until_complete(asyncio.start_server(self._handle, "127.0.0.1", 0))
        self.local_port = server.sockets[0].getsockname()[1]
        self._ready.set()
        loop.run_forever()

    @staticmethod
    async def _pipe(source, target):
        try:
            while True:
                data = await source.read(65536)
                if not data:
                    break
                target.write(data)
                await target.drain()
        except Exception:
            pass
        finally:
            try:
                target.close()
            except Exception:
                pass

    async def _handle(self, reader, writer):
        upstream_writer = None
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.split(b"\r\n")[:-2]
            first = lines[0]
            up_reader, upstream_writer = await asyncio.open_connection(self.host, self.port)
            if first.upper().startswith(b"CONNECT "):  # https sites
                target = first.split(b" ")[1]
                upstream_writer.write(
                    b"CONNECT " + target + b" HTTP/1.1\r\nHost: " + target + b"\r\n" + self.auth + b"\r\n\r\n"
                )
                await upstream_writer.drain()
                answer = await up_reader.readuntil(b"\r\n\r\n")
                writer.write(answer)
                await writer.drain()
                if b" 200" not in answer.split(b"\r\n")[0]:
                    return
            else:  # plain http sites
                skip = (b"proxy-authorization", b"proxy-connection", b"connection")
                kept = [first] + [x for x in lines[1:] if x.split(b":", 1)[0].strip().lower() not in skip]
                kept += [self.auth, b"Connection: close"]
                upstream_writer.write(b"\r\n".join(kept) + b"\r\n\r\n")
                await upstream_writer.drain()
            await asyncio.gather(self._pipe(reader, upstream_writer), self._pipe(up_reader, writer))
        except Exception:
            pass
        finally:
            for w in (writer, upstream_writer):
                if w is not None:
                    try:
                        w.close()
                    except Exception:
                        pass


# ---------- browsers ----------

def find_browser():
    custom = os.environ.get("BP_BROWSER")  # used by the tests
    if custom and os.path.exists(custom):
        return custom
    chrome, edge = [], []
    if os.name == "nt":
        for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            root = os.environ.get(key)
            if root:
                chrome.append(os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"))
                edge.append(os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"))
    elif sys.platform == "darwin":
        chrome = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
        edge = ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                chrome.append(found)
        found = shutil.which("microsoft-edge")
        if found:
            edge.append(found)
    for path in chrome + edge:
        if os.path.exists(path):
            return path
    raise AppError("Google Chrome or Microsoft Edge was not found. Install one of them and try again.")


def browser_name():
    try:
        path = find_browser().lower()
    except AppError:
        return "none found"
    if "edge" in path:
        return "Microsoft Edge"
    if "chrome" in path:
        return "Google Chrome" if "chromium" not in path else "Chromium"
    return "Chromium"


# ---------- creating, changing and deleting profiles ----------

def validate_name(name):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name or ""):
        raise AppError("A name can only use letters, numbers, - and _ (up to 40 characters).")


def create_profile(name, proxy_text=None, notes="", enforce=True):
    validate_name(name)
    if enforce and name.startswith(SELFTEST_PREFIX):
        raise AppError("A name can't start with an underscore.")
    db = load_db()
    if name in db:
        raise AppError(f"A profile called '{name}' already exists.")
    if enforce:
        limit = current_license().max_profiles
        if len(db) >= limit:
            raise AppError(f"Your plan allows {limit} profiles. Open 'Account' to upgrade.")
    proxy = normalize_proxy(proxy_text) if proxy_text and proxy_text.strip() else None
    if proxy:
        proxy_settings(proxy)  # checks that the proxy type is allowed
    os.makedirs(profile_dir(name), exist_ok=True)
    db[name] = {"proxy": proxy, "notes": notes or "", "created": time.strftime("%Y-%m-%d %H:%M")}
    save_db(db)


def set_proxy(name, proxy_text):
    db, profile = get_profile(name)
    if profile_running(name):
        raise AppError("Close this profile first, then change its proxy.")
    proxy = normalize_proxy(proxy_text) if proxy_text and proxy_text.strip() else None
    if proxy:
        proxy_settings(proxy)
    profile["proxy"] = proxy
    save_db(db)


def set_notes(name, notes):
    db, profile = get_profile(name)
    profile["notes"] = notes or ""
    save_db(db)


def delete_profile(name):
    db, _ = get_profile(name)
    stop_profile(name)
    for attempt in range(6):  # Windows can hold files for a moment after a browser closes
        shutil.rmtree(profile_dir(name), ignore_errors=True)
        if not os.path.exists(profile_dir(name)):
            break
        time.sleep(0.5)
    set_pid(name, None)
    db = load_db()
    db.pop(name, None)
    save_db(db)


# ---------- opening and closing ----------

def launch_profile(name, url=DEFAULT_URL):
    get_profile(name)
    if not profile_allowed(name):
        raise AppError(
            f"'{name}' is over your plan's limit ({current_license().max_profiles} profiles). "
            "Delete some profiles or open 'Account' to upgrade."
        )
    if profile_running(name):
        raise AppError(f"'{name}' is already open.")
    find_browser()  # shows a clear message here if there is no Chrome or Edge
    options = {}
    if os.name == "nt":  # run separately from the window
        options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    if getattr(sys, "frozen", False):  # the installed .exe starts itself again
        command = [sys.executable, "--run-profile", name, "--url", url]
    else:
        main_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
        command = [sys.executable, main_file, "--run-profile", name, "--url", url]
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **options,
    )


def run_profile(name, url):
    """Runs in its own process: starts the browser and waits until it is closed."""
    set_pid(name, os.getpid())
    try:
        db = load_db()
        if name not in db or not profile_allowed(name):
            return
        command = [
            find_browser(),
            f"--user-data-dir={profile_dir(name)}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        proxy = db[name]["proxy"]
        if proxy:
            settings = proxy_settings(proxy)
            if "username" in settings:
                server = urlparse(settings["server"])
                forwarder = Forwarder(server.hostname, server.port, settings["username"], settings["password"])
                command.append(f"--proxy-server=http://127.0.0.1:{forwarder.start()}")
            else:
                command.append(f"--proxy-server={settings['server']}")
        if os.environ.get("BP_HEADLESS") == "1":  # only used by the tests
            command += ["--headless=new", "--no-sandbox", "--disable-gpu"]
        command.append(url)
        subprocess.Popen(command).wait()
    except Exception:
        with open(os.path.join(LOGS_DIR, name + ".log"), "a") as f:
            f.write(traceback.format_exc())
    finally:
        set_pid(name, None)


def ask_to_close(process):
    """Ask a browser to close politely, so it saves cookies and logins."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,  # no console window
            )
        else:
            process.terminate()
    except Exception:
        pass


def stop_profile(name):
    """Close a running profile. Returns False if it was not running."""
    pid = get_pid(name)
    if not is_running(pid):
        set_pid(name, None)
        return False
    helper = psutil.Process(pid)
    family = helper.children(recursive=True) + [helper]
    for browser in helper.children():
        ask_to_close(browser)
    try:
        helper.wait(timeout=8)
    except psutil.TimeoutExpired:
        pass
    leftovers = [p for p in family if p.is_running()]
    for process in leftovers:
        try:
            process.terminate()
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(leftovers, timeout=3)
    for process in alive:
        try:
            process.kill()
        except psutil.Error:
            pass
    set_pid(name, None)
    return True
