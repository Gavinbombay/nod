"""Human-paced anti-periodic Shaker scheduler with audited After-Hours Override."""

from __future__ import annotations

import hashlib
import json
import os
import random
from dataclasses import dataclass, field
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "America/St_Johns"
DEFAULT_WAKE_HOUR = 7
DEFAULT_WAKE_MIN = 35
DEFAULT_SLEEP_HOUR = 22
DEFAULT_SLEEP_MIN = 50
DAILY_JITTER_MINS = 22

POST_DELTA_MIN_SECS = 115
POST_DELTA_MAX_SECS = 540
ANTI_PERIODIC_BAND_SECS = 45

MAX_BURST_SESSION_SECS = 210
MIN_BURST_COOLDOWN_SECS = 240
MAX_BURST_COOLDOWN_SECS = 660

MIN_POLL_INTERVAL_SECS = 23 * 60
MAX_POLL_INTERVAL_SECS = 49 * 60

MCP_OVERRIDE_MAX_MINUTES = 120
OVERRIDE_MIN_MINUTES = 5
OPERATOR_OVERRIDE_MAX_MINUTES = 720


def utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _resolve_tz(tz_name: str = DEFAULT_TIMEZONE) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or DEFAULT_TIMEZONE)
    except Exception:
        return ZoneInfo(DEFAULT_TIMEZONE)


def next_post_delta_secs(
    previous_delta: int | None = None,
    rng: random.Random | None = None,
) -> int:
    """Draw a non-uniform, anti-periodic randomized gap between posts (115s..540s)."""
    gen = rng if rng is not None else random.SystemRandom()
    bands = [
        (0.38, (115, 210)),
        (0.42, (211, 375)),
        (0.20, (376, 540)),
    ]
    for _ in range(16):
        roll = gen.random()
        acc = 0.0
        lo, hi = bands[0][1]
        for weight, span in bands:
            acc += weight
            if roll <= acc:
                lo, hi = span
                break
        mid = lo + (hi - lo) * gen.uniform(0.25, 0.78)
        candidate = int(round(mid))
        candidate = max(POST_DELTA_MIN_SECS, min(POST_DELTA_MAX_SECS, candidate))
        if previous_delta is None or abs(candidate - previous_delta) >= ANTI_PERIODIC_BAND_SECS:
            return candidate
    return int(gen.randint(POST_DELTA_MIN_SECS, POST_DELTA_MAX_SECS))


def next_burst_cooldown_secs(rng: random.Random | None = None) -> int:
    gen = rng if rng is not None else random.SystemRandom()
    return int(gen.randint(MIN_BURST_COOLDOWN_SECS, MAX_BURST_COOLDOWN_SECS))


def next_poll_interval_secs(rng: random.Random | None = None) -> int:
    gen = rng if rng is not None else random.SystemRandom()
    return int(gen.randint(MIN_POLL_INTERVAL_SECS, MAX_POLL_INTERVAL_SECS))


def compute_next_ship_slot(
    anchor_utc: datetime | None = None,
    previous_delta: int | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Compute the next valid human-paced UTC/local ship timestamp."""
    gen = rng if rng is not None else random.SystemRandom()
    base_utc = anchor_utc if anchor_utc is not None else utc_now_dt()
    delta_secs = next_post_delta_secs(previous_delta=previous_delta, rng=gen)
    candidate_utc = base_utc + timedelta(seconds=delta_secs)
    candidate_nl = candidate_utc.astimezone(NL_TZ)
    wake_nl, sleep_nl = daily_window_nl(candidate_nl)

    held_for_sleep = False
    if candidate_nl < wake_nl:
        held_for_sleep = True
        candidate_nl = wake_nl + timedelta(seconds=gen.randint(8 * 60, 26 * 60))
        candidate_utc = candidate_nl.astimezone(timezone.utc)
    elif candidate_nl > sleep_nl:
        held_for_sleep = True
        next_wake, _ = daily_window_nl(candidate_nl + timedelta(days=1))
        candidate_nl = next_wake + timedelta(seconds=gen.randint(8 * 60, 26 * 60))
        candidate_utc = candidate_nl.astimezone(timezone.utc)

    return {
        "scheduled_at_utc": candidate_utc.isoformat(),
        "scheduled_at_nl": candidate_nl.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "scheduled_clock_nl": candidate_nl.strftime("%H:%M %Z"),
        "delta_secs": delta_secs,
        "held_for_sleep": held_for_sleep,
    }


def audit_override_event(
    audit_log_path: Path | None,
    *,
    source: str,
    enabled: bool,
    minutes: int,
    reason: str,
) -> bool:
    """Append a 0600 JSONL audit record before mutating override state."""
    if audit_log_path is None:
        return False
    clean_reason = " ".join((reason or "").replace("\r", " ").replace("\n", " ").split())[:200]
    entry = {
        "ts_utc": utc_now_dt().isoformat(),
        "source": str(source)[:40],
        "enabled": bool(enabled),
        "minutes": int(minutes),
        "reason": clean_reason,
    }
    line = (json.dumps(entry, ensure_ascii=True) + "\n").encode("utf-8")
    try:
        audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(audit_log_path), flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, line)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


NL_TZ = _resolve_tz(DEFAULT_TIMEZONE)


def nl_now_dt(now_utc: datetime | None = None) -> datetime:
    base = now_utc if now_utc is not None else utc_now_dt()
    return base.astimezone(NL_TZ)


def daily_window_nl(day_nl: datetime) -> tuple[datetime, datetime]:
    return ShakerScheduler(DEFAULT_TIMEZONE).daily_window(day_nl)


def is_nl_awake(now_utc: datetime | None = None) -> dict[str, Any]:
    win = ShakerScheduler(DEFAULT_TIMEZONE).is_awake(now_utc)
    return {
        **win,
        "nl_now_iso": win["local_now_iso"],
        "nl_clock": win["local_clock"],
        "nl_date": win["local_date"],
        "wake_nl": win["wake_local"],
        "sleep_nl": win["sleep_local"],
        "next_wake_nl": win["next_wake_local"],
    }


class ShakerScheduler:
    """Daily jittered active-hours window calculator for a configured timezone."""

    def __init__(
        self,
        tz_name: str = DEFAULT_TIMEZONE,
        wake_hour: int = DEFAULT_WAKE_HOUR,
        wake_min: int = DEFAULT_WAKE_MIN,
        sleep_hour: int = DEFAULT_SLEEP_HOUR,
        sleep_min: int = DEFAULT_SLEEP_MIN,
        jitter_mins: int = DAILY_JITTER_MINS,
    ) -> None:
        self.tz_name = tz_name or DEFAULT_TIMEZONE
        self.tz = _resolve_tz(self.tz_name)
        self.wake_hour = wake_hour
        self.wake_min = wake_min
        self.sleep_hour = sleep_hour
        self.sleep_min = sleep_min
        self.jitter_mins = max(0, int(jitter_mins))

    def local_now(self, now_utc: datetime | None = None) -> datetime:
        base = now_utc if now_utc is not None else utc_now_dt()
        return base.astimezone(self.tz)

    def daily_window(self, day_local: datetime) -> tuple[datetime, datetime]:
        date_key = day_local.strftime("%Y-%m-%d")
        digest = hashlib.sha256(f"cavalier-shaker-{self.tz_name}-{date_key}".encode("utf-8")).hexdigest()
        rng = random.Random(int(digest[:12], 16))
        wake_jitter = rng.randint(-self.jitter_mins, self.jitter_mins)
        sleep_jitter = rng.randint(-self.jitter_mins, self.jitter_mins)
        base_wake = datetime.combine(day_local.date(), dt_time(self.wake_hour, self.wake_min), tzinfo=self.tz)
        base_sleep = datetime.combine(day_local.date(), dt_time(self.sleep_hour, self.sleep_min), tzinfo=self.tz)
        return base_wake + timedelta(minutes=wake_jitter), base_sleep + timedelta(minutes=sleep_jitter)

    def is_awake(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now_local = self.local_now(now_utc)
        wake_local, sleep_local = self.daily_window(now_local)
        awake = wake_local <= now_local <= sleep_local
        if now_local < wake_local:
            next_wake = wake_local
        elif now_local > sleep_local:
            next_wake, _ = self.daily_window(now_local + timedelta(days=1))
        else:
            next_wake = wake_local
        return {
            "awake": awake,
            "timezone": self.tz_name,
            "local_now_iso": now_local.isoformat(),
            "local_clock": now_local.strftime("%H:%M %Z"),
            "local_date": now_local.strftime("%Y-%m-%d"),
            "wake_local": wake_local.strftime("%H:%M %Z"),
            "sleep_local": sleep_local.strftime("%H:%M %Z"),
            "wake_utc": wake_local.astimezone(timezone.utc).isoformat(),
            "sleep_utc": sleep_local.astimezone(timezone.utc).isoformat(),
            "next_wake_local": next_wake.strftime("%Y-%m-%d %H:%M %Z"),
            "next_wake_utc": next_wake.astimezone(timezone.utc).isoformat(),
        }

    def schedule_batch(
        self,
        count: int,
        *,
        start_utc: datetime | None = None,
        rng: random.Random | None = None,
    ) -> list[dict[str, Any]]:
        cur = start_utc or utc_now_dt()
        prev_delta: int | None = None
        plan: list[dict[str, Any]] = []
        for idx in range(max(0, int(count))):
            delta = next_post_delta_secs(previous_delta=prev_delta, rng=rng)
            prev_delta = delta
            cur = cur + timedelta(seconds=delta)
            win = self.is_awake(cur)
            if not win["awake"]:
                cur = datetime.fromisoformat(win["next_wake_utc"]) + timedelta(seconds=delta)
            plan.append({
                "index": idx,
                "delta_secs": delta,
                "scheduled_at_utc": cur.astimezone(timezone.utc).isoformat(),
            })
        return plan


@dataclass
class BurstGovernor:
    """Enforces short browser sessions, daily caps, cooldowns, and audited overrides."""

    scheduler: ShakerScheduler = field(default_factory=ShakerScheduler)
    max_session_secs: int = MAX_BURST_SESSION_SECS
    daily_fetch_cap: int = 32
    daily_publish_cap: int = 24
    cooldown_until_utc: datetime | None = None
    last_burst_duration_secs: float = 0.0
    active_since_utc: datetime | None = None
    day_key_local: str = ""
    fetches_today: int = 0
    publishes_today: int = 0
    override_until_utc: datetime | None = None
    audit_log_path: Path | None = None
    halt_checker: Callable[[], bool] | None = None

    def _roll_day_if_needed(self, now_utc: datetime) -> None:
        key = self.scheduler.local_now(now_utc).strftime("%Y-%m-%d")
        if key != self.day_key_local:
            self.day_key_local = key
            self.fetches_today = 0
            self.publishes_today = 0

    def is_window_override_active(self, now_utc: datetime | None = None) -> bool:
        now = now_utc or utc_now_dt()
        return bool(self.override_until_utc is not None and now < self.override_until_utc)

    def apply_window_override(
        self,
        *,
        enabled: bool,
        minutes: int = MCP_OVERRIDE_MAX_MINUTES,
        reason: str = "",
        source: str = "mcp_agent",
        now_utc: datetime | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        """Apply or clear time-boxed After-Hours Override with HALT check and audit-first."""
        if self.halt_checker is not None:
            try:
                halted = bool(self.halt_checker())
            except Exception:
                halted = True
            if halted:
                return False, {
                    "ok": False,
                    "error": "system_halted",
                    "message": "After-hours override refused while HALT is active or unreadable.",
                }

        max_mins = MCP_OVERRIDE_MAX_MINUTES if source == "mcp_agent" else OPERATOR_OVERRIDE_MAX_MINUTES
        try:
            clamped = max(OVERRIDE_MIN_MINUTES, min(max_mins, int(minutes))) if enabled else 0
        except (TypeError, ValueError):
            clamped = MCP_OVERRIDE_MAX_MINUTES if enabled else 0

        if not audit_override_event(
            self.audit_log_path,
            source=source,
            enabled=enabled,
            minutes=clamped,
            reason=reason,
        ):
            return False, {
                "ok": False,
                "error": "audit_write_failed",
                "message": "Unable to persist window-override audit log; state unchanged.",
            }

        now = now_utc or utc_now_dt()
        if enabled:
            self.override_until_utc = now + timedelta(minutes=clamped)
            rem = int((self.override_until_utc - now).total_seconds())
            return True, {
                "ok": True,
                "active": True,
                "minutes": clamped,
                "override_until_utc": self.override_until_utc.isoformat(),
                "remaining_secs": rem,
                "source": source,
            }

        self.override_until_utc = None
        return True, {
            "ok": True,
            "active": False,
            "minutes": 0,
            "override_until_utc": None,
            "remaining_secs": 0,
            "source": source,
        }

    def set_window_override(self, minutes: int = 120, now_utc: datetime | None = None) -> dict[str, Any]:
        if self.halt_checker is not None:
            try:
                halted = bool(self.halt_checker())
            except Exception:
                halted = True
            if halted:
                return {"ok": False, "active": False, "error": "system_halted"}
        if self.audit_log_path is not None:
            clamped = max(OVERRIDE_MIN_MINUTES, min(OPERATOR_OVERRIDE_MAX_MINUTES, int(minutes)))
            if not audit_override_event(
                self.audit_log_path,
                source="http_operator",
                enabled=True,
                minutes=clamped,
                reason="set_window_override",
            ):
                return {"ok": False, "active": False, "error": "audit_write_failed"}
        now = now_utc or utc_now_dt()
        clamped = max(OVERRIDE_MIN_MINUTES, min(OPERATOR_OVERRIDE_MAX_MINUTES, int(minutes)))
        self.override_until_utc = now + timedelta(minutes=clamped)
        return {
            "active": True,
            "minutes": clamped,
            "override_until_utc": self.override_until_utc.isoformat(),
            "remaining_secs": int((self.override_until_utc - now).total_seconds()),
        }

    def clear_window_override(self, now_utc: datetime | None = None) -> dict[str, Any]:
        _ = now_utc or utc_now_dt()
        self.override_until_utc = None
        return {
            "active": False,
            "minutes": 0,
            "override_until_utc": None,
            "remaining_secs": 0,
        }

    def can_start_fetch(
        self,
        now_utc: datetime | None = None,
        bypass_cooldown: bool = False,
        override_window: bool = False,
    ) -> tuple[bool, str]:
        now = now_utc or utc_now_dt()
        self._roll_day_if_needed(now)
        win = self.scheduler.is_awake(now)
        bypassed = bool(override_window or self.is_window_override_active(now))
        if not win["awake"] and not bypassed:
            return False, f"Sleeping hours ({win['local_clock']}). Next wake around {win['next_wake_local']}."
        if self.fetches_today >= self.daily_fetch_cap:
            return False, f"Daily fetch cap ({self.daily_fetch_cap}) reached for {self.day_key_local}."
        if not bypass_cooldown and self.cooldown_until_utc and now < self.cooldown_until_utc:
            wait_s = int((self.cooldown_until_utc - now).total_seconds())
            return False, f"Shaker resting between bursts ({wait_s}s remaining)."
        return True, "ok"

    def can_start_publish(
        self,
        now_utc: datetime | None = None,
        override_window: bool = False,
    ) -> tuple[bool, str]:
        now = now_utc or utc_now_dt()
        self._roll_day_if_needed(now)
        win = self.scheduler.is_awake(now)
        bypassed = bool(override_window or self.is_window_override_active(now))
        if not win["awake"] and not bypassed:
            return False, f"Sleeping hours ({win['local_clock']}). Holding publish until {win['next_wake_local']}."
        if self.publishes_today >= self.daily_publish_cap:
            return False, f"Daily publish cap ({self.daily_publish_cap}) reached for {self.day_key_local}."
        return True, "ok"

    def mark_burst_start(self, now_utc: datetime | None = None) -> None:
        self.active_since_utc = now_utc or utc_now_dt()

    def mark_burst_end(self, kind: str, now_utc: datetime | None = None) -> None:
        now = now_utc or utc_now_dt()
        self._roll_day_if_needed(now)
        if self.active_since_utc is not None:
            self.last_burst_duration_secs = max(0.0, (now - self.active_since_utc).total_seconds())
        self.active_since_utc = None
        if kind == "fetch":
            self.fetches_today += 1
            self.cooldown_until_utc = now + timedelta(seconds=next_burst_cooldown_secs())
        elif kind == "publish":
            self.publishes_today += 1

    def snapshot(self, now_utc: datetime | None = None) -> dict[str, Any]:
        now = now_utc or utc_now_dt()
        self._roll_day_if_needed(now)
        cooldown_rem = 0
        if self.cooldown_until_utc and now < self.cooldown_until_utc:
            cooldown_rem = int((self.cooldown_until_utc - now).total_seconds())
        ov_active = self.is_window_override_active(now)
        ov_rem = int((self.override_until_utc - now).total_seconds()) if (ov_active and self.override_until_utc) else 0
        win = self.scheduler.is_awake(now)
        return {
            **win,
            "nl_now_iso": win["local_now_iso"],
            "nl_clock": win["local_clock"],
            "nl_date": win["local_date"],
            "wake_nl": win["wake_local"],
            "sleep_nl": win["sleep_local"],
            "next_wake_nl": win["next_wake_local"],
            "max_session_secs": self.max_session_secs,
            "daily_fetch_cap": self.daily_fetch_cap,
            "daily_publish_cap": self.daily_publish_cap,
            "fetches_today": self.fetches_today,
            "publishes_today": self.publishes_today,
            "cooldown_remaining_secs": cooldown_rem,
            "last_burst_duration_secs": round(self.last_burst_duration_secs, 1),
            "window_override_active": ov_active,
            "window_override_until_utc": self.override_until_utc.isoformat() if ov_active and self.override_until_utc else None,
            "window_override_remaining_secs": ov_rem,
        }
