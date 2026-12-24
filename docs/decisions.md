# Decisions and trade-offs

**Cloudflare Tunnel instead of opening ports.** The hosting provider didn't allow inbound ports, and Let's Encrypt failed because of it. A tunnel connects outward, gives HTTPS for free and hides the server's address. The cost is one more thing that has to be running.

**Accounts and codes on the server, not signed offline keys.** I first built Ed25519-signed offline license keys. They work without internet, but can't be revoked, can't show a plan, and can't stop one key being shared. Server-side accounts and one-time codes are simpler to reason about for a subscription product.

**One FastAPI process serves both the API and the site.** Fewer moving parts to run on a single small host. The static files are mounted last so they can't hide an API route.

**Server-side price table.** The website sends a plan name, never an amount.

**Two payment gateways behind one setting.** My first gateway account sat under review with no estimate. The checkout and notification code for each is separate, while the part that turns a paid order into a code and an email is shared, so a payment behaves the same whichever gateway sent it.

**Email-code verification before an account exists.** Pending sign-ups sit in their own table and become users only when the code is right. That keeps unverified addresses out of the user table and means every account email is real.

**SQLite.** One file, no extra service, enough for this scale.

**Fixed-rate invoices turned off.** Small plans failed at the gateway with a "minimum amount" error. I turned off the locked exchange rate in the invoice and set my payout coin to the same dollar-pegged coin customers pay with, then restarted the server, and the small plan started working. I changed those things together, so I can't say for certain which one mattered. Locking the rate isn't needed when both sides are a dollar-pegged coin, so I left it off.
