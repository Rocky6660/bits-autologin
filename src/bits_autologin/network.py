"""Current WiFi SSID (per OS) and internet connectivity check."""
from __future__ import annotations

import re
import subprocess
import sys

import requests

CHECK_URL = "http://connectivitycheck.gstatic.com/generate_204"


def _run(cmd: list[str]) -> str:
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: no console flash under pythonw
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10,
                           encoding="utf-8", errors="replace", **kw)
        return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_netsh(out: str) -> str | None:
    # "    SSID                   : BITS-STUDENT"  (must not match "BSSID")
    m = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", out, re.M)
    return m.group(1) if m else None


def parse_networksetup(out: str) -> str | None:
    m = re.search(r"Current Wi-Fi Network:\s*(.+?)\s*$", out, re.M)
    return m.group(1) if m else None


def parse_ipconfig_summary(out: str) -> str | None:
    m = re.search(r"^\s*SSID\s*:\s*(.+?)\s*$", out, re.M)
    if not m or m.group(1) == "<redacted>":
        return None
    return m.group(1)


def parse_nmcli(out: str) -> str | None:
    for line in out.splitlines():
        if line.startswith("yes:"):
            return line[4:].replace("\\:", ":") or None
    return None


def current_ssid() -> str | None:
    if sys.platform == "win32":
        return parse_netsh(_run(["netsh", "wlan", "show", "interfaces"]))
    if sys.platform == "darwin":
        return (parse_networksetup(_run(["networksetup", "-getairportnetwork", "en0"]))
                or parse_ipconfig_summary(_run(["ipconfig", "getsummary", "en0"])))
    return parse_nmcli(_run(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"]))


def connect_wifi(ssid: str) -> None:
    """Ask the OS to join a saved WiFi network. Windows and Linux only; best effort."""
    if sys.platform == "win32":
        _run(["netsh", "wlan", "connect", f"name={ssid}"])
    elif sys.platform.startswith("linux"):
        _run(["nmcli", "connection", "up", "id", ssid])


def ssid_matches(ssid: str | None, wanted: list[str]) -> bool:
    if not wanted:  # empty list = don't filter on SSID
        return True
    return ssid is not None and ssid.casefold() in {w.casefold() for w in wanted}


def check_online(timeout: float = 3.0) -> tuple[bool, str | None]:
    """Return (online, portal_redirect_url_or_None)."""
    try:
        r = requests.get(CHECK_URL, timeout=timeout, allow_redirects=False)
    except requests.RequestException:
        return False, None
    if r.status_code == 204:
        return True, None
    return False, r.headers.get("Location")
