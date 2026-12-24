BROWSER PROFILES
================
Many separate Chrome / Edge profiles. Each one has its own cookies, logins and its own proxy.

FOR USERS
---------
1. Install BrowseMulti-Setup.exe (or just run BrowseMulti.exe).
2. Click "+ Add profiles". Paste proxies, one per line:
       host:port:user:pass     user:pass@host:port     host:port
   Leave the box empty to add a profile without a proxy.
3. Select profiles in the table and click Launch. Ctrl-click or Shift-click selects several.
4. "Test proxy" checks that a proxy works and shows the IP address websites see.
5. Double-click a row (or right-click > Edit) to change its proxy or notes.

ACCOUNT AND PLANS
-----------------
The first time BrowseMulti opens, the main window appears and a sign-up screen opens on top of it.
Create a free account (email + password). We email a 6-digit code to check the address. One free account per computer.
Free:  3 profiles. Quit all, Delete all and Test proxy are locked and show an upgrade message.
Paid plans (Starter, Pro, Lifetime) unlock more profiles and those buttons. Buy at browsemulti.com,
pay with crypto, and your license code (MB-XXXX-XXXX-XXXX-XXXX) arrives by email.
In the app click "Account", paste the code and click Redeem.
The app checks your plan with the server each time it starts and every 15 minutes. It keeps working
without internet for up to 7 days. If a plan expires you are not locked out and nothing is deleted:
you go back to Free and the oldest 3 profiles keep working.

Requires Google Chrome or Microsoft Edge (Edge comes with Windows 10 and 11).
Your profiles are stored in:  %APPDATA%\BrowserProfiles   (proxy passwords are saved there as plain text)

FOR THE PERSON BUILDING THE PROGRAM (Windows)
---------------------------------------------
1. Install Python 3.10 or newer from python.org (tick "Add python.exe to PATH").
2. Optional, for the installer: install Inno Setup 6 from https://jrsoftware.org/isdl.php
3. Double-click build.bat
4. Results:
       dist\BrowseMulti.exe                      the program on its own
       installer_output\BrowseMulti-Setup.exe    the installer to give to people

THE SERVER
----------
The app talks to https://browsemulti.com (see account.py, SERVER). To test against another server, set the
environment variable BROWSEMULTI_SERVER (for example http://127.0.0.1:8000) before starting the app.
The old offline license keys (keygen.py, make_key.bat) are no longer used by the window.
