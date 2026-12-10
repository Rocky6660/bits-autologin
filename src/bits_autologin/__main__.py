"""CLI entry: setup | once | run | status | install | uninstall"""
from __future__ import annotations

import argparse
import getpass
import sys
import time

from . import config, creds, daemon, network, scheduler


def _out(s: str) -> None:
    try:
        print(s)
    except UnicodeEncodeError:  # old consoles without UTF-8
        print(s.encode("ascii", "replace").decode())


def cmd_setup(args) -> int:
    cfg = config.load()
    username = (args.username or input(f"BITS ID [{cfg['account']['username'] or 'e.g. 2099X9PS9999P'}]: ").strip()
                or cfg["account"]["username"])
    if not username:
        print("No BITS ID given.", file=sys.stderr)
        return 1
    while True:
        pw = getpass.getpass("WiFi portal password (hidden): ")
        if pw and pw == getpass.getpass("Confirm password: "):
            break
        print("Empty or not matching, try again.")
    creds.set_password(username, pw)
    del pw
    old = cfg["account"]["username"]
    if old and old != username:
        creds.delete_password(old)  # don't leave the old ID's password in the keychain
    cfg["account"]["username"] = username
    path = config.save(cfg)
    print(f"Password saved to the OS keychain for {config.mask(username)}.")
    print(f"Config written to {path}")
    return 0


def cmd_once(args) -> int:
    daemon.setup_logging()
    msg, ok, _ = daemon.check_once(config.load(), force=args.test)
    _out(("✅ " if ok else "❌ ") + msg)
    return 0 if ok else 1


def cmd_run(args) -> int:
    daemon.run_forever()
    return 0


def cmd_status(args) -> int:
    cfg = config.load()
    ssid = network.current_ssid()
    online, redirect = network.check_online()
    user = cfg["account"]["username"]
    st = daemon.load_state()
    print(f"Config:     {config.config_path()} ({'exists' if config.config_path().exists() else 'missing'})")
    print(f"Account:    {config.mask(user)} (password in keychain: {'yes' if user and creds.get_password(user) else 'no'})")
    print(f"SSID:       {ssid or '(none)'} ({'campus' if network.ssid_matches(ssid, cfg['network']['ssids']) else 'not campus'})")
    print(f"Online:     {'yes' if online else 'no'}" + (f" (redirected to {redirect})" if redirect else ""))
    hb = st.get("heartbeat")
    if hb:
        age = int(time.time() - hb)
        alive = age <= 3 * st.get("interval", 5) + 10
        print(f"Background: {'RUNNING' if alive else 'NOT RUNNING?'} (last check {age}s ago: {st.get('heartbeat_msg')})")
    else:
        print("Background: never ran (run `install`)")
    print(f"Last login: {st.get('last_login') or '-'}")
    print(f"Last error: {st.get('last_error') or '-'}")
    lf = daemon.log_file()
    if lf.exists():
        print(f"\nLast log lines ({lf}):")
        for line in lf.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]:
            print("  " + line)
    return 0


def cmd_install(args) -> int:
    ok, msg = scheduler.install()
    _out(("✅ " if ok else "❌ ") + msg)
    return 0 if ok else 1


def cmd_uninstall(args) -> int:
    ok, msg = scheduler.uninstall()
    _out(("✅ " if ok else "❌ ") + msg)
    user = config.load()["account"]["username"]
    if user and creds.delete_password(user):
        print("Password removed from the keychain.")
    print(f"Config left at {config.config_dir()} (delete it yourself if you want).")
    return 0 if ok else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="bits-autologin")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="store BITS ID + password (keychain) and write config")
    s.add_argument("--username", help="BITS ID (the password is always prompted, never an argument)")
    o = sub.add_parser("once", help="one check, log in if needed, print result")
    o.add_argument("--test", action="store_true", help="log in even if already online (installer test)")
    sub.add_parser("run", help="loop forever (what the background task runs)")
    sub.add_parser("status", help="show SSID, online state, last login, last error")
    sub.add_parser("install", help="register the background task for this OS")
    sub.add_parser("uninstall", help="remove the background task and the keychain entry")
    args = p.parse_args(argv)
    handlers = {"setup": cmd_setup, "once": cmd_once, "run": cmd_run, "status": cmd_status,
                "install": cmd_install, "uninstall": cmd_uninstall}
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
