"""Register / remove the background task (Windows Task Scheduler, macOS launchd)."""
from __future__ import annotations

import getpass
import os
import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path

from . import config

TASK_NAME = "bits-autologin"
LABEL = "com.bits.autologin"


def _template(name: str) -> str:
    return resources.files("bits_autologin").joinpath("templates", name).read_text(encoding="utf-8")


def _plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def install() -> tuple[bool, str]:
    if sys.platform == "win32":
        pyw = Path(sys.executable).with_name("pythonw.exe")
        user = f"{os.environ.get('USERDOMAIN', '')}\\{getpass.getuser()}".lstrip("\\")
        xml = _template("windows_task.xml").replace("{PYTHONW}", str(pyw)).replace("{USERID}", user)
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-16") as f:
            f.write(xml)
        try:
            r = subprocess.run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", f.name, "/F"],
                               capture_output=True, text=True)
            if r.returncode != 0:
                return False, (r.stderr or r.stdout).strip()
            subprocess.run(["schtasks", "/Run", "/TN", TASK_NAME], capture_output=True)
            return True, f"Task Scheduler task '{TASK_NAME}' registered and started"
        finally:
            os.unlink(f.name)
    if sys.platform == "darwin":
        p = _plist_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        logdir = Path.home() / "Library" / "Logs"
        p.write_text(_template(f"{LABEL}.plist").replace("{PYTHON}", sys.executable)
                     .replace("{LOGDIR}", str(logdir)), encoding="utf-8")
        dom = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", dom, str(p)], capture_output=True)
        r = subprocess.run(["launchctl", "bootstrap", dom, str(p)], capture_output=True, text=True)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout).strip()
        return True, f"launchd agent {LABEL} loaded"
    return False, "no installer for this OS yet; run `bits-autologin run` from your own autostart"


def uninstall() -> tuple[bool, str]:
    if sys.platform == "win32":
        subprocess.run(["schtasks", "/End", "/TN", TASK_NAME], capture_output=True)
        r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], capture_output=True, text=True)
        return r.returncode == 0, "task removed" if r.returncode == 0 else (r.stderr or r.stdout).strip()
    if sys.platform == "darwin":
        p = _plist_path()
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(p)], capture_output=True)
        p.unlink(missing_ok=True)
        return True, "launchd agent removed"
    return True, "nothing to remove on this OS"
