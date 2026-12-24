@echo off
rem ===== YOUR SECRET SETTINGS. Never share this file, never upload it. =====

rem A long secret that only you know (30+ random letters and digits). It unlocks the owner-only part of the server.
set ADMIN_TOKEN=

rem Your website address, with no slash at the end.
set BASE_URL=https://browsemulti.com

rem --- OxaPay (crypto payments). Dashboard > Merchant API > Generate merchant API key.
set OXAPAY_MERCHANT_KEY=
rem 1 = test mode (no real money), 0 = real payments. Start with 1.
set OXAPAY_SANDBOX=1

rem --- NOWPayments (backup crypto gateway). Dashboard > Store Settings > API keys, and > IPN secret key.
rem Test it first at account-sandbox.nowpayments.io (separate sandbox account and keys).
set NOWPAYMENTS_API_KEY=
set NOWPAYMENTS_IPN_SECRET=
rem 1 = sandbox (no real money), 0 = real payments.
set NOWPAYMENTS_SANDBOX=1

rem Which gateway takes payments: oxapay or nowpayments. Leave empty = OxaPay if it has a key, else NOWPayments.
set PAYMENT_PROVIDER=

rem --- Email sending (SMTP). Brevo, Resend, Namecheap Private Email... all give you these 5 values.
set SMTP_HOST=
set SMTP_PORT=587
set SMTP_USER=
set SMTP_PASS=
rem The quotes are needed because of the < and > characters.
set "MAIL_FROM=BrowseMulti <support@browsemulti.com>"
