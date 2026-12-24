# Architecture

```mermaid
flowchart LR
    subgraph Customer PC
        APP[BrowseMulti app<br/>tkinter]
        CH[Chrome / Edge profiles<br/>one proxy each]
        APP --> CH
    end
    WEB[Website<br/>static pages] -->|buy.html| API
    APP -->|HTTPS| CF[Cloudflare Tunnel]
    WEB --> CF
    CF --> API[FastAPI server<br/>SQLite]
    API -->|create invoice| NP[NOWPayments]
    NP -->|signed notification| API
    API -->|verification + license emails| MAIL[SMTP provider]
```

The server and the website are one FastAPI process. The static site is mounted last so it never shadows an API route. A Cloudflare Tunnel is the only way in, so the host opens no ports.

## Sign-up with an email code

```mermaid
sequenceDiagram
    participant A as App
    participant S as Server
    participant M as Email
    A->>S: POST /api/signup (email, password, device id)
    S->>S: store a pending sign-up (nothing is created yet)
    S->>M: 6-digit code
    M-->>A: customer reads the code
    A->>S: POST /api/verify (email, code, device id)
    S->>S: check code, tries left, expiry, same device
    S-->>A: account created, session token, plan
    A->>S: GET /api/me (every 15 minutes)
```

A code lasts 15 minutes, allows 5 wrong tries, and a new one can be requested once a minute. A network can trigger at most 10 sign-up emails an hour, so the server can't be used to flood someone's inbox.

## Payment to license

```mermaid
sequenceDiagram
    participant W as Website
    participant S as Server
    participant P as NOWPayments
    participant M as Email
    participant A as App
    W->>S: POST /api/checkout (plan, email)
    S->>P: create invoice (price taken from the server's own table)
    S-->>W: payment page address
    W->>P: customer pays
    P->>S: POST /api/nowpayments-ipn (HMAC-SHA512 signature)
    S->>S: status "finished", amount at least the price, signature valid
    S->>S: one license code, once (atomic update)
    S->>M: email the code
    A->>S: POST /api/redeem (code)
    S-->>A: new plan
```

If the signature doesn't match, the server asks NOWPayments directly about that payment and only trusts the answer it gets back. Notifications for waiting, confirming, partly paid, failed or expired payments are acknowledged and ignored.

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Is the server up |
| `POST /api/signup` | Step 1 of sign-up: check details, email a code |
| `POST /api/verify` | Step 2: enter the code, create the account |
| `POST /api/resend-code` | Ask for a new code (cooldown) |
| `POST /api/login` | Log in (lockout after repeated failures) |
| `GET /api/me` | Current plan and limits |
| `POST /api/logout` | End the session |
| `POST /api/redeem` | Apply a license code |
| `POST /api/checkout` | Create a payment invoice |
| `POST /api/nowpayments-ipn`, `POST /api/oxapay-webhook` | Payment notifications |
| `/admin/codes`, `/admin/grant`, `/admin/users`, `/admin/orders`, `/admin/resend` | Owner only (bearer token) |

## Data

SQLite tables: `users`, `devices`, `sessions`, `pending_signups`, `license_codes`, `orders`.
