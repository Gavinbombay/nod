"""Cavalier v1.1 Automations Hub: GitHub heartbeats, living dossiers, byte-bound approval, and replay rules.

Design principles:
- Quiet heartbeats earn every interruption: deduped pulses log SURFACED, NO_REPLY, or ERROR.
- Living dossiers (CASE-<hex>) store bounded 3-pass investigation evidence, temporal diffs,
  10-check preflight results, and byte-bound SHA-256 approval digests.
- Approval verifies exact SHA-256 digest (409 on stale/modified) and 10-check preflight (409).
- Default dispatch_live=False marks APPROVED_STAGED with zero outbound post/comment.
- Learned rules start PROPOSED and require a deterministic Replay Backtest before ACTIVE (409).
- Background loop runs ONLY when CAVALIER_ENABLE_AUTOMATION_LOOP=1 AND
  CAVALIER_DISABLE_BACKGROUND_WORKERS is not set.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import threading
import time
from typing import Any, Callable

from ..core.config import load_persona, persona_github_owner
from ..core.investigator import (
    compute_approval_digest,
    run_investigation,
    validate_investigation_url,
)
from ..core.preflight import run_preflight
from .db import CavalierDB, utc_now
from .evidence_composer import scrub_evidence_text, scrub_pr_checklist

_RULE_STATUSES = ("PROPOSED", "ACTIVE", "RETIRED")
_LIVE_DISPATCH_FLAG = "CAVALIER_ENABLE_LIVE_AUTOMATION_DISPATCH"
_SIM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _strip_dashes(text: str) -> str:
    return (text or "").replace("\u2014", " - ").replace("\u2013", "-")


def _pattern_matches(pattern: str, text: str) -> bool:
    pat = str(pattern or "").strip()
    hay = str(text or "")
    if not pat or not hay:
        return False
    if pat.startswith("re:"):
        raw_rx = pat[3:].strip()
        if not raw_rx or len(raw_rx) > 120:
            return False
        try:
            return bool(re.search(raw_rx, hay, re.IGNORECASE))
        except re.error:
            return raw_rx.lower() in hay.lower()
    return pat.lower() in hay.lower()


def _dedupe_key(runbook_id: str, source_url: str, source_updated_at: str) -> str:
    raw = f"{runbook_id}|{source_url}|{source_updated_at}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class AutomationsHub:
    """Orchestrates runbooks, quiet pulses, living dossiers, byte-bound approval, and replay rules."""

    def __init__(
        self,
        db: CavalierDB,
        *,
        github_probe: Callable[..., dict[str, Any]] | None = None,
        memory_probe: Callable[[str], list[str]] | None = None,
        streamline_probe: Callable[[], dict[str, Any]] | None = None,
        fleet_probe: Callable[[], dict[str, Any]] | None = None,
        llm_caller: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.db = db
        self._github_probe = github_probe
        self._memory_probe = memory_probe
        self._streamline_probe = streamline_probe
        self._fleet_probe = fleet_probe
        self._llm_caller = llm_caller

    # ---- Default read-only probes ----
    def _default_github_probe(
        self,
        *,
        repo: str,
        number: int | None = None,
        kind: str = "issue",
        query: str = "",
    ) -> dict[str, Any]:
        if self._github_probe is not None:
            return self._github_probe(repo=repo, number=number, kind=kind, query=query)
        try:
            from .social_engine import call_x_bridge

            code, data = call_x_bridge(
                "POST",
                "/api/github/investigate",
                body={"repo": repo, "number": number, "kind": kind, "query": query},
                timeout=20.0,
            )
            if code == 200 and isinstance(data, dict):
                return data
        except Exception:
            pass
        try:
            from ..bridge.github_tools import github_investigate_target

            return github_investigate_target(repo=repo, number=number, kind=kind, query=query)
        except Exception as exc:
            return {"ok": False, "error": f"github_probe_unavailable: {type(exc).__name__}"}

    def _default_x_context_probe(self, target_url: str) -> dict[str, Any]:
        norm = target_url.split("?")[0].rstrip("/")
        for it in self.db.list_social_items()[:120]:
            src = str(it.get("source_url") or "").split("?")[0].rstrip("/")
            if src and src == norm:
                return {
                    "ok": True,
                    "source_text": str(it.get("source_text") or ""),
                    "author_handle": str(it.get("author_handle") or ""),
                    "updated_at": str(it.get("updated_at") or it.get("created_at") or ""),
                    "status": str(it.get("status") or ""),
                }
        return {"ok": False, "summary": "x_context_not_cached"}

    def _default_memory_probe(self, query: str) -> list[str]:
        if self._memory_probe is not None:
            return self._memory_probe(query)
        try:
            from .integrations import search_thaladex

            sr = search_thaladex(query, layer="cavalier", limit=3)
            hits: list[str] = []
            for row in (sr.get("results") or sr.get("memory_records") or [])[:3]:
                if isinstance(row, dict):
                    ex = str(row.get("excerpt") or row.get("statement") or "").strip()
                    if ex:
                        hits.append(ex[:200])
            return hits
        except Exception:
            return []

    def _default_streamline_probe(self) -> dict[str, Any]:
        if self._streamline_probe is not None:
            return self._streamline_probe()
        try:
            from .integrations import get_streamline_snapshot

            snap = get_streamline_snapshot(force=False)
            if isinstance(snap, dict):
                return {"ok": bool(snap.get("online")), "summary": f"projects={len(snap.get('projects') or [])}"}
        except Exception:
            pass
        return {"ok": False, "summary": "streamline_unavailable"}

    def _default_fleet_probe(self) -> dict[str, Any]:
        if self._fleet_probe is not None:
            return self._fleet_probe()
        try:
            from .fleet_vitals import get_fleet_vitals

            fv = get_fleet_vitals(force=False)
            if isinstance(fv, dict):
                return {"ok": True, "summary": f"gpus={len(fv.get('gpus') or [])}"}
        except Exception:
            pass
        return {"ok": False, "summary": "fleet_unavailable"}

    def _build_probes(self) -> dict[str, Callable[..., Any]]:
        return {
            "github": self._default_github_probe,
            "x_context": self._default_x_context_probe,
            "memory": self._default_memory_probe,
            "streamline": self._default_streamline_probe,
            "fleet": self._default_fleet_probe,
        }

    # ---- Overview & Runbooks ----
    def overview(self) -> dict[str, Any]:
        halted, halt_reason, _ = self.db.is_halted()
        return {
            "ok": True,
            "runbooks": self.db.list_runbooks(),
            "pulses": self.db.list_pulses(limit=40),
            "cases": self.db.list_cases(limit=50),
            "rules": self.db.list_rules(limit=100),
            "kpis": self.db.automations_kpis(),
            "halt_active": halted,
            "halt_reason": halt_reason,
        }

    def upsert_runbook(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not isinstance(payload, dict):
            return 400, {"ok": False, "error": "invalid_runbook"}
        rb = self.db.upsert_runbook(payload)
        self.db.log_audit("AUTOMATION_RUNBOOK_UPSERT", rb["id"], f"surface={rb['surface']} enabled={rb['enabled']}")
        return 200, {"ok": True, "runbook": rb}

    def simulate_runbook(
        self,
        runbook_id: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Zero-write Heartbeat Dry-Run Simulator & Approval Digest Diff (R7-C Fork A).

        Strictly read-only: ZERO SQLite writes (never touches automation_pulses,
        investigation_cases, automation_runbooks, or audit_log) and ZERO outbound calls.
        """
        t0 = time.monotonic()
        rb_id = str(runbook_id or "").strip()
        if not rb_id or not _SIM_ID_RE.match(rb_id):
            return 400, {"ok": False, "error": "invalid_runbook_id"}

        rb = self.db.get_runbook(rb_id)
        if rb is None:
            return 404, {"ok": False, "error": "runbook_not_found"}

        body = payload if isinstance(payload, dict) else {}
        try:
            lim = max(1, min(20, int(body.get("max_items") or 5)))
        except (TypeError, ValueError):
            lim = 5

        case_id_arg = str(body.get("case_id") or "").strip()
        explicit_case: dict[str, Any] | None = None
        if case_id_arg:
            if not _SIM_ID_RE.match(case_id_arg):
                return 400, {"ok": False, "error": "invalid_case_id"}
            explicit_case = self.db.get_case(case_id_arg)
            if explicit_case is None:
                return 404, {"ok": False, "error": "case_not_found"}

        cand_url_arg = str(body.get("candidate_url") or "").strip()
        cand_draft_arg = str(body.get("candidate_draft") or "").strip()
        surface = str(rb.get("surface") or "github").strip().lower()

        def _existing_digest(case_obj: dict[str, Any] | None) -> tuple[dict[str, str], str]:
            if not case_obj:
                return (
                    {"target_kind": "", "target_url": "", "status": "", "verdict": "", "draft_text": ""},
                    "",
                )
            st_map = {
                "target_kind": str(case_obj.get("target_kind") or ""),
                "target_url": str(case_obj.get("target_url") or ""),
                "status": str(case_obj.get("status") or ""),
                "verdict": str(case_obj.get("verdict") or ""),
                "draft_text": scrub_evidence_text(case_obj.get("draft_text") or "", 1200),
            }
            ex_dig = str(case_obj.get("approval_digest") or "").strip().lower()
            if len(ex_dig) == 64 and all(c in "0123456789abcdef" for c in ex_dig):
                return st_map, ex_dig
            dig = compute_approval_digest(
                st_map["target_kind"],
                st_map["target_url"],
                str(case_obj.get("source_updated_at") or case_obj.get("updated_at") or ""),
                st_map["draft_text"],
            )
            return st_map, dig

        trace: list[dict[str, Any]] = []
        halted, halt_reason, _ = self.db.is_halted()
        if halted:
            _, dig_before = _existing_digest(explicit_case)
            trace.append({
                "step": 1,
                "target": rb_id,
                "rule": "halt_gate",
                "verdict": "INTERRUPTED_HALT",
                "outcome": "interrupted",
                "reason": scrub_evidence_text(halt_reason or "halt_active", 160),
            })
            return 200, {
                "ok": True,
                "simulated": True,
                "zero_writes": True,
                "runbook_id": rb_id,
                "surface": surface,
                "outcome": "interrupted",
                "trace": trace,
                "digest_before": dig_before,
                "digest_after": dig_before,
                "changed_fields": [],
                "elapsed_ms": int(round((time.monotonic() - t0) * 1000)),
            }

        if not rb.get("enabled"):
            _, dig_before = _existing_digest(explicit_case)
            trace.append({
                "step": 1,
                "target": rb_id,
                "rule": "runbook_disabled",
                "verdict": "NO_REPLY_STAY_SILENT",
                "outcome": "quiet_no_reply",
                "reason": "runbook_disabled",
            })
            return 200, {
                "ok": True,
                "simulated": True,
                "zero_writes": True,
                "runbook_id": rb_id,
                "surface": surface,
                "outcome": "quiet_no_reply",
                "trace": trace,
                "digest_before": dig_before,
                "digest_after": dig_before,
                "changed_fields": [],
                "elapsed_ms": int(round((time.monotonic() - t0) * 1000)),
            }

        # Collect candidates strictly read-only from local SQLite + optional caller candidate.
        candidates: list[dict[str, Any]] = []
        if cand_url_arg:
            candidates.append({
                "source_url": cand_url_arg,
                "source_updated_at": str(body.get("source_updated_at") or ""),
                "text": str(body.get("candidate_text") or cand_draft_arg or ""),
            })
        elif explicit_case is not None and str(explicit_case.get("target_url") or "").strip():
            candidates.append({
                "source_url": str(explicit_case.get("target_url") or "").strip(),
                "source_updated_at": str(explicit_case.get("source_updated_at") or explicit_case.get("updated_at") or ""),
                "text": str(explicit_case.get("draft_text") or cand_draft_arg or ""),
            })
        elif surface == "x":
            for it in self.db.list_social_items()[:60]:
                if str(it.get("status") or "").upper() in ("INBOX", "SCOUT", "DRAFTING"):
                    src_url = str(it.get("source_url") or "").strip()
                    if src_url:
                        candidates.append({
                            "source_url": src_url,
                            "source_updated_at": str(it.get("updated_at") or it.get("created_at") or ""),
                            "text": str(it.get("source_text") or ""),
                        })
                    if len(candidates) >= lim:
                        break
        else:
            for cm in self.db.list_comms("PENDING"):
                if str(cm.get("platform") or "").lower() == "github":
                    src_url = str(cm.get("source_ref") or "").strip()
                    if src_url:
                        candidates.append({
                            "source_url": src_url,
                            "source_updated_at": str(cm.get("updated_at") or cm.get("created_at") or ""),
                            "text": f"{cm.get('source_title') or ''} {cm.get('source_body') or ''}".strip(),
                        })
                    if len(candidates) >= lim:
                        break

        all_cases = self.db.list_cases(limit=100)
        cases_by_url: dict[str, dict[str, Any]] = {}
        for c in all_cases:
            u = str(c.get("target_url") or "").strip().rstrip("/").lower()
            if u and u not in cases_by_url:
                cases_by_url[u] = c

        overall_outcome = "quiet_no_reply"
        primary_case: dict[str, Any] | None = explicit_case
        staged_candidate: dict[str, Any] | None = None

        if not candidates:
            trace.append({
                "step": 1,
                "target": rb_id,
                "rule": "quiet_heartbeat",
                "verdict": "NO_REPLY_STAY_SILENT",
                "outcome": "quiet_no_reply",
                "reason": "no_unanswered_items_earning_interruption",
            })
        else:
            for idx, cand in enumerate(candidates[:lim], 1):
                src_url = str(cand.get("source_url") or "").strip()
                norm_u = src_url.rstrip("/").lower()
                text_clean = scrub_evidence_text(cand.get("text") or "", 400)
                matched_case = explicit_case or cases_by_url.get(norm_u)
                if primary_case is None and matched_case is not None:
                    primary_case = matched_case

                matched_rule = self._matching_active_rule(surface, text_clean)
                if matched_rule and matched_rule.get("action_bias") == "NO_REPLY_STAY_SILENT":
                    trace.append({
                        "step": idx,
                        "target": scrub_evidence_text(src_url, 180),
                        "rule": str(matched_rule["id"]),
                        "verdict": "NO_REPLY_STAY_SILENT",
                        "outcome": "quiet_no_reply",
                        "reason": f"filtered_by_active_rule:{matched_rule['id']}",
                    })
                    continue

                try:
                    url_info = validate_investigation_url(src_url)
                except ValueError:
                    trace.append({
                        "step": idx,
                        "target": scrub_evidence_text(src_url, 180),
                        "rule": "ssrf_allowlist",
                        "verdict": "NO_REPLY_STAY_SILENT",
                        "outcome": "quiet_no_reply",
                        "reason": "url_not_in_allowlist",
                    })
                    continue

                if matched_case is not None and (
                    str(matched_case.get("verdict") or "").upper() == "NO_REPLY_STAY_SILENT"
                    or str(matched_case.get("status") or "").upper() in ("CLOSED", "ARCHIVED", "APPROVED_STAGED", "SHIPPED")
                ):
                    trace.append({
                        "step": idx,
                        "target": scrub_evidence_text(url_info["target_url"], 180),
                        "rule": "existing_case_state",
                        "verdict": "NO_REPLY_STAY_SILENT",
                        "outcome": "quiet_no_reply",
                        "reason": "existing_case_settled_or_no_reply",
                    })
                    continue

                overall_outcome = "would_stage"
                if staged_candidate is None:
                    staged_candidate = {
                        "target_kind": str(url_info.get("target_kind") or ("x_status" if surface == "x" else "github_issue")),
                        "target_url": str(url_info.get("target_url") or src_url),
                        "source_updated_at": str(cand.get("source_updated_at") or ""),
                        "text": text_clean,
                        "matched_case": matched_case,
                    }
                trace.append({
                    "step": idx,
                    "target": scrub_evidence_text(url_info["target_url"], 180),
                    "rule": rb_id,
                    "verdict": "REPLY_WITH_RECEIPTS",
                    "outcome": "would_stage",
                    "reason": "unanswered_candidate_would_stage",
                })

        before_map, digest_before = _existing_digest(
            staged_candidate["matched_case"] if (staged_candidate and staged_candidate.get("matched_case")) else primary_case
        )
        if overall_outcome == "would_stage" and staged_candidate is not None:
            sim_draft = scrub_evidence_text(
                cand_draft_arg or f"Simulated receipt reply for {staged_candidate['target_url']}: {staged_candidate['text'][:160]}",
                1200,
            )
            after_map = {
                "target_kind": staged_candidate["target_kind"],
                "target_url": staged_candidate["target_url"],
                "status": "STAGED",
                "verdict": "REPLY_WITH_RECEIPTS",
                "draft_text": sim_draft,
            }
            digest_after = compute_approval_digest(
                after_map["target_kind"],
                after_map["target_url"],
                staged_candidate["source_updated_at"],
                after_map["draft_text"],
            )
            changed_fields = sorted(k for k in after_map if after_map[k] != before_map.get(k, ""))
        else:
            digest_after = digest_before
            changed_fields = []

        return 200, {
            "ok": True,
            "simulated": True,
            "zero_writes": True,
            "runbook_id": rb_id,
            "surface": surface,
            "outcome": overall_outcome,
            "trace": trace,
            "digest_before": digest_before,
            "digest_after": digest_after,
            "changed_fields": changed_fields,
            "elapsed_ms": int(round((time.monotonic() - t0) * 1000)),
        }

    # ---- Quiet Heartbeat Pulse ----
    def _matching_active_rule(self, surface: str, text: str) -> dict[str, Any] | None:
        for rule in self.db.list_rules(status="ACTIVE"):
            scope = str(rule.get("scope") or "all").lower()
            if scope not in ("all", surface):
                continue
            if _pattern_matches(rule.get("trigger_pattern") or "", text):
                return rule
        return None

    def run_pulse(
        self,
        *,
        runbook_id: str | None = None,
        dry_run: bool = True,
        max_items: int = 5,
    ) -> tuple[int, dict[str, Any]]:
        lim = max(1, min(20, int(max_items or 5)))
        if runbook_id:
            rb = self.db.get_runbook(runbook_id)
            if rb is None:
                return 404, {"ok": False, "error": "runbook_not_found"}
            targets = [rb]
        else:
            targets = [r for r in self.db.list_runbooks() if r.get("enabled")]

        pulses_out: list[dict[str, Any]] = []
        surfaced = 0
        no_reply = 0
        deduped = 0

        if dry_run:
            # Astra Fork A polish: dry_run=True routes cleanly through zero-write simulate_runbook().
            simulations: list[dict[str, Any]] = []
            for rb in targets:
                rb_id = rb["id"]
                _, sim = self.simulate_runbook(rb_id, {"max_items": lim})
                simulations.append(sim)
                for step in (sim.get("trace") or []):
                    is_stage = step.get("outcome") == "would_stage"
                    out_label = "SURFACED" if is_stage else "NO_REPLY"
                    if is_stage:
                        surfaced += 1
                    else:
                        no_reply += 1
                    pulses_out.append({
                        "id": f"SIM-{rb_id[:12]}-{step.get('step', 1)}",
                        "runbook_id": rb_id,
                        "outcome": out_label,
                        "reason": str(step.get("reason") or ""),
                        "source_url": str(step.get("target") or "") if str(step.get("target") or "").startswith("http") else "",
                        "case_id": "",
                        "deduped": False,
                        "simulated": True,
                        "meta": {"dry_run": True, "zero_writes": True, "rule": str(step.get("rule") or "")},
                    })
            return 200, {
                "ok": True,
                "dry_run": True,
                "zero_writes": True,
                "surfaced": surfaced,
                "no_reply": no_reply,
                "deduped": 0,
                "pulses": pulses_out,
                "simulations": simulations,
            }

        for rb in targets:
            rb_id = rb["id"]
            surface = rb["surface"]
            candidates: list[dict[str, Any]] = []

            if surface == "x":
                for it in self.db.list_social_items()[:60]:
                    if str(it.get("status") or "").upper() in ("INBOX", "SCOUT", "DRAFTING"):
                        src_url = str(it.get("source_url") or "").strip()
                        if src_url:
                            candidates.append({
                                "source_url": src_url,
                                "source_updated_at": str(it.get("updated_at") or it.get("created_at") or ""),
                                "text": str(it.get("source_text") or ""),
                                "already_answered": False,
                            })
                        if len(candidates) >= lim:
                            break
            else:
                # GitHub surface: inspect pending local GitHub comms items (strictly read-only, zero outbound spam)
                for cm in self.db.list_comms("PENDING"):
                    if str(cm.get("platform") or "").lower() == "github":
                        src_url = str(cm.get("source_ref") or "").strip()
                        if src_url:
                            candidates.append({
                                "source_url": src_url,
                                "source_updated_at": str(cm.get("updated_at") or cm.get("created_at") or ""),
                                "text": f"{cm.get('source_title') or ''} {cm.get('source_body') or ''}".strip(),
                                "already_answered": False,
                            })
                        if len(candidates) >= lim:
                            break

            if not candidates:
                bucket = utc_now()[:13]  # hourly bucket avoids infinite identical empty pulse spam
                dkey = _dedupe_key(rb_id, f"idle:{surface}", bucket)
                pulse, inserted = self.db.record_pulse(
                    runbook_id=rb_id,
                    dedupe_key=dkey,
                    outcome="NO_REPLY",
                    reason="no_unanswered_items_earning_interruption",
                    source_url="",
                    meta={"dry_run": bool(dry_run)},
                )
                self.db.touch_runbook_pulse(rb_id, "NO_REPLY")
                pulses_out.append({**pulse, "deduped": not inserted})
                if inserted:
                    no_reply += 1
                else:
                    deduped += 1
                continue

            rb_last_outcome = "NO_REPLY"
            for cand in candidates[:lim]:
                src_url = cand["source_url"]
                upd = cand["source_updated_at"]
                dkey = _dedupe_key(rb_id, src_url, upd)
                matched_rule = self._matching_active_rule(surface, cand["text"])
                if matched_rule and matched_rule.get("action_bias") == "NO_REPLY_STAY_SILENT":
                    pulse, inserted = self.db.record_pulse(
                        runbook_id=rb_id,
                        dedupe_key=dkey,
                        outcome="NO_REPLY",
                        reason=f"filtered_by_active_rule:{matched_rule['id']}",
                        source_url=src_url,
                        meta={"dry_run": bool(dry_run), "rule_id": matched_rule["id"]},
                    )
                    pulses_out.append({**pulse, "deduped": not inserted})
                    if inserted:
                        no_reply += 1
                    else:
                        deduped += 1
                    continue

                try:
                    validate_investigation_url(src_url)
                except ValueError:
                    pulse, inserted = self.db.record_pulse(
                        runbook_id=rb_id,
                        dedupe_key=dkey,
                        outcome="NO_REPLY",
                        reason="url_not_in_allowlist",
                        source_url=src_url[:200],
                        meta={"dry_run": bool(dry_run)},
                    )
                    pulses_out.append({**pulse, "deduped": not inserted})
                    if inserted:
                        no_reply += 1
                    else:
                        deduped += 1
                    continue

                case_id = ""
                outcome = "SURFACED"
                reason = "unanswered_candidate_surfaced_dry_run" if dry_run else "unanswered_candidate_investigated"
                if not dry_run:
                    st_i, res_i = self.investigate({
                        "target_url": src_url,
                        "prompt": cand["text"][:400],
                        "mode": "investigate",
                        "runbook_id": rb_id,
                    })
                    if st_i in (200, 201) and isinstance(res_i.get("case"), dict):
                        case_obj = res_i["case"]
                        case_id = case_obj["id"]
                        if case_obj.get("verdict") == "NO_REPLY_STAY_SILENT":
                            outcome = "NO_REPLY"
                            reason = str((case_obj.get("challenge") or {}).get("no_reply_reason") or "skeptic_silent")
                        else:
                            rb_last_outcome = "SURFACED"
                    else:
                        outcome = "ERROR"
                        reason = str(res_i.get("error") or "investigation_error")
                else:
                    rb_last_outcome = "SURFACED"

                pulse, inserted = self.db.record_pulse(
                    runbook_id=rb_id,
                    dedupe_key=dkey,
                    outcome=outcome,
                    reason=reason,
                    source_url=src_url,
                    case_id=case_id,
                    meta={"dry_run": bool(dry_run)},
                )
                pulses_out.append({**pulse, "deduped": not inserted})
                if not inserted:
                    deduped += 1
                elif outcome == "SURFACED":
                    surfaced += 1
                elif outcome == "NO_REPLY":
                    no_reply += 1

            self.db.touch_runbook_pulse(rb_id, rb_last_outcome)

        self.db.log_audit(
            "AUTOMATION_PULSE",
            runbook_id or "all",
            f"dry_run={bool(dry_run)} surfaced={surfaced} no_reply={no_reply} deduped={deduped}",
        )
        return 200, {
            "ok": True,
            "dry_run": bool(dry_run),
            "surfaced": surfaced,
            "no_reply": no_reply,
            "deduped": deduped,
            "pulses": pulses_out,
            "kpis": self.db.automations_kpis(),
        }

    # ---- Living Dossiers (Cases) ----
    def investigate(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not isinstance(payload, dict):
            return 400, {"ok": False, "error": "invalid_payload"}
        target_url = str(payload.get("target_url") or "").strip()
        repo = str(payload.get("repo") or "").strip()
        raw_num = payload.get("number")
        num_int: int | None = None
        if raw_num is not None and str(raw_num).strip() != "":
            try:
                num_int = int(raw_num)
            except (TypeError, ValueError):
                return 400, {"ok": False, "error": "invalid_number"}
        kind = str(payload.get("kind") or "issue").strip()
        prompt = str(payload.get("prompt") or "").strip()
        mode = str(payload.get("mode") or "investigate").strip().lower()
        if mode not in ("direct", "challenge", "investigate", "council"):
            mode = "investigate"
        runbook_id = str(payload.get("runbook_id") or "").strip()
        context_refs = payload.get("context_refs") if isinstance(payload.get("context_refs"), list) else []

        try:
            result = run_investigation(
                target_url=target_url,
                repo=repo,
                number=num_int,
                kind=kind,
                prompt=prompt,
                mode=mode,
                context_refs=context_refs,
                probes=self._build_probes(),
                llm_caller=self._llm_caller,
                persona=load_persona(),
            )
        except ValueError as exc:
            return 400, {"ok": False, "error": "disallowed_url", "message": str(exc)}

        case = self.db.create_case({
            "target_kind": result["target_kind"],
            "target_url": result["target_url"],
            "repo": result["repo"],
            "number": result["number"],
            "source_updated_at": result["source_updated_at"],
            "status": "OPEN",
            "verdict": result["verdict"],
            "challenge": result["challenge"],
            "council": result["council"],
            "tool_trace": result["tool_trace"],
            "draft_text": result["draft_text"],
            "preflight": result["preflight"],
            "approval_digest": result["approval_digest"],
            "evidence_diff": {
                "checked_at": utc_now(),
                "new_commits": 0,
                "new_comments": 0,
                "already_answered": bool(result["evidence_summary"]["owner_replied"]),
                "source_updated_at_changed": False,
                "baseline_commit_sha": result["evidence_summary"]["latest_commit_sha"],
                "baseline_comment_count": result["evidence_summary"]["comment_count"],
            },
            "pr_checklist": scrub_pr_checklist(result.get("pr_checklist")),
            "budget": result["budget"],
            "runbook_id": runbook_id,
        })
        self.db.log_audit("AUTOMATION_INVESTIGATE", case["id"], f"verdict={case['verdict']} target={case['target_url'] or 'prompt'}")
        return 200, {"ok": True, "case": case, "untrusted_excerpt": result.get("untrusted_excerpt", "")}

    def reverify_case(self, case_id: str) -> tuple[int, dict[str, Any]]:
        case = self.db.get_case(case_id)
        if not case:
            return 404, {"ok": False, "error": "case_not_found"}

        prev_diff = case.get("evidence_diff") if isinstance(case.get("evidence_diff"), dict) else {}
        prev_updated = str(case.get("source_updated_at") or "")
        prev_comments = int(prev_diff.get("baseline_comment_count") or 0)
        prev_sha = str(prev_diff.get("baseline_commit_sha") or "")

        new_commits = 0
        new_comments = 0
        already_answered = bool(prev_diff.get("already_answered"))
        cur_updated = prev_updated
        cur_sha = prev_sha
        cur_comments = prev_comments
        refreshed_checklist: dict[str, Any] | None = None

        if case["target_kind"].startswith("github") and case.get("repo"):
            kind = "pr" if case["target_kind"] == "github_pr" else "issue"
            gh = self._default_github_probe(repo=case["repo"], number=case.get("number"), kind=kind, query="")
            if isinstance(gh, dict) and gh.get("ok"):
                tgt = gh.get("target") if isinstance(gh.get("target"), dict) else {}
                commits = gh.get("recent_commits") if isinstance(gh.get("recent_commits"), list) else []
                cur_updated = str(tgt.get("updatedAt") or (gh.get("repo_overview") or {}).get("pushedAt") or prev_updated)
                cur_comments = int(tgt.get("comment_count") or 0)
                new_comments = max(0, cur_comments - prev_comments)
                already_answered = bool(tgt.get("owner_replied"))
                if kind == "pr":
                    raw_chk = gh.get("pr_checklist") if isinstance(gh.get("pr_checklist"), dict) else tgt.get("pr_checklist")
                    if isinstance(raw_chk, dict) and raw_chk:
                        refreshed_checklist = scrub_pr_checklist(raw_chk)
                if commits:
                    cur_sha = str(commits[0].get("sha") or "")[:12]
                    if prev_sha:
                        shas = [str(c.get("sha") or "")[:12] for c in commits]
                        new_commits = shas.index(prev_sha) if prev_sha in shas else len(shas)
                    else:
                        new_commits = 0
        elif case["target_kind"] == "x_status" and case.get("target_url"):
            xctx = self._default_x_context_probe(case["target_url"])
            if xctx.get("ok") and xctx.get("updated_at"):
                cur_updated = str(xctx["updated_at"])

        source_changed = cur_updated != prev_updated
        new_digest = compute_approval_digest(
            case["target_kind"],
            case["target_url"],
            cur_updated,
            case["draft_text"],
        )
        digest_changed = new_digest != case["approval_digest"]
        evidence_diff = {
            "checked_at": utc_now(),
            "new_commits": new_commits,
            "new_comments": new_comments,
            "already_answered": already_answered,
            "source_updated_at_changed": source_changed,
            "previous_updated_at": prev_updated,
            "current_updated_at": cur_updated,
            "digest_changed": digest_changed,
            "baseline_commit_sha": cur_sha,
            "baseline_comment_count": cur_comments,
        }
        patch: dict[str, Any] = {
            "source_updated_at": cur_updated,
            "approval_digest": new_digest,
            "evidence_diff": evidence_diff,
        }
        if refreshed_checklist is not None:
            patch["pr_checklist"] = refreshed_checklist
        if digest_changed and case["status"] == "STAGED":
            patch["status"] = "OPEN"
        updated = self.db.update_case(case_id, patch)
        self.db.log_audit(
            "AUTOMATION_CASE_REVERIFY",
            case_id,
            f"changed={source_changed} new_comments={new_comments} new_commits={new_commits} already_answered={already_answered}",
        )
        return 200, {"ok": True, "case": updated, "evidence_diff": evidence_diff}

    def stage_case(self, case_id: str, draft_text: str | None = None) -> tuple[int, dict[str, Any]]:
        case = self.db.get_case(case_id)
        if not case:
            return 404, {"ok": False, "error": "case_not_found"}

        text = str(draft_text if draft_text is not None else case.get("draft_text") or "").strip()
        if not text:
            return 400, {"ok": False, "error": "empty_draft", "message": "Draft text is required before staging."}

        platform = "github" if case["target_kind"].startswith("github") else "x"
        pf = run_preflight(
            text=text,
            platform=platform,
            context_type="github_reply" if platform == "github" else "reply",
            persona=load_persona(),
        )
        digest = compute_approval_digest(case["target_kind"], case["target_url"], case["source_updated_at"], text)
        if not pf.get("ok"):
            self.db.update_case(case_id, {"draft_text": text, "preflight": pf, "approval_digest": digest})
            return 409, {
                "ok": False,
                "error": "preflight_failed",
                "message": "Draft failed 10-check preflight; fix blockers before staging.",
                "preflight": pf,
                "approval_digest": digest,
            }

        updated = self.db.update_case(
            case_id,
            {"draft_text": text, "preflight": pf, "approval_digest": digest, "status": "STAGED"},
        )
        self.db.log_audit("AUTOMATION_CASE_STAGED", case_id, f"digest={digest[:12]}")
        return 200, {"ok": True, "case": updated}

    def approve_case(
        self,
        case_id: str,
        *,
        approval_digest: str,
        final_text: str | None = None,
        dispatch_live: bool = False,
    ) -> tuple[int, dict[str, Any]]:
        case = self.db.get_case(case_id)
        if not case:
            return 404, {"ok": False, "error": "case_not_found"}

        provided_digest = str(approval_digest or "").strip()
        if not provided_digest:
            return 409, {
                "ok": False,
                "error": "stale_or_modified_approval",
                "message": "approval_digest is required for byte-bound approval.",
            }

        effective_text = str(final_text if final_text is not None else case.get("draft_text") or "").strip()
        if not effective_text:
            return 400, {"ok": False, "error": "empty_draft", "message": "Draft text is empty."}

        expected_digest = compute_approval_digest(
            case["target_kind"],
            case["target_url"],
            case["source_updated_at"],
            effective_text,
        )
        # Also verify provided digest matches the case's stored digest so silent drift fails closed.
        if (
            not hmac.compare_digest(provided_digest, expected_digest)
            or not hmac.compare_digest(provided_digest, str(case.get("approval_digest") or ""))
        ):
            return 409, {
                "ok": False,
                "error": "stale_or_modified_approval",
                "message": "Target evidence or draft text changed since review; re-verify and stage before approving.",
                "expected_digest": expected_digest,
            }

        platform = "github" if case["target_kind"].startswith("github") else "x"
        pf = run_preflight(
            text=effective_text,
            platform=platform,
            context_type="github_reply" if platform == "github" else "reply",
            persona=load_persona(),
        )
        if not pf.get("ok"):
            return 409, {
                "ok": False,
                "error": "preflight_failed",
                "message": "Draft failed 10-check preflight; cannot approve.",
                "preflight": pf,
            }

        if dispatch_live:
            if os.environ.get(_LIVE_DISPATCH_FLAG, "").strip() != "1":
                return 403, {
                    "ok": False,
                    "error": "live_dispatch_disabled",
                    "message": "Live automation dispatch is disabled. Approve with dispatch_live=false to mark APPROVED_STAGED safely.",
                }
            return 403, {
                "ok": False,
                "error": "live_dispatch_requires_manual_comms_gate",
                "message": "Use dispatch_live=false to stage safely; live publishing remains operator-gated.",
            }

        updated = self.db.update_case(
            case_id,
            {
                "draft_text": effective_text,
                "preflight": pf,
                "approval_digest": expected_digest,
                "status": "APPROVED_STAGED",
            },
        )
        self.db.log_audit("AUTOMATION_CASE_APPROVED_STAGED", case_id, f"digest={expected_digest[:12]} dispatch_live=False")
        return 200, {
            "ok": True,
            "case": updated,
            "dispatched_live": False,
            "approval_digest": expected_digest,
        }

    # ---- Learned Rules & Deterministic Replay Gate ----
    def distill_rule(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not isinstance(payload, dict):
            return 400, {"ok": False, "error": "invalid_payload"}
        case_id = str(payload.get("case_id") or "").strip()
        case = self.db.get_case(case_id) if case_id else None
        if case_id and case is None:
            return 404, {"ok": False, "error": "case_not_found"}

        title = str(payload.get("title") or "").strip()
        scope = str(payload.get("scope") or "").strip().lower()
        pattern = str(payload.get("trigger_pattern") or "").strip()
        bias = str(payload.get("action_bias") or "").strip().upper()
        rule_text = str(payload.get("rule_text") or "").strip()

        if case is not None:
            if not scope:
                scope = "github" if case["target_kind"].startswith("github") else ("x" if case["target_kind"] == "x_status" else "all")
            if not bias:
                bias = str(case.get("verdict") or "NO_REPLY_STAY_SILENT")
            ch = case.get("challenge") if isinstance(case.get("challenge"), dict) else {}
            if not title:
                title = f"Rule from {case['id']} ({case.get('repo') or case['target_kind']})"
            if not pattern:
                pattern = str(case.get("repo") or ch.get("no_reply_reason") or "already answered")[:120]
            if not rule_text:
                rule_text = str(ch.get("hidden_premise") or ch.get("authentic_addition") or "Check evidence before replying.")
        else:
            if not title or not pattern:
                return 400, {"ok": False, "error": "missing_rule_fields", "message": "Provide case_id or both title and trigger_pattern."}
            scope = scope or "all"
            bias = bias or "NO_REPLY_STAY_SILENT"
            rule_text = rule_text or f"Apply {bias} when matching '{pattern}'."

        rule = self.db.create_rule({
            "title": title,
            "scope": scope,
            "trigger_pattern": pattern,
            "action_bias": bias,
            "rule_text": rule_text,
            "source_case_id": case_id,
        })
        self.db.log_audit("AUTOMATION_RULE_DISTILLED", rule["id"], f"from={case_id or 'manual'} bias={rule['action_bias']}")
        return 201, {"ok": True, "rule": rule}

    def replay_rule(self, rule_id: str) -> tuple[int, dict[str, Any]]:
        rule = self.db.get_rule(rule_id)
        if not rule:
            return 404, {"ok": False, "error": "rule_not_found"}

        pattern = str(rule.get("trigger_pattern") or "").strip()
        scope = str(rule.get("scope") or "all").lower()
        bias = str(rule.get("action_bias") or "NO_REPLY_STAY_SILENT").upper()

        corpus: list[dict[str, str]] = []
        for c in self.db.list_cases(limit=200):
            surf = "github" if c["target_kind"].startswith("github") else ("x" if c["target_kind"] == "x_status" else "all")
            if scope != "all" and surf != scope:
                continue
            blob = f"{c.get('repo', '')} {c.get('target_url', '')} {c.get('draft_text', '')} {(c.get('challenge') or {}).get('hidden_premise', '')}"
            corpus.append({"kind": "case", "id": c["id"], "text": blob})
        for s in self.db.list_social_items()[:200]:
            if scope not in ("all", "x"):
                continue
            blob = f"{s.get('author_handle', '')} {s.get('source_text', '')} {s.get('user_reply', '')}"
            corpus.append({"kind": "social", "id": str(s.get("id") or ""), "text": blob})
        for cm in self.db.list_comms("ALL")[:200]:
            plat = str(cm.get("platform") or "").lower()
            if scope != "all" and plat != scope:
                continue
            blob = f"{cm.get('source_title', '')} {cm.get('source_body', '')} {cm.get('draft_text', '')}"
            corpus.append({"kind": "comms", "id": str(cm.get("id") or ""), "text": blob})
        for pl in self.db.list_pulses(limit=200):
            blob = f"{pl.get('runbook_id', '')} {pl.get('reason', '')} {pl.get('source_url', '')}"
            corpus.append({"kind": "pulse", "id": pl["id"], "text": blob})

        matched: list[dict[str, str]] = []
        for row in corpus:
            if _pattern_matches(pattern, row["text"]):
                matched.append({
                    "kind": row["kind"],
                    "id": row["id"],
                    "excerpt": _strip_dashes(row["text"].strip())[:140],
                })

        would_silence = len(matched) if bias == "NO_REPLY_STAY_SILENT" else 0
        would_surface = 0 if bias == "NO_REPLY_STAY_SILENT" else len(matched)
        report = {
            "total_checked": len(corpus),
            "matched_count": len(matched),
            "would_silence": would_silence,
            "would_surface": would_surface,
            "sample_hits": matched[:8],
            "ran_at": utc_now(),
        }
        updated = self.db.update_rule(rule_id, {"replay_report": report})
        self.db.log_audit(
            "AUTOMATION_RULE_REPLAY",
            rule_id,
            f"checked={report['total_checked']} matched={report['matched_count']}",
        )
        return 200, {"ok": True, "rule": updated, "replay_report": report}

    def set_rule_status(self, rule_id: str, next_status: str) -> tuple[int, dict[str, Any]]:
        rule = self.db.get_rule(rule_id)
        if not rule:
            return 404, {"ok": False, "error": "rule_not_found"}
        st = str(next_status or "").strip().upper()
        if st not in _RULE_STATUSES:
            return 400, {"ok": False, "error": "invalid_rule_status", "allowed": list(_RULE_STATUSES)}

        if rule["status"] == "PROPOSED" and st == "ACTIVE":
            rep = rule.get("replay_report")
            if not isinstance(rep, dict) or not rep.get("ran_at"):
                return 409, {
                    "ok": False,
                    "error": "replay_required",
                    "message": "Run Replay Backtest on historical items before promoting a rule from PROPOSED to ACTIVE.",
                }

        updated = self.db.update_rule(rule_id, {"status": st})
        self.db.log_audit("AUTOMATION_RULE_STATUS", rule_id, f"{rule['status']}->{st}")
        return 200, {"ok": True, "rule": updated}


class AutomationLoopWorker:
    """Optional background pulse worker strictly gated by CAVALIER_ENABLE_AUTOMATION_LOOP=1."""

    def __init__(self, hub: AutomationsHub, db: CavalierDB, poll_secs: float = 300.0) -> None:
        self.hub = hub
        self.db = db
        self.poll_secs = max(30.0, float(poll_secs or 300.0))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def should_start() -> bool:
        disabled = os.environ.get("CAVALIER_DISABLE_BACKGROUND_WORKERS", "").strip().lower() in ("1", "true", "yes", "on")
        enabled = os.environ.get("CAVALIER_ENABLE_AUTOMATION_LOOP", "").strip().lower() in ("1", "true", "yes", "on")
        return enabled and not disabled

    def start(self) -> bool:
        if not self.should_start():
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="cavalier-automation-loop", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def _run(self) -> None:
        while not self._stop.wait(self.poll_secs):
            try:
                halted, _, _ = self.db.is_halted()
                if halted:
                    continue
                self.hub.run_pulse(dry_run=True, max_items=5)
            except Exception:
                continue
