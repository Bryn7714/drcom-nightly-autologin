#!/usr/bin/env python3
"""Configurable Dr.COM ePortal auto-login for a campus network.

The implementation follows the login_method=1 flow used by the Dr.COM
ePortal web front end:

1. GET the portal status endpoint (JSONP) to decide whether login is needed.
2. GET the login endpoint with account/password and client parameters.
3. Check the status endpoint again; retry only while login is unconfirmed.

Only the Python standard library is required. The portal URL, account,
operator suffix, retries, timeout and blackout dates are configurable.

This is an independently written personal combination inspired by the
public projects credited in README.md; it is not an official fork of them.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

__version__ = "1.0.0"

DEFAULTS: dict[str, Any] = {
    "portal_address": "",
    "login_port": 801,
    "login_path": "/eportal/portal/login",
    "login_url": "",
    "logout_path": "/eportal/portal/logout",
    "logout_url": "",
    "status_port": 80,
    "status_path": "/drcom/chkstatus",
    "status_url": "",
    "account": "",
    "account_prefix": "",
    "account_suffix": "",
    "password": "",
    "wlan_user_ip": "",
    "wlan_user_mac": "",
    "wlan_ac_ip": "",
    "wlan_ac_name": "",
    "js_version": "4.2.1",
    "login_method": "1",
    "terminal_type": "1",
    "lang": "zh-cn",
    "extra_login_params": {},
    "max_login_attempts": 2,
    "attempt_delay_seconds": 1,
    "post_login_poll_attempts": 5,
    "post_login_poll_interval_seconds": 1,
    "logout_poll_attempts": 5,
    "logout_poll_interval_seconds": 0.5,
    "reachability_attempts": 3,
    "reachability_delay_seconds": 2,
    "request_timeout_seconds": 8,
    "log_file": "logs/drcom_login.log",
    "blackout_periods": [],
}


class ConfigError(ValueError):
    """The local configuration is incomplete or invalid."""


@dataclass(frozen=True)
class BlackoutPeriod:
    name: str
    start: date
    end: date


@dataclass(frozen=True)
class Config:
    portal_address: str
    login_url: str
    logout_url: str
    status_url: str
    account: str
    account_prefix: str
    account_suffix: str
    password: str = field(repr=False)
    wlan_user_ip: str = ""
    wlan_user_mac: str = ""
    wlan_ac_ip: str = ""
    wlan_ac_name: str = ""
    js_version: str = "4.2.1"
    login_method: str = "1"
    terminal_type: str = "1"
    lang: str = "zh-cn"
    extra_login_params: Mapping[str, str] = field(default_factory=dict)
    max_login_attempts: int = 2
    attempt_delay_seconds: float = 1
    post_login_poll_attempts: int = 5
    post_login_poll_interval_seconds: float = 1
    logout_poll_attempts: int = 5
    logout_poll_interval_seconds: float = 0.5
    reachability_attempts: int = 3
    reachability_delay_seconds: float = 2
    request_timeout_seconds: float = 8
    log_file: Optional[Path] = None
    blackout_periods: Sequence[BlackoutPeriod] = field(default_factory=tuple)
    config_dir: Path = field(default_factory=Path.cwd, repr=False)

    @property
    def login_account(self) -> str:
        return self.account_prefix + self.account + self.account_suffix


@dataclass(frozen=True)
class HttpResponse:
    ok: bool
    status: int = 0
    body: str = ""
    error: str = ""


@dataclass(frozen=True)
class PortalStatus:
    reachable: bool
    online: bool = False
    account_matches: bool = False
    client_ip: str = ""
    client_mac: str = ""
    error: str = ""


def build_endpoint(portal_address: str, port: int, path: str) -> str:
    """Build a URL on the portal host, replacing any port/path in the address."""
    raw = portal_address.strip()
    if not raw:
        raise ConfigError("portal_address is empty")
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urllib.parse.urlsplit(raw)
    host = parsed.hostname
    if not host:
        raise ConfigError("portal_address has no host name")
    host_part = f"[{host}]" if ":" in host else host
    if port is None:
        if parsed.port:
            port = parsed.port
        else:
            port = 443 if parsed.scheme.lower() == "https" else 80
    if not path.startswith("/"):
        path = "/" + path
    return f"{parsed.scheme or 'http'}://{host_part}:{int(port)}{path}"


def parse_jsonp(text: str) -> Optional[dict[str, Any]]:
    """Extract and decode the JSON object from a JSONP or plain JSON body."""
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def redact(text: str, secret: str) -> str:
    """Remove literal/URL-encoded copies of a secret from diagnostic text."""
    if not secret:
        return text
    forms = {
        secret,
        urllib.parse.quote_plus(secret),
        urllib.parse.quote(secret, safe=""),
        json.dumps(secret)[1:-1],
    }
    for form in sorted((f for f in forms if f), key=len, reverse=True):
        text = text.replace(form, "[REDACTED]")
    return text


def _number(value: Any, kind: type, name: str) -> Any:
    try:
        result = kind(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be a number") from exc
    return result


def _parse_blackouts(raw_periods: Any) -> tuple[BlackoutPeriod, ...]:
    if raw_periods in (None, ""):
        return ()
    if not isinstance(raw_periods, list):
        raise ConfigError("blackout_periods must be a list")
    periods: list[BlackoutPeriod] = []
    for index, raw in enumerate(raw_periods):
        if not isinstance(raw, dict):
            raise ConfigError(f"blackout_periods[{index}] must be an object")
        try:
            start = date.fromisoformat(str(raw["start"]))
            end = date.fromisoformat(str(raw["end"]))
        except (KeyError, ValueError) as exc:
            raise ConfigError(
                f"blackout_periods[{index}] needs ISO dates start/end"
            ) from exc
        if end < start:
            raise ConfigError(f"blackout_periods[{index}]: end is before start")
        periods.append(BlackoutPeriod(str(raw.get("name", "blackout")), start, end))
    return tuple(periods)


def load_config(path: Path, require_password: bool = True) -> Config:
    """Load the local JSON config. The password environment variable wins."""
    path = Path(path).expanduser().resolve()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"config file not found: {path}") from exc
    except (OSError, ValueError) as exc:
        raise ConfigError(f"cannot read JSON config: {type(exc).__name__}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("top-level config value must be a JSON object")

    values: dict[str, Any] = dict(DEFAULTS)
    values.update(raw)
    portal_address = str(values["portal_address"]).strip()
    account = str(values["account"]).strip()
    if not portal_address:
        raise ConfigError("portal_address is missing (example: http://10.0.0.1)")
    if not account or account.startswith("YOUR_"):
        raise ConfigError("account is missing (copy config.example.json and edit it)")

    login_url = str(values.get("login_url") or "").strip()
    logout_url = str(values.get("logout_url") or "").strip()
    status_url = str(values.get("status_url") or "").strip()
    if not login_url:
        login_url = build_endpoint(
            portal_address, _number(values["login_port"], int, "login_port"),
            str(values["login_path"]),
        )
    if not status_url:
        status_url = build_endpoint(
            portal_address, _number(values["status_port"], int, "status_port"),
            str(values["status_path"]),
        )
    if not logout_url:
        login_parts = urllib.parse.urlsplit(login_url)
        logout_path = str(values.get("logout_path") or "/eportal/portal/logout")
        if not logout_path.startswith("/"):
            logout_path = "/" + logout_path
        logout_url = urllib.parse.urlunsplit((login_parts.scheme, login_parts.netloc, logout_path, "", ""))
    for label, value in (("login_url", login_url), ("logout_url", logout_url), ("status_url", status_url)):
        if not value.lower().startswith(("http://", "https://")):
            raise ConfigError(f"{label} must start with http:// or https://")

    password = os.environ.get("DRCOM_PASSWORD") or str(values.get("password") or "")
    if require_password and (not password or password == "YOUR_PASSWORD"):
        raise ConfigError(
            "password is missing; edit local config.json or set DRCOM_PASSWORD"
        )

    extra = values.get("extra_login_params") or {}
    if not isinstance(extra, dict):
        raise ConfigError("extra_login_params must be an object")

    log_raw = str(values.get("log_file") or "").strip()
    log_file: Optional[Path]
    if log_raw:
        log_path = Path(log_raw).expanduser()
        log_file = log_path if log_path.is_absolute() else path.parent / log_path
    else:
        log_file = None

    max_attempts = _number(values["max_login_attempts"], int, "max_login_attempts")
    if max_attempts < 1:
        raise ConfigError("max_login_attempts must be at least 1")

    return Config(
        portal_address=portal_address,
        login_url=login_url,
        logout_url=logout_url,
        status_url=status_url,
        account=account,
        account_prefix=str(values.get("account_prefix") or ""),
        account_suffix=str(values.get("account_suffix") or ""),
        password=password,
        wlan_user_ip=str(values.get("wlan_user_ip") or ""),
        wlan_user_mac=str(values.get("wlan_user_mac") or "").replace("-", "").replace(":", ""),
        wlan_ac_ip=str(values.get("wlan_ac_ip") or ""),
        wlan_ac_name=str(values.get("wlan_ac_name") or ""),
        js_version=str(values.get("js_version") or "4.2.1"),
        login_method=str(values.get("login_method") or "1"),
        terminal_type=str(values.get("terminal_type") or "1"),
        lang=str(values.get("lang") or "zh-cn"),
        extra_login_params={str(k): str(v) for k, v in extra.items()},
        max_login_attempts=max_attempts,
        attempt_delay_seconds=max(0.0, _number(values["attempt_delay_seconds"], float, "attempt_delay_seconds")),
        post_login_poll_attempts=max(1, _number(values["post_login_poll_attempts"], int, "post_login_poll_attempts")),
        post_login_poll_interval_seconds=max(0.0, _number(values["post_login_poll_interval_seconds"], float, "post_login_poll_interval_seconds")),
        logout_poll_attempts=max(1, _number(values["logout_poll_attempts"], int, "logout_poll_attempts")),
        logout_poll_interval_seconds=max(0.0, _number(values["logout_poll_interval_seconds"], float, "logout_poll_interval_seconds")),
        reachability_attempts=max(1, _number(values["reachability_attempts"], int, "reachability_attempts")),
        reachability_delay_seconds=max(0.0, _number(values["reachability_delay_seconds"], float, "reachability_delay_seconds")),
        request_timeout_seconds=max(1.0, _number(values["request_timeout_seconds"], float, "request_timeout_seconds")),
        log_file=log_file,
        blackout_periods=_parse_blackouts(values.get("blackout_periods")),
        config_dir=path.parent,
    )


_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url: str, params: Mapping[str, Any], timeout: float) -> HttpResponse:
    """Issue one GET request. The URL is never logged by this module."""
    try:
        separator = "&" if "?" in url else "?"
        query_url = url + separator + urllib.parse.urlencode(params)
        request = urllib.request.Request(query_url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/143.0 Safari/537.36",
            "Referer": "{0.scheme}://{0.netloc}/".format(urllib.parse.urlsplit(url)),
        })
        with _DIRECT_OPENER.open(request, timeout=timeout) as response:
            raw = response.read()
            status = int(response.status)
            charset = response.headers.get_content_charset() if response.headers else None
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:
            raw = b""
        status = int(exc.code)
        charset = exc.headers.get_content_charset() if exc.headers else None
    except Exception as exc:
        return HttpResponse(False, 0, "", type(exc).__name__)

    text = ""
    for encoding in (charset, "utf-8", "gb18030"):
        if not encoding:
            continue
        try:
            text = raw.decode(encoding)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if not text:
        text = raw.decode("utf-8", "replace")
    return HttpResponse(True, status, text, "")


def get_portal_status(
    config: Config,
    http_get_func: Optional[Callable[..., HttpResponse]] = None,
) -> PortalStatus:
    getter = http_get_func or http_get
    response = getter(
        config.status_url,
        {"callback": "drcomStatus", "_": int(time.time() * 1000)},
        config.request_timeout_seconds,
    )
    if not response.ok or response.status != 200:
        return PortalStatus(False, error=response.error or f"http_{response.status}")
    data = parse_jsonp(response.body)
    if data is None or "result" not in data:
        return PortalStatus(False, error="unexpected_status_response")
    online = str(data.get("result")) == "1"
    expected = config.login_account
    matches = str(data.get("uid", "")).lower() == expected.lower()
    client_ip = str(data.get("v4ip") or data.get("v46ip") or data.get("ss5") or "")
    client_mac = str(data.get("olmac") or "").upper()
    return PortalStatus(True, online, matches, client_ip, client_mac)


def submit_login(
    config: Config,
    status: PortalStatus,
    password: str,
    http_get_func: Optional[Callable[..., HttpResponse]] = None,
) -> str:
    """POST-equivalent GET used by the web front end. Returns a safe outcome label."""
    getter = http_get_func or http_get
    params: dict[str, Any] = {
        "callback": "drcomLogin",
        "login_method": config.login_method,
        "user_account": config.login_account,
        "user_password": password,
        "wlan_user_ip": config.wlan_user_ip or status.client_ip,
        "wlan_user_ipv6": "",
        "wlan_user_mac": config.wlan_user_mac or status.client_mac,
        "wlan_ac_ip": config.wlan_ac_ip,
        "wlan_ac_name": config.wlan_ac_name,
        "jsVersion": config.js_version,
        "terminal_type": config.terminal_type,
        "lang": config.lang,
        "v": str(int(time.time() * 1000) % 10000),
    }
    params.update(config.extra_login_params)
    response = getter(config.login_url, params, config.request_timeout_seconds)
    if not response.ok:
        return "transport_error:" + response.error
    if response.status != 200:
        return "unexpected_http_" + str(response.status)
    data = parse_jsonp(response.body)
    if data is None or "result" not in data:
        return "unexpected_response"
    if str(data.get("result")).lower() in ("1", "ok"):
        return "accepted"
    message = str(data.get("msg") or "ret_code=" + str(data.get("ret_code", "")))
    return "rejected:" + message[:160].replace("\r", " ").replace("\n", " ")


def submit_logout(
    config: Config,
    http_get_func: Optional[Callable[..., HttpResponse]] = None,
) -> str:
    """Ask the same portal to end the current-IP session before a retry.

    Some Dr.COM site limits allow only two connected devices. When a first
    login attempt is not confirmed, logging out through the portal clears any
    stale session before the second attempt. If the computer is already
    offline the server normally replies with an error; that is harmless and
    the caller still proceeds to the second login.
    """
    getter = http_get_func or http_get
    params = {
        "callback": "drcomLogout",
        "jsVersion": config.js_version,
        "lang": config.lang,
        "v": str(int(time.time() * 1000) % 10000),
    }
    response = getter(config.logout_url, params, config.request_timeout_seconds)
    if not response.ok:
        return "transport_error:" + response.error
    if response.status != 200:
        return "unexpected_http_" + str(response.status)
    data = parse_jsonp(response.body)
    if data is None or "result" not in data:
        return "unexpected_response"
    if str(data.get("result")).lower() in ("1", "ok"):
        return "accepted"
    message = str(data.get("msg") or "ret_code=" + str(data.get("ret_code", "")))
    return "rejected:" + message[:160].replace("\r", " ").replace("\n", " ")


def is_blackout(config: Config, current: date | datetime) -> Optional[BlackoutPeriod]:
    day = current.date() if isinstance(current, datetime) else current
    for period in config.blackout_periods:
        if period.start <= day <= period.end:
            return period
    return None


def configure_logging(config: Config) -> logging.Logger:
    logger = logging.getLogger("drcom_autologin")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()
    logger.propagate = False
    formatter = logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    logger.addHandler(stream)
    if config.log_file is not None:
        config.log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(config.log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    return logger


def run_once(
    config: Config,
    logger: logging.Logger,
    now: Optional[date | datetime] = None,
    *,
    getter: Optional[Callable[..., PortalStatus]] = None,
    login_submitter: Optional[Callable[..., str]] = None,
    logout_submitter: Optional[Callable[..., str]] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run one idempotent check/login cycle. Returns a process exit code."""
    current: date | datetime = now or datetime.now().astimezone()
    blocked = is_blackout(config, current)
    if blocked is not None:
        logger.info("SKIPPED blackout period=%s (%s..%s)", blocked.name, blocked.start, blocked.end)
        return 0

    get_status = getter or get_portal_status
    submit = login_submitter or submit_login
    logout = logout_submitter or submit_logout
    state: Optional[PortalStatus] = None
    for attempt in range(1, config.reachability_attempts + 1):
        state = get_status(config)
        if state.reachable:
            break
        if attempt < config.reachability_attempts:
            sleep(config.reachability_delay_seconds)
    if state is None or not state.reachable:
        logger.info("SKIPPED not_on_campus_network_or_portal_unreachable")
        return 0

    if state.online:
        if state.account_matches:
            logger.info("already_online; no_login_needed")
        else:
            logger.warning("already_online_with_a_different_account; no_login_attempted")
        return 0

    password = config.password
    last_outcome = "not_attempted"
    final_state: Optional[PortalStatus] = None
    for attempt in range(1, config.max_login_attempts + 1):
        last_outcome = redact(submit(config, state, password), password)
        final_state = None
        for _ in range(config.post_login_poll_attempts):
            sleep(config.post_login_poll_interval_seconds)
            final_state = get_status(config)
            if final_state.reachable and final_state.online:
                break
        if final_state is not None and final_state.reachable and final_state.online and final_state.account_matches:
            logger.info(
                "SUCCESS login_succeeded; attempt=%d/%d; response=%s",
                attempt, config.max_login_attempts, last_outcome,
            )
            return 0
        if attempt < config.max_login_attempts:
            logger.warning(
                "login_not_confirmed; attempt=%d/%d; response=%s; will_logout_and_retry",
                attempt, config.max_login_attempts, last_outcome,
            )
            logout_outcome = redact(logout(config), password)
            logger.info("logout_before_retry; response=%s", logout_outcome)
            # Confirm that any leftover session has disappeared before the
            # second login request. If logout reports "already offline", the
            # very first poll is already offline and the retry proceeds.
            logout_state: Optional[PortalStatus] = None
            offline_confirmed = False
            for _ in range(config.logout_poll_attempts):
                sleep(config.logout_poll_interval_seconds)
                logout_state = get_status(config)
                if logout_state.reachable and not logout_state.online:
                    offline_confirmed = True
                    break
                if logout_state.reachable and logout_state.online and logout_state.account_matches:
                    break
            if logout_state is not None and logout_state.reachable and logout_state.online and logout_state.account_matches:
                logger.info("SUCCESS online_after_logout; no_second_login_needed")
                return 0
            logger.info("logout_checked; offline_confirmed=%s; retrying_login", offline_confirmed)
            sleep(config.attempt_delay_seconds)

    if final_state is not None and final_state.reachable and final_state.online:
        logger.warning("online_after_attempts_but_account_not_confirmed; attempts=%d", config.max_login_attempts)
        return 0
    logger.error("login_failed; attempts=%d; last_response=%s", config.max_login_attempts, last_outcome)
    return 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Dr.COM ePortal auto-login with configurable portal address and operator suffix.",
    )
    parser.add_argument("--config", default=str(Path(__file__).with_name("config.json")),
                        help="path to your local config.json (default: next to this script)")
    parser.add_argument("--status", action="store_true", help="only check whether this computer is online")
    args = parser.parse_args(argv)

    try:
        config = load_config(Path(args.config), require_password=not args.status)
    except ConfigError as exc:
        print(f"CONFIG ERROR: {exc}", file=sys.stderr)
        return 2
    logger = configure_logging(config)

    if args.status:
        state = get_portal_status(config)
        if not state.reachable:
            logger.info("status=unreachable_not_on_campus_network")
        elif state.online:
            logger.info("status=online; account_matches_expected=%s", state.account_matches)
        else:
            logger.info("status=offline")
        return 0
    return run_once(config, logger)


if __name__ == "__main__":
    sys.exit(main())
