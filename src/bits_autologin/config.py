"""Load and save config.toml from the per-user config directory (never the repo)."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

APP = "bits-autologin"

DEFAULTS: dict = {
    "network": {
        "ssids": ["BITS-STUDENT", "BITS-STAFF", "BITS-WIFI"],
        "check_interval_seconds": 2,
        "notify": True,
    },
    "portal": {
        "mode": "form",
        "login_page_url": "http://fw.bits-pilani.ac.in:1000/login?",
        "login_url": "",
        "method": "POST",
        "username_field": "username",
        "password_field": "password",
        "extra_fields": {},
        "add_timestamp_field": "",
        "success_markers": ["keepalive"],
        "failure_markers": ["Authentication failed", "Invalid"],
        "verify_tls": False,
    },
    "account": {"username": ""},
}


def config_dir() -> Path:
    override = os.environ.get("BITS_AUTOLOGIN_HOME")  # used by tests
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP


def config_path() -> Path:
    return config_dir() / "config.toml"


def log_dir() -> Path:
    if sys.platform == "darwin" and not os.environ.get("BITS_AUTOLOGIN_HOME"):
        return Path.home() / "Library" / "Logs"
    return config_dir() / "logs"


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "extra_fields":
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    p = config_path()
    if not p.exists():
        return copy.deepcopy(DEFAULTS)
    # utf-8-sig: tolerate the BOM that Notepad / PowerShell 5 add when saving
    return _merge(DEFAULTS, tomllib.loads(p.read_text(encoding="utf-8-sig")))


def _val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return json.dumps(v)  # JSON string escaping is valid TOML basic-string escaping
    if isinstance(v, list):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{json.dumps(k)} = {_val(x)}" for k, x in v.items()) + " }" if v else "{}"
    raise TypeError(f"unsupported config value: {v!r}")


def dumps(cfg: dict) -> str:
    lines = ["# bits-autologin config. The password is NOT stored here (OS keychain only).", ""]
    for section, values in cfg.items():
        lines.append(f"[{section}]")
        lines += [f"{k} = {_val(v)}" for k, v in values.items()]
        lines.append("")
    return "\n".join(lines)


def save(cfg: dict) -> Path:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dumps(cfg), encoding="utf-8")
    return p


def mask(username: str) -> str:
    """2099X9PS9999P -> 2099X9…"""
    return (username[:6] + "…") if username else "?"
