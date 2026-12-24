"""Environment-driven loopback probes for Diffuser, n8n, Arena, and Streamline."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from ..core.http_pool import LoopbackClient, parallel_fetch


def _client() -> LoopbackClient:
    return LoopbackClient(default_timeout=4.0, block_redirects=True, loopback_only=True)


def homelab_fleet_status(diffuser_url: str) -> dict[str, Any]:
    cli = _client()
    st, data = cli.request_json("GET", f"{diffuser_url.rstrip('/')}/v1/fleet/workers", timeout=4.0)
    if st != 200:
        return {"ok": False, "status": st, "workers": []}
    workers = data.get("workers") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    return {"ok": True, "workers": workers}


def homelab_diffuser_jobs(diffuser_url: str, *, limit: int = 20) -> dict[str, Any]:
    cli = _client()
    st, data = cli.request_json("GET", f"{diffuser_url.rstrip('/')}/v1/fleet/jobs?limit={max(1, min(100, int(limit)))}", timeout=4.0)
    if st != 200:
        return {"ok": False, "status": st, "jobs": []}
    jobs = data.get("jobs") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    return {"ok": True, "jobs": jobs}


def homelab_n8n_status(n8n_url: str) -> dict[str, Any]:
    cli = _client()
    st, _ = cli.request_json("GET", f"{n8n_url.rstrip('/')}/healthz", timeout=2.5)
    return {"ok": st == 200, "online": st == 200, "status": st}


def homelab_services_health(urls: dict[str, str]) -> dict[str, Any]:
    cli = _client()
    tasks = {
        name: (lambda u=url: _probe_one(cli, u))
        for name, url in urls.items()
        if url
    }
    res = parallel_fetch(tasks, max_workers=6)
    return {"ok": True, "services": res}


def _probe_one(cli: LoopbackClient, url: str) -> dict[str, Any]:
    st, _ = cli.request_json("GET", url, timeout=2.5)
    return {"online": 200 <= st < 500 and st != 502, "status": st}


def projects_progress_report(streamline_db_path: Path | None) -> dict[str, Any]:
    if streamline_db_path is None or not streamline_db_path.is_file():
        return {"ok": False, "error": "streamline_db_unconfigured", "projects": []}
    try:
        conn = sqlite3.connect(f"file:{streamline_db_path}?mode=ro", uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
        try:
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "projects" not in tables:
                return {"ok": True, "projects": []}
            rows = conn.execute("SELECT * FROM projects LIMIT 50").fetchall()
            return {"ok": True, "projects": [dict(r) for r in rows]}
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        return {"ok": False, "error": str(exc)[:180], "projects": []}


def arena_status(arena_url: str) -> dict[str, Any]:
    cli = _client()
    st, data = cli.request_json("GET", f"{arena_url.rstrip('/')}/api/health", timeout=3.0)
    return {"ok": st == 200, "online": st == 200, "data": data if st == 200 else {}}
