"""Diffuser Power & Wake-on-LAN Hub (loopback powerd client with strict MAC/IP scrubbing).

Security & privacy invariants:
- Reads CAVALIER_POWERD_URL (default http://127.0.0.1:5839, strictly loopback-only) and
  CAVALIER_POWERD_BEARER_FILE in memory only. Never prints or returns bearer tokens.
- Scrubs ALL MAC addresses, broadcast addresses, hostnames/IPs, and private LAN IPs from
  /v1/power/status and /v1/power/audit before returning anything to callers.
- ALWAYS sends force=False on /v1/power/sleep.
- NEVER exposes /v1/power/cold-shutdown.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .db import CavalierDB

DEFAULT_POWERD_URL = "http://127.0.0.1:5839"
NODE_ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
CAPABILITY_RE = re.compile(r"^[a-z0-9._/-]{1,80}$")
IDEM_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,96}$")

THERMAL_WARN_C = 80
THERMAL_HOT_C = 92

_MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6_LOCAL_RE = re.compile(r"\b(?:fe80|fc[0-9a-f]{2}|fd[0-9a-f]{2}):[0-9a-fA-F:]+\b", re.IGNORECASE)
_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]{8,}|(?:api[_-]?key|token|secret|password)\s*[:=]\s*[\"']?[A-Za-z0-9._\-/+=]{6,}[\"']?|sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|hf_[A-Za-z0-9]{12,})"
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(req.full_url, code, "redirect_blocked", headers, fp)


_OPENER = urllib.request.build_opener(_NoRedirectHandler)


def scrub_power_text(value: Any, max_len: int = 240) -> str:
    """Remove MAC addresses, IP addresses, secrets, and typographic dashes."""
    text = str(value or "").replace("\u2014", " - ").replace("\u2013", "-")
    text = _SECRET_RE.sub("[REDACTED]", text)
    text = _MAC_RE.sub("[MAC_REDACTED]", text)
    text = _IPV4_RE.sub("[IP_REDACTED]", text)
    text = _IPV6_LOCAL_RE.sub("[IP_REDACTED]", text)
    return text.strip()[:max_len]


def _is_loopback_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except Exception:
        return False
    if parsed.scheme.lower() != "http":
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _clean_reason(raw: Any) -> str:
    txt = scrub_power_text(raw, max_len=160)
    return txt.strip()


def _normalize_node(raw: Any) -> dict[str, Any] | None:
    """Whitelist strictly safe node fields; drops host, mac, ip, broadcast, addr."""
    if not isinstance(raw, dict):
        return None
    nid = str(raw.get("id") or raw.get("node") or "").strip().lower()
    if not nid or not NODE_ID_RE.match(nid):
        return None
    power_mode = scrub_power_text(raw.get("power_mode") or "unknown", 32).lower()
    state = scrub_power_text(raw.get("state") or "unknown", 32).lower()
    role = scrub_power_text(raw.get("role") or "", 32).lower()
    worker_id = scrub_power_text(raw.get("worker_id") or "", 64) or None
    worker_status = scrub_power_text(raw.get("worker_status") or "", 32) or None

    def _opt_int(v: Any) -> int | None:
        if v is None or v == "":
            return None
        try:
            return max(0, int(v))
        except (TypeError, ValueError):
            return None

    def _opt_temp_c(v: Any) -> float | None:
        if isinstance(v, bool) or v is None or v == "":
            return None
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None
        if not (0.0 < f < 130.0) or f != f:
            return None
        return round(f, 1)

    gpus = [scrub_power_text(g, 80) for g in (raw.get("gpus") or []) if str(g or "").strip()][:8]
    caps = [scrub_power_text(c, 80) for c in (raw.get("cached_capabilities") or []) if str(c or "").strip()][:24]

    wol_capable = power_mode in ("wol_s5", "wol")
    can_wake = wol_capable and state not in ("awake", "waking")
    can_lease = power_mode != "always_on"
    can_sleep = wol_capable and state in ("awake", "idle", "online")

    lease_rem = _opt_int(raw.get("lease_remaining_secs"))
    raw_exp = scrub_power_text(raw.get("lease_expires_at") or "", 40) or None
    if not raw_exp and lease_rem is not None and lease_rem > 0:
        raw_exp = (datetime.now(timezone.utc) + timedelta(seconds=lease_rem)).strftime("%Y-%m-%dT%H:%M:%SZ")

    temp_c = _opt_temp_c(
        raw.get("temp_c")
        if raw.get("temp_c") is not None
        else (raw.get("gpu_temp_c") if raw.get("gpu_temp_c") is not None else raw.get("cpu_temp_c"))
    )

    if state in ("awake", "online", "active", "idle"):
        observed_state = "awake"
    elif state in ("sleeping", "asleep", "off", "s5", "offline", "suspended"):
        observed_state = "sleeping"
    elif state == "waking":
        observed_state = "waking"
    else:
        observed_state = "unknown"

    raw_age = raw.get("sample_age_secs")
    sample_age: float | None = None
    if raw_age is not None and not isinstance(raw_age, bool):
        try:
            fa = float(raw_age)
            if fa == fa and fa >= 0.0:
                sample_age = round(fa, 1)
        except (TypeError, ValueError):
            sample_age = None

    return {
        "id": nid,
        "power_mode": power_mode,
        "state": state,
        "observed_state": observed_state,
        "role": role,
        "worker_id": worker_id,
        "worker_status": worker_status,
        "gpus": gpus,
        "cached_capabilities": caps,
        "running_jobs": _opt_int(raw.get("running_jobs")) or 0,
        "pinned_awake": bool(raw.get("pinned_awake", False)),
        "idle_remaining_secs": _opt_int(raw.get("idle_remaining_secs")),
        "lease_remaining_secs": lease_rem,
        "lease_expires_at": raw_exp,
        "lease_reason": scrub_power_text(raw.get("lease_reason") or "", 160) or None,
        "temp_c": temp_c,
        "sample_age_secs": sample_age,
        "last_wake_reason": scrub_power_text(raw.get("last_wake_reason") or "", 160) or None,
        "last_wake_ts": scrub_power_text(raw.get("last_wake_ts") or "", 40) or None,
        "last_sleep_reason": scrub_power_text(raw.get("last_sleep_reason") or "", 160) or None,
        "can_wake": can_wake,
        "can_lease": can_lease,
        "can_sleep": can_sleep,
    }


def _compute_thermal_guard(
    nodes: list[dict[str, Any]],
    *,
    host_temp_c: float | None = None,
) -> dict[str, Any]:
    """Compute fleet thermal_guard status from scrubbed node temperatures + host package temp."""
    temps: list[float] = []
    if host_temp_c is not None and not isinstance(host_temp_c, bool) and 0.0 < float(host_temp_c) < 130.0:
        temps.append(round(float(host_temp_c), 1))
    for n in nodes:
        t = n.get("temp_c")
        if isinstance(t, (int, float)) and not isinstance(t, bool) and 0.0 < float(t) < 130.0:
            temps.append(round(float(t), 1))
    max_t = max(temps) if temps else None
    if max_t is not None and max_t >= THERMAL_HOT_C:
        status = "hot"
    elif max_t is not None and max_t >= THERMAL_WARN_C:
        status = "warn"
    else:
        status = "ok"
    return {
        "status": status,
        "max_temp_c": max_t,
        "warn_c": THERMAL_WARN_C,
        "hot_c": THERMAL_HOT_C,
    }


def _normalize_idempotency_key(raw: Any, action: str) -> str:
    cand = str(raw or "").strip()
    if cand and IDEM_KEY_RE.match(cand):
        return cand
    return f"cav-pwr-{action}-{secrets.token_hex(4).upper()}"


def _normalize_audit(raw_events: Any, limit: int = 30) -> list[dict[str, Any]]:
    if not isinstance(raw_events, list):
        return []
    out: list[dict[str, Any]] = []
    for ev in raw_events[-limit:]:
        if not isinstance(ev, dict):
            continue
        item: dict[str, Any] = {
            "ts": scrub_power_text(ev.get("ts") or ev.get("timestamp") or "", 40),
            "event": scrub_power_text(ev.get("event") or ev.get("action") or "", 48),
            "node": scrub_power_text(ev.get("node") or "", 32),
            "reason": scrub_power_text(ev.get("reason") or "", 160),
        }
        if ev.get("duration_mins") is not None:
            try:
                item["duration_mins"] = int(ev["duration_mins"])
            except (TypeError, ValueError):
                pass
        out.append(item)
    return list(reversed(out))


class PowerHub:
    """Loopback client to diffuser-powerd with fail-closed validation and scrubbing."""

    def __init__(
        self,
        db: CavalierDB,
        *,
        url: str | None = None,
        bearer_file: Path | str | None = None,
        opener: Any | None = None,
        temp_reader: Callable[[], float | None] | None = None,
    ) -> None:
        self.db = db
        self._url_override = url
        self._bearer_file_override = bearer_file
        self._opener = opener or _OPENER
        self._temp_reader = temp_reader

    def _read_host_temp_c(self) -> float | None:
        if self._temp_reader is not None:
            try:
                return self._temp_reader()
            except Exception:
                return None
        try:
            from .fleet_vitals import _cpu_temp_c
            return _cpu_temp_c()
        except Exception:
            return None

    def _base_url(self) -> str:
        raw = self._url_override if self._url_override is not None else os.environ.get("CAVALIER_POWERD_URL", DEFAULT_POWERD_URL)
        return str(raw or DEFAULT_POWERD_URL).strip().rstrip("/")

    def _read_bearer(self) -> str:
        raw_path = (
            str(self._bearer_file_override)
            if self._bearer_file_override is not None
            else os.environ.get("CAVALIER_POWERD_BEARER_FILE", "").strip()
        )
        if not raw_path:
            return ""
        try:
            p = Path(raw_path).expanduser()
            if p.is_file():
                return p.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        return ""

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        timeout: float = 8.0,
        require_bearer: bool = True,
        idempotency_key: str = "",
    ) -> tuple[int, dict[str, Any]]:
        base = self._base_url()
        if not _is_loopback_url(base):
            return 503, {"ok": False, "error": "powerd_non_loopback_rejected"}
        tok = self._read_bearer()
        if require_bearer and not tok:
            return 503, {"ok": False, "error": "powerd_unconfigured"}
        headers: dict[str, str] = {"Accept": "application/json"}
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw = resp.read(256 * 1024).decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else {}
                return int(getattr(resp, "status", 200)), parsed if isinstance(parsed, dict) else {"data": parsed}
        except urllib.error.HTTPError as exc:
            try:
                err_raw = exc.read(64 * 1024).decode("utf-8", errors="replace")
                parsed_err = json.loads(err_raw) if err_raw.strip() else {}
            except Exception:
                parsed_err = {}
            msg = scrub_power_text(
                (parsed_err.get("error") or parsed_err.get("message") or f"powerd_http_{exc.code}")
                if isinstance(parsed_err, dict)
                else f"powerd_http_{exc.code}",
                160,
            )
            return int(exc.code), {"ok": False, "error": msg}
        except Exception as exc:
            return 503, {"ok": False, "error": f"powerd_offline:{type(exc).__name__}"}

    def get_power_status(self, *, audit_limit: int = 25) -> dict[str, Any]:
        from .fleet_vitals import STALE_SAMPLE_SECS, classify_readiness, compute_fleet_readiness

        code_s, data_s = self._request("GET", "/v1/power/status", timeout=5.0, require_bearer=True)
        host_temp = self._read_host_temp_c()
        if code_s != 200 or not isinstance(data_s, dict) or data_s.get("ok") is False:
            return {
                "ok": True,
                "online": False,
                "blackout_mode": False,
                "nodes": [],
                "audit": [],
                "thermal_guard": _compute_thermal_guard([], host_temp_c=host_temp),
                "readiness": compute_fleet_readiness(nodes=[], host_temp_c=host_temp, sample_age_secs=None),
                "error": scrub_power_text(data_s.get("error") if isinstance(data_s, dict) else "powerd_offline", 120),
            }

        raw_top_age = data_s.get("sample_age_secs")
        top_age: float | None = 0.0
        if raw_top_age is not None and not isinstance(raw_top_age, bool):
            try:
                fa = float(raw_top_age)
                top_age = round(fa, 1) if (fa == fa and fa >= 0.0) else None
            except (TypeError, ValueError):
                top_age = None

        nodes = [n for n in (_normalize_node(x) for x in (data_s.get("nodes") or [])) if n is not None]
        for n in nodes:
            n_age = n["sample_age_secs"] if n["sample_age_secs"] is not None else top_age
            n["sample_age_secs"] = n_age
            n["stale"] = bool(n_age is None or float(n_age) > STALE_SAMPLE_SECS)
            n["readiness"] = classify_readiness(
                observed_state=n["observed_state"],
                temp_c=n["temp_c"],
                sample_age_secs=n_age,
                stale_after_secs=STALE_SAMPLE_SECS,
            )

        code_a, data_a = self._request("GET", "/v1/power/audit", timeout=5.0, require_bearer=True)
        raw_events = (data_a.get("events") if isinstance(data_a, dict) else []) if code_a == 200 else []
        return {
            "ok": True,
            "online": True,
            "blackout_mode": bool(data_s.get("blackout_mode", False)),
            "nodes": nodes,
            "audit": _normalize_audit(raw_events, limit=audit_limit),
            "thermal_guard": _compute_thermal_guard(nodes, host_temp_c=host_temp),
            "readiness": compute_fleet_readiness(nodes=nodes, host_temp_c=host_temp, sample_age_secs=top_age),
            "error": "",
        }

    def get_power_audit(self, limit: int = 30) -> dict[str, Any]:
        code_a, data_a = self._request("GET", "/v1/power/audit", timeout=5.0, require_bearer=True)
        if code_a != 200 or not isinstance(data_a, dict) or data_a.get("ok") is False:
            return {
                "ok": True,
                "online": False,
                "audit": [],
                "error": scrub_power_text(data_a.get("error") if isinstance(data_a, dict) else "powerd_offline", 120),
            }
        return {
            "ok": True,
            "online": True,
            "audit": _normalize_audit(data_a.get("events") or [], limit=max(1, min(100, int(limit or 30)))),
            "error": "",
        }

    def _validate_node_and_reason(self, node: Any, reason: Any) -> tuple[str | None, str | None, str]:
        nid = str(node or "").strip().lower()
        if not NODE_ID_RE.match(nid):
            return None, None, "Invalid node id (expected 1..32 lowercase letters, digits, _ or -)."
        clean_r = _clean_reason(reason)
        if not clean_r:
            return None, None, "Non-empty reason (<=160 chars) is required."
        return nid, clean_r, ""

    def _record_power_receipt(
        self,
        *,
        action: str,
        target: str,
        code: int,
        idempotency_key: str,
        res: dict[str, Any],
    ) -> dict[str, Any]:
        rec_status = "accepted" if code < 400 else ("outcome_unknown" if code == 503 else "rejected")
        return self.db.create_fleet_receipt({
            "status": rec_status,
            "http_status": code,
            "job_id": "",
            "idempotency_key": idempotency_key,
            "capability": target[:96],
            "source": f"power_{action}",
            "reason_scrubbed": "" if code < 400 else scrub_power_text(res.get("error") or f"{action}_failed", 160),
        })

    def wake(
        self,
        *,
        node: str,
        reason: str,
        lease_mins: int | None = None,
        wait: bool = False,
        idempotency_key: str = "",
    ) -> tuple[int, dict[str, Any]]:
        nid, clean_r, err = self._validate_node_and_reason(node, reason)
        if err or not nid or not clean_r:
            return 400, {"ok": False, "error": "invalid_request", "message": err}
        payload: dict[str, Any] = {"node": nid, "reason": clean_r, "wait": bool(wait)}
        if lease_mins is not None and str(lease_mins).strip() != "":
            try:
                lm = int(lease_mins)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "invalid_lease_mins", "message": "lease_mins must be an integer 5..240."}
            if lm < 5 or lm > 240:
                return 400, {"ok": False, "error": "invalid_lease_mins", "message": "lease_mins must be between 5 and 240."}
            payload["lease_mins"] = lm
        idem = _normalize_idempotency_key(idempotency_key, "wake")
        code, res = self._request("POST", "/v1/power/wake", body=payload, timeout=15.0, idempotency_key=idem)
        self.db.log_audit("FLEET_POWER_WAKE", nid, f"http={code} idem={idem} reason={clean_r[:80]}")
        rec = self._record_power_receipt(action="wake", target=nid, code=code, idempotency_key=idem, res=res)
        if code >= 400:
            return code, {
                "ok": False,
                "node": nid,
                "idempotency_key": idem,
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
                "error": scrub_power_text(res.get("error") or "wake_failed", 160),
            }
        return 200, {
            "ok": True,
            "node": nid,
            "action": "wake",
            "reason": clean_r,
            "idempotency_key": idem,
            "receipt_id": rec["receipt_id"],
            "receipt": rec,
            "state": scrub_power_text(res.get("state") or "waking", 32),
            "result": _scrub_shallow_dict(res),
        }

    def wake_for_job(
        self,
        *,
        capability: str,
        vram_gb: float | None = None,
        reason: str = "",
        idempotency_key: str = "",
    ) -> tuple[int, dict[str, Any]]:
        cap = str(capability or "").strip()
        if not CAPABILITY_RE.match(cap):
            return 400, {"ok": False, "error": "invalid_capability", "message": "Capability format is invalid."}
        clean_r = _clean_reason(reason)
        if not clean_r:
            return 400, {"ok": False, "error": "invalid_request", "message": "Non-empty reason (<=160 chars) is required."}
        payload: dict[str, Any] = {"capability": cap, "reason": clean_r}
        if vram_gb is not None and str(vram_gb).strip() != "":
            try:
                vg = float(vram_gb)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "invalid_vram_gb"}
            if vg < 0 or vg > 256:
                return 400, {"ok": False, "error": "invalid_vram_gb"}
            payload["vram_gb"] = vg
        idem = _normalize_idempotency_key(idempotency_key, "wake_for_job")
        code, res = self._request("POST", "/v1/power/wake-for-job", body=payload, timeout=15.0, idempotency_key=idem)
        self.db.log_audit("FLEET_POWER_WAKE_FOR_JOB", cap[:60], f"http={code} idem={idem} reason={clean_r[:80]}")
        rec = self._record_power_receipt(action="wake_for_job", target=cap, code=code, idempotency_key=idem, res=res)
        if code >= 400:
            return code, {
                "ok": False,
                "capability": cap,
                "idempotency_key": idem,
                "error": scrub_power_text(res.get("error") or "wake_for_job_failed", 160),
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
            }
        return 200, {
            "ok": True,
            "capability": cap,
            "action": "wake_for_job",
            "reason": clean_r,
            "idempotency_key": idem,
            "result": _scrub_shallow_dict(res),
            "receipt_id": rec["receipt_id"],
            "receipt": rec,
        }

    def lease(self, *, node: str, mins: int, reason: str, idempotency_key: str = "") -> tuple[int, dict[str, Any]]:
        nid, clean_r, err = self._validate_node_and_reason(node, reason)
        if err or not nid or not clean_r:
            return 400, {"ok": False, "error": "invalid_request", "message": err}
        try:
            lm = int(mins)
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_lease_mins", "message": "mins must be an integer 5..240."}
        if lm < 5 or lm > 240:
            return 400, {"ok": False, "error": "invalid_lease_mins", "message": "mins must be between 5 and 240."}
        payload = {"node": nid, "mins": lm, "duration_mins": lm, "reason": clean_r}
        idem = _normalize_idempotency_key(idempotency_key, "lease")
        code, res = self._request("POST", "/v1/power/lease", body=payload, timeout=10.0, idempotency_key=idem)
        self.db.log_audit("FLEET_POWER_LEASE", nid, f"http={code} mins={lm} idem={idem} reason={clean_r[:80]}")
        rec = self._record_power_receipt(action="lease", target=nid, code=code, idempotency_key=idem, res=res)
        if code >= 400:
            return code, {
                "ok": False,
                "node": nid,
                "idempotency_key": idem,
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
                "error": scrub_power_text(res.get("error") or "lease_failed", 160),
            }
        return 200, {
            "ok": True,
            "node": nid,
            "action": "lease",
            "mins": lm,
            "reason": clean_r,
            "idempotency_key": idem,
            "receipt_id": rec["receipt_id"],
            "receipt": rec,
            "result": _scrub_shallow_dict(res),
        }

    def unpin(self, *, node: str, reason: str, idempotency_key: str = "") -> tuple[int, dict[str, Any]]:
        nid, clean_r, err = self._validate_node_and_reason(node, reason)
        if err or not nid or not clean_r:
            return 400, {"ok": False, "error": "invalid_request", "message": err}
        idem = _normalize_idempotency_key(idempotency_key, "unpin")
        code, res = self._request("POST", "/v1/power/unpin", body={"node": nid, "reason": clean_r}, timeout=10.0, idempotency_key=idem)
        self.db.log_audit("FLEET_POWER_UNPIN", nid, f"http={code} idem={idem} reason={clean_r[:80]}")
        rec = self._record_power_receipt(action="unpin", target=nid, code=code, idempotency_key=idem, res=res)
        if code >= 400:
            return code, {
                "ok": False,
                "node": nid,
                "idempotency_key": idem,
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
                "error": scrub_power_text(res.get("error") or "unpin_failed", 160),
            }
        return 200, {
            "ok": True,
            "node": nid,
            "action": "unpin",
            "reason": clean_r,
            "idempotency_key": idem,
            "receipt_id": rec["receipt_id"],
            "receipt": rec,
            "result": _scrub_shallow_dict(res),
        }

    def sleep(self, *, node: str, reason: str, idempotency_key: str = "") -> tuple[int, dict[str, Any]]:
        nid, clean_r, err = self._validate_node_and_reason(node, reason)
        if err or not nid or not clean_r:
            return 400, {"ok": False, "error": "invalid_request", "message": err}
        # Hard invariant: ALWAYS pass force=False; never force-sleep or cold-shutdown.
        payload = {"node": nid, "reason": clean_r, "force": False}
        idem = _normalize_idempotency_key(idempotency_key, "sleep")
        code, res = self._request("POST", "/v1/power/sleep", body=payload, timeout=15.0, idempotency_key=idem)
        self.db.log_audit("FLEET_POWER_SLEEP", nid, f"http={code} force=False idem={idem} reason={clean_r[:80]}")
        rec = self._record_power_receipt(action="sleep", target=nid, code=code, idempotency_key=idem, res=res)
        if code >= 400:
            return code, {
                "ok": False,
                "node": nid,
                "idempotency_key": idem,
                "receipt_id": rec["receipt_id"],
                "receipt": rec,
                "error": scrub_power_text(res.get("error") or "sleep_failed", 160),
            }
        return 200, {
            "ok": True,
            "node": nid,
            "action": "sleep",
            "force": False,
            "reason": clean_r,
            "idempotency_key": idem,
            "receipt_id": rec["receipt_id"],
            "receipt": rec,
            "result": _scrub_shallow_dict(res),
        }


def _scrub_shallow_dict(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    banned_keys = ("mac", "ip", "broadcast", "addr", "host", "token", "secret", "bearer", "password")
    out: dict[str, Any] = {}
    for k, v in raw.items():
        kl = str(k).lower()
        if any(b in kl for b in banned_keys):
            continue
        if isinstance(v, (int, float, bool)) or v is None:
            out[str(k)] = v
        elif isinstance(v, str):
            out[str(k)] = scrub_power_text(v, 200)
        elif isinstance(v, list):
            out[str(k)] = [scrub_power_text(x, 120) if isinstance(x, str) else x for x in v[:10] if isinstance(x, (str, int, float, bool))]
    return out
