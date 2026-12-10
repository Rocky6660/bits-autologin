# bits-autologin

Silent auto re-login for the **BITS Pilani campus WiFi** captive portal.

The campus firewall ends your session every ~4 hours and makes you log in again. This tool notices within ~1 second, logs you back in, and shows a desktop notification. You enter your password **once**, at setup, and it goes into your OS keychain. Nothing else stores it.

- Windows and macOS (Linux: `run` works, no auto-start installer yet)
- No UI. Starts at logon, on unlock, on wake and when the network changes
- Only talks to `connectivitycheck.gstatic.com` and the campus portal. No telemetry
- Works out of the box with the Pilani FortiGate portal (`fw.bits-pilani.ac.in:1000`)

> For personal use on **your own** account, in line with campus IT policy. It does not bypass the 4-hour limit. It only logs you back in, as you would by hand.

## Install (one time)

You need Python 3.9+ ([python.org](https://www.python.org/downloads/)) and git.

```bash
git clone https://github.com/Rocky6660/bits-autologin.git
cd bits-autologin
```

**Windows** (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File install\install_windows.ps1
```

**macOS** (Terminal):

```bash
bash install/install_mac.sh
```

The installer:

1. creates a private virtual environment and installs the dependencies
2. asks for your BITS ID and WiFi password (hidden prompt) and puts the password in Windows Credential Manager or the macOS Keychain
3. registers the background task (Task Scheduler / launchd)
4. does a test login and prints ✅ or ❌

That's it. You can delete the cloned folder afterwards if you want; the installed copy lives in
`%LOCALAPPDATA%\bits-autologin\venv` (Windows) or `~/Library/Application Support/bits-autologin/venv` (macOS).

## Commands

Run through the installed Python:
Windows `%LOCALAPPDATA%\bits-autologin\venv\Scripts\python -m bits_autologin <cmd>`,
macOS `~/Library/Application\ Support/bits-autologin/venv/bin/python -m bits_autologin <cmd>`.

| Command | What it does |
|---|---|
| `setup` | Ask for BITS ID + password again (e.g. after a password change) |
| `once` | One check, log in if needed, print the result. `once --test` logs in even if already online |
| `run` | Loop forever (what the background task runs) |
| `status` | SSID, online/offline, last login, last error, last log lines |
| `install` | Register the background task for this OS |
| `uninstall` | Remove the background task and the keychain entry |

## How it works

Every 1 s (a tiny HTTP request), and on logon, unlock, wake and network change:

1. Is the WiFi SSID one of `BITS-STUDENT`, `BITS-STAFF`, `BITS-WIFI`? If not, do nothing.
2. `GET http://connectivitycheck.gstatic.com/generate_204`. A `204` means online, so do nothing.
3. Otherwise load the portal login page, copy its hidden form fields (FortiGate's per-session `magic` token), add your username and password, and submit.
4. Check connectivity again and log the result.

After 3 *rejected* logins in a row (e.g. a changed password) it waits 10 minutes so your account doesn't get locked, and notifies you. Anything else (the portal being slow to respond, or the firewall taking a few seconds to open after a successful login) is simply retried every second, never paused.

On Windows the task also has a 1-minute watchdog trigger: if the loop is ever killed, it is back within a minute. It starts the moment you sign in.

You get a desktop notification each time it logs you back in (turn it off with `notify = false` under `[network]`). Routine checks aren't logged; `status` shows a heartbeat ("last check 1s ago") so you can see it's alive. It runs as an OS background task, independent of any terminal or app.

**Why `curl`?** The Pilani FortiGate silently drops HTTPS connections from Python's OpenSSL but answers the OS's own TLS stack. Portal requests therefore go through the system `curl` (built into Windows 10+ and macOS). The form body, including the password, goes to curl through stdin, never as a command-line argument. If `curl` is missing, it falls back to Python `requests`.

## Config

`config.toml` lives in your user config dir, **never in the repo**:

- Windows: `%APPDATA%\bits-autologin\config.toml`
- macOS: `~/Library/Application Support/bits-autologin/config.toml`

See [`config.example.toml`](config.example.toml) for every option. The usual edits:

- `network.ssids`: add your hostel's SSID if it's different (an empty list means "any network")
- `network.check_interval_seconds` (default 1), `network.notify`, `network.reconnect_wifi` (default on: if WiFi disconnects entirely, it rejoins the campus network by itself; Windows/Linux)

Changes apply on the next check, with no restart needed.

### Another campus or portal? Find the details with DevTools

1. Wait for the login page to show (or log out from the portal).
2. Open it in Chrome or Edge, press F12, go to **Network** and tick **Preserve log**.
3. Log in normally.
4. Click the login request (a POST to `/`, `/login`, `/login.xml`, …).
5. Put the details in `config.toml`:
   - If the page has a normal HTML form with hidden fields (FortiGate, most portals): keep `mode = "form"` and set `login_page_url` to the login page URL.
   - If it's a fixed request (e.g. Sophos `login.xml`): set `mode = "post"`, `login_url` = the request URL, the field names in `username_field` / `password_field`, any other static fields in `extra_fields`, and `add_timestamp_field = "a"` if there's a millisecond timestamp.
   - Text from a successful response goes in `success_markers`, and text from a wrong-password response in `failure_markers`.

**Never paste the Payload tab anywhere public. It shows your password in plain text.**

## Logs

A rotating log (1 MB × 3) at `%APPDATA%\bits-autologin\logs\bits-autologin.log` (Windows) or `~/Library/Logs/bits-autologin.log` (macOS). It has one line per event:

```
2026-12-09 14:02:11 | BITS-STUDENT | offline | login | success (matched 'keepalive') as 2099X9…
```

The password and request bodies are never logged, and the BITS ID is masked.

Every single check also goes to `bits-autologin-checks.log` in the same folder (one line per second, about the last 8 hours), so you can watch it working live:

```powershell
Get-Content "$env:APPDATA\bits-autologin\logs\bits-autologin-checks.log" -Wait -Tail 20
```

## Security

- The password is stored **only** in the OS keychain (`keyring`, service `bits-autologin`). It never goes in config, logs, env vars or CLI arguments.
- `config.toml`, logs and virtual environments are git-ignored.
- `verify_tls = false` by default because the campus portal uses a self-signed certificate. Requests only ever go to the configured portal host.

### macOS note

On macOS 14.4+ Apple can hide the WiFi name from command-line tools. If the SSID can't be read, the tool still runs the check (an off-campus login attempt just fails harmlessly). To restore SSID detection: `sudo ipconfig setverbose 1`.

## Uninstall

```powershell
%LOCALAPPDATA%\bits-autologin\venv\Scripts\python -m bits_autologin uninstall
```

(macOS: the same with the macOS venv path.) Then delete the `bits-autologin` folder in `%LOCALAPPDATA%` / `~/Library/Application Support` if you want.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e .   # Windows: .venv\Scripts\pip
python -m unittest discover -s tests
```

## License

MIT
