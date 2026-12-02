
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from typing import Any, Mapping, Optional, Sequence

SECRET_PREFIX = "whsec_"
MIN_KEY_BYTES = 24
MAX_KEY_BYTES = 64
MAX_PAYLOAD_BYTES = 256 * 1024


class SigningError(ValueError):
    pass


def decode_secret(secret: Any) -> bytes:
    if not isinstance(secret, str) or not secret.startswith(SECRET_PREFIX):
        raise SigningError("signing secret must start with 'whsec_'")
    encoded = secret[len(SECRET_PREFIX):]
    if not encoded or any(ch.isspace() for ch in encoded):
        raise SigningError("signing secret must contain valid base64 without whitespace")
    try:
        key = base64.b64decode(encoded.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise SigningError("signing secret is not valid base64") from exc
    if not (MIN_KEY_BYTES <= len(key) <= MAX_KEY_BYTES):
        raise SigningError(
            f"signing secret must decode to between {MIN_KEY_BYTES} and {MAX_KEY_BYTES} bytes"
        )
    return key


def encode_json_body(payload: Mapping[str, Any]) -> bytes:
    try:
        body = json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SigningError(f"payload is not valid JSON: {type(exc).__name__}") from exc
    if len(body) > MAX_PAYLOAD_BYTES:
        raise SigningError(f"event payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    return body


def sign_raw(webhook_id: str, timestamp: str, body: bytes, secret: str) -> str:
    if not webhook_id or not timestamp:
        raise SigningError("webhook_id and timestamp must be non-empty")
    key = decode_secret(secret)
    signed_content = f"{webhook_id}.{timestamp}.".encode("utf-8") + body
    digest = hmac.digest(key, signed_content, hashlib.sha256)
    return "v1," + base64.b64encode(digest).decode("ascii")


def build_signed_headers(
    *,
    webhook_id: str,
    subscription_id: str,
    body: bytes,
    secret: str,
    previous_secret: Optional[str] = None,
    now: Optional[float] = None,
) -> dict[str, str]:
    if not subscription_id:
        raise SigningError("subscription_id must be non-empty")
    if len(body) > MAX_PAYLOAD_BYTES:
        raise SigningError(f"event payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    ts = str(int(time.time() if now is None else now))
    sigs = [sign_raw(webhook_id, ts, body, secret)]
    if previous_secret and previous_secret != secret:
        sigs.append(sign_raw(webhook_id, ts, body, previous_secret))
    return {
        "Content-Type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": ts,
        "webhook-signature": " ".join(sigs),
        "X-MCP-Subscription-Id": subscription_id,
    }


def verify_signature(
    *,
    webhook_id: str,
    timestamp: str,
    body: bytes,
    signature_header: str,
    secrets_list: Sequence[str],
    now: Optional[float] = None,
    tolerance_seconds: int = 300,
) -> bool:
    if not webhook_id or not timestamp or not signature_header:
        return False
    try:
        ts_val = int(timestamp)
    except ValueError:
        return False
    current = int(time.time() if now is None else now)
    if abs(current - ts_val) > tolerance_seconds:
        return False
    presented = [tok.strip() for tok in signature_header.split() if tok.strip().startswith("v1,")]
    if not presented:
        return False
    for candidate_secret in secrets_list:
        try:
            expected = sign_raw(webhook_id, timestamp, body, candidate_secret)
        except SigningError:
            continue
        for token in presented:
            if hmac.compare_digest(token.encode("ascii"), expected.encode("ascii")):
                return True
    return False
