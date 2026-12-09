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


def log_file():
    return config.log_dir() / "bits-autologin.log"


def setup_logging() -> None:
    if log.handlers:
        return
    path = log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s | %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(h)
    log.setLevel(logging.INFO)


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


def check_once(cfg: dict, force: bool = False) -> tuple[str, bool]:
    """One cycle. Returns (message, ok). `force` logs in even if online (installer test)."""
    ssid = network.current_ssid()
    wanted = cfg["network"]["ssids"]
    on_campus = network.ssid_matches(ssid, wanted) or (ssid is None and sys.platform == "darwin")
    if not on_campus and not force:
        return f"not on campus WiFi (SSID: {ssid or 'none'})", True

    online, redirect = network.check_online()
    if online and not force:
        return "online, nothing to do", True  # not logged: every 5 s would flood the log

    user = cfg["account"]["username"]
    pw = creds.get_password(user) if user else None
    if not pw:
        _event(ssid, online, "login", "no credentials, run setup")
        _save_state(last_error="no credentials in keychain")
        return "no credentials: run `bits-autologin setup`", False

    ok, why = portal.login(cfg, user, pw, redirect)
    del pw
    for _ in range(6):  # the firewall can take a moment to open up
        now_online, _ = network.check_online()
        if now_online:
            break
        time.sleep(0.5)
    # Was offline: the real test is whether we're online now. Was already online (forced
    # test): connectivity proves nothing, so trust the portal's response markers.
    ok = ok and now_online if online else now_online
    result = f"{'success' if ok else 'failed'} ({why}) as {config.mask(user)}"
    _event(ssid, online, "login", result)
    if ok:
        _save_state(last_login=datetime.now().isoformat(timespec="seconds"), last_error=None)
        if not online and cfg["network"].get("notify", True):
            notify.send("BITS WiFi: logged back in", f"Session had expired on {ssid or 'WiFi'}. You're online again.")
    else:
        _save_state(last_error=f"{datetime.now():%Y-%m-%d %H:%M} {why}")
    return result, ok


def run_forever() -> None:
    setup_logging()
    log.info("- | - | start | pid daemon started")
    fails = 0
    while True:
        cfg = config.load()  # re-read so config edits apply without a restart
        interval = max(2, int(cfg["network"]["check_interval_seconds"]))
        try:
            msg, ok = check_once(cfg)
        except Exception as e:  # never die; the scheduler would just restart us anyway
            log.exception("- | - | error | %s", type(e).__name__)
            msg, ok = f"error: {type(e).__name__}", False
        _save_state(heartbeat=time.time(), heartbeat_msg=msg, interval=interval)  # read by `status`
        fails = 0 if ok else fails + 1
        if fails >= MAX_FAILS:
            log.info("- | - | backoff | %d failures, waiting %ds", fails, BACKOFF_SECONDS)
            if cfg["network"].get("notify", True):
                notify.send("BITS WiFi: auto-login failing", f"{msg}. Retrying in 10 min; check `status`.")
            fails = 0
            time.sleep(BACKOFF_SECONDS)
            continue
        # Sleep in short steps; a big jump in wall time means the laptop slept -> check now.
        start = time.time()
        while time.time() - start < interval:
            before = time.time()
            time.sleep(1)
            if time.time() - before > 10:
                break
