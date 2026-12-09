"""Native desktop notifications with no extra dependencies. Best effort: never raises."""
from __future__ import annotations

import base64
import subprocess
import sys
from xml.sax.saxutils import escape

# Windows only shows toasts for a registered app id; PowerShell's is always present.
_PS_APPID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def _windows(title: str, body: str) -> None:
    xml = (f"<toast><visual><binding template='ToastGeneric'><text>{escape(title)}</text>"
           f"<text>{escape(body)}</text></binding></visual></toast>").replace("'", "''")
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null;"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml('{xml}');"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_PS_APPID}')"
        ".Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                      "-EncodedCommand", enc], creationflags=0x08000000,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _mac(title: str, body: str) -> None:
    q = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.Popen(["osascript", "-e", f'display notification "{q(body)}" with title "{q(title)}"'],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def send(title: str, body: str) -> None:
    try:
        if sys.platform == "win32":
            _windows(title, body)
        elif sys.platform == "darwin":
            _mac(title, body)
        else:
            subprocess.Popen(["notify-send", title, body], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
