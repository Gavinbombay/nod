"""Declarative HTTP router with keep-alive draining, auth gates, and security headers."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable

DEFAULT_MAX_BODY_BYTES = 12 * 1024 * 1024
MAX_DRAIN_BYTES = 16 * 1024 * 1024

SECURITY_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "connect-src 'self'; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def extract_client_ip(headers: Any, remote_addr: str) -> str:
    """Read client IP cleanly from X-Real-IP or last hop of X-Forwarded-For."""
    remote = (remote_addr or "").strip()
    if remote not in ("127.0.0.1", "::1"):
        return remote or "unknown"
    real_ip = (headers.get("X-Real-IP") or "").strip()
    if real_ip:
        try:
            ipaddress.ip_address(real_ip)
            return real_ip
        except ValueError:
            pass
    xff = (headers.get("X-Forwarded-For") or "").strip()
    if xff:
        last_hop = xff.split(",")[-1].strip()
        try:
            ipaddress.ip_address(last_hop)
            return last_hop
        except ValueError:
            pass
    return remote or "127.0.0.1"


def _header_values(headers: Any, name: str) -> list[str]:
    """Return all values for a header name case-insensitively."""
    target = name.lower()
    if hasattr(headers, "get_all"):
        vals = headers.get_all(name)
        if vals:
            return [str(v) for v in vals]
    if hasattr(headers, "items"):
        return [str(v) for k, v in headers.items() if str(k).lower() == target]
    v = headers.get(name)
    return [str(v)] if v is not None else []


def _parse_content_length(headers: Any) -> tuple[bool, int]:
    """Validate framing headers strictly against TE/CL smuggling.

    Returns (ok, length). Rejects non-empty Transfer-Encoding, duplicate/multiple
    Content-Length headers, comma-separated Content-Length, negative, or non-integer.
    """
    te_vals = [v.strip() for v in _header_values(headers, "Transfer-Encoding") if v.strip()]
    if te_vals:
        return False, -1
    cl_vals = _header_values(headers, "Content-Length")
    if not cl_vals:
        return True, 0
    if len(cl_vals) > 1:
        return False, -1
    raw = cl_vals[0].strip()
    if not raw:
        return True, 0
    if "," in raw or not raw.isdigit():
        return False, -1
    length = int(raw)
    if length < 0:
        return False, -1
    return True, length


def drain_request_body(rfile: Any, headers: Any, max_drain: int = MAX_DRAIN_BYTES) -> bool:
    """Drain remaining Content-Length bytes to prevent HTTP/1.1 keep-alive desync.

    Returns True when the stream is cleanly drained, False if the caller must close.
    """
    ok, remaining = _parse_content_length(headers)
    if not ok:
        return False
    if remaining <= 0:
        return True
    if remaining > max_drain:
        return False
    try:
        while remaining > 0:
            chunk = rfile.read(min(65536, remaining))
            if not chunk:
                return False
            remaining -= len(chunk)
        return True
    except OSError:
        return False


def build_security_headers(*, is_https: bool = False) -> list[tuple[str, str]]:
    hdrs = [
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "no-referrer"),
        ("Cache-Control", "no-store"),
        ("Content-Security-Policy", SECURITY_CSP),
    ]
    if is_https:
        hdrs.append(("Strict-Transport-Security", "max-age=31536000; includeSubDomains"))
    return hdrs


class PinGate:
    """Salted PBKDF2 PIN gate with per-client lockout and in-memory session tokens."""

    def __init__(
        self,
        pin_file: Path,
        *,
        max_attempts: int = 5,
        lockout_secs: int = 300,
        session_ttl_secs: int = 86400,
    ) -> None:
        self.pin_file = Path(pin_file)
        self.max_attempts = max(1, int(max_attempts))
        self.lockout_secs = max(30, int(lockout_secs))
        self.session_ttl_secs = max(300, int(session_ttl_secs))
        self._lock = threading.Lock()
        self._sessions: dict[str, float] = {}
        self._failures: dict[str, tuple[int, float]] = {}

    @staticmethod
    def _pin_fields(rec: dict[str, Any]) -> tuple[str, str, int]:
        salt_hex = str(rec.get("salt") or rec.get("salt_hex") or "")
        expected_hex = str(rec.get("hash") or rec.get("hash_hex") or "")
        try:
            iterations = int(rec.get("iterations") or 200_000)
        except (TypeError, ValueError):
            iterations = 200_000
        return salt_hex, expected_hex, max(1, iterations)

    def pin_length(self) -> int:
        rec = self._load_record()
        try:
            raw = int(rec.get("pin_length") or 6)
        except (TypeError, ValueError):
            raw = 6
        return max(4, min(8, raw))

    def is_configured(self) -> bool:
        try:
            if not self.pin_file.is_file():
                return False
            salt_hex, expected_hex, _ = self._pin_fields(self._load_record())
            return bool(salt_hex and expected_hex)
        except Exception:
            return False

    def _load_record(self) -> dict[str, Any]:
        if not self.pin_file.is_file():
            return {}
        try:
            data = json.loads(self.pin_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def set_pin(self, pin: str, *, iterations: int = 200_000) -> None:
        if not pin or len(pin) < 4:
            raise ValueError("PIN must be at least 4 characters")
        salt = secrets.token_hex(16)
        dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(salt), iterations)
        rec = {
            "algo": "pbkdf2_sha256",
            "iterations": iterations,
            "salt": salt,
            "hash": dk.hex(),
            "pin_length": len(pin),
        }
        self.pin_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.pin_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(self.pin_file)
        self.pin_file.chmod(0o600)

    def lockout_remaining(self, client_key: str) -> int:
        with self._lock:
            entry = self._failures.get(client_key)
            if not entry:
                return 0
            count, until = entry
            if count < self.max_attempts:
                return 0
            rem = int(until - time.monotonic())
            if rem <= 0:
                self._failures.pop(client_key, None)
                return 0
            return rem

    def verify_pin(self, pin: str, client_key: str) -> tuple[bool, str, int]:
        rem = self.lockout_remaining(client_key)
        if rem > 0:
            return False, "locked_out", rem

        rec = self._load_record()
        salt_hex, expected_hex, iterations = self._pin_fields(rec)
        if not salt_hex or not expected_hex:
            return False, "pin_not_configured", 0

        try:
            dk = hashlib.pbkdf2_hmac(
                "sha256",
                (pin or "").encode("utf-8"),
                bytes.fromhex(salt_hex),
                iterations,
                dklen=32,
            )
            matched = hmac.compare_digest(dk.hex(), expected_hex)
        except ValueError:
            matched = False

        with self._lock:
            if matched:
                self._failures.pop(client_key, None)
                token = secrets.token_urlsafe(32)
                self._sessions[token] = time.monotonic() + self.session_ttl_secs
                return True, token, 0

            prev_count, _ = self._failures.get(client_key, (0, 0.0))
            new_count = prev_count + 1
            until = time.monotonic() + self.lockout_secs if new_count >= self.max_attempts else 0.0
            self._failures[client_key] = (new_count, until)
            return False, "invalid_pin", (self.lockout_secs if until else 0)

    def verify_session_token(self, token: str | None) -> bool:
        if not token:
            return False
        now = time.monotonic()
        with self._lock:
            exp = self._sessions.get(token)
            if exp is None:
                return False
            if now >= exp:
                self._sessions.pop(token, None)
                return False
            return True

    def revoke_session(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            self._sessions.pop(token, None)


class BodyTooLargeError(ValueError):
    """Raised when Content-Length exceeds route max_bytes."""


class InvalidJsonError(ValueError):
    """Raised when request body cannot be decoded as a JSON object."""


@dataclass(slots=True)
class RequestContext:
    method: str
    path: str
    query: dict[str, list[str]]
    params: dict[str, str]
    headers: dict[str, str]
    client_ip: str
    auth_mode: str
    body: dict[str, Any] = field(default_factory=dict)
    raw_body: bytes = b""


@dataclass(slots=True)
class RouteResponse:
    status: int
    payload: Any
    headers: list[tuple[str, str]] = field(default_factory=list)
    content_type: str = "application/json; charset=utf-8"
    is_raw: bool = False


RouteHandler = Callable[[RequestContext], RouteResponse | tuple[int, Any]]


@dataclass(slots=True)
class RouteSpec:
    method: str
    pattern: str
    regex: re.Pattern[str]
    auth: str
    halt_guarded: bool
    max_bytes: int
    handler: RouteHandler


class HttpRouter:
    """Declarative router enforcing auth scopes, HALT checks, max_bytes, and draining."""

    VALID_AUTH = frozenset({"public", "pin", "bridge", "pin_or_bridge", "operator"})

    def __init__(self) -> None:
        self.routes: list[RouteSpec] = []

    def route(
        self,
        method: str,
        pattern: str,
        *,
        auth: str = "pin",
        halt_guarded: bool = False,
        max_bytes: int = DEFAULT_MAX_BODY_BYTES,
    ) -> Callable[[RouteHandler], RouteHandler]:
        if auth not in self.VALID_AUTH:
            raise ValueError(f"Unsupported auth mode: {auth}")
        m = method.upper().strip()
        regex = re.compile(pattern if pattern.startswith("^") else f"^{pattern}$")

        def decorator(fn: RouteHandler) -> RouteHandler:
            self.routes.append(
                RouteSpec(
                    method=m,
                    pattern=pattern,
                    regex=regex,
                    auth=auth,
                    halt_guarded=bool(halt_guarded),
                    max_bytes=max(1024, int(max_bytes)),
                    handler=fn,
                )
            )
            return fn

        return decorator

    def match(self, method: str, path: str) -> tuple[RouteSpec | None, dict[str, str]]:
        m = method.upper()
        for spec in self.routes:
            if spec.method != m:
                continue
            hit = spec.regex.match(path)
            if hit:
                return spec, {k: v for k, v in hit.groupdict().items() if v is not None}
        return None, {}

    def dispatch(
        self,
        *,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: Any,
        remote_addr: str,
        rfile: Any,
        is_pin_auth: Callable[[], bool],
        is_bridge_auth: Callable[[], bool],
        is_operator_auth: Callable[[], bool],
        is_halted: Callable[[], bool],
        is_https: bool = False,
    ) -> tuple[RouteResponse, bool]:
        """Dispatch request and return (RouteResponse, should_close_connection)."""
        spec, params = self.match(method, path)
        sec_hdrs = build_security_headers(is_https=is_https)

        framing_ok, framing_len = _parse_content_length(headers)
        if not framing_ok:
            return (
                RouteResponse(
                    status=int(HTTPStatus.BAD_REQUEST),
                    payload={"ok": False, "error": "ambiguous_framing"},
                    headers=sec_hdrs,
                ),
                True,
            )

        if spec is None:
            drained = drain_request_body(rfile, headers)
            return (
                RouteResponse(
                    status=int(HTTPStatus.NOT_FOUND),
                    payload={"ok": False, "error": "not_found"},
                    headers=sec_hdrs,
                ),
                not drained,
            )

        # Never bypass auth via Sec-Fetch-Site or Origin headers.
        auth_mode = "public"
        authorized = False
        if spec.auth == "public":
            authorized = True
        elif spec.auth == "pin":
            if is_pin_auth():
                authorized = True
                auth_mode = "pin"
        elif spec.auth == "bridge":
            if is_bridge_auth():
                authorized = True
                auth_mode = "bridge"
        elif spec.auth == "pin_or_bridge":
            if is_pin_auth():
                authorized = True
                auth_mode = "pin"
            elif is_bridge_auth():
                authorized = True
                auth_mode = "bridge"
        elif spec.auth == "operator":
            if is_operator_auth():
                authorized = True
                auth_mode = "operator"

        if not authorized:
            drained = drain_request_body(rfile, headers)
            return (
                RouteResponse(
                    status=int(HTTPStatus.UNAUTHORIZED),
                    payload={"ok": False, "error": "locked", "message": "Authentication required"},
                    headers=sec_hdrs,
                ),
                not drained,
            )

        if spec.halt_guarded:
            try:
                halted = bool(is_halted())
            except Exception:
                halted = True
            if halted:
                drained = drain_request_body(rfile, headers)
                return (
                    RouteResponse(
                        status=423,
                        payload={"ok": False, "error": "system_halted", "message": "System is halted."},
                        headers=sec_hdrs,
                    ),
                    not drained,
                )

        body: dict[str, Any] = {}
        raw_body = b""
        should_close = False
        if method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            length = framing_len
            if length > spec.max_bytes:
                drained = drain_request_body(rfile, headers)
                return (
                    RouteResponse(
                        status=int(HTTPStatus.REQUEST_ENTITY_TOO_LARGE),
                        payload={"ok": False, "error": "payload_too_large", "max_bytes": spec.max_bytes},
                        headers=sec_hdrs,
                    ),
                    not drained,
                )
            if length > 0:
                raw_body = rfile.read(length)
                if len(raw_body) != length:
                    return (
                        RouteResponse(
                            status=int(HTTPStatus.BAD_REQUEST),
                            payload={"ok": False, "error": "incomplete_body"},
                            headers=sec_hdrs,
                        ),
                        True,
                    )
                ctype = (headers.get("Content-Type") or "").lower()
                skip_json = any(
                    tok in ctype
                    for tok in ("multipart/", "application/octet-stream", "image/", "video/")
                )
                if not skip_json:
                    try:
                        parsed = json.loads(raw_body.decode("utf-8"))
                        if not isinstance(parsed, dict):
                            raise InvalidJsonError("JSON object expected")
                        body = parsed
                    except (UnicodeDecodeError, json.JSONDecodeError, InvalidJsonError):
                        return (
                            RouteResponse(
                                status=int(HTTPStatus.BAD_REQUEST),
                                payload={"ok": False, "error": "invalid_json"},
                                headers=sec_hdrs,
                            ),
                            should_close,
                        )

        ctx = RequestContext(
            method=method.upper(),
            path=path,
            query=query,
            params=params,
            headers={k.lower(): str(v) for k, v in (headers.items() if hasattr(headers, "items") else [])},
            client_ip=extract_client_ip(headers, remote_addr),
            auth_mode=auth_mode,
            body=body,
            raw_body=raw_body,
        )

        result = spec.handler(ctx)
        if isinstance(result, RouteResponse):
            resp = result
            resp.headers = [*sec_hdrs, *resp.headers]
            return resp, should_close
        status_code, payload = result
        return RouteResponse(status=int(status_code), payload=payload, headers=sec_hdrs), should_close
