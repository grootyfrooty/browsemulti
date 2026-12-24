# Security notes and known limits

## What is in place

- Passwords are hashed with scrypt and a per-user salt. Session tokens and verification codes are stored as hashes.
- Logins are slowed after 5 failures in 10 minutes for the same address and email.
- Verification codes expire, allow 5 wrong tries, and can only be re-sent once a minute. Sign-up emails are limited per network.
- Prices live on the server. A request can't change what it costs.
- Payment notifications are signature-checked, double-checked with the provider when the signature doesn't match, and can only turn an order into a license once.
- Under-paid, wrong-currency and not-yet-finished payments never create a license.
- API documentation pages are switched off. The real visitor address is only read from the proxy header when the request really came through the local tunnel.
- Secrets live in environment variables loaded from `settings.bat`, which is git-ignored. `settings.example.bat` is the blank template.

## What I know is weak

- **The free-plan locks are in the desktop app.** Someone who edits or patches the program can remove them. Anything that matters has to be enforced on the server.
- **"One free account per computer" is not enforced.** The server records a device code at sign-up but doesn't act on it. It could not stop a virtual machine, a clone of the same Windows image, or a reinstall anyway. A real version would combine device, email and network signals and accept some false results.
- **Sessions don't expire.** A stolen token works until the person logs out.
- **No password reset.** Support is by email.
- **Rate-limit counters are in memory**, so they reset when the server restarts, and they wouldn't work across more than one server.
- **SQLite and one process.** Fine for testing and early users, not for real load.
- **Windows batch file for secrets.** Convenient on the host I had. A secrets manager or at least a file outside the project folder would be better.
- **Email delivery depends on the provider.** My first license email was rejected until the sender was verified, and the server had already marked it as sent. A delivery-status check would catch that.
- **Not an anti-detect browser.** It separates profiles and proxies. It does not alter browser fingerprints.
