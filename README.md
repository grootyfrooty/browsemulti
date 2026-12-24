<p align="center"><img src="docs/logo.svg" width="72" alt="BrowseMulti logo"></p>

# BrowseMulti

[![tests](https://github.com/grootyfrooty/browsemulti/actions/workflows/ci.yml/badge.svg)](https://github.com/grootyfrooty/browsemulti/actions)

A Windows app that opens separate Chrome or Edge profiles, each with its own proxy, plus the web service around it: accounts with email verification, plans, crypto checkout, license codes delivered by email, and a marketing site. I built and tested all of it end to end.

**Status:** pre-launch. Every part works and is tested, and I ran a real small payment through the whole chain. It has not been released to customers, and the section "What is not done" says what stands between this and a launch.

I'm a software developer moving into data analysis. This is a full-stack build from my software side, and the same sign-up, order and plan data is what I'd analyse next. My data work is in [job-market-tracker](https://github.com/grootyfrooty/job-market-tracker) and the other repositories on this profile.

| Sign up | Email code | Free plan |
|---|---|---|
| ![Sign-up screen over the main window](docs/screenshots/1-signup.png) | ![Email code step](docs/screenshots/2-email-code.png) | ![Free plan with locked actions](docs/screenshots/3-free-plan.png) |

| Upgrade pop-up | Pro plan | Website |
|---|---|---|
| ![Upgrade pop-up](docs/screenshots/4-upgrade-popup.png) | ![Pro plan](docs/screenshots/5-pro-plan.png) | ![Website](docs/screenshots/website-desktop.png) |

*The app screenshots were taken on Linux in a test harness, so the window frame differs from Windows.*

---

## What it does

- **Desktop app (Python, tkinter).** Create many browser profiles, each with its own cookies and proxy. Launch, close and test them. Authenticated proxies work through a small local forwarder.
- **Accounts.** Sign up with email and a 6-digit code that is emailed, then log in. Passwords are hashed with scrypt, session tokens are stored hashed, and failed logins are rate-limited.
- **Plans.** Free allows 3 profiles. Quit all, Delete all and Test proxy are locked and show an upgrade message that opens the pricing page. Paid plans unlock more profiles and those buttons.
- **Crypto checkout.** The server creates an invoice with NOWPayments (OxaPay code is in there too). When the gateway confirms a payment, the server creates a one-time license code and emails it. The customer redeems it in the app.
- **Website.** Home, pricing, download, buy, thanks, contact. Static pages served by the same server.
- **Packaging.** PyInstaller `.exe` and an Inno Setup installer.

## What I built, in more detail

- A FastAPI + SQLite server with accounts, sessions, plans, license codes, orders and pending sign-ups.
- Prices are set on the server only. The website can't change what a customer is charged.
- Payment notifications are verified (HMAC signature, plus a direct look-up with the gateway if the signature doesn't match). A repeated notification can't create a second code.
- A payment that is too small, in the wrong currency or only partly paid doesn't create a license.
- The app keeps working offline for 7 days, then asks for a connection.
- 18 automated tests (see below) with a fake payment gateway and a local mail catcher, covering sign-up verification, expiry, wrong codes, resend limits, duplicate and forged payment notifications, and code redemption.
- Public access through a Cloudflare Tunnel, so no ports are opened on the host.

I did run a real small payment through the whole chain: checkout, payment confirmation, license code, email.

## What is not done

These are the gaps between this and a public launch.

- **Not launched.** No real customers yet. The only payment was my own test.
- **Same-device blocking is not built.** The app sends a device code and the server stores it, but "one free account per computer" is not enforced. It also couldn't stop a determined person using a virtual machine or reinstalling.
- **The free-plan locks live in the app.** Anyone willing to edit or patch the program can bypass them. Real enforcement needs the checks on the server.
- **Not an anti-detect browser.** It does not change browser fingerprints. It separates profiles and proxies, and the site says so.
- **No code-signing certificate**, so Windows shows the blue "protected your PC" warning on install. A certificate costs money and the reputation it builds takes weeks.
- **No password reset.** The sign-in screen tells people to email support.
- **Payment gateway approval took longer than I could wait.** One gateway left my account under review, so I added NOWPayments as a second option behind a single setting. I then hit a minimum-amount error that took a while to track down, partly because my own old server process was still running and my fixes hadn't loaded.
- **Email deliverability is unfinished.** My first license email was rejected until the sender was verified.
- **Hosting is a trial Windows server.** Fine for testing, not for customers. The site went down more than once when the server window was closed.
- **Terms, Privacy and refund pages are placeholders.**

More detail in [docs/security-and-limits.md](docs/security-and-limits.md).

## What I learned

- Payment code is mostly about what happens when things go wrong: duplicate notifications, partial payments, unreachable email, a gateway that says one thing and an invoice that says another.
- Checking a webhook signature is not enough on its own. Asking the provider directly closes the gap.
- "Works on my machine" and "is actually running" are different. Several of my longest debugging sessions came from an old process holding a port, an edited file that wasn't the one being read, and a settings file where a `<` character was read by Windows as a redirect.
- Free-plan limits in a desktop app only stop casual use. Anything that matters has to be checked on the server.
- Naming and honesty matter for a product like this. I changed the name after finding an existing product, and I described the tool for what it does and no more.

## How this connects to my data work

This project produces the same kind of data I analyse elsewhere: sign-ups, verified accounts, orders, redemptions and plan changes in SQLite. I never had real users, so there is nothing to analyse. If it had launched, the first things I'd have measured are the funnel (visit, download, sign-up, verified email, first profile, upgrade) and how long new accounts take to reach their first launch. That's the same pipeline-to-dashboard thinking as my [job market tracker](https://github.com/grootyfrooty/job-market-tracker), which pulls data through an API into Postgres on a schedule and presents it in Power BI and Streamlit.

## Docs

- [Architecture](docs/architecture.md): diagrams of the system, sign-up and payment flows, and the endpoint list
- [Decisions and trade-offs](docs/decisions.md)
- [Security notes and known limits](docs/security-and-limits.md)

## Tech

Python 3.12, tkinter with sv-ttk, psutil, FastAPI, uvicorn, SQLite, scrypt, Cloudflare Tunnel, SMTP email, NOWPayments and OxaPay APIs, pytest, GitHub Actions, PyInstaller, Inno Setup, plain HTML and CSS.

## Layout

```
app/        the Windows app (account.py talks to the server)
server/     FastAPI service, tests/, and the website in site/
docs/       architecture, decisions, security notes, screenshots
```

Keys, databases and built installers are not in this repository. `server/settings.example.bat` lists the settings the server reads, with every value blank.

## Run the tests

```
cd server
pip install -r requirements-dev.txt
python -m pytest
```

The tests need no internet and no keys.

## Run it locally

Server (Windows: copy `settings.example.bat` to `settings.bat`, fill it in, then `run_server.bat`):

```
pip install -r requirements.txt
set ADMIN_TOKEN=choose-a-long-random-value
set BASE_URL=http://127.0.0.1:8000
uvicorn app:app --host 127.0.0.1 --port 8000
```

Payments need gateway keys, and sign-up needs working SMTP settings. Without them the site loads, but checkout and sign-up email won't work.

App, pointing at your local server:

```
set BROWSEMULTI_SERVER=http://127.0.0.1:8000
python main.py
```

`app/build.bat` builds the Windows `.exe` and installer.

## Note on how it was built

I built this with an AI assistant for much of the code. I did the setup, accounts, domain, server, payments and testing myself, and ran it on Windows.
