"""Cavalier Console HTTP server built on declarative HttpRouter."""

from __future__ import annotations

import hmac
import http.cookies
import json
import mimetypes
import os
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from ..core.config import CavalierConfig
from ..core.halt import HaltManager
from ..core.metrics import MetricsLogger
from ..core.router import HttpRouter, PinGate, build_security_headers
from .db import CavalierDB
from .hud_director import HudDirector
from .integrations import Integrations
from .nod_bridge import NodBridge
from .routes import register_all_routes
from .routes.auth import COOKIE_NAME


class ConsoleApp:
    """Application container for Cavalier Console."""

    def __init__(
        self,
        config: CavalierConfig | None = None,
        *,
        db: CavalierDB | None = None,
        halt: HaltManager | None = None,
        metrics: MetricsLogger | None = None,
        pin_gate: PinGate | None = None,
    ) -> None:
        self.config = config or CavalierConfig.from_env()
        self.db = db or CavalierDB(self.config.db_path)
        self.halt = halt or HaltManager(db_path=self.config.db_path, halt_file=self.config.halt_file)
        self.metrics = metrics or MetricsLogger(
            self.config.db_path,
            persona=self.config.persona,
            markdown_log_path=self.config.metrics_log_path,
        )
        self.pin_gate = pin_gate or PinGate(self.config.pin_file)
        self.integrations = Integrations(self.config)
        self.nod = NodBridge(self.config)
        self.hud = HudDirector()
        self.router = HttpRouter()
        register_all_routes(self)

    def has_valid_bridge_token(self, remote_addr: str, header_val: str) -> bool:
        if remote_addr not in ("127.0.0.1", "::1"):
            return False
        exp = self.config.read_secret(self.config.bridge_token_file)
        got = (header_val or "").strip()
        return bool(exp and got and hmac.compare_digest(got, exp))

    def has_valid_operator_token(self, remote_addr: str, header_val: str) -> bool:
        if remote_addr not in ("127.0.0.1", "::1"):
            return False
        exp = self.config.read_secret(self.config.operator_token_file)
        got = (header_val or "").strip()
        if got.lower().startswith("bearer "):
            got = got[7:].strip()
        return bool(exp and got and hmac.compare_digest(got, exp))


def _session_cookie_token(headers: Any) -> str | None:
    raw = headers.get("Cookie")
    if not raw:
        return None
    jar = http.cookies.SimpleCookie()
    try:
        jar.load(raw)
    except http.cookies.CookieError:
        return None
    morsel = jar.get(COOKIE_NAME)
    return morsel.value if morsel else None


def _send_file_with_range(
    handler: BaseHTTPRequestHandler,
    target: Path,
    is_https: bool,
    *,
    is_media_download_check: bool = False,
) -> None:
    mime, _ = mimetypes.guess_type(str(target))
    ctype = mime or "application/octet-stream"
    fsize = target.stat().st_size
    sec_hdrs = build_security_headers(is_https=is_https)
    if is_media_download_check:
        is_safe_inline = (
            (ctype.startswith("image/") and ctype != "image/svg+xml")
            or ctype.startswith("video/")
        )
        if not is_safe_inline:
            sec_hdrs.append(("Content-Disposition", "attachment"))
    range_hdr = (handler.headers.get("Range") or "").strip()

    if range_hdr.startswith("bytes="):
        spec = range_hdr[6:].split(",")[0].strip()
        p0, _, p1 = spec.partition("-")
        try:
            start = int(p0) if p0 else 0
            end = int(p1) if p1 else (fsize - 1)
            start = max(0, start)
            end = min(fsize - 1, end)
        except ValueError:
            start, end = 0, fsize - 1
        if start > end or start >= fsize:
            handler.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            for k, v in sec_hdrs:
                handler.send_header(k, v)
            handler.send_header("Content-Range", f"bytes */{fsize}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        length = end - start + 1
        handler.send_response(HTTPStatus.PARTIAL_CONTENT)
        for k, v in sec_hdrs:
            handler.send_header(k, v)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Content-Range", f"bytes {start}-{end}/{fsize}")
        handler.send_header("Content-Length", str(length))
        handler.end_headers()
        if handler.command != "HEAD":
            with target.open("rb") as fh:
                fh.seek(start)
                rem = length
                while rem > 0:
                    chunk = fh.read(min(65536, rem))
                    if not chunk:
                        break
                    handler.wfile.write(chunk)
                    rem -= len(chunk)
        return

    handler.send_response(HTTPStatus.OK)
    for k, v in sec_hdrs:
        handler.send_header(k, v)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(fsize))
    handler.end_headers()
    if handler.command != "HEAD":
        with target.open("rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                handler.wfile.write(chunk)


def create_server(app: ConsoleApp) -> ThreadingHTTPServer:
    host = app.config.mfd_host
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError("Cavalier Console must bind strictly to loopback.")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _is_https(self) -> bool:
            return (self.headers.get("X-Forwarded-Proto") or "").strip().lower() == "https"

        def _serve_media(self, fname: str) -> None:
            tok = _session_cookie_token(self.headers)
            if not app.pin_gate.verify_session_token(tok):
                self._send_json(401, {"ok": False, "error": "locked"}, True)
                return
            clean = urllib.parse.unquote(fname).strip()
            if not clean or "/" in clean or "\\" in clean or ".." in clean:
                self._send_json(400, {"ok": False, "error": "invalid_filename"}, False)
                return
            mdir = app.config.media_dir.resolve()
            leaf = mdir / clean
            try:
                if leaf.is_symlink():
                    self._send_json(404, {"ok": False, "error": "not_found"}, False)
                    return
                target = leaf.resolve()
            except OSError:
                self._send_json(404, {"ok": False, "error": "not_found"}, False)
                return
            if not target.is_relative_to(mdir) or not target.is_file():
                self._send_json(404, {"ok": False, "error": "not_found"}, False)
                return
            _send_file_with_range(self, target, self._is_https(), is_media_download_check=True)

        def _serve_static(self, rel_path: str) -> None:
            if rel_path in ("", "/"):
                rel_path = "index.html"
            clean = rel_path.lstrip("/")
            root = app.config.static_dir.resolve()
            target = (root / clean).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                self._send_json(404, {"ok": False, "error": "not_found"}, False)
                return
            _send_file_with_range(self, target, self._is_https(), is_media_download_check=False)

        def _send_json(self, status: int, payload: Any, close_conn: bool) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            sec_hdrs = build_security_headers(is_https=self._is_https())
            if close_conn:
                self.close_connection = True
            self.send_response(status)
            for k, v in sec_hdrs:
                self.send_header(k, v)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            if close_conn:
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def _dispatch(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if self.command in ("GET", "HEAD") and path.startswith("/api/social/media/"):
                self._serve_media(path[len("/api/social/media/"):])
                return
            if self.command in ("GET", "HEAD") and not path.startswith("/api/"):
                self._serve_static(path)
                return

            qs = parse_qs(parsed.query)
            tok = _session_cookie_token(self.headers)
            bridge_hdr = self.headers.get("X-Cavalier-Bridge-Token") or ""
            auth_hdr = self.headers.get("Authorization") or ""
            resp, should_close = app.router.dispatch(
                method=self.command,
                path=path,
                query=qs,
                headers=self.headers,
                remote_addr=self.client_address[0],
                rfile=self.rfile,
                is_pin_auth=lambda: app.pin_gate.verify_session_token(tok),
                is_bridge_auth=lambda: app.has_valid_bridge_token(self.client_address[0], bridge_hdr),
                is_operator_auth=lambda: app.has_valid_operator_token(self.client_address[0], auth_hdr),
                is_halted=app.halt.is_halted,
                is_https=self._is_https(),
            )
            if resp.is_raw:
                raw = resp.payload if isinstance(resp.payload, bytes) else str(resp.payload).encode("utf-8")
            else:
                raw = json.dumps(resp.payload, ensure_ascii=False).encode("utf-8")
            if should_close:
                self.close_connection = True
            self.send_response(resp.status)
            for k, v in resp.headers:
                self.send_header(k, v)
            self.send_header("Content-Type", resp.content_type)
            self.send_header("Content-Length", str(len(raw)))
            if should_close:
                self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def do_GET(self) -> None:
            self._dispatch()

        def do_HEAD(self) -> None:
            self._dispatch()

        def do_POST(self) -> None:
            self._dispatch()

        def do_PUT(self) -> None:
            self._dispatch()

        def do_PATCH(self) -> None:
            self._dispatch()

        def do_DELETE(self) -> None:
            self._dispatch()

    return ThreadingHTTPServer((host, app.config.mfd_port), Handler)
