
from __future__ import annotations

import hmac
import ipaddress
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Optional
from urllib.parse import urlsplit

import httpcore
import structlog

from src.core.mcp.events.signing import build_signed_headers, encode_json_body
from src.core.notifications import http as guarded_http

logger = structlog.get_logger(__name__)

VERIFICATION_CACHE_TTL_S = 15 * 60
VERIFICATION_CACHE_MAX = 256
DEFAULT_TIMEOUT_S = 10.0

_EXTRA_BLOCKED_CIDRS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "0.0.0.0/8",
        "100.64.0.0/10",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "240.0.0.0/4",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "3fff::/20",
    )
)
_IPV6_GLOBAL_UNICAST = ipaddress.ip_network("2000::/3")
_PUBLIC_HTTPS_POLICY = guarded_http.HostPolicy(
    any_host=True, allow_private=False, allow_plain_http=False, switchable=False
)


@dataclass(frozen=True)
class HttpResult:

    status: int
    body: bytes
    headers: Mapping[str, str]


class CallbackError(RuntimeError):

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


TransportFn = Callable[[str, bytes, dict[str, str], float], Awaitable[HttpResult]]


def is_public_callback_ip(raw_ip: str) -> bool:
    try:
        ip = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = guarded_http._embedded_v4(ip)
        if embedded is not None:
            return is_public_callback_ip(str(embedded))
        if ip not in _IPV6_GLOBAL_UNICAST:
            return False
    if not guarded_http.address_verdict(ip, allow_private=False):
        return False
    for net in _EXTRA_BLOCKED_CIDRS:
        if ip.version == net.version and ip in net:
            return False
    return True


def validate_callback_url(url: Any) -> str:
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise CallbackError("invalid_url", "callback URL must be a non-empty HTTPS URL")
    if "\\" in url or any(ch.isspace() for ch in url):
        raise CallbackError("invalid_url", "callback URL contains disallowed characters")
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise CallbackError("invalid_url", "callback URL must be an absolute HTTPS URL")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise CallbackError("invalid_url", "callback URL must not contain credentials")
    if parsed.fragment:
        raise CallbackError("invalid_url", "callback URL must not contain a fragment")
    try:
        _ = parsed.port
    except ValueError as exc:
        raise CallbackError("invalid_url", "callback URL has an invalid port") from exc

    host = parsed.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise CallbackError("blocked_address", "callback host is not public")
    literal = guarded_http.ip_literal(host)
    if literal is not None and not is_public_callback_ip(str(literal)):
        raise CallbackError("blocked_address", "callback address is not public")
    return url


async def post_validated(
    url: str,
    body: bytes,
    headers: dict[str, str],
    timeout: float = DEFAULT_TIMEOUT_S,
    *,
    resolver: Optional[guarded_http.Resolver] = None,
    network_backend: Optional[httpcore.AsyncNetworkBackend] = None,
) -> HttpResult:
    validate_callback_url(url)
    try:
        target = await guarded_http.vet_target(
            url, policy=_PUBLIC_HTTPS_POLICY, timeout=timeout, resolver=resolver
        )
    except guarded_http.GuardBlocked as exc:
        reason = "invalid_url" if exc.reason in ("url", "scheme", "userinfo", "host") else "blocked_address"
        raise CallbackError(reason, f"callback blocked: {exc.reason}") from exc
    except guarded_http.GuardTimeout as exc:
        raise CallbackError("timeout", "callback DNS resolution timed out") from exc
    except guarded_http.GuardNetworkError as exc:
        raise CallbackError("network_error", f"callback DNS resolution failed: {exc.reason}") from exc

    for addr in target.addrs:
        if not is_public_callback_ip(addr):
            logger.warning("mcp_event_callback_blocked", host=target.host, reason="non_public_ip")
            raise CallbackError("blocked_address", "callback resolved to a non-public address")

    last_net_exc: Optional[guarded_http.GuardNetworkError] = None
    for addr in target.addrs:
        try:
            resp = await guarded_http._send(
                "POST",
                target.url,
                addr,
                dict(headers),
                None,
                None,
                body,
                None,
                timeout,
                network_backend,
            )
            return HttpResult(status=resp.status, body=resp.body, headers=resp.headers)
        except guarded_http.GuardBlocked as exc:
            reason = "redirect_blocked" if exc.reason == "redirect" else "blocked_address"
            raise CallbackError(reason, f"callback blocked: {exc.reason}") from exc
        except guarded_http.GuardTimeout as exc:
            raise CallbackError("timeout", "callback request timed out") from exc
        except guarded_http.GuardNetworkError as exc:
            last_net_exc = exc
            continue

    raise CallbackError(
        "network_error",
        f"callback transport failed: {last_net_exc.reason if last_net_exc else 'connect'}",
    ) from last_net_exc


class VerificationCache:

    def __init__(self, ttl_s: float = VERIFICATION_CACHE_TTL_S, max_entries: int = VERIFICATION_CACHE_MAX) -> None:
        self._ttl_s = ttl_s
        self._max_entries = max_entries
        self._entries: dict[tuple[str, str, str], float] = {}

    def is_verified(self, principal_id: str, url: str, secret_fp: str, now: Optional[float] = None) -> bool:
        current = time.monotonic() if now is None else now
        key = (principal_id, url, secret_fp)
        expires = self._entries.get(key)
        if expires is None:
            return False
        if current >= expires:
            self._entries.pop(key, None)
            return False
        return True

    def mark_verified(self, principal_id: str, url: str, secret_fp: str, now: Optional[float] = None) -> None:
        current = time.monotonic() if now is None else now
        if len(self._entries) >= self._max_entries:
            expired = [k for k, exp in self._entries.items() if current >= exp]
            for k in expired:
                self._entries.pop(k, None)
            if len(self._entries) >= self._max_entries:
                oldest = min(self._entries, key=self._entries.__getitem__)
                self._entries.pop(oldest, None)
        self._entries[(principal_id, url, secret_fp)] = current + self._ttl_s

    def invalidate_principal(self, principal_id: str) -> None:
        for key in [k for k in self._entries if k[0] == principal_id]:
            self._entries.pop(key, None)

    def clear(self) -> None:
        self._entries.clear()


async def verify_callback(
    *,
    principal_id: str,
    subscription_id: str,
    url: str,
    secret: str,
    transport: Optional[TransportFn] = None,
    cache: Optional[VerificationCache] = None,
    timeout: float = DEFAULT_TIMEOUT_S,
    now: Optional[float] = None,
) -> bool:
    validate_callback_url(url)
    secret_fp = hmac.digest(b"mcp-verify-cache", secret.encode("utf-8"), "sha256").hex()[:24]
    if cache is not None and cache.is_verified(principal_id, url, secret_fp):
        return False

    challenge = secrets.token_urlsafe(32)
    webhook_id = f"msg_verification_{secrets.token_hex(12)}"
    body = encode_json_body({"type": "verification", "challenge": challenge})
    headers = build_signed_headers(
        webhook_id=webhook_id,
        subscription_id=subscription_id,
        body=body,
        secret=secret,
        now=now,
    )
    sender = transport or post_validated
    result = await sender(url, body, headers, timeout)
    if 300 <= result.status < 400:
        raise CallbackError("redirect_blocked", "callback verification redirects are not allowed")
    if not (200 <= result.status < 300):
        raise CallbackError("http_error", f"callback verification returned HTTP {result.status}")
    try:
        parsed = json.loads(result.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CallbackError("challenge_failed", "callback verification response was not valid JSON") from exc
    echoed = parsed.get("challenge") if isinstance(parsed, dict) else None
    if not isinstance(echoed, str) or not hmac.compare_digest(echoed.encode("utf-8"), challenge.encode("utf-8")):
        raise CallbackError("challenge_failed", "callback verification challenge mismatch")

    if cache is not None:
        cache.mark_verified(principal_id, url, secret_fp)
    return True
