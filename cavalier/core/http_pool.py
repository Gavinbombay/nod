"""Thread-safe loopback HTTP client and bounded parallel fetcher."""

from __future__ import annotations

import concurrent.futures
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

DEFAULT_MAX_BYTES = 2 * 1024 * 1024


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block 3xx redirects so loopback calls never follow SSRF targets."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"redirect_blocked:{code}",
            headers,
            fp,
        )


def _is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    return h in ("127.0.0.1", "::1", "localhost")


def _validate_url(url: str, loopback_only: bool) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, "invalid_scheme"
    if not parsed.hostname:
        return False, "missing_host"
    if loopback_only and not _is_loopback_host(parsed.hostname):
        return False, "non_loopback_host_blocked"
    return True, ""


class LoopbackClient:
    """Thread-safe HTTP client with redirect blocking, timeout, and size caps."""

    def __init__(
        self,
        *,
        default_timeout: float = 10.0,
        max_bytes: int = DEFAULT_MAX_BYTES,
        block_redirects: bool = True,
        loopback_only: bool = True,
    ) -> None:
        self.default_timeout = float(default_timeout)
        self.max_bytes = max(1024, int(max_bytes))
        self.block_redirects = bool(block_redirects)
        self.loopback_only = bool(loopback_only)
        if self.block_redirects:
            self._opener = urllib.request.build_opener(_NoRedirectHandler())
        else:
            self._opener = urllib.request.build_opener()

    def request_json(
        self,
        method: str,
        url: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        max_bytes: int | None = None,
    ) -> tuple[int, Any]:
        ok, err = _validate_url(url, self.loopback_only)
        if not ok:
            return 400, {"ok": False, "error": err}

        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        raw: bytes | None = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"

        cap = max(1024, int(max_bytes or self.max_bytes))
        req = urllib.request.Request(
            url,
            data=raw,
            headers=req_headers,
            method=method.upper(),
        )
        try:
            with self._opener.open(req, timeout=float(timeout or self.default_timeout)) as resp:
                status = int(resp.status)
                data = resp.read(cap + 1)
                if len(data) > cap:
                    return 502, {"ok": False, "error": "response_too_large"}
                if not data:
                    return status, {"ok": True}
                text = data.decode("utf-8", errors="replace")
                try:
                    return status, json.loads(text)
                except json.JSONDecodeError:
                    return status, {"ok": True, "raw": text[:500]}
        except urllib.error.HTTPError as exc:
            code = int(exc.code)
            if 300 <= code < 400 and self.block_redirects:
                return 502, {"ok": False, "error": "redirect_blocked", "status": code}
            try:
                err_data = exc.read(min(cap, 65536)).decode("utf-8", errors="replace")
            except Exception:
                err_data = ""
            try:
                parsed = json.loads(err_data) if err_data else {"error": f"http_{code}"}
            except json.JSONDecodeError:
                parsed = {"error": f"http_{code}", "message": err_data[:400]}
            return code, parsed
        except Exception as exc:
            return 502, {"ok": False, "error": "unreachable", "message": str(exc)[:240]}

    def request_bytes(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        max_bytes: int | None = None,
    ) -> tuple[int, bytes, dict[str, str]]:
        ok, err = _validate_url(url, self.loopback_only)
        if not ok:
            return 400, err.encode("utf-8"), {}
        cap = max(1024, int(max_bytes or self.max_bytes))
        req = urllib.request.Request(url, headers=dict(headers or {}), method=method.upper())
        try:
            with self._opener.open(req, timeout=float(timeout or self.default_timeout)) as resp:
                data = resp.read(cap + 1)
                if len(data) > cap:
                    return 502, b"", {}
                return int(resp.status), data, dict(resp.headers.items())
        except urllib.error.HTTPError as exc:
            return int(exc.code), b"", {}
        except Exception:
            return 502, b"", {}


def parallel_fetch(
    tasks: dict[str, Callable[[], Any]],
    *,
    max_workers: int = 6,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Run independent callables concurrently and preserve partial results."""
    if not tasks:
        return {}
    workers = max(1, min(int(max_workers), len(tasks)))
    results: dict[str, Any] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(fn): key for key, fn in tasks.items()}
        for fut in concurrent.futures.as_completed(future_map, timeout=timeout):
            key = future_map[fut]
            try:
                results[key] = fut.result()
            except Exception as exc:
                results[key] = {"ok": False, "error": "task_failed", "message": str(exc)[:200]}
    for key in tasks:
        results.setdefault(key, {"ok": False, "error": "timeout"})
    return results
