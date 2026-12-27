import json
import logging
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import drcom_autologin as app  # noqa: E402


class ConfigTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tmp = Path(self.temp.name)
        self._old_password_env = os.environ.pop("DRCOM_PASSWORD", None)
        self.addCleanup(self._restore_password_env)

    def _restore_password_env(self):
        if self._old_password_env is not None:
            os.environ["DRCOM_PASSWORD"] = self._old_password_env

    def write_config(self, **overrides):
        raw = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        raw.update({
            "portal_address": "http://192.0.2.10",
            "account": "20260001",
            "password": "ExamplePassword?",
            "account_suffix": "@operator",
            "wlan_user_mac": "AA-BB-CC-DD-EE-FF",
            "wlan_ac_ip": "192.0.2.10",
            "wlan_ac_name": "ME60-TEST",
            "max_login_attempts": 2,
            "attempt_delay_seconds": 0,
            "post_login_poll_attempts": 1,
            "post_login_poll_interval_seconds": 0,
            "reachability_attempts": 1,
            "reachability_delay_seconds": 0,
            "request_timeout_seconds": 1,
        })
        raw.update(overrides)
        path = self.tmp / "config.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        return app.load_config(path)

    def test_endpoint_defaults_and_explicit_overrides(self):
        cfg = self.write_config()
        self.assertEqual(cfg.login_url, "http://192.0.2.10:801/eportal/portal/login")
        self.assertEqual(cfg.logout_url, "http://192.0.2.10:801/eportal/portal/logout")
        self.assertEqual(cfg.status_url, "http://192.0.2.10:80/drcom/chkstatus")
        self.assertEqual(cfg.wlan_user_mac, "AABBCCDDEEFF")
        self.assertEqual(cfg.login_account, "20260001@operator")

        custom = self.write_config(
            portal_address="https://campus.example.edu:8443",
            login_port=1801,
            login_path="/custom/login",
            logout_url="https://campus.example.edu:1801/custom/logout",
            status_port=8443,
            status_path="/custom/status",
            login_url="http://192.0.2.50:801/custom/login",
        )
        self.assertEqual(custom.login_url, "http://192.0.2.50:801/custom/login")
        self.assertEqual(custom.logout_url, "https://campus.example.edu:1801/custom/logout")
        self.assertEqual(custom.status_url, "https://campus.example.edu:8443/custom/status")

    def test_password_env_overrides_local_config(self):
        with mock.patch.dict(os.environ, {"DRCOM_PASSWORD": "FromEnvironment"}):
            cfg = self.write_config()
            self.assertEqual(cfg.password, "FromEnvironment")

    def test_placeholder_or_missing_password_is_rejected(self):
        with self.assertRaises(app.ConfigError):
            self.write_config(password="YOUR_PASSWORD")
        with self.assertRaises(app.ConfigError):
            self.write_config(password="")
        with self.assertRaises(app.ConfigError):
            self.write_config(portal_address="")
        with self.assertRaises(app.ConfigError):
            self.write_config(account="YOUR_STUDENT_ID")

    def test_jsonp_and_redaction(self):
        self.assertEqual(app.parse_jsonp('cb({"result":1,"msg":"ok"});'), {"result": 1, "msg": "ok"})
        self.assertEqual(app.parse_jsonp('  plain = {"result":0} '), {"result": 0})
        self.assertIsNone(app.parse_jsonp("<html>not json</html>"))
        self.assertEqual(app.redact("raw secret? encoded secret%3F", "secret?"),
                         "raw [REDACTED] encoded [REDACTED]")


class PortalProtocolTests(unittest.TestCase):
    def make_config(self):
        return app.Config(
            portal_address="http://192.0.2.10",
            login_url="http://192.0.2.10:801/eportal/portal/login",
            logout_url="http://192.0.2.10:801/eportal/portal/logout",
            status_url="http://192.0.2.10/drcom/chkstatus",
            account="20260001",
            account_prefix="",
            account_suffix="@operator",
            password="ExamplePassword?",
            wlan_user_mac="AABBCCDDEEFF",
            wlan_ac_ip="192.0.2.10",
            wlan_ac_name="ME60-TEST",
            extra_login_params={},
            max_login_attempts=2,
            attempt_delay_seconds=0,
            post_login_poll_attempts=1,
            post_login_poll_interval_seconds=0,
            reachability_attempts=1,
            reachability_delay_seconds=0,
            request_timeout_seconds=1,
            blackout_periods=(),
        )

    def test_status_uses_offline_v46ip_fallback_and_reports_account_match(self):
        calls = []

        def fake_get(url, params, timeout):
            calls.append((url, params, timeout))
            return app.HttpResponse(True, 200, 'cb({"result":0,"v46ip":"192.0.2.77","ss5":"192.0.2.77"});')

        cfg = self.make_config()
        state = app.get_portal_status(cfg, fake_get)
        self.assertTrue(state.reachable)
        self.assertFalse(state.online)
        self.assertEqual(state.client_ip, "192.0.2.77")
        self.assertEqual(calls[0][0], cfg.status_url)

    def test_login_request_is_exactly_what_portal_expects(self):
        captured = {}

        def fake_get(url, params, timeout):
            captured["url"] = url
            captured["params"] = dict(params)
            captured["timeout"] = timeout
            return app.HttpResponse(True, 200, 'cb({"result":1,"msg":"success"});')

        cfg = self.make_config()
        offline = app.PortalStatus(True, False, False, "192.0.2.77", "")
        outcome = app.submit_login(cfg, offline, cfg.password, fake_get)
        self.assertEqual(outcome, "accepted")
        self.assertEqual(captured["url"], cfg.login_url)
        self.assertEqual(captured["params"]["login_method"], "1")
        self.assertEqual(captured["params"]["user_account"], "20260001@operator")
        self.assertEqual(captured["params"]["user_password"], "ExamplePassword?")
        self.assertEqual(captured["params"]["wlan_user_ip"], "192.0.2.77")
        self.assertEqual(captured["params"]["wlan_user_mac"], "AABBCCDDEEFF")
        self.assertEqual(captured["params"]["wlan_ac_name"], "ME60-TEST")
        self.assertEqual(captured["params"]["terminal_type"], "1")

    def test_login_failure_message_is_sanitized(self):
        def fake_get(url, params, timeout):
            self.assertEqual(params["user_password"], "ExamplePassword?")
            return app.HttpResponse(True, 200, 'cb({"result":0,"msg":"bad password","ret_code":1});')

        cfg = self.make_config()
        offline = app.PortalStatus(True, False, False, "192.0.2.77", "")
        outcome = app.submit_login(cfg, offline, cfg.password, fake_get)
        self.assertEqual(outcome, "rejected:bad password")

    def test_transport_error_does_not_include_secret(self):
        def fake_get(url, params, timeout):
            return app.HttpResponse(False, 0, "", "TimeoutError")

        cfg = self.make_config()
        offline = app.PortalStatus(True, False, False, "192.0.2.77", "")
        outcome = app.submit_login(cfg, offline, cfg.password, fake_get)
        self.assertEqual(outcome, "transport_error:TimeoutError")

    def test_logout_uses_same_portal_and_parses_success_or_failure(self):
        captured = {}

        def ok_get(url, params, timeout):
            captured["url"] = url
            captured["params"] = dict(params)
            return app.HttpResponse(True, 200, 'cb({"result":1,"msg":"Radius注销成功！"});')

        cfg = self.make_config()
        self.assertEqual(app.submit_logout(cfg, ok_get), "accepted")
        self.assertEqual(captured["url"], cfg.logout_url)
        self.assertEqual(captured["url"], "http://192.0.2.10:801/eportal/portal/logout")
        self.assertIn("jsVersion", captured["params"])
        self.assertNotIn("user_password", captured["params"])

        failed = app.submit_logout(
            cfg,
            lambda url, params, timeout: app.HttpResponse(True, 200, 'cb({"result":0,"msg":"Radius注销失败！"});'),
        )
        self.assertEqual(failed, "rejected:Radius注销失败！")


class RunBehaviourTests(unittest.TestCase):
    def logger(self):
        logger = logging.getLogger("drcom_autologin_tests")
        logger.handlers.clear()
        logger.addHandler(logging.NullHandler())
        logger.propagate = False
        return logger

    def make_config(self, **overrides):
        base = dict(
            portal_address="http://192.0.2.10",
            login_url="http://192.0.2.10:801/eportal/portal/login",
            logout_url="http://192.0.2.10:801/eportal/portal/logout",
            status_url="http://192.0.2.10/drcom/chkstatus",
            account="20260001",
            account_prefix="",
            account_suffix="@operator",
            password="ExamplePassword?",
            wlan_user_mac="AABBCCDDEEFF",
            wlan_ac_ip="192.0.2.10",
            wlan_ac_name="ME60-TEST",
            extra_login_params={},
            max_login_attempts=2,
            attempt_delay_seconds=0,
            post_login_poll_attempts=1,
            post_login_poll_interval_seconds=0,
            reachability_attempts=1,
            reachability_delay_seconds=0,
            request_timeout_seconds=1,
            blackout_periods=(),
        )
        base.update(overrides)
        return app.Config(**base)

    def test_already_online_never_submits_login(self):
        cfg = self.make_config()
        submitted = []
        result = app.run_once(
            cfg, self.logger(),
            getter=lambda c: app.PortalStatus(True, True, True, "192.0.2.77", "AABBCCDDEEFF"),
            login_submitter=lambda *a: submitted.append(True) or "accepted",
            sleep=lambda s: None,
        )
        self.assertEqual(result, 0)
        self.assertEqual(submitted, [])

    def test_first_attempt_success_stops_without_second_login(self):
        cfg = self.make_config()
        states = iter([
            app.PortalStatus(True, False, False, "192.0.2.77", ""),
            app.PortalStatus(True, True, True, "192.0.2.77", "AABBCCDDEEFF"),
        ])
        submitted = []
        logged_out = []

        def fake_login(config, state, password):
            submitted.append(password)
            return "accepted"

        result = app.run_once(
            cfg, self.logger(), getter=lambda c: next(states),
            login_submitter=fake_login,
            logout_submitter=lambda c: logged_out.append(True) or "accepted",
            sleep=lambda s: None,
        )
        self.assertEqual(result, 0)
        self.assertEqual(len(submitted), 1)
        self.assertEqual(logged_out, [])

    def test_second_attempt_only_after_first_not_confirmed(self):
        cfg = self.make_config()
        states = iter([
            app.PortalStatus(True, False, False, "192.0.2.77", ""),
            app.PortalStatus(True, False, False, "192.0.2.77", ""),
            app.PortalStatus(True, False, False, "192.0.2.77", ""),
            app.PortalStatus(True, True, True, "192.0.2.77", "AABBCCDDEEFF"),
        ])
        outcomes = iter(["rejected:try again", "accepted"])
        events = []

        def fake_login(config, state, password):
            events.append("login")
            return next(outcomes)

        def fake_logout(config):
            events.append("logout")
            return "rejected:Radius注销失败！"

        result = app.run_once(
            cfg, self.logger(), getter=lambda c: next(states),
            login_submitter=fake_login,
            logout_submitter=fake_logout,
            sleep=lambda s: None,
        )
        self.assertEqual(result, 0)
        # The second login must be preceded by exactly one same-portal logout
        # and an offline-status poll. Logout failing while already offline
        # must not block the retry.
        self.assertEqual(events, ["login", "logout", "login"])

    def test_online_after_logout_stops_without_second_login(self):
        cfg = self.make_config()
        states = iter([
            app.PortalStatus(True, False, False, "192.0.2.77", ""),
            app.PortalStatus(True, False, False, "192.0.2.77", ""),
            app.PortalStatus(True, True, True, "192.0.2.77", "AABBCCDDEEFF"),
        ])
        events = []
        result = app.run_once(
            cfg, self.logger(), getter=lambda c: next(states),
            login_submitter=lambda c, s, p: events.append("login") or "accepted",
            logout_submitter=lambda c: events.append("logout") or "accepted",
            sleep=lambda s: None,
        )
        self.assertEqual(result, 0)
        self.assertEqual(events, ["login", "logout"])

    def test_two_failures_stop_and_return_one(self):
        cfg = self.make_config()

        def always_offline(config):
            return app.PortalStatus(True, False, False, "192.0.2.77", "")

        events = []

        def fake_login(config, state, password):
            events.append("login")
            return "rejected:bad password"

        result = app.run_once(
            cfg, self.logger(), getter=always_offline,
            login_submitter=fake_login,
            logout_submitter=lambda c: events.append("logout") or "rejected:Radius注销失败！",
            sleep=lambda s: None,
        )
        self.assertEqual(result, 1)
        # Two login attempts total, one logout between them, none after the last.
        self.assertEqual(events, ["login", "logout", "login"])

    def test_blackout_and_unreachable_skip_without_login(self):
        from datetime import date
        blocked = self.make_config(blackout_periods=(app.BlackoutPeriod("holiday", date(2030, 1, 1), date(2030, 1, 7)),))
        touched = []
        self.assertEqual(
            app.run_once(blocked, self.logger(), now=date(2030, 1, 3),
                         getter=lambda c: touched.append(True),
                         sleep=lambda s: None),
            0,
        )
        self.assertEqual(touched, [])

        cfg = self.make_config()
        result = app.run_once(
            cfg, self.logger(), now=date(2030, 1, 8),
            getter=lambda c: app.PortalStatus(False, error="TimeoutError"),
            login_submitter=lambda *a: touched.append("login") or "accepted",
            sleep=lambda s: None,
        )
        self.assertEqual(result, 0)
        self.assertEqual(touched, [])

    def test_blackout_boundaries_are_inclusive(self):
        from datetime import date
        cfg = self.make_config(blackout_periods=(app.BlackoutPeriod("holiday", date(2030, 1, 1), date(2030, 1, 7)),))
        self.assertIsNone(app.is_blackout(cfg, date(2029, 12, 31)))
        self.assertIsNotNone(app.is_blackout(cfg, date(2030, 1, 1)))
        self.assertIsNotNone(app.is_blackout(cfg, date(2030, 1, 7)))
        self.assertIsNone(app.is_blackout(cfg, date(2030, 1, 8)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
