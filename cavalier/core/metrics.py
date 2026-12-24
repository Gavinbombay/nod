"""Quiet Daily Metrics Logger with honest unavailable states and milestone alerts."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS metrics_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    date_local TEXT NOT NULL,
    timezone_label TEXT NOT NULL DEFAULT 'UTC',
    surface TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    deltas_json TEXT NOT NULL DEFAULT '{}',
    alerts_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_metrics_snapshots_surface_id
    ON metrics_snapshots (surface, id DESC);
"""

Fetcher = Callable[[], dict[str, Any]]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _compute_deltas(current: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    deltas: dict[str, Any] = {}
    prev_map = previous if isinstance(previous, dict) else {}
    for key, val in current.items():
        if isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            p = prev_map.get(key)
            if isinstance(p, (int, float)) and not isinstance(p, bool):
                deltas[key] = val - p
            else:
                deltas[key] = None
        else:
            deltas[key] = "unavailable" if val == "unavailable" else None
    return deltas


def _check_milestones(
    surface: str,
    current: dict[str, Any],
    previous: dict[str, Any] | None,
    milestones_cfg: dict[str, Any],
) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    if not isinstance(previous, dict):
        return alerts
    spike_pct = float(milestones_cfg.get("spike_pct") or 25)
    for key, val in current.items():
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        prev = previous.get(key)
        if not isinstance(prev, (int, float)) or isinstance(prev, bool):
            continue

        cfg_key = f"{surface}_{key}"
        thresholds = milestones_cfg.get(cfg_key) or milestones_cfg.get(key) or []
        if isinstance(thresholds, list):
            for th in sorted(t for t in thresholds if isinstance(t, (int, float))):
                if prev < th <= val:
                    alerts.append({
                        "surface": surface,
                        "metric": key,
                        "kind": "milestone",
                        "threshold": th,
                        "previous": prev,
                        "current": val,
                        "delta": val - prev,
                    })
        if prev > 0 and abs(val - prev) / prev * 100.0 >= spike_pct:
            alerts.append({
                "surface": surface,
                "metric": key,
                "kind": "spike" if val > prev else "drop",
                "previous": prev,
                "current": val,
                "delta": val - prev,
                "delta_pct": round((val - prev) / prev * 100.0, 1),
            })
    return alerts


class MetricsLogger:
    """SQLite-backed read-only metrics snapshotter and markdown exporter."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        persona: dict[str, Any] | None = None,
        markdown_log_path: Path | str | None = None,
        fetchers: dict[str, Fetcher] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.persona = persona if isinstance(persona, dict) else {}
        self.markdown_log_path = Path(markdown_log_path) if markdown_log_path else None
        self.fetchers: dict[str, Fetcher] = dict(fetchers or {})
        self.ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def ensure_schema(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(SCHEMA_SQL)
            conn.commit()
        finally:
            conn.close()

    def _latest_for_surface(self, conn: sqlite3.Connection, surface: str) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT metrics_json FROM metrics_snapshots WHERE surface = ? ORDER BY id DESC LIMIT 1",
            (surface,),
        ).fetchone()
        if not row:
            return None
        try:
            parsed = json.loads(row["metrics_json"])
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None

    def collect_surface(self, surface: str) -> dict[str, Any]:
        fn = self.fetchers.get(surface)
        if fn is None:
            return {"status": "unavailable"}
        try:
            data = fn()
            if not isinstance(data, dict) or not data:
                return {"status": "unavailable"}
            cleaned: dict[str, Any] = {}
            for k, v in data.items():
                if v is None:
                    cleaned[str(k)] = "unavailable"
                elif isinstance(v, (int, float, str, bool)):
                    cleaned[str(k)] = v
                else:
                    cleaned[str(k)] = str(v)
            return cleaned
        except Exception:
            return {"status": "unavailable"}

    def take_snapshot(
        self,
        *,
        surfaces: list[str] | None = None,
        override_data: dict[str, dict[str, Any]] | None = None,
        now_utc: datetime | None = None,
        tz_label: str = "UTC",
    ) -> dict[str, Any]:
        now = now_utc or _utc_now()
        ts_iso = now.isoformat()
        date_local = now.strftime("%Y-%m-%d")
        target_surfaces = surfaces or ["x", "github", "hf"]
        milestones_cfg = self.persona.get("metrics_milestones") or {}
        all_alerts: list[dict[str, Any]] = []
        records: list[dict[str, Any]] = []

        conn = self._connect()
        try:
            for surface in target_surfaces:
                prev = self._latest_for_surface(conn, surface)
                if override_data and surface in override_data:
                    raw = override_data[surface]
                    current = {
                        str(k): ("unavailable" if v is None else v)
                        for k, v in (raw.items() if isinstance(raw, dict) else [])
                    } or {"status": "unavailable"}
                else:
                    current = self.collect_surface(surface)
                deltas = _compute_deltas(current, prev)
                alerts = _check_milestones(surface, current, prev, milestones_cfg)
                all_alerts.extend(alerts)
                cur = conn.execute(
                    """
                    INSERT INTO metrics_snapshots
                        (ts_utc, date_local, timezone_label, surface, metrics_json, deltas_json, alerts_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts_iso,
                        date_local,
                        tz_label,
                        surface,
                        json.dumps(current, ensure_ascii=True),
                        json.dumps(deltas, ensure_ascii=True),
                        json.dumps(alerts, ensure_ascii=True),
                    ),
                )
                records.append({
                    "id": cur.lastrowid,
                    "ts_utc": ts_iso,
                    "date_local": date_local,
                    "timezone_label": tz_label,
                    "surface": surface,
                    "metrics": current,
                    "deltas": deltas,
                    "alerts": alerts,
                })
            conn.commit()
        finally:
            conn.close()

        if self.markdown_log_path is not None:
            self._append_markdown(records)

        return {
            "ok": True,
            "ts_utc": ts_iso,
            "snapshots": records,
            "milestone_alerts": all_alerts,
            "quiet": len(all_alerts) == 0,
        }

    def summary(self, *, limit: int = 30) -> dict[str, Any]:
        cap = max(1, min(365, int(limit)))
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT id, ts_utc, date_local, timezone_label, surface,
                       metrics_json, deltas_json, alerts_json
                FROM metrics_snapshots
                ORDER BY id DESC
                LIMIT ?
                """,
                (cap,),
            ).fetchall()
        finally:
            conn.close()

        items: list[dict[str, Any]] = []
        latest: dict[str, dict[str, Any]] = {}
        alerts: list[dict[str, Any]] = []
        for r in rows:
            m = json.loads(r["metrics_json"])
            d = json.loads(r["deltas_json"])
            a = json.loads(r["alerts_json"])
            rec = {
                "id": r["id"],
                "ts_utc": r["ts_utc"],
                "date_local": r["date_local"],
                "timezone_label": r["timezone_label"],
                "surface": r["surface"],
                "metrics": m,
                "deltas": d,
                "alerts": a,
            }
            items.append(rec)
            latest.setdefault(r["surface"], rec)
            if isinstance(a, list):
                alerts.extend(a)

        return {
            "ok": True,
            "latest": latest,
            "history": items,
            "milestone_alerts": alerts[:20],
            "count": len(items),
        }

    def export_markdown(self, *, limit: int = 90) -> str:
        data = self.summary(limit=limit)
        lines = [
            "# Quiet Daily Metrics Log",
            "",
            "| Date | Surface | Metrics | Deltas | Alerts |",
            "|---|---|---|---|---|",
        ]
        for rec in reversed(data["history"]):
            m_str = ", ".join(f"{k}={v}" for k, v in rec["metrics"].items())
            d_str = ", ".join(
                f"{k}={('+' + str(v)) if isinstance(v, (int, float)) and v > 0 else v}"
                for k, v in rec["deltas"].items()
                if v is not None
            ) or "baseline"
            a_str = ", ".join(f"{a.get('kind')}:{a.get('metric')}" for a in rec["alerts"]) or "quiet"
            lines.append(f"| {rec['date_local']} ({rec['timezone_label']}) | {rec['surface']} | {m_str} | {d_str} | {a_str} |")
        return "\n".join(lines) + "\n"

    def _append_markdown(self, records: list[dict[str, Any]]) -> None:
        if self.markdown_log_path is None:
            return
        try:
            self.markdown_log_path.parent.mkdir(parents=True, exist_ok=True)
            exists = self.markdown_log_path.is_file()
            with self.markdown_log_path.open("a", encoding="utf-8") as fh:
                if not exists:
                    fh.write("# Quiet Daily Metrics Log\n\n| Date | Surface | Metrics | Deltas | Alerts |\n|---|---|---|---|---|\n")
                for rec in records:
                    m_str = ", ".join(f"{k}={v}" for k, v in rec["metrics"].items())
                    d_str = ", ".join(
                        f"{k}={('+' + str(v)) if isinstance(v, (int, float)) and v > 0 else v}"
                        for k, v in rec["deltas"].items()
                        if v is not None
                    ) or "baseline"
                    a_str = ", ".join(f"{a.get('kind')}:{a.get('metric')}" for a in rec["alerts"]) or "quiet"
                    fh.write(f"| {rec['date_local']} ({rec['timezone_label']}) | {rec['surface']} | {m_str} | {d_str} | {a_str} |\n")
        except OSError:
            pass
