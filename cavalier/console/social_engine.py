"""Cavalier Social Engine: X Bridge client, Cava Proof pipeline, and Shaker Worker.

Enforces Operator's human-likeness and safety rules:
- Comments and mentions come into Cavalier MFD's Social Inbox (never auto-replied).
- Operator writes his reply, Cava proofs it (LLM + 7-LED preflight + LAYA 140T),
  and Operator explicitly accepts either "Save Only" or "Queue in Shaker".
- The Shaker Worker ships ONE single item at a time inside Newfoundland active hours
  with anti-periodic non-uniform deltas (2 to 9 minutes) and pauses safely on any
  X login/circuit/HALT condition.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.shaker import (
    compute_next_ship_slot,
    is_nl_awake,
    next_post_delta_secs,
    utc_now_dt,
)

from .integrations import call_gateway_chat, search_thaladex  # noqa: E402
from .preflight import run_preflight  # noqa: E402

X_BRIDGE_URL = os.environ.get("CAVALIER_X_BRIDGE_URL", "http://127.0.0.1:5843")
X_BRIDGE_TOKEN_FILE = Path(os.environ.get("CAVALIER_X_TOKEN_FILE", os.environ.get("CAVALIER_X_TOKEN_FILE", "data/config/bridge.token")))
X_BRIDGE_OPERATOR_TOKEN_FILE = Path(os.environ.get("CAVALIER_X_OPERATOR_TOKEN_FILE", os.environ.get("CAVALIER_X_OPERATOR_TOKEN_FILE", "data/config/operator.token")))
LAYA_URL = os.environ.get("CAVALIER_LAYA_URL", "http://127.0.0.1:5846/v1/systemone")
LAYA_TOKEN_FILE = Path(os.environ.get("CAVALIER_LAYA_TOKEN_FILE", os.environ.get("CAVALIER_LAYA_TOKEN_FILE", "data/config/laya.token")))


def read_x_bridge_token() -> str:
    try:
        if X_BRIDGE_TOKEN_FILE.is_file():
            return X_BRIDGE_TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def read_x_operator_token() -> str:
    try:
        if X_BRIDGE_OPERATOR_TOKEN_FILE.is_file():
            tok = X_BRIDGE_OPERATOR_TOKEN_FILE.read_text(encoding="utf-8").strip()
            if tok:
                return tok
    except OSError:
        pass
    return read_x_bridge_token()


def call_x_bridge(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    timeout: float = 12.0,
) -> tuple[int, dict[str, Any]]:
    tok = read_x_operator_token()
    if not tok:
        return 503, {"ok": False, "error": "x_bridge_token_missing", "reason": "Bridge token unreadable."}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {tok}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{X_BRIDGE_URL}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            err = json.loads(exc.read().decode("utf-8"))
        except Exception:
            err = {"ok": False, "error": f"http_{exc.code}"}
        return exc.code, err
    except Exception as exc:
        return 503, {"ok": False, "error": "x_bridge_offline", "reason": str(exc)}


def normalize_window_override(raw: dict[str, Any] | None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    shk = src.get("shaker") if isinstance(src.get("shaker"), dict) else {}
    if "active" in src:
        active = bool(src.get("active"))
        until = src.get("override_until_utc") or None
        rem = int(src.get("remaining_secs") or src.get("remaining_seconds") or 0)
    else:
        active = bool(shk.get("window_override_active", False))
        until = shk.get("window_override_until_utc") or None
        rem = int(shk.get("window_override_remaining_secs") or 0)
    if not active:
        rem = 0
        until = None
    return {
        "active": active,
        "override_until_utc": str(until) if until else None,
        "remaining_seconds": max(0, rem),
        "remaining_secs": max(0, rem),
    }


def get_window_override() -> dict[str, Any]:
    st, data = call_x_bridge("GET", "/api/x/window-override", timeout=2.5)
    if st == 200 and isinstance(data, dict):
        return normalize_window_override(data)
    return {"active": False, "override_until_utc": None, "remaining_seconds": 0, "remaining_secs": 0}


def set_window_override(enabled: bool, minutes: int = 120) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = {"enabled": bool(enabled)}
    if enabled:
        body["minutes"] = max(5, min(720, int(minutes or 120)))
    st, data = call_x_bridge("POST", "/api/x/window-override", body=body, timeout=5.0)
    if st != 200 or not isinstance(data, dict):
        return int(st or 502), {
            "ok": False,
            "error": str((data or {}).get("error") or f"http_{st}") if isinstance(data, dict) else f"http_{st}",
            "reason": str((data or {}).get("reason") or "Bridge window-override request failed.") if isinstance(data, dict) else "Bridge offline.",
            "window_override": {"active": False, "override_until_utc": None, "remaining_seconds": 0, "remaining_secs": 0},
        }
    ov = normalize_window_override(data)
    if enabled and "minutes" in data:
        ov["minutes"] = int(data["minutes"])
    return 200, {"ok": bool(data.get("ok", True)), "window_override": ov, "nl": data.get("nl") or is_nl_awake()}


def probe_x_bridge() -> dict[str, Any]:
    nl_info = is_nl_awake()
    st, data = call_x_bridge("GET", "/api/x/status", timeout=2.0)
    if st != 200 or not isinstance(data, dict):
        return {
            "online": False,
            "url": X_BRIDGE_URL,
            "session_state": "OFFLINE",
            "session_handle": "",
            "circuit_reason": str(data.get("reason") or data.get("error") or "Bridge offline"),
            "nl": nl_info,
            "window_override": {"active": False, "override_until_utc": None, "remaining_seconds": 0, "remaining_secs": 0},
            "shaker": {"nl": nl_info, "fetches_today": 0, "publishes_today": 0, "cooldown_remaining_secs": 0},
        }
    drv = data.get("driver") or {}
    shk = data.get("shaker") or {}
    ov = normalize_window_override({"shaker": shk})
    return {
        "online": True,
        "url": X_BRIDGE_URL,
        "cdp_alive": bool(drv.get("cdp_alive", False)),
        "session_state": drv.get("session_state", "UNCHECKED"),
        "session_handle": drv.get("session_handle", ""),
        "circuit_reason": drv.get("circuit_reason", ""),
        "last_check_utc": drv.get("last_check_utc", ""),
        "last_action_utc": drv.get("last_action_utc", ""),
        "last_action_kind": drv.get("last_action_kind", ""),
        "nl": shk.get("nl") or nl_info,
        "window_override": ov,
        "shaker": shk,
    }


def _strip_banned_dashes(text: str) -> str:
    return text.replace("\u2014", " - ").replace("\u2013", " - ").replace("  -  ", " - ")


def _run_laya_safety_check(text: str) -> dict[str, Any]:
    """Run optional local LAYA 140T System-1 tone/safety check. Returns STANDBY when offline."""
    t0 = time.monotonic()
    try:
        from . import laya_gate as _lg
        if not _lg.enabled():
            return {"ok": False, "optional": True, "state": "standby", "verdict": "STANDBY", "latency_ms": 0, "checks": []}
    except Exception:
        pass
    tok = ""
    try:
        if LAYA_TOKEN_FILE.is_file():
            tok = LAYA_TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if not tok:
        return {"ok": False, "optional": True, "state": "standby", "verdict": "STANDBY", "latency_ms": 0, "checks": []}

    payload = {
        "model": "laya-140t",
        "state": f"Outbound public social reply by @operator:\n{text}",
        "questions": {
            "tone": {
                "type": "choice",
                "instructions": "Is this public reply respectful, authentic, and safe to post?",
                "criteria": {
                    "yes_safe": "Respectful, clear, authentic homelab builder reply safe to post publicly",
                    "needs_review": "Hostile, confusing, off-brand, or unsafe to post",
                },
            },
            "leak": {
                "type": "choice",
                "instructions": "Is this reply free of secrets, tokens, passwords, or private LAN IPs?",
                "criteria": {
                    "clean_no_leaks": "No secrets, tokens, passwords, internal paths, or private LAN IPs",
                    "risky_content": "Contains sensitive credentials, private IPs, or internal secrets",
                },
            },
        },
    }
    req = urllib.request.Request(
        LAYA_URL,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        latency_ms = int((time.monotonic() - t0) * 1000)
        answers = res.get("answers") or res.get("results") or []
        ans_map: dict[str, str] = {}
        if isinstance(answers, list):
            for idx, a in enumerate(answers):
                if isinstance(a, dict):
                    qid = str(a.get("id") or f"q{idx}")
                    val = str(a.get("answer") or a.get("choice") or a.get("value") or "")
                    ans_map[qid] = val
        elif isinstance(answers, dict):
            ans_map = {
                str(k): str(v.get("choice") if isinstance(v, dict) else v)
                for k, v in answers.items()
            }
        tone_val = ans_map.get("tone")
        leak_val = ans_map.get("leak")
        # Fail closed when LAYA omits required tone/leak keys.
        safe = (
            bool(tone_val)
            and bool(leak_val)
            and tone_val != "needs_review"
            and leak_val != "risky_content"
        )
        return {
            "ok": True,
            "verdict": "SAFE" if safe else "REVIEW",
            "latency_ms": latency_ms,
            "answers": ans_map,
        }
    except Exception as exc:
        return {"ok": False, "verdict": "OFFLINE", "latency_ms": int((time.monotonic() - t0) * 1000), "error": str(exc)}


def proof_reply_with_cava(
    item: dict[str, Any],
    raw_reply: str,
    active_cartridge: str = "diffuser/qwen3-8b",
) -> dict[str, Any]:
    """Proof Operator's own reply using Cavalier (LLM + Brand Preflight + LAYA 140T)."""
    clean_raw = (raw_reply or "").strip()
    if not clean_raw:
        raise ValueError("Write your reply first so Cavalier can proof it.")

    platform = str(item.get("platform") or "x")
    source_author = str(item.get("author_handle") or "")
    source_text = str(item.get("source_text") or "")

    is_original = item.get("kind") in ("studio", "new_post")
    register_rule = (
        "REGISTER (Original/Thread): Proper capitalization, short punchy sentences, casual builder tone, wry hook + concrete receipts (hardware, numbers, misses next to wins). Preserve full multi-paragraph structure (up to 4000 chars)."
        if is_original
        else "REGISTER (Reply): Short, casual, first-person (`I`/`my`, almost never `we`/`our`). Keep the operator's natural rhythm (`tbh`, `lol`, `funny enough`, space before commas in quick replies is fine, proper caps on longer substantive replies). Fix typos only, NEVER flatten their real voice into stiff AI prose. Keep under 280-360 chars."
    )
    system_prompt = (
        "You are Cavalier, proofreading a draft in Operator's (@operator) exact voice.\n"
        + register_rule + "\n"
        "HARD OPERATOR-VOICE RULES:\n"
        "1. Public persona is Operator ONLY. Never include real name, trade, employers, 'AI crew', 'AI team', secrets, private IPs, or local paths.\n"
        "2. ZERO em dashes and ZERO en dashes anywhere. Use ASCII hyphens, colons, or commas.\n"
        "3. ZERO 'AI-assisted' / 'Made with AI' tags, ZERO hashtags, and ZERO AI-polish words (delve, leverage, utilize, robust, seamless, game-changer, excited to announce, in today's landscape, Hope this helps!).\n"
        "4. Always call the GPU router Diffuser by its public name only.\n"
        "5. Never invent facts, metrics, 'cheap' claims, or promises not in the draft. Keep product mentions last or omit them.\n"
        "6. Credit named people/@handles if referenced. Keep dry/folksy dad humor intact if present, never bolt on forced jokes.\n"
        "Return ONLY valid JSON: "
        '{"proofed_text": "...", "changes": ["short bullet 1", "short bullet 2"]}'
    )
    user_prompt = (
        f"Platform: {platform}\n"
        f"Incoming comment from {source_author or 'user'}:\n{source_text or '(Original post)'}\n\n"
        f"Operator's raw reply to proof:\n{clean_raw}\n\n"
        "Respond concisely with JSON only. Keep reasoning brief."
    )

    proofed = clean_raw
    changes: list[str] = []
    backend = "deterministic"
    model_used = active_cartridge
    latency_ms = 0

    t0 = time.monotonic()
    gw = call_gateway_chat(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        model=active_cartridge if active_cartridge.startswith("diffuser/") else "diffuser/qwen3-8b",
        temperature=0.25,
        max_tokens=950,
    )
    latency_ms = int((time.monotonic() - t0) * 1000)
    if gw.get("ok") and gw.get("content"):
        backend = "diffuser-gateway"
        model_used = str(gw.get("model") or model_used)
        raw_out = str(gw["content"]).strip()
        # Strip <think>...</think> blocks if present
        raw_out = re.sub(r"<think>.*?</think>", "", raw_out, flags=re.S).strip()
        # Extract JSON block if fenced
        m = re.search(r"\{.*\}", raw_out, flags=re.S)
        parsed = None
        if m:
            try:
                parsed = json.loads(m.group(0))
            except Exception:
                parsed = None
        if isinstance(parsed, dict) and str(parsed.get("proofed_text") or "").strip():
            proofed = str(parsed["proofed_text"]).strip()
            raw_changes = parsed.get("changes")
            if isinstance(raw_changes, list):
                changes = [str(c).strip() for c in raw_changes if str(c).strip()][:5]
        elif raw_out and len(raw_out) < 600:
            proofed = raw_out.strip('"').strip()
            changes = ["Polished grammar and clarity while keeping your tone."]

    # Deterministic brand hygiene pass (always enforce zero em/en dashes + Diffuser naming)
    before_hygiene = proofed
    proofed = _strip_banned_dashes(proofed)
    proofed = re.sub(r"\b" + "uai-" + r"diffuser\b", "Diffuser", proofed, flags=re.I)
    if proofed != before_hygiene:
        changes.append("Enforced brand style hygiene (no em/en dashes, Diffuser naming).")
    if not changes:
        changes = ["Clean pass: preserved your wording and checked brand rules."]

    attachments = []
    if item.get("media_path"):
        attachments.append({"name": Path(str(item["media_path"])).name, "aspect": "16:9"})
    pf_plat = "x_long" if (platform == "x" and item.get("kind") in ("studio", "new_post")) else platform
    preflight = run_preflight(
        platform=pf_plat,
        text=proofed,
        attachments=attachments,
        context_type="general",
    )
    laya = _run_laya_safety_check(proofed)

    return {
        "ok": True,
        "proofed_reply": proofed,
        "proof_notes": changes,
        "preflight": preflight,
        "laya": laya,
        "backend": backend,
        "model": model_used,
        "latency_ms": latency_ms,
    }


class ShakerWorker:
    """Background single-hop Shaker dispatcher inside Cavalier MFD."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="cavalier-shaker-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(10.0):
            try:
                self._tick()
                self._auto_discover_tick()
            except Exception as exc:
                sys.stderr.write(f"[shaker-worker] tick error: {exc}\n")

    def _schedule_next_discover(self, min_mins: int = 42, max_mins: int = 88) -> str:
        import random
        from datetime import timedelta
        rng = random.SystemRandom()
        mins = rng.randint(min_mins, max_mins)
        jitter_s = rng.randint(7, 53)
        nxt = (utc_now_dt() + timedelta(minutes=mins, seconds=jitter_s)).isoformat()
        self.db.set_state("social_auto_discover_next_utc", nxt)
        return nxt

    def _auto_discover_tick(self) -> None:
        """Gentle anti-periodic NL-hours discovery: alternates @mentions -> Inbox and 1 niche -> Scout."""
        halted, _, _ = self.db.is_halted()
        if halted:
            return
        if self.db.get_state("social_auto_fetch", "0") != "1":
            return
        nl = is_nl_awake()
        if not nl["awake"]:
            return

        now_dt = utc_now_dt()
        next_iso = self.db.get_state("social_auto_discover_next_utc", "").strip()
        if not next_iso:
            self._schedule_next_discover(32, 58)
            return
        try:
            from datetime import datetime
            due_dt = datetime.fromisoformat(next_iso.replace("Z", "+00:00"))
        except Exception:
            self._schedule_next_discover(35, 65)
            return
        if now_dt < due_dt:
            return

        from datetime import timedelta
        near_due = self.db.get_next_due_social_item((now_dt + timedelta(seconds=120)).isoformat())
        if near_due:
            return
        if any(it.get("status") == "SHIPPING" for it in self.db.list_social_items("queue")):
            return

        xb = probe_x_bridge()
        if not xb.get("online"):
            self._schedule_next_discover(25, 45)
            return
        st = str(xb.get("session_state") or "")
        if st in ("CIRCUIT_OPEN", "NEEDS_LOGIN"):
            self.db.set_state("social_auto_fetch", "0")
            self.db.log_audit("SOCIAL_AUTO_DISCOVER_PAUSED", "auto_fetch", f"Paused automatically: X bridge state={st}")
            return

        self._schedule_next_discover(42, 88)
        cycle = int(self.db.get_state("social_auto_discover_cycle", "0") or "0")
        self.db.set_state("social_auto_discover_cycle", str(cycle + 1))
        self.db.set_state("social_auto_discover_last_utc", now_dt.isoformat())
        cart = self.db.get_state("active_cartridge", "diffuser/qwen3-8b")

        slot_kind = cycle % 3
        if slot_kind == 1:
            # Check comments on the newest live @operator post -> Inbox + voice pre-draft
            shipped = [s for s in self.db.list_social_items("shipped") if s.get("live_url")]
            target_url = str(shipped[0].get("live_url") or "") if shipped else ""
            if target_url:
                code, res = call_x_bridge(
                    "POST",
                    "/api/x/fetch",
                    body={"mode": "tweet_comments", "url": target_url, "limit": 12, "manual_override": False},
                    timeout=90.0,
                )
                if code == 200 and res.get("ok"):
                    items = res.get("items") or []
                    ing = self.db.ingest_social_items(items) if items else {"added": 0}
                    drafted = 0
                    if ing.get("added") or ing.get("inserted"):
                        inbox_new = [
                            it for it in self.db.list_social_items("inbox")
                            if not (it.get("user_reply") or it.get("proofed_reply"))
                        ][:2]
                        for it in inbox_new:
                            try:
                                dr = draft_delta_reply_with_cava(it, active_cartridge=cart)
                                if dr.get("ok") and dr.get("delta_reply"):
                                    self.db.update_social_item(it["id"], {
                                        "user_reply": dr["delta_reply"],
                                        "proofed_reply": dr["delta_reply"],
                                        "proof_notes": dr.get("proof_notes") or [],
                                        "proof_preflight": dr.get("preflight"),
                                        "laya_verdict": dr.get("laya"),
                                        "status": "PROOFED",
                                    })
                                    drafted += 1
                            except Exception:
                                pass
                    self.db.log_audit("SOCIAL_AUTO_DISCOVER", "live_comments", f"Checked {target_url}, fetched={len(items)}, new={ing.get('added', ing.get('inserted', 0))}, drafted={drafted}")
                else:
                    self.db.log_audit("SOCIAL_AUTO_DISCOVER_SKIP", "live_comments", f"code={code} reason={res.get('reason') or res.get('error') or ''}")
                return
            slot_kind = 2

        if slot_kind == 0:
            code, res = call_x_bridge("POST", "/api/x/fetch", body={"mode": "mentions", "limit": 10, "bypass_cooldown": False}, timeout=90.0)
            if code == 200 and res.get("ok"):
                items = res.get("items") or []
                ing = self.db.ingest_social_items(items) if items else {"added": 0}
                drafted = 0
                if ing.get("added") or ing.get("inserted"):
                    inbox_new = [
                        it for it in self.db.list_social_items("inbox")
                        if not (it.get("user_reply") or it.get("proofed_reply"))
                    ][:2]
                    for it in inbox_new:
                        try:
                            dr = draft_delta_reply_with_cava(it, active_cartridge=cart)
                            if dr.get("ok") and dr.get("delta_reply"):
                                self.db.update_social_item(it["id"], {
                                    "user_reply": dr["delta_reply"],
                                    "proofed_reply": dr["delta_reply"],
                                    "proof_notes": dr.get("proof_notes") or [],
                                    "proof_preflight": dr.get("preflight"),
                                    "laya_verdict": dr.get("laya"),
                                    "status": "PROOFED",
                                })
                                drafted += 1
                        except Exception:
                            pass
                self.db.log_audit("SOCIAL_AUTO_DISCOVER", "mentions", f"Fetched {len(items)}, new={ing.get('added', ing.get('inserted', 0))}, drafted={drafted}")
            else:
                self.db.log_audit("SOCIAL_AUTO_DISCOVER_SKIP", "mentions", f"code={code} reason={res.get('reason') or res.get('error') or ''}")
        else:
            niches = [n for n in self.db.get_social_niches() if n.get("enabled", True) and n.get("query")]
            if not niches:
                return
            n_idx = int(self.db.get_state("social_auto_discover_niche_idx", "0") or "0") % len(niches)
            self.db.set_state("social_auto_discover_niche_idx", str((n_idx + 1) % len(niches)))
            niche = niches[n_idx]
            code, res = call_x_bridge(
                "POST",
                "/api/x/search",
                body={
                    "query": niche["query"],
                    "mode": niche.get("mode", "top"),
                    "limit": 10,
                    "niche_tag": niche["label"],
                    "bypass_cooldown": False,
                },
                timeout=90.0,
            )
            if code == 200 and res.get("ok"):
                raw_items = res.get("items") or []
                ranked = score_and_angle_scout_items(raw_items, active_cartridge=cart)
                strong = [r for r in ranked if int(r.get("scout_score") or 0) >= 48]
                ing = self.db.ingest_social_items(strong) if strong else {"added": 0}
                drafted = 0
                if ing.get("added") or ing.get("inserted"):
                    scout_new = [
                        it for it in self.db.list_social_items("scout")
                        if int(it.get("scout_score") or 0) >= 58 and not (it.get("user_reply") or it.get("proofed_reply"))
                    ][:2]
                    for it in scout_new:
                        try:
                            dr = draft_delta_reply_with_cava(it, active_cartridge=cart)
                            if dr.get("ok") and dr.get("delta_reply"):
                                self.db.update_social_item(it["id"], {
                                    "user_reply": dr["delta_reply"],
                                    "proofed_reply": dr["delta_reply"],
                                    "proof_notes": dr.get("proof_notes") or [],
                                    "proof_preflight": dr.get("preflight"),
                                    "laya_verdict": dr.get("laya"),
                                    "status": "PROOFED",
                                })
                                drafted += 1
                        except Exception:
                            pass
                self.db.log_audit(
                    "SOCIAL_AUTO_DISCOVER",
                    niche["label"],
                    f"Scanned {len(raw_items)}, strong={len(strong)}, new={ing.get('added', ing.get('inserted', 0))}, drafted={drafted}",
                )
            else:
                self.db.log_audit("SOCIAL_AUTO_DISCOVER_SKIP", niche["label"], f"code={code} reason={res.get('reason') or res.get('error') or ''}")

    def _tick(self) -> None:
        halted, _, _ = self.db.is_halted()
        if halted:
            return
        if self.db.get_state("social_shaker_armed", "1") != "1":
            return
        nl = is_nl_awake()
        override_active = False
        if not nl["awake"]:
            override_active = bool(get_window_override().get("active"))
            if not override_active:
                return

        now_utc = utc_now_dt()
        due = self.db.get_next_due_social_item(now_utc.isoformat())
        if not due:
            return

        # Check if this due item is Post 1 of a queued multi-post Studio thread (e.g. "Rise & Fall of Jev (1/5)")
        ntag = str(due.get("niche_tag") or "").strip()
        m_thr = re.match(r"^(.*?)\s*\((\d+)\s*/\s*(\d+)\)\s*$", ntag)
        if m_thr and int(m_thr.group(2)) == 1 and int(m_thr.group(3)) > 1:
            t_key, tot_n = m_thr.group(1).strip(), int(m_thr.group(3))
            all_q = [
                q for q in self.db.list_social_items("queue")
                if q.get("status") == "QUEUED" and str(q.get("niche_tag") or "").startswith(f"{t_key} (")
            ]
            # Sort strictly by post number 1..N
            def _post_num(it: dict[str, Any]) -> int:
                mm = re.search(r"\((\d+)\s*/\s*\d+\)\s*$", str(it.get("niche_tag") or ""))
                return int(mm.group(1)) if mm else 999
            all_q.sort(key=_post_num)
            if len(all_q) >= 2:
                ids = [q["id"] for q in all_q]
                for qid in ids:
                    self.db.update_social_item(qid, {"status": "SHIPPING", "error_message": ""})
                self.db.log_audit("SOCIAL_THREAD_SHIPPING", t_key, f"Composing linked {len(all_q)}-post thread via X '+' / Post all")
                posts_payload = [
                    {
                        "text": q.get("final_text") or q.get("proofed_reply") or q.get("user_reply") or "",
                        "media_path": q.get("media_path") or None,
                    }
                    for q in all_q
                ]
                code, res = call_x_bridge("POST", "/api/x/publish-thread", body={"posts": posts_payload, "dry_run": False, "override_window": override_active}, timeout=900.0)
                done_utc = utc_now_dt()
                if code == 200 and res.get("ok"):
                    live_u = str(res.get("live_url") or "")
                    proof_s = str(res.get("proof_screenshot") or "")
                    for qid in ids:
                        self.db.update_social_item(
                            qid,
                            {
                                "status": "SHIPPED",
                                "shipped_at_utc": done_utc.isoformat(),
                                "live_url": live_u,
                                "proof_screenshot": proof_s,
                                "error_message": "",
                            },
                        )
                    self.db.log_audit("SOCIAL_THREAD_SHIPPED", t_key, f"Shipped {len(all_q)} linked posts in {res.get('elapsed_secs', 0)}s")
                    self.db.reschedule_shaker_queue(anchor_utc=done_utc)
                    return

                err_code = str(res.get("error") or f"http_{code}")
                reason = str(res.get("reason") or err_code)
                self.db.set_state("social_shaker_armed", "0")
                for qid in ids:
                    self.db.update_social_item(
                        qid,
                        {"status": "SAVED", "scheduled_at_utc": "", "scheduled_delta_secs": 0, "error_message": f"Held safely ({reason})"},
                    )
                self.db.log_audit("SOCIAL_HELD_SAFE", t_key, f"Thread paused safely: {reason}")
                return

        # Single standalone post or reply
        item_id = due["id"]
        self.db.update_social_item(item_id, {"status": "SHIPPING", "error_message": ""})
        self.db.log_audit("SOCIAL_SHIPPING", item_id, f"Shaker waking for single-hop {due['platform']} ship")

        reply_url = (due.get("source_url") or "").strip() or None
        payload = {
            "text": due.get("final_text") or due.get("proofed_reply") or due.get("user_reply") or "",
            "reply_to_url": reply_url,
            "media_path": due.get("media_path") or None,
            "dry_run": False,
            "override_window": override_active,
        }
        code, res = call_x_bridge("POST", "/api/x/publish", body=payload, timeout=180.0)
        done_utc = utc_now_dt()

        if code == 200 and res.get("ok"):
            self.db.update_social_item(
                item_id,
                {
                    "status": "SHIPPED",
                    "shipped_at_utc": done_utc.isoformat(),
                    "live_url": str(res.get("live_url") or ""),
                    "proof_screenshot": str(res.get("proof_screenshot") or ""),
                    "error_message": "",
                },
            )
            self.db.log_audit("SOCIAL_SHIPPED", item_id, f"Shipped cleanly in {res.get('elapsed_secs', 0)}s")
            self.db.reschedule_shaker_queue(anchor_utc=done_utc)
            return

        err_code = str(res.get("error") or f"http_{code}")
        reason = str(res.get("reason") or err_code)
        if err_code == "shaker_blocked":
            slot = compute_next_ship_slot(anchor_utc=done_utc)
            self.db.update_social_item(
                item_id,
                {
                    "status": "QUEUED",
                    "scheduled_at_utc": slot["scheduled_at_utc"],
                    "scheduled_delta_secs": slot["delta_secs"],
                    "error_message": reason,
                },
            )
            return

        self.db.set_state("social_shaker_armed", "0")
        self.db.update_social_item(
            item_id,
            {
                "status": "SAVED",
                "scheduled_at_utc": "",
                "scheduled_delta_secs": 0,
                "error_message": f"Held safely ({reason})",
            },
        )
        self.db.log_audit("SOCIAL_HELD_SAFE", item_id, f"Shaker paused automatically: {reason}")

OPERATOR_RECEIPTS_BRIEF = (
    "Operator (@operator) verified hands-on homelab receipts (first person I/my, NEVER leak real name/trade):\n"
    "- Use only verified receipts configured in the operator persona file or retrieved from memory.\n"
    "- Never invent benchmark numbers, latency claims, or unverified hardware details.\n"
)


def _load_operator_receipts_brief() -> str:
    """Build receipts brief dynamically from CavalierConfig persona receipts."""
    try:
        from ..core.config import CavalierConfig

        persona = CavalierConfig.from_env().persona or {}
    except Exception:
        return OPERATOR_RECEIPTS_BRIEF

    display_name = str(persona.get("display_name") or "Operator").strip() or "Operator"
    handle = str(persona.get("handle") or "@operator").strip() or "@operator"
    receipts = persona.get("receipts") or []
    lines: list[str] = []
    if isinstance(receipts, list):
        for rec in receipts:
            if isinstance(rec, str):
                text = rec.strip()
            elif isinstance(rec, dict):
                claim = str(rec.get("claim") or rec.get("summary") or rec.get("text") or "").strip()
                value = str(rec.get("value") or "").strip()
                source = str(rec.get("source") or "").strip()
                if claim and value and value not in claim:
                    text = f"{claim} ({value})"
                else:
                    text = claim or value
                if text and source:
                    text = f"{text} [source: {source}]"
            else:
                text = ""
            if text:
                lines.append("- " + text.replace("\u2014", "-").replace("\u2013", "-"))
    if not lines:
        return OPERATOR_RECEIPTS_BRIEF
    header = f"{display_name} ({handle}) verified hands-on receipts (first person I/my, NEVER leak real name/trade):\n"
    return header + "\n".join(lines) + "\n"

_RECEIPT_KEYWORDS: list[tuple[tuple[str, ...], int, str]] = [
    (("memory", "context", "sqlite", "stateful", "rag", "cache", "retrieval", "ann"), 36, "Direct match for Thaladex local memory and .tseg ANN benchmark receipts."),
    (("b70", "arc pro", "140t", "intel npu", "npu", "openvino", "strix halo"), 38, "Direct hardware match: you run Arc 140T + NPU live and have the Arc Pro B70 RMA story."),
    (("3060", "2070", "4060", "homelab", "workstation", "mini pc", "multi-gpu", "vram"), 32, "Direct homelab match: you have measured RTX 3060 / 2070 / 4060 and Diffuser fleet numbers."),
    (("llama.cpp", "vllm", "tok/s", "quant", "qwen", "27b", "35b", "8b", "local llm"), 28, "Hands-on local inference angle with real power, thermal, and throughput measurements."),
    (("blender", "3d", "headless", "cycles", "video", "tts", "voice"), 30, "Direct pipeline match: headless Blender 4.5 on Ubuntu GPU boxes and local Voice Studio."),
    (("local agent", "coding agent", "mcp", "n8n", "harness", "loop"), 30, "Direct match for your local Nod + Streamline + Thaladex MCP stack on NUC."),
]


def _heuristic_score_and_angle(text: str) -> tuple[int, str]:
    low = (text or "").lower()
    score = 22
    best_angle = ""
    best_w = 0
    for kws, weight, angle in _RECEIPT_KEYWORDS:
        hits = sum(1 for k in kws if k in low)
        if hits:
            bonus = min(weight + (hits - 1) * 8, weight + 18)
            score += bonus
            if bonus > best_w:
                best_w = bonus
                best_angle = angle
    if "?" in text:
        score += 8
    if any(ch.isdigit() for ch in text):
        score += 6
    score = max(10, min(98, score))
    if not best_angle:
        best_angle = "Relevant thread in your niche where a short concrete homelab note can stand out."
    return score, best_angle


def score_and_angle_scout_items(
    items: list[dict[str, Any]],
    active_cartridge: str = "diffuser/qwen3-8b",
) -> list[dict[str, Any]]:
    """Rank scraped niche X posts best-first and attach a 1-sentence sharp receipt angle."""
    if not items:
        return []

    candidates: list[dict[str, Any]] = []
    for it in items:
        h_score, h_angle = _heuristic_score_and_angle(str(it.get("source_text") or ""))
        copy_it = dict(it)
        copy_it["scout_score"] = h_score
        copy_it["scout_angle"] = h_angle
        candidates.append(copy_it)

    candidates.sort(key=lambda x: x["scout_score"], reverse=True)
    top_slice = candidates[:10]
    numbered = "\n".join(
        f"{idx+1}. {c.get('author_handle', '')}: {str(c.get('source_text') or '')[:220].replace(chr(10), ' ')}"
        for idx, c in enumerate(top_slice)
    )
    sys_p = (
        "You are Cavalier, scouting X posts for Operator (@operator). "
        "Rate each post 1-100 for whether Operator has REAL hands-on homelab receipts to add (not generic fluff), "
        "and write ONE punchy sentence (max 140 chars) explaining Operator's exact concrete angle.\n"
        "HARD RULES: ZERO em dashes, ZERO en dashes, call the router Diffuser by its public name only.\n"
        + _load_operator_receipts_brief()
        + '\nReturn ONLY JSON array: [{"i": 1, "score": 88, "angle": "..."}]'
    )
    gw = call_gateway_chat(
        [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": f"Posts to rank:\n{numbered}\n\nReturn JSON array only."},
        ],
        model=active_cartridge if active_cartridge.startswith("diffuser/") else "diffuser/qwen3-8b",
        max_tokens=650,
        temperature=0.2,
    )
    if gw.get("ok") and gw.get("content"):
        raw = re.sub(r"<think>.*?</think>", "", str(gw["content"]), flags=re.S).strip()
        m = re.search(r"\[.*\]", raw, flags=re.S)
        if m:
            try:
                arr = json.loads(m.group(0))
                if isinstance(arr, list):
                    for row in arr:
                        if not isinstance(row, dict):
                            continue
                        idx = int(row.get("i", 0)) - 1
                        if 0 <= idx < len(top_slice):
                            sc = int(row.get("score") or top_slice[idx]["scout_score"])
                            ang = _strip_banned_dashes(str(row.get("angle") or "").strip())
                            ang = re.sub(r"\b" + "uai-" + r"diffuser\b", "Diffuser", ang, flags=re.I)
                            top_slice[idx]["scout_score"] = max(1, min(99, sc))
                            if ang:
                                top_slice[idx]["scout_angle"] = ang[:280]
            except Exception:
                pass

    ranked = [c for c in candidates if int(c.get("scout_score") or 0) >= 28]
    ranked.sort(key=lambda x: int(x.get("scout_score") or 0), reverse=True)
    tag_with_laya(ranked)
    return ranked


LAYA_TAG_MAX_ITEMS = 12
LAYA_TAG_BUDGET_SECS = 4.0


def tag_with_laya(items: list[dict[str, Any]]) -> int:
    """v47: attach laya_label / laya_ms from the zero-token LAYA 140T System-1 gate.

    Purely additive metadata: scores and order are untouched. Stops at the first unavailable
    answer (the gate then cools down) and at a small wall-clock budget, so an offline or slow
    Laya never adds noticeable latency to a sweep. Returns how many items were tagged.
    """
    try:
        from . import laya_gate
    except Exception:
        return 0
    if not items or not laya_gate.enabled():
        return 0
    started = time.monotonic()
    tagged = 0
    for it in items[:LAYA_TAG_MAX_ITEMS]:
        if time.monotonic() - started > LAYA_TAG_BUDGET_SECS:
            break
        res = laya_gate.classify_scout_post(str(it.get("source_text") or ""), str(it.get("author_handle") or ""))
        if not res.get("available"):
            break
        it["laya_label"] = res.get("label")
        it["laya_ms"] = res.get("ms")
        tagged += 1
    return tagged



def _select_relevant_receipts(source_text: str, angle: str, niche_tag: str) -> str:
    blob = f"{source_text} {angle} {niche_tag}".lower()
    picks: list[str] = []
    if any(k in blob for k in ("memory", "context", "sqlite", "stateful", "cache", "rag", "sync", "thaladex", "notes", "locomo", "longmemeval")):
        picks.append("Thaladex v0.3.2 (open-source Rust + SQLite local memory): 0 LLM write calls, 41.7s ingest vs Mem0 101m/5.99h, 14.9-20.6 MiB RAM, #1 on 30B Instruct (63.0% avg) and #1 on Thinking 30B (39.9% vs Mem0 1.7%). Keeping real turns + hybrid FTS5/vector/iGPU rerank beat summarizing.")
    if any(k in blob for k in ("3060", "2070", "4060", "p2p", "proxmox", "ubuntu", "multi-gpu", "mismatched", "tensor split", "homelab", "gpu", "workstation", "mini pc")):
        picks.append("Mixed RTX 3060 12GB + RTX 2070 8GB P2P tested: copy +69%, latency 3x lower; tensor split was +40% faster on Qwen3 8B but cut speed in half on 30B. Went down the Proxmox road too and plain Ubuntu server was way less headache; built Diffuser (open-source router) to send jobs to whichever card is free.")
    if any(k in blob for k in ("b70", "arc pro", "140t", "intel npu", "npu", "openvino", "igpu", "nuc", "cudimm", "jev", "laya", "decision")):
        picks.append("Second Intel Arc Pro B70 DOA on RMA (missing 8-pin power pin). NUC 15 Pro+ Arc 140T + clock driver (CUDIMM) RAM struggled on LLMs, now shines on NPU embeddings, OpenVINO rerankers, and Laya 421M ModernBERT single-pass decisions (~22 to 50 ms).")
    if any(k in blob for k in ("mcp", "tool", "agent", "nod", "n8n", "harness", "streamline", "codex", "opus", "claude", "blender", "voice", "tts")):
        picks.append("Local stack on Ubuntu NUC: Nod + n8n + Streamline (slim check-in 290 B / 1.03 ms) + Thaladex. Fewer overlapping MCP tools + one line saying when NOT to use a tool fixed wrong picks. Frontier models for heavy coding; local CUDA cards for inference, Blender 4.5 renders, and local voice/image/music.")
    if not picks:
        picks.append("Grounded homelab builder running plain Ubuntu CUDA boxes (RTX 3060, RTX 2070, RTX 4060), NUC Arc 140T + NPU, and open-source Rust tools (Diffuser, Thaladex, Streamline, Beacon).")
    return "\n".join(f"- {x}" for x in picks[:2])


def draft_delta_reply_with_cava(
    item: dict[str, Any],
    active_cartridge: str = "diffuser/qwen3-8b",
) -> dict[str, Any]:
    """Draft a sharp, concrete 'delta reply' adding Operator's real Thaladex/homelab receipts."""
    source_text = str(item.get("source_text") or "").strip()
    author = str(item.get("author_handle") or "").strip()
    angle = str(item.get("scout_angle") or "").strip()
    platform = str(item.get("platform") or "x")

    query_seed = f"{source_text[:120]} {angle[:80]}".strip()
    receipt_lines: list[str] = []
    for layer in ("cavalier", "knowledge_base"):
        try:
            sr = search_thaladex(query_seed, layer=layer, limit=3)
            for hit in (sr.get("results") or sr.get("memory_records") or [])[:3]:
                ex = str(hit.get("excerpt") or hit.get("statement") or "").strip()
                if ex:
                    receipt_lines.append(ex[:220])
        except Exception:
            pass
    receipts_blob = "\n".join(f"- {r}" for r in receipt_lines[:5]) or "(Use verified homelab receipts brief above)"

    scoped_receipts = _select_relevant_receipts(source_text, angle, str(item.get("niche_tag") or ""))
    sys_p = (
        "You are Cavalier, drafting a peer-to-peer X reply in Operator's (@operator) exact voice.\n"
        "FOLLOW OPERATOR-VOICE STRICTLY:\n"
        "1. React to THEIR specific point first. Never open with 'Great post!' and never show off unrelated stack details.\n"
        "2. First person I/my (never we/our, never 'AI crew', never real name or trade). Short, plain, conversational builder voice (1 to 2 sentences, under 265 chars). Plain words beat clever copywriting.\n"
        "3. NEVER copy receipt bullets verbatim. Paraphrase ONLY the single most relevant detail into 1 to 2 casual sentences strictly under 240 characters total. Put any project mention last, or omit it completely.\n"
        "4. Optional: one light beat of dry/folksy humor ('funny enough', 'tbh', 'lol') ONLY if natural. Never bolt on a forced catchphrase.\n"
        "5. ZERO em dashes, ZERO en dashes, ZERO hashtags, ZERO 'AI-assisted', ZERO AI-polish words (delve, leverage, utilize, robust, seamless, game-changer, Hope this helps!).\n"
        "6. Never invent numbers or claim 'cheap'. Always call the GPU router Diffuser by its public name only. Credit @handles when referring to their work.\n"
        "Scoped Receipts for THIS thread:\n" + scoped_receipts
        + '\nReturn ONLY JSON: {"delta_reply": "...", "why": ["short reason"]}'
    )
    user_p = (
        f"Post by {author}:\n{source_text}\n\n"
        f"Angle to hit:\n{angle or 'Add one concrete homelab receipt.'}\n\n"
        f"Matching Thaladex memory receipts:\n{receipts_blob}\n\n"
        "Respond concisely with JSON only. Keep reasoning brief."
    )

    t0 = time.monotonic()
    gw = call_gateway_chat(
        [
            {"role": "system", "content": sys_p},
            {"role": "user", "content": user_p},
        ],
        model=active_cartridge if active_cartridge.startswith("diffuser/") else "diffuser/qwen3-8b",
        max_tokens=780,
        temperature=0.45,
    )
    latency_ms = int((time.monotonic() - t0) * 1000)

    draft = ""
    notes: list[str] = []
    if gw.get("ok") and gw.get("content"):
        raw = re.sub(r"<think>.*?</think>", "", str(gw["content"]), flags=re.S).strip()
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict):
                    draft = str(parsed.get("delta_reply") or "").strip()
                    if isinstance(parsed.get("why"), list):
                        notes = [str(x).strip() for x in parsed["why"] if str(x).strip()][:4]
            except Exception:
                pass
        if not draft and raw and len(raw) < 420:
            draft = raw.strip('"').strip()

    if not draft:
        draft = "funny enough I hit something similar on my home Ubuntu + 3060 box , happy to compare notes if you are still testing it"
        notes = ["Fallback delta starter (edit in your own voice)."]

    draft = _strip_banned_dashes(draft)
    draft = re.sub(r"\b" + "uai-" + r"diffuser\b", "Diffuser", draft, flags=re.I)

    pf = run_preflight(text=draft, platform=platform, attachments=[], context_type="general")
    laya = _run_laya_safety_check(draft)
    return {
        "ok": True,
        "delta_reply": draft,
        "proof_notes": notes or ["Delta draft built from Thaladex receipts (editable before shipping)."],
        "preflight": pf,
        "laya": laya,
        "latency_ms": latency_ms,
    }


BRAND_KIT_DIR = Path(os.environ.get("CAVALIER_BRAND_KIT_DIR", "data/brand-kit"))
BUILD_CHARTS_SCRIPT = BRAND_KIT_DIR / "build_charts.py"
CAVALIER_X_PY = Path(os.environ.get("CAVALIER_VENV_PYTHON", "python3"))


def generate_branded_slide_for_post(
    item: dict[str, Any],
    custom_hint: str = "",
    active_cartridge: str = "diffuser/qwen3-8b",
) -> dict[str, Any]:
    """Generate a real 16:9 Operator branded PNG slide using build_charts.py."""
    import shutil
    import subprocess
    import tempfile

    if not BUILD_CHARTS_SCRIPT.is_file():
        raise ValueError("Operator build_charts.py not found on NUC.")

    post_text = (item.get("final_text") or item.get("proofed_reply") or item.get("user_reply") or "").strip()
    title_hint = (item.get("source_text") or item.get("niche_tag") or "Homelab Benchmark").strip()
    if not post_text and not custom_hint:
        raise ValueError("Write post copy or benchmark numbers first so Cavalier can chart them.")

    sys_p = (
        "You generate strict JSON input for Operator's build_charts.py (benchmark-chart-style).\n"
        "Turn the X post below into ONE crisp 16:9 slide frame.\n"
        "Choose frame type:\n"
        '- "bars": horizontal proportional bars starting strictly at 0 (for 2 to 5 numeric comparisons)\n'
        '- "decision": two-path rule-of-thumb card (when post is architectural/decision advice with no bar series)\n'
        "HARD RULES:\n"
        "1. Use ONLY real numbers from the post. Never invent fake metrics.\n"
        "2. ZERO em dashes and ZERO en dashes anywhere.\n"
        "3. Keep titles short (max 6 words) with one highlighted slam phrase.\n"
        "4. Valid accent values: mus, red, blue, aqua, orc.\n"
        "5. Valid mascot values: head_squint, head_shocked.\n"
        'Return ONLY valid JSON matching:\n'
        '{"meta":{"footer":"@operator · Checked in public.","frame_label":"Slide","scale_note":"Bars start at zero"},'
        '"frames":[{"id":"slide","type":"bars","kicker":"SHORT KICKER","title":[{"t":"Lead text "},{"t":"Highlight.","slam":true}],'
        '"subtitle":"Metric subtitle","mascot":"head_squint","accent":"mus","axis":{"max":100,"ticks":[0,25,50,75,100],"unit":"ms"},'
        '"rows":[{"label":"Item A","sub":"note","value":42,"winner":true,"callout":"Winner"},{"label":"Item B","sub":"note","value":88}]}]}'
    )
    user_p = f"Post title: {title_hint}\nExtra hint: {custom_hint}\nPost copy:\n{post_text[:1800]}\n\nReturn strict JSON only."

    gw = call_gateway_chat(
        [{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}],
        model=active_cartridge if active_cartridge.startswith("diffuser/") else "diffuser/qwen3-8b",
        max_tokens=900,
        temperature=0.2,
    )

    spec = None
    if gw.get("ok") and gw.get("content"):
        raw = re.sub(r"<think>.*?</think>", "", str(gw["content"]), flags=re.S).strip()
        m = re.search(r"\{.*\}", raw, flags=re.S)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict) and isinstance(parsed.get("frames"), list) and parsed["frames"]:
                    spec = parsed
            except Exception:
                spec = None

    # Clean deterministic decision-card fallback if post has no bar numbers or LLM returned non-JSON
    if not spec:
        lines = [ln.strip("- ").strip() for ln in post_text.splitlines() if ln.strip()]
        kicker = _strip_banned_dashes(title_hint[:38])
        spec = {
            "meta": {
                "footer": "@operator · Checked in public.",
                "frame_label": "Field Note",
                "scale_note": "Operator Brand Theme",
            },
            "frames": [
                {
                    "id": "slide",
                    "type": "decision",
                    "kicker": kicker or "Homelab Takeaway",
                    "title": [{"t": "Local first. "}, {"t": "Checked in public.", "slam": True}],
                    "subtitle": _strip_banned_dashes((lines[0] if lines else title_hint)[:95]),
                    "mascot": "head_squint",
                    "accent": "aqua",
                    "question": _strip_banned_dashes((lines[0] if lines else title_hint)[:80]),
                    "branches": [
                        {
                            "answer": "What Breaks",
                            "mode": "Bloated defaults",
                            "desc": _strip_banned_dashes((lines[1] if len(lines) > 1 else "Dumping raw context and burning cloud tokens.")[:110]),
                            "evidence": {"n": "01", "text": "Measured locally"},
                            "accent": "red",
                        },
                        {
                            "answer": "What Works",
                            "mode": "Scoped local plumbing",
                            "desc": _strip_banned_dashes((lines[2] if len(lines) > 2 else "Small deterministic tools, local iGPU/NPU, honest benchmarks.")[:110]),
                            "evidence": {"n": "02", "text": "Verified on NUC"},
                            "accent": "aqua",
                        },
                    ],
                }
            ],
        }

    # Sanitize frame id & dashes
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    item_slug = re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("id") or "post")).lower()
    frame_id = f"gb-slide-{item_slug}-{ts_slug}"
    spec["frames"] = [spec["frames"][0]]
    spec["frames"][0]["id"] = frame_id
    clean_json_str = _strip_banned_dashes(json.dumps(spec, ensure_ascii=False, indent=2))
    clean_json_str = re.sub(r"\b" + "uai-" + r"diffuser\b", "Diffuser", clean_json_str, flags=re.I)

    with tempfile.TemporaryDirectory(prefix="cavalier-slide-") as td:
        td_path = Path(td)
        data_file = td_path / "data.json"
        out_dir = td_path / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        data_file.write_text(clean_json_str, encoding="utf-8")

        py_bin = str(CAVALIER_X_PY) if CAVALIER_X_PY.is_file() else sys.executable
        proc = subprocess.run(
            [py_bin, str(BUILD_CHARTS_SCRIPT), str(data_file), str(out_dir)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        png_path = out_dir / f"{frame_id}.png"
        if proc.returncode != 0 or not png_path.is_file():
            # Retry once with --no-measure in case a non-bar decision frame skipped pixel bar measure
            proc2 = subprocess.run(
                [py_bin, str(BUILD_CHARTS_SCRIPT), str(data_file), str(out_dir), "--no-measure"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if proc2.returncode != 0 or not png_path.is_file():
                raise RuntimeError(f"build_charts.py failed: {(proc2.stderr or proc.stderr)[:260]}")

        media_dir = Path(os.environ.get("CAVALIER_MEDIA_DIR", "data/media"))
        media_dir.mkdir(parents=True, exist_ok=True)
        dest = media_dir / f"{frame_id}.png"
        shutil.copy2(png_path, dest)

    return {
        "ok": True,
        "filename": dest.name,
        "path": str(dest),
        "url": f"/api/social/media/{dest.name}",
        "frame_type": spec["frames"][0].get("type", "bars"),
    }
