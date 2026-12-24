"""Owner tool. Shows orders, resends a license email, makes a code by hand.

    python admin_tool.py orders
    python admin_tool.py resend BM-1A2B3C4D5E
    python admin_tool.py code pro 30        (plan, days; 0 = lifetime)

It reads ADMIN_TOKEN from settings.bat, so run it from this folder after the server is running.
"""
import json, os, re, sys, urllib.request

base = "http://127.0.0.1:8000"
settings = open("settings.bat", encoding="utf-8", errors="ignore").read()
token = re.search(r"set ADMIN_TOKEN=(\S+)", settings).group(1)

def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())

command = sys.argv[1] if len(sys.argv) > 1 else "orders"
if command == "orders":
    for o in call("GET", "/admin/orders"):
        print(o["id"], o["status"].ljust(8), o["plan"].ljust(10), "$%s" % o["amount"], o["email"], "| code:", o["code"], "| emailed:", bool(o["emailed"]))
elif command == "resend":
    print(call("POST", "/admin/resend", {"order_id": sys.argv[2]}))
elif command == "code":
    print(call("POST", "/admin/codes", {"plan": sys.argv[2], "days": int(sys.argv[3]) if len(sys.argv) > 3 else 30, "count": 1}))
else:
    print(__doc__)
