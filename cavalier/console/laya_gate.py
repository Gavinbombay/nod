"""v47 Laya Gate: zero-token System-1 pre-filter on the live LAYA 140T decision server.

LAYA 140T serves typed decisions on loopback only:

    POST http://127.0.0.1:5846/v1/decide
    Authorization: Bearer <token from <nod-config-dir>/laya.token>
    {"model": "...", "state": "<text>",
     "questions": {"<name>": {"type": "choice", "instructions": "...",
                               "criteria": {"<label>": "<description>", ...}}}}
 -> {"answers": {"<name>": {"type": "choice", "choice": "<label>",
                             "probabilities": {"<label>": 0.91, ...}}},
     "usage": {"input_tokens": n, "output_tokens": 0, "cost": 0}, "latency_ms": 41.2}

Rules for this module:
  * Loopback only. The base URL is fixed to 127.0.0.1; an override that is not loopback is ignored.
  * Short 2.0s timeout and a thread-safe circuit breaker: after a failure the gate stays quiet for
    a cool-down window, so an offline Laya never adds latency to Scout sweeps.
  * 100% graceful: every public call returns {available, label, confidence, ms} and never raises.
  * The bearer token is read in memory only. It is never logged, returned, or stored.
  * Disabled outright when CAVALIER_LAYA_GATE=0 (the unit tests set this).
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect_blocked", headers, fp)


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler)

LAYA_BASE = "http://127.0.0.1:5846"
DECIDE_PATH = "/v1/decide"
HEALTH_PATH = "/health"
TIMEOUT_SECS = 2.0
COOLDOWN_SECS = 60.0
MAX_STATE_CHARS = 1200
MODEL = "laya-typed-decisions-fp16"

SCOUT_LABELS = ("builder_signal", "casual_chatter", "spam_or_hype")
HUNT_LABELS = ("high_fit_hardware", "watch_only", "skip_noise")

_SCOUT_QUESTION = {
    "type": "choice",
    "instructions": "What kind of X post is this for a local AI homelab builder deciding where to reply?",
    "criteria": {
        "builder_signal": "Authentic local AI, homelab, or engineering build, benchmark, or hands-on question",
        "casual_chatter": "General conversation, opinion, or news with no build detail",
        "spam_or_hype": "Engagement bait, crypto spam, bot roundup, giveaway farming, or empty hype",
    },
}

_HUNT_QUESTION = {
    "type": "choice",
    "instructions": "Is this hardware prospect worth an individual in Newfoundland, Canada acting on?",
    "criteria": {
        "high_fit_hardware": "Hardware challenge or giveaway open to individuals in Canada including Newfoundland",
        "watch_only": "Unconfirmed rules, eligibility unclear, or opens in the future",
        "skip_noise": "Game DLC, US only, company only, student only, or spam",
    },
}

_lock = threading.Lock()
_state: dict[str, Any] = {
    "down_until": 0.0,
    "last_ok_at": 0.0,
    "last_error": "",
    "last_ms": None,
    "calls": 0,
    "failures": 0,
}


def _offline(reason: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {
        "available": False,
        "optional": True,
        "state": "standby",
        "label": None,
        "confidence": None,
        "ms": None,
    }
    if reason:
        out["reason"] = reason
    return out


def enabled() -> bool:
    return os.environ.get("CAVALIER_LAYA_GATE", "1").strip() not in ("0", "false", "off", "no")


def _token_file() -> Path:
    return Path(os.environ.get("CAVALIER_LAYA_TOKEN_FILE", os.environ.get("CAVALIER_LAYA_TOKEN_FILE", "data/config/laya.token")))


def _read_token() -> str:
    try:
        fp = _token_file()
        if fp.is_file():
            tok = fp.read_text(encoding="utf-8").strip()
            if tok and len(tok) < 512 and "\n" not in tok:
                return tok
    except OSError:
        pass
    return ""


def base_url() -> str:
    """Loopback base URL. Overridable via CAVALIER_LAYA_URL (or legacy CAVALIER_LAYA_GATE_URL).
    Non-loopback overrides are ignored so the gate can never leave the box.
    """
    raw = (
        os.environ.get("CAVALIER_LAYA_URL", "").strip()
        or os.environ.get("CAVALIER_LAYA_GATE_URL", "").strip()
    )
    if raw:
        try:
            parts = urllib.parse.urlsplit(raw)
            if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost", "::1") and not parts.username:
                return f"http://{parts.netloc}"
        except ValueError:
            pass
    return LAYA_BASE


def is_laya_health_payload(data: Any) -> bool:
    """Validate that /health explicitly identifies LAYA (rejecting thaladex/mcp bridges on :5842)."""
    if not isinstance(data, dict) or not data.get("ok"):
        return False
    svc = str(data.get("service") or "").strip().lower()
    if svc:
        if "thaladex" in svc or "mcp-bridge" in svc:
            return False
        if "laya" in svc:
            return True
        return False
    model = str(data.get("model") or "").strip().lower()
    if "laya" in model:
        return True
    if "avg_ms" in data and ("device" in data or "inferences" in data):
        return True
    return False


def reset() -> None:
    with _lock:
        _state.update(down_until=0.0, last_ok_at=0.0, last_error="", last_ms=None, calls=0, failures=0)


def _mark_down(reason: str) -> None:
    with _lock:
        _state["down_until"] = time.monotonic() + COOLDOWN_SECS
        _state["last_error"] = reason
        _state["failures"] += 1


def _cooling() -> bool:
    with _lock:
        return time.monotonic() < float(_state["down_until"])


def _post_decide(state_text: str, question_name: str, question: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    tok = _read_token()
    if not tok:
        return None, "token_unavailable"
    payload = {"model": MODEL, "state": state_text, "questions": {question_name: question}}
    req = urllib.request.Request(
        base_url() + DECIDE_PATH,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
    )
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=TIMEOUT_SECS) as resp:
            raw = resp.read(256 * 1024).decode("utf-8", errors="replace")
        data = json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        return None, f"http_{exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, "unreachable"
    except ValueError:
        return None, "bad_json"
    except Exception:
        return None, "error"
    return (data if isinstance(data, dict) else None), ("" if isinstance(data, dict) else "bad_json")


def _decide(state_text: str, question_name: str, question: dict[str, Any], labels: tuple[str, ...]) -> dict[str, Any]:
    if not enabled():
        return _offline("disabled")
    if _cooling():
        return _offline("cooling_down")
    text = " ".join(str(state_text or "").split())[:MAX_STATE_CHARS]
    if not text:
        return _offline("empty")
    t0 = time.monotonic()
    data, err = _post_decide(text, question_name, question)
    ms = int(round((time.monotonic() - t0) * 1000))
    with _lock:
        _state["calls"] += 1
    if data is None:
        _mark_down(err or "unreachable")
        return _offline(err or "unreachable")
    answers = data.get("answers") if isinstance(data.get("answers"), dict) else {}
    ans = answers.get(question_name) if isinstance(answers.get(question_name), dict) else {}
    label = str(ans.get("choice") or "")
    if label not in labels:
        _mark_down("bad_answer")
        return _offline("bad_answer")
    probs = ans.get("probabilities") if isinstance(ans.get("probabilities"), dict) else {}
    try:
        conf = round(max(0.0, min(1.0, float(probs.get(label)))), 3)
    except (TypeError, ValueError):
        conf = None
    with _lock:
        _state["last_ok_at"] = time.time()
        _state["last_ms"] = ms
        _state["last_error"] = ""
        _state["down_until"] = 0.0
    return {"available": True, "label": label, "confidence": conf, "ms": ms}


def classify_scout_post(text: str, handle: str = "") -> dict[str, Any]:
    """3-way System-1 read of one scouted X post. Never raises, never blocks past 2.0s."""
    try:
        who = str(handle or "").strip()[:40]
        body = str(text or "")
        state = f"X post by {who}: {body}" if who else f"X post: {body}"
        return _decide(state, "scout", _SCOUT_QUESTION, SCOUT_LABELS)
    except Exception:
        return _offline("error")


def classify_hunt_lead(title: str, prize: str = "", eligibility: str = "") -> dict[str, Any]:
    """3-way System-1 read of one hardware hunt lead. Never raises, never blocks past 2.0s."""
    try:
        parts = [f"Prospect: {str(title or '').strip()[:200]}"]
        if prize:
            parts.append(f"Prize: {str(prize).strip()[:200]}")
        if eligibility:
            parts.append(f"Eligibility: {str(eligibility).strip()[:300]}")
        return _decide(". ".join(parts), "hunt", _HUNT_QUESTION, HUNT_LABELS)
    except Exception:
        return _offline("error")


def status(probe: bool = False) -> dict[str, Any]:
    """Read-only gate status. With probe=True, ask Laya /health (unauthenticated, 2.0s).
    LAYA is optional: when offline, busy, or unconfigured, return clean state=standby, optional=True.
    """
    with _lock:
        snap = dict(_state)
    is_enabled = enabled()
    out: dict[str, Any] = {
        "enabled": is_enabled,
        "optional": True,
        "state": "standby",
        "endpoint": "loopback /v1/decide",
        "url": base_url(),
        "cooling_down": time.monotonic() < float(snap["down_until"]),
        "last_ms": snap["last_ms"],
        "last_error": snap["last_error"] or None,
        "calls": int(snap["calls"]),
        "failures": int(snap["failures"]),
        "online": None if is_enabled else False,
        "avg_ms": None,
        "device": None,
        "detail": "Optional LAYA local classifier in standby.",
    }
    if not probe or not is_enabled:
        return out
    try:
        with _NO_REDIRECT_OPENER.open(base_url() + HEALTH_PATH, timeout=TIMEOUT_SECS) as resp:
            data = json.loads(resp.read(16 * 1024).decode("utf-8", errors="replace"))
        if is_laya_health_payload(data):
            out["online"] = True
            out["state"] = "online"
            out["detail"] = "LAYA local classifier online."
            try:
                out["avg_ms"] = round(float(data.get("avg_ms") or 0.0), 1)
            except (TypeError, ValueError):
                out["avg_ms"] = None
            dev = str(data.get("device") or "")
            out["device"] = "Intel Arc 140T" if "140T" in dev else ("Laya" if dev else None)
            if isinstance(data.get("inferences"), (int, float)):
                out["inferences"] = int(data["inferences"])
            if data.get("model"):
                out["model"] = str(data["model"])
        else:
            out["online"] = False
            out["state"] = "standby"
            svc = str(data.get("service") or "") if isinstance(data, dict) else ""
            out["last_error"] = "non_laya_service" if svc else "invalid_health_payload"
            out["detail"] = "Non-LAYA service on configured port; running in optional standby."
    except Exception:
        out["online"] = False
        out["state"] = "standby"
        out["detail"] = "LAYA offline or Arc 140T busy; running in optional standby."
    return out
