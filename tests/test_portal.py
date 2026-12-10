import copy
import os
import tempfile
import unittest
from unittest import mock

import requests

from bits_autologin import config, daemon, portal

REDIRECT = '<html><body><script language="JavaScript">window.location="https://fw.example:1000/fgtauth?abc123";</script></body></html>'
FORM = """<html><head><title>Firewall Authentication</title></head><body>
<form action="/" method="post">
<input type="hidden" name="4Tredir" value="http://fw.example:1000/login?">
<input type="hidden" name="magic" value="abc123">
<input type="hidden" name="" value="">
<input name="username" id="ft_un" type="text">
<input name="password" id="ft_pd" type="password">
</form></body></html>"""
OK = '<html><script>window.location="https://fw.example:1000/keepalive?xyz";</script></html>'
BAD = "<html><body>Firewall authentication failed. Authentication failed, please try again.</body></html>"


def resp(text, url="https://fw.example:1000/fgtauth?abc123"):
    return mock.Mock(text=text, url=url, status_code=200)


def cfg(**portal_over):
    c = copy.deepcopy(config.DEFAULTS)
    c["portal"]["login_page_url"] = "http://fw.example:1000/login?"
    c["portal"].update(portal_over)
    return c


class TestForm(unittest.TestCase):
    def setUp(self):  # exercise the pure-requests path; curl is tested separately
        p = mock.patch.object(portal, "CURL", None)
        p.start()
        self.addCleanup(p.stop)

    def test_curl_keeps_password_off_argv(self):
        out = mock.Mock(returncode=0, stdout="<html>keepalive</html>" + portal._MARK + "https://fw/keepalive?1")
        with mock.patch.object(portal, "CURL", "curl"), mock.patch("subprocess.run", return_value=out) as run:
            r = portal._curl("POST", "https://fw/", False, {"username": "u", "password": "s3cret"})
        self.assertNotIn("s3cret", " ".join(run.call_args.args[0]))
        self.assertIn("s3cret", run.call_args.kwargs["input"])
        self.assertEqual((r.text, r.url), ("<html>keepalive</html>", "https://fw/keepalive?1"))

    def test_parse(self):
        f = portal.parse_login_form(FORM, "password")
        self.assertEqual(f["hidden"], {"4Tredir": "http://fw.example:1000/login?", "magic": "abc123"})
        self.assertEqual(f["action"], "/")
        self.assertIsNone(portal.parse_login_form("<form><input name=q></form>", "password"))

    def _run(self, final):
        calls = []

        def fake(self_, method, url, **kw):
            calls.append((method, url, kw.get("data")))
            if url.endswith("/login?"):
                return resp(REDIRECT, url)
            if "fgtauth" in url:
                return resp(FORM, url)
            return resp(final, url)

        with mock.patch.object(requests.Session, "request", fake):
            result = portal.login(cfg(), "2099X9PS9999P", "s3cret")
        return result, calls

    def test_fortigate_success(self):
        (ok, why), calls = self._run(OK)
        self.assertTrue(ok, why)
        method, url, data = calls[-1]
        self.assertEqual((method, url), ("POST", "https://fw.example:1000/"))
        self.assertEqual(data["magic"], "abc123")
        self.assertEqual(data["username"], "2099X9PS9999P")
        self.assertEqual(data["password"], "s3cret")

    def test_fortigate_failure(self):
        (ok, why), _ = self._run(BAD)
        self.assertFalse(ok)
        self.assertIn("Authentication failed", why)

    def test_unreachable(self):
        with mock.patch.object(requests.Session, "request", side_effect=requests.ConnectionError), \
             mock.patch("socket.gethostbyname", side_effect=OSError):
            ok, why = portal.login(cfg(), "u", "p")
        self.assertFalse(ok)
        self.assertIn("unreachable", why)

    def test_same_portal(self):
        with mock.patch("socket.gethostbyname", return_value="172.24.3.254"):
            self.assertTrue(portal.same_portal("https://fw.example:8090/fgtauth?1", "http://fw.example:1000/login?"))
            self.assertTrue(portal.same_portal("https://172.24.3.254:1000/fgtauth?1", "http://fw.example:1000/login?"))
            self.assertFalse(portal.same_portal("https://evil.example/fgtauth?1", "http://fw.example:1000/login?"))

    def test_uses_captive_redirect_first(self):
        seen = []

        def fake(self_, method, url, **kw):
            seen.append(url)
            if "fgtauth" in url and method == "GET":
                return resp(FORM, url)
            return resp(OK, url)

        with mock.patch.object(requests.Session, "request", fake):
            ok, _ = portal.login(cfg(), "u", "p", redirect="https://fw.example:8090/fgtauth?zz")
        self.assertTrue(ok)
        self.assertEqual(seen[0], "https://fw.example:8090/fgtauth?zz")  # skipped the /login? hop

    def test_ignores_foreign_redirect(self):
        seen = []

        def fake(self_, method, url, **kw):
            seen.append(url)
            if url.endswith("/login?"):
                return resp(REDIRECT, url)
            if "fgtauth" in url:
                return resp(FORM, url)
            return resp(OK, url)

        with mock.patch.object(requests.Session, "request", fake), \
             mock.patch("socket.gethostbyname", return_value="10.9.9.9"):
            ok, _ = portal.login(cfg(), "u", "p", redirect="https://evil.example/fgtauth?zz")
        self.assertTrue(ok)
        self.assertFalse(any("evil" in u for u in seen))  # credentials never go to the rogue host

    def test_ip_fallback(self):
        with mock.patch("socket.gethostbyname", return_value="10.0.0.1"):
            self.assertEqual(portal._ip_fallback("https://fw.example:1000/x?y"), "https://10.0.0.1:1000/x?y")
        self.assertIsNone(portal._ip_fallback("https://10.0.0.1:1000/"))

    def test_static_post(self):
        c = cfg(mode="post", login_url="https://p:8090/login.xml", extra_fields={"mode": "191"},
                add_timestamp_field="a", success_markers=["You are signed in"])
        with mock.patch.object(requests.Session, "request",
                               return_value=resp("<message>You are signed in as x</message>")) as m:
            ok, _ = portal.login(c, "u", "p")
        self.assertTrue(ok)
        data = m.call_args.kwargs["data"]
        self.assertEqual(data["mode"], "191")
        self.assertIn("a", data)


class TestDaemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"BITS_AUTOLOGIN_HOME": self.tmp.name})
        self.env.start()
        n = mock.patch("bits_autologin.notify.send")
        self.notify = n.start()
        self.addCleanup(n.stop)

    def tearDown(self):
        for lg in (daemon.log, daemon.check_log):
            for h in list(lg.handlers):
                h.close()
                lg.removeHandler(h)
        self.env.stop()
        self.tmp.cleanup()

    def _check(self, ssid="BITS-STUDENT", online_seq=(False, True), login=(True, "ok"), pw="x"):
        c = cfg()
        c["account"]["username"] = "2099X9PS9999P"
        seq = iter([(o, None) for o in online_seq])
        with mock.patch("bits_autologin.network.current_ssid", return_value=ssid), \
             mock.patch("bits_autologin.network.check_online", side_effect=lambda: next(seq, (online_seq[-1], None))), \
             mock.patch("bits_autologin.creds.get_password", return_value=pw), \
             mock.patch("bits_autologin.portal.login", return_value=login) as lg, \
             mock.patch("time.sleep"), \
             mock.patch("time.time", side_effect=__import__("itertools").count(0, 1)):
            msg, ok, self.strike = daemon.check_once(c)
        return msg, ok, lg

    def test_wifi_off_rejoins_campus_network(self):
        daemon._last_reconnect = 0.0
        c = cfg()
        with mock.patch("sys.platform", "win32"), \
             mock.patch("bits_autologin.network.current_ssid", return_value=None), \
             mock.patch("bits_autologin.network.connect_wifi") as cw, \
             mock.patch("bits_autologin.portal.login") as lg:
            msg, ok, strike = daemon.check_once(c)
        cw.assert_called_once_with(c["network"]["ssids"][0])
        lg.assert_not_called()  # portal login happens on the next tick, once WiFi is back
        self.assertFalse(ok)
        self.assertFalse(strike)
        self.assertIn("rejoining", msg)

    def test_rejoins_last_campus_ssid(self):
        daemon._last_reconnect = 0.0
        daemon._save_state(last_campus_ssid="BITS-STAFF")
        with mock.patch("sys.platform", "win32"), \
             mock.patch("bits_autologin.network.current_ssid", return_value=None), \
             mock.patch("bits_autologin.network.connect_wifi") as cw:
            daemon.check_once(cfg())
        cw.assert_called_once_with("BITS-STAFF")

    def test_off_campus(self):
        msg, ok, lg = self._check(ssid="Home")
        self.assertTrue(ok)
        lg.assert_not_called()

    def test_online_noop(self):
        _, ok, lg = self._check(online_seq=(True,))
        self.assertTrue(ok)
        lg.assert_not_called()

    def test_relogin(self):
        msg, ok, lg = self._check()
        self.assertTrue(ok)
        lg.assert_called_once()
        self.assertNotIn("2099X9PS9999P", msg)  # username masked
        self.assertIsNotNone(daemon.load_state()["last_login"])
        self.notify.assert_called_once()

    def test_wrong_password_is_a_strike(self):
        _, ok, _ = self._check(online_seq=(False, False), login=(False, "portal said: Authentication failed"))
        self.assertFalse(ok)
        self.assertTrue(self.strike)

    def test_accepted_but_firewall_slow_is_not_a_strike(self):
        # Yesterday's bug: the portal said yes but the internet took a few seconds to
        # come back; that must never count toward the 10-minute lockout pause.
        msg, ok, _ = self._check(online_seq=(False, False), login=(True, "matched 'keepalive'"))
        self.assertFalse(ok)
        self.assertFalse(self.strike)
        self.assertIn("portal accepted", msg)

    def test_waits_for_firewall_to_open(self):
        # Offline before, still offline on the first few checks, then online: success.
        _, ok, _ = self._check(online_seq=(False, False, False, False, True), login=(True, "matched 'keepalive'"))
        self.assertTrue(ok)

    def test_unreachable_portal_is_not_a_strike(self):
        _, ok, _ = self._check(online_seq=(False, False), login=(False, "portal unreachable (ConnectionError)"))
        self.assertFalse(ok)
        self.assertFalse(self.strike)

    def test_no_creds(self):
        _, ok, lg = self._check(pw=None)
        self.assertFalse(ok)
        lg.assert_not_called()

    def test_backoff(self):
        class Stop(Exception):
            pass

        def fake_sleep(s):
            if s == daemon.BACKOFF_SECONDS:
                raise Stop

        with mock.patch("bits_autologin.daemon.check_once", return_value=("fail", False, True)) as co, \
             mock.patch("time.sleep", side_effect=fake_sleep), \
             mock.patch("time.time", side_effect=__import__("itertools").count(0, 100)):
            with self.assertRaises(Stop):
                daemon.run_forever()
        self.assertEqual(co.call_count, daemon.MAX_FAILS)

    def test_transient_failures_never_pause_10_min(self):
        calls = []

        class Stop(BaseException):  # BaseException: the daemon's `except Exception` must not swallow it
            pass

        def fake_sleep(s):
            if s == daemon.BACKOFF_SECONDS:
                raise AssertionError("10-minute pause triggered by non-rejection failures")

        def fake_check(cfg):
            calls.append(1)
            if len(calls) > 8:
                raise Stop
            return "portal accepted, internet not back yet", False, False

        with mock.patch("bits_autologin.daemon.check_once", side_effect=fake_check), \
             mock.patch("time.sleep", side_effect=fake_sleep), \
             mock.patch("time.time", side_effect=__import__("itertools").count(0, 100)):
            with self.assertRaises(Stop):
                daemon.run_forever()

    def test_log_has_no_password(self):
        daemon.setup_logging()
        self._check()
        for h in daemon.log.handlers:
            h.flush()
        text = daemon.log_file().read_text(encoding="utf-8")
        self.assertIn("2099X9…", text)
        self.assertNotIn("2099X9PS9999P", text)


if __name__ == "__main__":
    unittest.main()
