import os
import tempfile
import unittest
from unittest import mock

from bits_autologin import config, network

NETSH = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    State                  : connected
    SSID                   : BITS-STUDENT
    AP BSSID               : 00:11:22:33:44:55
"""


class TestSSID(unittest.TestCase):
    def test_netsh(self):
        self.assertEqual(network.parse_netsh(NETSH), "BITS-STUDENT")
        self.assertIsNone(network.parse_netsh("    State : disconnected\n    AP BSSID : x"))

    def test_mac(self):
        self.assertEqual(network.parse_networksetup("Current Wi-Fi Network: BITS-WIFI\n"), "BITS-WIFI")
        self.assertIsNone(network.parse_networksetup("You are not associated with an AirPort network.\n"))
        self.assertEqual(network.parse_ipconfig_summary("  BSSID : aa\n  SSID : BITS-WIFI\n"), "BITS-WIFI")
        self.assertIsNone(network.parse_ipconfig_summary("  SSID : <redacted>\n"))

    def test_nmcli(self):
        self.assertEqual(network.parse_nmcli("no:Other\nyes:BITS-STUDENT\n"), "BITS-STUDENT")
        self.assertIsNone(network.parse_nmcli("no:Other\n"))

    def test_match(self):
        self.assertTrue(network.ssid_matches("bits-student", ["BITS-STUDENT"]))
        self.assertFalse(network.ssid_matches("Home", ["BITS-STUDENT"]))
        self.assertFalse(network.ssid_matches(None, ["BITS-STUDENT"]))
        self.assertTrue(network.ssid_matches(None, []))


class TestOnline(unittest.TestCase):
    def _resp(self, code, loc=None):
        r = mock.Mock(status_code=code, headers={"Location": loc} if loc else {})
        return r

    def test_204(self):
        with mock.patch("requests.get", return_value=self._resp(204)):
            self.assertEqual(network.check_online(), (True, None))

    def test_redirect(self):
        with mock.patch("requests.get", return_value=self._resp(302, "https://portal/login")):
            self.assertEqual(network.check_online(), (False, "https://portal/login"))

    def test_error(self):
        import requests
        with mock.patch("requests.get", side_effect=requests.ConnectionError):
            self.assertEqual(network.check_online(), (False, None))


class TestConfig(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"BITS_AUTOLOGIN_HOME": d}):
            cfg = config.load()
            cfg["account"]["username"] = 'x"y'
            cfg["portal"]["extra_fields"] = {"mode": "191"}
            config.save(cfg)
            self.assertEqual(config.load(), cfg)
            self.assertNotIn("password =", config.config_path().read_text().replace("password_field", ""))

    def test_mask(self):
        self.assertEqual(config.mask("2099X9PS9999P"), "2099X9…")


if __name__ == "__main__":
    unittest.main()
