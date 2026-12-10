"""Main loop: SSID check -> connectivity check -> login if needed, with backoff and logging."""
from __future__ import annotations

import json
import logging
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler

from . import config, creds, network, notify, portal

MAX_FAILS = 3
BACKOFF_SECONDS = 600
log = logging.getLogger("bits_autologin")
# One line per check (every second). Kept apart from the event log so routine checks
# don't push logins/failures out of it; 2 x 1 MB keeps roughly the last 8 hours.
check_log = logging.getLogger("bits_autologin_checks")


def log_file():
    return config.log_dir() / "bits-autologin.log"


def checks_file():
    return config.log_dir() / "bits-autologin-checks.log"


def setup_logging() -> None:
    if log.handlers:
        return
    path = log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s | %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(h)
    log.setLevel(logging.INFO)
    c = RotatingFileHandler(checks_file(), maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    c.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d | %(message)s", "%Y-%m-%d %H:%M:%S"))
    check_log.addHandler(c)
    check_log.setLevel(logging.INFO)


def _state_path():
    return config.config_dir() / "state.json"


def load_state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(**kw) -> None:
    st = load_state()
    st.update(kw)
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st), encoding="utf-8")


def _event(ssid, online, action, result) -> None:
    log.info("%s | %s | %s | %s", ssid or "-", "online" if online else "offline", action, result)


VERIFY_SECONDS = 10  # how long to wait for the firewall to open after the portal accepts us
RECONNECT_EVERY = 3  # seconds between "rejoin the WiFi" requests while disconnected
_last_reconnect = 0.0


def _is_rejection(why: str) -> bool:
    """Only the portal turning down the credentials risks an account lockout."""
    return why.startswith("portal said:") or why.startswith("no success marker")


def check_once(cfg: dict, force: bool = False) -> tuple[str, bool, bool]:
    """One cycle. Returns (message, ok, strike).

    `strike` is True only when the portal rejected the credentials; those are the
    failures that count toward the lockout pause. A login the portal accepted but
    the firewall hasn't opened up for yet, or an unreachable portal, is not a strike:
    the loop simply retries quickly. `force` logs in even if online (installer test).
    """
    global _last_reconnect
    ssid = network.current_ssid()
    wanted = cfg["network"]["ssids"]
    # WiFi not connected at all (not just "on another network"): rejoin the campus network.
    # Skipped on macOS, where "no SSID" can also mean the name is merely hidden from us.
    if ssid is None and not force and sys.platform != "darwin" and cfg["network"].get("reconnect_wifi", True):
        target = load_state().get("last_campus_ssid") or (wanted[0] if wanted else None)
        if target:
            if time.time() - _last_reconnect >= RECONNECT_EVERY:
                _last_reconnect = time.time()
                network.connect_wifi(target)
                _event(None, False, "wifi", f"disconnected, asking Windows to rejoin {target}")
            return f"WiFi disconnected, rejoining {target}", False, False
    on_campus = network.ssid_matches(ssid, wanted) or (ssid is None and sys.platform == "darwin")
    if not on_campus and not force:
        return f"not on campus WiFi (SSID: {ssid or 'none'})", True, False
    if ssid and load_state().get("last_campus_ssid") != ssid:
        _save_state(last_campus_ssid=ssid)  # remembered so a dropped connection rejoins it

    online, redirect = network.check_online()
    if online and not force:
        return "online, nothing to do", True, False  # not logged: would flood the log

    user = cfg["account"]["username"]
    pw = creds.get_password(user) if user else None
    if not pw:
        _event(ssid, online, "login", "no credentials, run setup")
        _save_state(last_error="no credentials in keychain")
        return "no credentials: run `bits-autologin setup`", False, False

    t0 = time.monotonic()
    accepted, why = portal.login(cfg, user, pw, redirect)
    del pw
    now_online = False
    if accepted:
        deadline = time.time() + VERIFY_SECONDS
        while True:  # the firewall can take a few seconds to open after a login
            now_online, _ = network.check_online()
            if now_online or time.time() >= deadline:
                break
            time.sleep(0.5)
    ok = accepted and now_online
    strike = not accepted and _is_rejection(why)
    if ok:
        result = f"success in {time.monotonic() - t0:.1f}s ({why}) as {config.mask(user)}"
    elif accepted:
        result = f"portal accepted, internet not back yet; retrying ({why}) as {config.mask(user)}"
    else:
        result = f"failed ({why}) as {config.mask(user)}"
    _event(ssid, online, "login", result)
    if ok:
        _save_state(last_login=datetime.now().isoformat(timespec="seconds"), last_error=None)
        if not online and cfg["network"].get("notify", True):
            notify.send("BITS WiFi: logged back in", f"Session had expired on {ssid or 'WiFi'}. You're online again.")
    else:
        _save_state(last_error=f"{datetime.now():%Y-%m-%d %H:%M} {why}")
    return result, ok, strike


def run_forever() -> None:
    setup_logging()
    log.info("- | - | start | pid daemon started")
    strikes = 0     # portal rejections in a row (wrong password etc.)
    while True:
        cycle_start = time.time()  # interval is measured start-to-start, not after the check
        cfg = config.load()  # re-read so config edits apply without a restart
        interval = max(1, int(cfg["network"]["check_interval_seconds"]))
        try:
            msg, ok, strike = check_once(cfg)
        except Exception as e:  # never die; the scheduler would just restart us anyway
            log.exception("- | - | error | %s", type(e).__name__)
            msg, ok, strike = f"error: {type(e).__name__}", False, False
        _save_state(heartbeat=time.time(), heartbeat_msg=msg, interval=interval)  # read by `status`
        check_log.info("%s", msg)
        if ok:
            strikes = 0
        elif strike:
            strikes += 1
        # Anything that isn't a password rejection is simply retried on the next tick.
        if strikes >= MAX_FAILS:
            # Only repeated rejections pause for 10 min, so the account doesn't get locked.
            log.info("- | - | backoff | %d rejected logins, waiting %ds", strikes, BACKOFF_SECONDS)
            if cfg["network"].get("notify", True):
                notify.send("BITS WiFi: auto-login failing", f"{msg}. Retrying in 10 min; check `status`.")
            strikes = 0
            time.sleep(BACKOFF_SECONDS)
            continue
        # Sleep in short steps until the next tick; a big jump in wall time means the
        # laptop slept -> check now.
        while True:
            remaining = cycle_start + interval - time.time()
            if remaining <= 0:
                break
            before = time.time()
            time.sleep(min(1.0, remaining))
            if time.time() - before > 10:
                break
