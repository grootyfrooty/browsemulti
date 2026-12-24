"""The Browser Profiles window."""
import os
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

try:
    import sv_ttk  # Windows 11 look
except ImportError:
    sv_ttk = None

import account
import licensing
import profile_core as core

widgets = {}
test_results = {}  # profile name -> text shown in the "Proxy test" column


def attempt(function, *args):
    """Run something. If it fails, show the reason in a message box."""
    try:
        function(*args)
        return True
    except core.AppError as error:
        messagebox.showerror("Problem", str(error))
        return False


def selected_names():
    return list(widgets["table"].selection())


# ---------- the table ----------

def refresh():
    """Make the table match the saved profiles and the search box."""
    table = widgets["table"]
    db = core.load_db()
    query = widgets["search_text"].get().strip().lower()
    visible = []
    running_count = 0
    for name, profile in db.items():
        running = core.profile_running(name)
        running_count += running
        proxy = "none"
        if profile.get("proxy"):
            proxy = core.proxy_settings(profile["proxy"])["server"]  # never shows the password
        notes = profile.get("notes", "")
        if query and query not in f"{name} {proxy} {notes}".lower():
            continue
        visible.append(name)
        result = test_results.get(name, "")
        tags = []
        if running:
            tags.append("running")
        if result.startswith("OK"):
            tags.append("ok")
        elif result.startswith("Failed"):
            tags.append("failed")
        values = (name, "\u25cf  Running" if running else "\u25cb  Stopped", proxy, result, notes)
        if table.exists(name):
            table.item(name, values=values, tags=tags)
        else:
            table.insert("", "end", iid=name, values=values, tags=tags)
    for name in table.get_children():
        if name not in visible:
            table.delete(name)
    for position, name in enumerate(visible):
        table.move(name, "", position)
    lic = core.current_license()
    limit = "unlimited" if lic.max_profiles >= licensing.UNLIMITED else str(lic.max_profiles)
    widgets["status"].config(text=f"{len(db)} of {limit} profiles   \u00b7   {running_count} open   \u00b7   {core.browser_name()}")
    widgets["plan"].config(text=lic.plan)
    widgets["plan_note"].config(text=f"Expires {lic.expires.isoformat()}" if lic.expires else lic.note)
    free = not core.bulk_allowed()
    if free:
        widgets["banner_text"].config(text=f"Free plan: {lic.max_profiles} profiles. Quit all, Delete all and Test proxy need a paid plan.")
    if free and not widgets["banner_on"]:
        widgets["banner"].pack(fill="x", padx=20, pady=(0, 4), before=widgets["toolbar"])
        widgets["banner_on"] = True
    elif not free and widgets["banner_on"]:
        widgets["banner"].pack_forget()
        widgets["banner_on"] = False
    if db:
        widgets["empty"].place_forget()
    else:
        widgets["empty"].place(relx=0.5, rely=0.45, anchor="center")


def tick():
    refresh()
    widgets["ticks"] = widgets.get("ticks", 0) + 1
    if widgets["ticks"] % 900 == 0:
        run_async(account.refresh, recheck_done)
    widgets["root"].after(1000, tick)


def recheck_done(data, error):
    """Quiet check of the plan every 15 minutes. If the login was ended on the server, ask to log in again."""
    if error is None or not isinstance(error, account.AccountError) or isinstance(error, account.OfflineError):
        refresh()
        return
    if error.status == 401 and not widgets.get("signing_in"):
        widgets["signing_in"] = True
        messagebox.showinfo("BrowseMulti", "You were signed out. Please log in again.")
        if not sign_in():
            widgets["root"].destroy()
            return
        widgets["signing_in"] = False
        refresh()


# ---------- actions ----------

def add_profiles(text, prefix, notes):
    """Make one profile per proxy line. Nothing is made if any line is wrong."""
    lines = [x.strip() for x in text.splitlines() if x.strip() and not x.strip().startswith("#")]
    prefix = prefix.strip() or "profile"
    for number, line in enumerate(lines, start=1):
        try:
            core.normalize_proxy(line)
        except core.AppError as error:
            messagebox.showerror("Problem", f"Line {number}: {error}")
            return False
    if not lines:
        lines = [None]  # no proxy: make one plain profile
    db = core.load_db()
    limit = core.current_license().max_profiles
    room = max(limit - len(db), 0)
    if len(lines) > room:
        upgrade_dialog(
            f"Your {core.current_license().plan} plan allows {limit} profiles and you have {len(db)}, "
            f"so you can add {room} more. You tried to add {len(lines)}.",
            "Get more profiles",
        )
        return False
    counter = 1
    for line in lines:
        while f"{prefix}{counter}" in db:
            counter += 1
        name = f"{prefix}{counter}"
        if not attempt(core.create_profile, name, line, notes):
            return False
        db[name] = {}
    refresh()
    return True


def launch_selected():
    url = widgets["url"].get().strip() or core.DEFAULT_URL
    for name in selected_names():
        if not core.profile_running(name):
            if not attempt(core.launch_profile, name, url):
                break
    widgets["root"].after(1500, refresh)


def close_selected():
    for name in selected_names():
        attempt(core.stop_profile, name)
    refresh()


def delete_selected():
    names = selected_names()
    if not names:
        return
    if not messagebox.askyesno("Delete", f"Delete {len(names)} profile(s) and all their cookies and data?"):
        return
    for name in names:
        if not attempt(core.delete_profile, name):
            break
        test_results.pop(name, None)
    refresh()


def paid_only(feature):
    """True if this account may use the feature. Otherwise shows the upgrade pop-up and returns False."""
    if core.bulk_allowed():
        return True
    upgrade_dialog(f"{feature} is part of the paid plans.", f"Unlock {feature}")
    return False


def quit_all():
    if not paid_only("Quit all"):
        return
    running = [name for name in core.load_db() if core.profile_running(name)]
    if not running:
        messagebox.showinfo("Quit all", "No profiles are open.")
        return
    for name in running:
        attempt(core.stop_profile, name)
    refresh()


def delete_all():
    if not paid_only("Delete all"):
        return
    names = list(core.load_db())
    if not names:
        messagebox.showinfo("Delete all", "There are no profiles to delete.")
        return
    question = f"Delete ALL {len(names)} profiles and all their cookies and data?\n\nThis cannot be undone."
    if not messagebox.askyesno("Delete all", question, icon="warning"):
        return
    for name in names:
        if not attempt(core.delete_profile, name):
            break
        test_results.pop(name, None)
    refresh()


def run_test(name):
    try:
        test_results[name] = core.check_proxy(name)
    except core.AppError as error:
        test_results[name] = f"Failed - {error}"


def test_proxies():
    """Test the selected profiles, or all of them if none are selected."""
    if not paid_only("Test proxy"):
        return
    names = selected_names() or list(core.load_db())
    for name in names:
        test_results[name] = "testing..."
        threading.Thread(target=run_test, args=(name,), daemon=True).start()
    refresh()


def apply_edit(name, proxy_text, notes):
    if not attempt(core.set_proxy, name, proxy_text):
        return False
    attempt(core.set_notes, name, notes)
    test_results.pop(name, None)
    refresh()
    return True


# ---------- dialogs ----------

def open_dialog(title):
    window = tk.Toplevel(widgets["root"])
    window.title(title)
    window.transient(widgets["root"])
    window.resizable(False, False)
    window.grab_set()
    return window


def open_add_dialog():
    window = open_dialog("Add profiles")
    body = ttk.Frame(window, padding=20)
    body.pack()
    ttk.Label(
        body,
        text="Paste proxies, one per line.\nFormats: host:port:user:pass   or   user:pass@host:port   or   host:port\n"
        "Leave it empty to add one profile without a proxy.",
    ).grid(row=0, column=0, columnspan=2, sticky="w")
    box = tk.Text(body, width=72, height=10)
    box.grid(row=1, column=0, columnspan=2, pady=8)
    ttk.Label(body, text="Name prefix:").grid(row=2, column=0, sticky="w")
    prefix = ttk.Entry(body, width=24)
    prefix.insert(0, "profile")
    prefix.grid(row=2, column=1, sticky="w")
    ttk.Label(body, text="Notes (optional):").grid(row=3, column=0, sticky="w", pady=6)
    notes = ttk.Entry(body, width=50)
    notes.grid(row=3, column=1, sticky="w")

    def submit():
        if add_profiles(box.get("1.0", "end"), prefix.get(), notes.get()):
            window.destroy()

    buttons = ttk.Frame(body)
    buttons.grid(row=4, column=0, columnspan=2, sticky="e", pady=(8, 0))
    ttk.Button(buttons, text="Add", command=submit).pack(side="left")
    ttk.Button(buttons, text="Cancel", command=window.destroy).pack(side="left", padx=6)
    box.focus_set()


def open_edit_dialog(name=None):
    if name is None:
        names = selected_names()
        if len(names) != 1:
            messagebox.showinfo("Edit", "Select one profile to edit.")
            return
        name = names[0]
    profile = core.load_db().get(name)
    if profile is None:
        return
    window = open_dialog(f"Edit {name}")
    body = ttk.Frame(window, padding=20)
    body.pack()
    ttk.Label(body, text="Proxy (empty = no proxy):").grid(row=0, column=0, sticky="w")
    proxy = ttk.Entry(body, width=56)
    proxy.insert(0, core.proxy_to_text(profile.get("proxy")))
    proxy.grid(row=1, column=0, pady=(2, 8))
    ttk.Label(body, text="Notes:").grid(row=2, column=0, sticky="w")
    notes = ttk.Entry(body, width=56)
    notes.insert(0, profile.get("notes", ""))
    notes.grid(row=3, column=0, pady=2)

    def submit():
        if apply_edit(name, proxy.get(), notes.get()):
            window.destroy()

    buttons = ttk.Frame(body)
    buttons.grid(row=4, column=0, sticky="e", pady=(10, 0))
    ttk.Button(buttons, text="Save", command=submit).pack(side="left")
    ttk.Button(buttons, text="Cancel", command=window.destroy).pack(side="left", padx=6)
    notes.focus_set()


def run_async(work, done):
    """Run work() in the background so the window never freezes, then call done(result, error)."""
    box = {}

    def target():
        try:
            box["result"] = work()
        except Exception as error:  # shown to the customer by done()
            box["error"] = error

    threading.Thread(target=target, daemon=True).start()

    def poll():
        if box:
            done(box.get("result"), box.get("error"))
        else:
            widgets["root"].after(100, poll)

    widgets["root"].after(100, poll)


def nice_error(error):
    return str(error) if isinstance(error, account.AccountError) else "Something went wrong. Please try again."


def open_site(url):
    webbrowser.open(url)


def upgrade_dialog(reason, title="Upgrade to unlock"):
    """The pop-up shown when a free account reaches a paid feature. Its button opens the website."""
    window = open_dialog(title)
    body = ttk.Frame(window, padding=24)
    body.pack()
    ttk.Label(body, text=title, font=("Segoe UI Semibold", 14)).pack(anchor="w")
    ttk.Label(body, text=reason, wraplength=420, justify="left").pack(anchor="w", pady=(10, 4))
    ttk.Label(
        body,
        text="Plans start at $4 a month. Pay with crypto and your license code arrives by email.",
        style="Muted.TLabel",
        wraplength=420,
        justify="left",
    ).pack(anchor="w")
    row = ttk.Frame(body)
    row.pack(anchor="e", pady=(18, 0))

    def see_plans():
        open_site(account.PRICING_URL)
        window.destroy()

    def have_code():
        window.destroy()
        open_account_dialog()

    ttk.Button(row, text="See plans", style="Accent.TButton", command=see_plans).pack(side="left")
    ttk.Button(row, text="I have a code", command=have_code).pack(side="left", padx=6)
    ttk.Button(row, text="Not now", command=window.destroy).pack(side="left")
    window.wait_window()


def open_account_dialog():
    window = open_dialog("Account")
    body = ttk.Frame(window, padding=22)
    body.pack()
    info = account.entitlement()
    lic = core.current_license()
    ttk.Label(body, text=info["email"] or "Not signed in", font=("Segoe UI Semibold", 12)).grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Label(body, text=core.license_summary().split("  |  ")[0], style="Muted.TLabel").grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 14))
    ttk.Label(body, text="Have a license code? Paste it here:").grid(row=2, column=0, columnspan=3, sticky="w")
    code = ttk.Entry(body, width=34)
    code.grid(row=3, column=0, sticky="w", pady=(4, 0))
    message = ttk.Label(body, text="", wraplength=420, justify="left")
    message.grid(row=4, column=0, columnspan=3, sticky="w", pady=(8, 0))
    redeem_button = ttk.Button(body, text="Redeem")
    redeem_button.grid(row=3, column=1, sticky="w", padx=8, pady=(4, 0))

    def redeemed(result, error):
        if not window.winfo_exists():
            return
        redeem_button.config(state="normal")
        if error:
            message.config(text=nice_error(error), foreground="#b3261e")
            return
        refresh()
        messagebox.showinfo("Account", "Your plan is now: " + core.license_summary().split("  |  ")[0], parent=window)
        window.destroy()

    def redeem():
        text = code.get().strip()
        if not text:
            message.config(text="Paste your license code first.", foreground="#b3261e")
            return
        redeem_button.config(state="disabled")
        message.config(text="Checking the code...", foreground="#6b7280")
        run_async(lambda: account.redeem(text), redeemed)

    redeem_button.config(command=redeem)
    code.bind("<Return>", lambda event: redeem())

    def log_out():
        if not messagebox.askyesno("Log out", "Log out of BrowseMulti on this computer?\nYour profiles stay on this computer.", parent=window):
            return
        window.destroy()
        account.logout()
        refresh()
        if not sign_in():
            widgets["root"].destroy()

    row = ttk.Frame(body)
    row.grid(row=5, column=0, columnspan=3, sticky="e", pady=(18, 0))
    if lic.plan == "Free":
        ttk.Button(row, text="See plans", style="Accent.TButton", command=lambda: open_site(account.PRICING_URL)).pack(side="left", padx=(0, 6))
    else:
        ttk.Button(row, text="Manage plan", command=lambda: open_site(account.PRICING_URL)).pack(side="left", padx=(0, 6))
    ttk.Button(row, text="Log out", command=log_out).pack(side="left")
    ttk.Button(row, text="Close", command=window.destroy).pack(side="left", padx=6)
    ttk.Label(body, text="Support: " + licensing.SUPPORT, style="Muted.TLabel").grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))
    code.focus_set()


# ---------- sign up and log in ----------

def auth_dialog():
    """Sign up or log in. Returns True once the customer is signed in, False if they closed it."""
    root = widgets["root"]
    window = tk.Toplevel(root)
    window.title("BrowseMulti")
    window.resizable(False, False)
    if root.winfo_viewable():
        window.transient(root)
    result = {"ok": False}
    state = {"view": "form", "email": "", "wait": 0}
    mode = tk.StringVar(value="signup")
    GREEN, RED = "#0f7a4d", "#b3261e"

    # ----- view 1: email + password -----
    body = ttk.Frame(window, padding=(30, 26, 30, 22))
    body.pack()
    ttk.Label(body, text="Welcome to BrowseMulti", style="Brand.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
    heading = ttk.Label(body, text="", style="Muted.TLabel", wraplength=360, justify="left")
    heading.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 12))
    tabs = ttk.Frame(body)
    tabs.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 12))
    ttk.Radiobutton(tabs, text="Create account", value="signup", variable=mode, style="Toolbutton").pack(side="left")
    ttk.Radiobutton(tabs, text="Log in", value="login", variable=mode, style="Toolbutton").pack(side="left", padx=4)
    ttk.Label(body, text="Email").grid(row=3, column=0, columnspan=2, sticky="w")
    email = ttk.Entry(body, width=40)
    email.grid(row=4, column=0, columnspan=2, sticky="we", pady=(2, 8))
    ttk.Label(body, text="Password").grid(row=5, column=0, columnspan=2, sticky="w")
    password = ttk.Entry(body, width=40, show="\u2022")
    password.grid(row=6, column=0, columnspan=2, sticky="we", pady=(2, 8))
    confirm_label = ttk.Label(body, text="Repeat password")
    confirm_label.grid(row=7, column=0, columnspan=2, sticky="w")
    confirm = ttk.Entry(body, width=40, show="\u2022")
    confirm.grid(row=8, column=0, columnspan=2, sticky="we", pady=(2, 8))
    show = tk.BooleanVar(value=False)

    def toggle_show():
        mark = "" if show.get() else "\u2022"
        password.config(show=mark)
        confirm.config(show=mark)

    ttk.Checkbutton(body, text="Show password", variable=show, command=toggle_show).grid(row=9, column=0, columnspan=2, sticky="w")
    message = ttk.Label(body, text="", wraplength=360, justify="left", foreground=RED)
    message.grid(row=10, column=0, columnspan=2, sticky="w", pady=(8, 0))
    go = ttk.Button(body, text="", style="Accent.TButton")
    go.grid(row=11, column=0, columnspan=2, sticky="we", pady=(12, 0), ipady=3)
    note = ttk.Label(body, text="", style="Muted.TLabel", wraplength=360, justify="left")
    note.grid(row=12, column=0, columnspan=2, sticky="w", pady=(12, 0))
    links = ttk.Frame(body)
    links.grid(row=13, column=0, columnspan=2, sticky="w", pady=(6, 0))
    for text, url in (("Terms", account.TERMS_URL), ("Privacy", account.PRIVACY_URL)):
        link = ttk.Label(links, text=text, foreground="#1F4FE0", cursor="hand2")
        link.pack(side="left", padx=(0, 12))
        link.bind("<Button-1>", lambda event, url=url: open_site(url))

    # ----- view 2: the 6-digit code from the email -----
    code_body = ttk.Frame(window, padding=(30, 26, 30, 22))
    ttk.Label(code_body, text="Check your email", style="Brand.TLabel").pack(anchor="w")
    code_info = ttk.Label(code_body, text="", style="Muted.TLabel", wraplength=360, justify="left")
    code_info.pack(anchor="w", pady=(6, 14))
    ttk.Label(code_body, text="6-digit code").pack(anchor="w")
    code_entry = ttk.Entry(code_body, width=12, font=("Segoe UI Semibold", 18), justify="center")
    code_entry.pack(anchor="w", pady=(2, 8))
    code_message = ttk.Label(code_body, text="", wraplength=360, justify="left", foreground=RED)
    code_message.pack(anchor="w", pady=(4, 0))
    verify_button = ttk.Button(code_body, text="Verify and continue", style="Accent.TButton")
    verify_button.pack(fill="x", pady=(12, 0), ipady=3)
    code_row = ttk.Frame(code_body)
    code_row.pack(anchor="w", pady=(12, 0))
    resend_button = ttk.Button(code_row, text="Send a new code")
    resend_button.pack(side="left")
    back_button = ttk.Button(code_row, text="Use a different email")
    back_button.pack(side="left", padx=8)
    ttk.Label(code_body, text="Not there? Look in your spam folder.", style="Muted.TLabel").pack(anchor="w", pady=(12, 0))

    def center():
        window.update_idletasks()
        if root.winfo_viewable():
            x = root.winfo_rootx() + (root.winfo_width() - window.winfo_reqwidth()) // 2
            y = root.winfo_rooty() + max((root.winfo_height() - window.winfo_reqheight()) // 3, 0)
        else:
            x = (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2
            y = max((window.winfo_screenheight() - window.winfo_reqheight()) // 3, 0)
        window.geometry(f"+{max(x, 0)}+{max(y, 0)}")

    def switch(*args):
        message.config(text="")
        if mode.get() == "signup":
            heading.config(text="Create a free account to start. The free plan includes 3 profiles.")
            go.config(text="Create free account")
            confirm_label.grid()
            confirm.grid()
            note.config(text="One free account per computer. We email you a code to check your address.")
        else:
            heading.config(text="Log in to your BrowseMulti account.")
            go.config(text="Log in")
            confirm_label.grid_remove()
            confirm.grid_remove()
            note.config(text="Forgot your password? Email " + licensing.SUPPORT)

    def start_cooldown(seconds):
        state["wait"] = seconds
        tick_wait()

    def tick_wait():
        if not window.winfo_exists():
            return
        if state["wait"] > 0:
            resend_button.config(state="disabled", text=f"Send a new code in {state['wait']}s")
            state["wait"] -= 1
            window.after(1000, tick_wait)
        else:
            resend_button.config(state="normal", text="Send a new code")

    def show_code_view(address, minutes):
        state.update(view="code", email=address)
        body.pack_forget()
        code_body.pack()
        code_info.config(text=f"We sent a 6-digit code to {address}. It works for {minutes} minutes.")
        code_entry.delete(0, "end")
        code_message.config(text="")
        center()
        code_entry.focus_set()
        start_cooldown(60)

    def show_form_view():
        state["view"] = "form"
        code_body.pack_forget()
        body.pack()
        center()
        email.focus_set()

    def form_done(data, error):
        if not window.winfo_exists():
            return
        go.config(state="normal")
        switch()
        if error:
            message.config(text=nice_error(error), foreground=RED)
            return
        if data and data.get("need_code"):
            show_code_view(data.get("email", email.get().strip()), data.get("minutes", 15))
            return
        result["ok"] = True
        window.destroy()

    def submit_form():
        address = email.get().strip()
        secret = password.get()
        if "@" not in address or "." not in address.split("@")[-1]:
            message.config(text="Please enter a real email address.", foreground=RED)
            return
        if mode.get() == "signup":
            if len(secret) < 8:
                message.config(text="The password must be at least 8 characters.", foreground=RED)
                return
            if secret != confirm.get():
                message.config(text="The two passwords are not the same.", foreground=RED)
                return
        message.config(text="")
        go.config(state="disabled", text="Please wait...")
        action = account.signup if mode.get() == "signup" else account.login
        run_async(lambda: action(address, secret), form_done)

    def code_done(data, error):
        if not window.winfo_exists():
            return
        verify_button.config(state="normal", text="Verify and continue")
        if error:
            code_message.config(text=nice_error(error), foreground=RED)
            return
        result["ok"] = True
        window.destroy()

    def submit_code():
        digits = "".join(c for c in code_entry.get() if c.isdigit())
        if len(digits) != 6:
            code_message.config(text="Type the 6 digits from the email.", foreground=RED)
            return
        code_message.config(text="")
        verify_button.config(state="disabled", text="Checking...")
        run_async(lambda: account.verify(state["email"], digits), code_done)

    def resent(data, error):
        if not window.winfo_exists():
            return
        if error:
            code_message.config(text=nice_error(error), foreground=RED)
            resend_button.config(state="normal", text="Send a new code")
            return
        code_message.config(text="A new code is on its way.", foreground=GREEN)
        start_cooldown(60)

    def resend():
        code_message.config(text="")
        resend_button.config(state="disabled", text="Sending...")
        run_async(lambda: account.resend_code(state["email"]), resent)

    def on_enter(event=None):
        if state["view"] == "form":
            if str(go.cget("state")) != "disabled":
                submit_form()
        elif str(verify_button.cget("state")) != "disabled":
            submit_code()

    go.config(command=submit_form)
    verify_button.config(command=submit_code)
    resend_button.config(command=resend)
    back_button.config(command=show_form_view)
    window.bind("<Return>", on_enter)
    mode.trace_add("write", switch)
    switch()
    window.protocol("WM_DELETE_WINDOW", window.destroy)
    center()
    window.lift()
    window.focus_force()
    email.focus_set()
    try:
        window.wait_visibility()
        window.grab_set()
    except tk.TclError:
        pass
    window.wait_window()
    return result["ok"]


def sign_in():
    return auth_dialog()


def offline_block(error):
    """The saved login cannot be checked (no internet for too long). Waits for Try again or Quit."""
    root = widgets["root"]
    window = open_dialog("BrowseMulti")
    body = ttk.Frame(window, padding=24)
    body.pack()
    ttk.Label(body, text="Can't check your account", font=("Segoe UI Semibold", 14)).pack(anchor="w")
    ttk.Label(body, text=nice_error(error), wraplength=400, justify="left").pack(anchor="w", pady=(10, 0))
    row = ttk.Frame(body)
    row.pack(anchor="e", pady=(18, 0))
    choice = {"retry": False}

    def retry():
        choice["retry"] = True
        window.destroy()

    ttk.Button(row, text="Try again", style="Accent.TButton", command=retry).pack(side="left")
    ttk.Button(row, text="Quit", command=window.destroy).pack(side="left", padx=6)
    window.protocol("WM_DELETE_WINDOW", window.destroy)
    window.wait_window()
    if choice["retry"]:
        run_async(account.refresh, checked)
    else:
        root.destroy()


def checked(data, error):
    """Result of checking the saved login with the server at start-up."""
    if error is None:
        refresh()
        return
    if isinstance(error, account.AccountError) and not isinstance(error, account.OfflineError) and error.status == 401:
        if sign_in():
            refresh()
        else:
            widgets["root"].destroy()
        return
    offline_block(error)


def startup():
    """The window is already on screen. Now make sure the customer is signed in."""
    root = widgets["root"]
    if not account.load():
        if sign_in():
            refresh()
        else:
            root.destroy()
    else:
        run_async(account.refresh, checked)


def on_close():
    running = [name for name in core.load_db() if core.profile_running(name)]
    if running:
        answer = messagebox.askyesnocancel(
            "Exit", f"{len(running)} profile(s) are still open.\n\nClose them too?\n(No = leave them open)"
        )
        if answer is None:
            return
        if answer:
            for name in running:
                attempt(core.stop_profile, name)
    widgets["root"].destroy()


# ---------- building the window ----------

def build():
    root = tk.Tk()
    root.title("BrowseMulti")
    root.geometry("1120x680")
    root.minsize(940, 460)
    widgets["root"] = root
    try:
        folder = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        widgets["icon"] = tk.PhotoImage(file=os.path.join(folder, "icon.png"))  # keep a reference
        root.iconphoto(True, widgets["icon"])
    except Exception:
        pass  # a missing icon should never stop the app

    style = ttk.Style(root)
    if sv_ttk is not None:
        sv_ttk.set_theme("light")
    else:
        for theme in ("vista", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
    font = ("Segoe UI", 10)
    root.option_add("*Font", font)
    style.configure("Treeview", rowheight=38, font=font)
    style.configure("Treeview.Heading", font=("Segoe UI Semibold", 10))
    style.configure("Brand.TLabel", font=("Segoe UI Semibold", 16))
    style.configure("Muted.TLabel", foreground="#6b7280")
    style.configure("Danger.TButton", foreground="#b3261e")

    # header: name on the left, plan on the right
    header = ttk.Frame(root, padding=(20, 16, 20, 6))
    header.pack(fill="x")
    ttk.Label(header, text="BrowseMulti", style="Brand.TLabel").pack(side="left")
    widgets["plan_note"] = ttk.Label(header, text="", style="Muted.TLabel")
    widgets["plan_note"].pack(side="right", padx=(8, 0))
    widgets["plan"] = tk.Label(header, text="", bg="#e6edff", fg="#1F4FE0", font=("Segoe UI Semibold", 9), padx=10, pady=3)
    widgets["plan"].pack(side="right")
    ttk.Button(header, text="Account", command=open_account_dialog).pack(side="right", padx=14)

    # toolbar
    toolbar = ttk.Frame(root, padding=(20, 8, 20, 8))
    toolbar.pack(fill="x")
    widgets["toolbar"] = toolbar
    banner = tk.Frame(root, bg="#fff4d6", padx=14, pady=8)
    widgets["banner_text"] = tk.Label(banner, text="", bg="#fff4d6", fg="#6b4a00", font=("Segoe UI", 10))
    widgets["banner_text"].pack(side="left")
    ttk.Button(banner, text="See plans", command=lambda: open_site(account.PRICING_URL)).pack(side="right")
    widgets["banner"] = banner
    widgets["banner_on"] = False
    ttk.Button(toolbar, text="+  Add profiles", style="Accent.TButton", command=open_add_dialog).pack(side="left")
    ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=14)
    ttk.Button(toolbar, text="Launch", command=launch_selected).pack(side="left")
    ttk.Button(toolbar, text="Close", command=close_selected).pack(side="left", padx=6)
    ttk.Button(toolbar, text="Test proxy", command=test_proxies).pack(side="left")
    ttk.Button(toolbar, text="Edit", command=open_edit_dialog).pack(side="left", padx=6)
    ttk.Button(toolbar, text="Delete", command=delete_selected).pack(side="left")
    ttk.Button(toolbar, text="Delete all", style="Danger.TButton", command=delete_all).pack(side="right")
    ttk.Button(toolbar, text="Quit all", command=quit_all).pack(side="right", padx=6)
    widgets["search_text"] = tk.StringVar()
    widgets["search_text"].trace_add("write", lambda *args: refresh())
    search = ttk.Entry(toolbar, textvariable=widgets["search_text"], width=24)
    search.pack(side="right", padx=(0, 18))
    ttk.Label(toolbar, text="Search", style="Muted.TLabel").pack(side="right", padx=(0, 8))

    # table
    middle = ttk.Frame(root, padding=(20, 4, 20, 4))
    middle.pack(fill="both", expand=True)
    columns = (
        ("name", "Name", 140),
        ("status", "Status", 110),
        ("proxy", "Proxy", 240),
        ("test", "Proxy test", 260),
        ("notes", "Notes", 280),
    )
    table = ttk.Treeview(middle, columns=[c[0] for c in columns], show="headings", selectmode="extended")
    for column, title, width in columns:
        table.heading(column, text=title, anchor="w")
        table.column(column, width=width, anchor="w")
    table.tag_configure("running", foreground="#0f7a4d")
    table.tag_configure("failed", foreground="#b3261e")
    table.pack(side="left", fill="both", expand=True)
    scroll = ttk.Scrollbar(middle, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    widgets["table"] = table

    # shown instead of an empty grid
    empty = ttk.Frame(middle)
    ttk.Label(empty, text="No profiles yet", font=("Segoe UI Semibold", 15)).pack()
    ttk.Label(empty, text="Click  + Add profiles  and paste your proxies,\none profile is created for each line.", style="Muted.TLabel", justify="center").pack(pady=(6, 0))
    widgets["empty"] = empty
    empty.place(in_=table, relx=0.5, rely=0.45, anchor="center")

    # footer
    bottom = ttk.Frame(root, padding=(20, 6, 20, 14))
    bottom.pack(fill="x")
    widgets["status"] = ttk.Label(bottom, text="", style="Muted.TLabel")
    widgets["status"].pack(side="left")
    widgets["url"] = ttk.Entry(bottom, width=34)
    widgets["url"].insert(0, core.DEFAULT_URL)
    widgets["url"].pack(side="right")
    ttk.Label(bottom, text="Start page", style="Muted.TLabel").pack(side="right", padx=8)

    # right-click menu
    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="Launch", command=launch_selected)
    menu.add_command(label="Close", command=close_selected)
    menu.add_command(label="Test proxy", command=test_proxies)
    menu.add_command(label="Edit...", command=open_edit_dialog)
    menu.add_separator()
    menu.add_command(label="Delete", command=delete_selected)

    def show_menu(event):
        row = table.identify_row(event.y)
        if row and row not in table.selection():
            table.selection_set(row)
        if row:
            menu.tk_popup(event.x_root, event.y_root)

    def double_click(event):
        row = table.identify_row(event.y)
        if row:
            open_edit_dialog(row)

    table.bind("<Button-3>", show_menu)
    table.bind("<Button-2>", show_menu)
    table.bind("<Double-1>", double_click)
    table.bind("<Delete>", lambda event: delete_selected())
    table.bind("<Return>", lambda event: launch_selected())
    root.protocol("WM_DELETE_WINDOW", on_close)

    refresh()
    return root


def main():
    try:  # sharper text on Windows
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    window = build()
    refresh()
    window.after(1000, tick)
    window.after(300, startup)  # the interface shows first, then the sign-in opens on top of it
    window.mainloop()
