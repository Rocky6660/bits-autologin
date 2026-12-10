"""Build and send the portal login request, and decide whether it worked.

Two modes:
- "form" (default, used by the BITS FortiGate portal): GET `login_page_url`, follow the
  JS redirect to the login page, scrape the form's hidden fields (e.g. FortiGate's
  per-session `magic`), add username/password and submit to the form's action.
- "post": a static POST/GET to `login_url` with `extra_fields` (e.g. Sophos login.xml).

Nothing here ever logs the password or the request body.
"""
from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import subprocess
import sys
import time
from html.parser import HTMLParser
from types import SimpleNamespace
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

TIMEOUT = 10
JS_REDIRECT = re.compile(r"""(?:window\.)?location(?:\.href)?\s*=\s*["']([^"']+)["']""")


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms: list[dict] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.forms.append({"action": a.get("action") or "", "method": (a.get("method") or "post").upper(),
                               "inputs": []})
        elif tag == "input" and self.forms:
            self.forms[-1]["inputs"].append(a)


def parse_login_form(html: str, password_field: str) -> dict | None:
    p = _FormParser()
    p.feed(html)
    for f in p.forms:
        if any(i.get("name") == password_field or (i.get("type") or "").lower() == "password" for i in f["inputs"]):
            f["hidden"] = {i["name"]: i.get("value") or "" for i in f["inputs"]
                           if (i.get("type") or "").lower() == "hidden" and i.get("name")}
            return f
    return None


def _ip_fallback(url: str) -> str | None:
    parts = urlsplit(url)
    host = parts.hostname
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
        return None  # already an IP
    except ValueError:
        pass
    try:
        ip = socket.gethostbyname(host)
    except OSError:
        return None
    netloc = ip + (f":{parts.port}" if parts.port else "")
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


# The BITS FortiGate silently drops HTTPS requests from Python's OpenSSL but answers the
# OS TLS stack (Schannel on Windows, Apple's on macOS). The system `curl` uses that stack,
# so prefer it. The form body (incl. password) goes via stdin, never argv.
CURL = shutil.which("curl")
UA = "Mozilla/5.0 (bits-autologin)"
_MARK = "\n@@bits-autologin-url@@"


def _curl(method: str, url: str, verify: bool, data: dict | None = None) -> SimpleNamespace:
    cmd = [CURL, "-sS", "-L", "--max-time", str(TIMEOUT), "-A", UA, "-w", _MARK + "%{url_effective}"]
    if not verify:
        cmd.append("-k")
    body = None
    if data is not None:
        body = urlencode(data)
        cmd += ["--data-binary", "@-", "-H", "Content-Type: application/x-www-form-urlencoded"]
        if method == "GET":
            cmd.append("-G")
    cmd.append(url)
    kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
    r = subprocess.run(cmd, input=body or "", capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=TIMEOUT + 5, **kw)
    if r.returncode != 0:
        raise requests.ConnectionError(f"curl exit {r.returncode}")
    text, _, eff = r.stdout.rpartition(_MARK)
    return SimpleNamespace(text=text, url=eff or url)


def _send(s, method, url, verify, data=None):
    if CURL:
        return _curl(method, url, verify, data)
    if data is None:
        return s.request(method, url, timeout=TIMEOUT, verify=verify)
    key = "params" if method == "GET" else "data"
    return s.request(method, url, timeout=TIMEOUT, verify=verify, **{key: data})


def _request(s: requests.Session, method: str, url: str, verify: bool, data: dict | None = None):
    """Some portals drop HTTPS-by-hostname; retry once against the resolved IP."""
    try:
        return _send(s, method, url, verify, data)
    except (requests.ConnectionError, subprocess.TimeoutExpired):
        alt = _ip_fallback(url)
        if not alt:
            raise requests.ConnectionError("portal unreachable")
        return _send(s, method, alt, False, data)


def _judge(text: str, success: list[str], failure: list[str]) -> tuple[bool, str]:
    low = text.lower()
    for m in failure:
        if m.lower() in low:
            return False, f"portal said: {m}"
    if success:
        for m in success:
            if m.lower() in low:
                return True, f"matched '{m}'"
        return False, "no success marker in response"
    return True, "submitted"


def _login_form(s, p, username, password, start_url) -> tuple[bool, str]:
    verify = p["verify_tls"]
    r = _request(s, "GET", start_url, verify)
    for _ in range(3):  # follow <script>window.location="..."</script> hops
        form = parse_login_form(r.text, p["password_field"])
        if form:
            break
        m = JS_REDIRECT.search(r.text)
        if not m:
            return False, f"no login form found at {urlsplit(r.url).netloc}"
        r = _request(s, "GET", urljoin(r.url, m.group(1)), verify)
    else:
        return False, "too many redirects before login form"
    data = dict(form["hidden"])
    data.update(p["extra_fields"])
    data[p["username_field"]] = username
    data[p["password_field"]] = password
    action = urljoin(r.url, form["action"])
    if form["method"] == "GET":
        resp = _request(s, "GET", action, verify, data)
    else:
        resp = _request(s, "POST", action, verify, data)
    return _judge(resp.text + " " + resp.url, p["success_markers"], p["failure_markers"])


def _login_post(s, p, username, password) -> tuple[bool, str]:
    data = dict(p["extra_fields"])
    data[p["username_field"]] = username
    data[p["password_field"]] = password
    if p.get("add_timestamp_field"):
        data[p["add_timestamp_field"]] = str(int(time.time() * 1000))
    if p["method"].upper() == "GET":
        resp = _request(s, "GET", p["login_url"], p["verify_tls"], data)
    else:
        resp = _request(s, "POST", p["login_url"], p["verify_tls"], data)
    return _judge(resp.text, p["success_markers"], p["failure_markers"])


def same_portal(redirect: str, configured: str) -> bool:
    """True if the captive redirect points at the configured portal host (by name or its IP).

    Guards against a rogue hotspot redirecting us to some other server: credentials are
    only ever sent to the portal host from the config.
    """
    rh, ch = urlsplit(redirect).hostname, urlsplit(configured).hostname
    if not rh or not ch:
        return False
    if rh.lower() == ch.lower():
        return True
    try:
        return rh == socket.gethostbyname(ch)
    except OSError:
        return False


# Failures where nothing was submitted yet, so trying the other entry URL is safe.
_RETRYABLE = ("no login form", "too many redirects", "portal unreachable")


def _form_attempt(s, p, username, password, start) -> tuple[bool, str]:
    try:
        return _login_form(s, p, username, password, start)
    except requests.RequestException as e:
        return False, f"portal unreachable ({type(e).__name__})"


def login(cfg: dict, username: str, password: str, redirect: str | None = None) -> tuple[bool, str]:
    """Return (ok, short_reason). `redirect` is the captive-portal URL seen by the connectivity check."""
    p = cfg["portal"]
    s = requests.Session()
    s.headers["User-Agent"] = UA
    if p.get("mode", "form") == "form":
        configured = p.get("login_page_url") or ""
        # Fast path: the firewall's own redirect usually lands straight on the login form
        # (the fgtauth page you see in the browser), saving a hop.
        if redirect and configured and same_portal(redirect, configured):
            ok, why = _form_attempt(s, p, username, password, redirect)
            if ok or not why.startswith(_RETRYABLE):
                return ok, why
        if not configured:
            return False, "portal.login_page_url not set"
        return _form_attempt(s, p, username, password, configured)
    if not p.get("login_url"):
        return False, "portal.login_url not set"
    try:
        return _login_post(s, p, username, password)
    except requests.RequestException as e:
        return False, f"portal unreachable ({type(e).__name__})"
