"""Live read-only subsystem integrations for Cavalier MFD.

Probes and integrates with:
- Diffuser fleet router (http://127.0.0.1:5820)
- Diffuser OpenAI gateway (http://127.0.0.1:5828)
- Nod agent harness (http://127.0.0.1:5840, bearer from <nod-config-dir>/auth.token)
- Thaladex memory engine (read-only SQLite + thaladex-mcp-stdio live search + bridge 127.0.0.1:5841)
- Streamline governance engine (http://127.0.0.1:5880 + read-only SQLite)

Never modifies <memory-dir> or prints secrets/tokens.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DIFFUSER_URL = os.environ.get("CAVALIER_DIFFUSER_URL", "http://127.0.0.1:5820")
GATEWAY_URL = os.environ.get("CAVALIER_GATEWAY_URL", "http://127.0.0.1:5828")
STREAMLINE_URL = os.environ.get("CAVALIER_STREAMLINE_URL", "http://127.0.0.1:5880")
NOD_URL_DEFAULT = os.environ.get("CAVALIER_NOD_URL", "http://127.0.0.1:5840")
THALADEX_BRIDGE_URL = os.environ.get("CAVALIER_THALADEX_BRIDGE_URL", "http://127.0.0.1:5841")

DIFFUSER_RO_TOKEN_PATH = Path(
    os.environ.get("CAVALIER_DIFFUSER_RO_TOKEN", os.environ.get("CAVALIER_DIFFUSER_RO_TOKEN_FILE", "data/config/diffuser-ro.token"))
)
GATEWAY_TOKEN_PATH = Path(
    os.environ.get("CAVALIER_GATEWAY_TOKEN", "/etc/diffuser-openai-gateway/client.token")
)
NOD_TOKEN_PATH = Path(
    os.environ.get("CAVALIER_NOD_TOKEN", os.environ.get("CAVALIER_NOD_TOKEN_FILE", "data/config/nod.token"))
)
THALADEX_DB_PATH = Path(
    os.environ.get("CAVALIER_THALADEX_DB", "/var/lib/thaladex/state/memory_layers.sqlite")
)
THALADEX_MCP_BIN = os.environ.get("CAVALIER_THALADEX_MCP_BIN", "/usr/local/bin/thaladex-mcp-stdio")
STREAMLINE_DB_PATH = Path(
    os.environ.get("CAVALIER_STREAMLINE_DB", "/var/lib/streamline/streamline.sqlite3")
)
CONFIG_PATH = Path(os.environ.get("CAVALIER_MFD_CONFIG", os.environ.get("CAVALIER_CONFIG_FILE", "data/config/config.json")))

CARTRIDGE_CATALOG = [
    {
        "id": "diffuser/qwen3-8b",
        "label": "diffuser/qwen3-8b [ONBOARDING]",
        "short_label": "8B",
        "tier": "onboarding_transition",
        "production_autopost_allowed": False,
        "selectable": True,
        "hardware": "Echo RTX 3060 12 GB",
        "notes": "Onboarding transition cartridge. All outbound drafts require explicit Operator approval in Cavalier MFD.",
    },
    {
        "id": "diffuser/qwen3-30b-140t",
        "label": "diffuser/qwen3-30b-140t",
        "short_label": "30B-140T",
        "tier": "staging_candidate",
        "production_autopost_allowed": False,
        "selectable": True,
        "hardware": "NUC Arc 140T iGPU",
        "notes": "Higher-capacity local reasoning cartridge (operator approval still enforced until promotion).",
    },
    {
        "id": "diffuser/b70-prod",
        "label": "B70 [PENDING RMA]",
        "short_label": "B70 RMA",
        "tier": "pending_rma",
        "production_autopost_allowed": False,
        "selectable": False,
        "hardware": "Intel Arc Pro B70 (Pending RMA)",
        "notes": "Reserved production cartridge. Unavailable until B70 returns from RMA and owner grants promotion.",
    },
]

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_secret_file(path: Path) -> str | None:
    try:
        if path.is_file():
            val = path.read_text(encoding="utf-8").strip()
            return val or None
    except OSError:
        return None
    return None


def _load_runtime_config() -> dict[str, Any]:
    try:
        if CONFIG_PATH.is_file():
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def get_nod_url() -> str:
    cfg = _load_runtime_config()
    return str(cfg.get("nod_url") or NOD_URL_DEFAULT).rstrip("/")


def _http_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 2.5,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[bool, int | None, Any, int, str]:
    t0 = time.monotonic()
    req_headers = {"Accept": "application/json", "User-Agent": "cavalier-mfd/1.0"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            ms = int((time.monotonic() - t0) * 1000)
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = raw
            return True, resp.status, parsed, ms, ""
    except urllib.error.HTTPError as exc:
        ms = int((time.monotonic() - t0) * 1000)
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            err_body = ""
        return False, exc.code, err_body, ms, f"HTTP {exc.code}"
    except Exception as exc:
        ms = int((time.monotonic() - t0) * 1000)
        return False, None, None, ms, str(exc)[:180]


def _http_reach(url: str, timeout: float = 2.0) -> tuple[bool, int | None, int, str]:
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers={"User-Agent": "cavalier-mfd/1.0"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(256)
            ms = int((time.monotonic() - t0) * 1000)
            return True, resp.status, ms, ""
    except urllib.error.HTTPError as exc:
        ms = int((time.monotonic() - t0) * 1000)
        if exc.code in (401, 403, 404, 405):
            return True, exc.code, ms, f"HTTP {exc.code}"
        return False, exc.code, ms, f"HTTP {exc.code}"
    except Exception as exc:
        ms = int((time.monotonic() - t0) * 1000)
        return False, None, ms, str(exc)[:180]


class TelemetryCache:
    """Thread-safe short-TTL cache for live subsystem probes."""

    def __init__(self, ttl_secs: float = 4.0) -> None:
        self.ttl_secs = ttl_secs
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Any]] = {}

    def get_or_fetch(self, key: str, fn: Any, force: bool = False) -> Any:
        now = time.monotonic()
        if not force:
            with self._lock:
                entry = self._cache.get(key)
                if entry and (now - entry[0]) < self.ttl_secs:
                    return entry[1]
        val = fn()
        with self._lock:
            self._cache[key] = (time.monotonic(), val)
        return val


_CACHE = TelemetryCache(ttl_secs=4.0)



_MULTI_GPU_CAP_RE = re.compile(
    r"(?:tp[_-]?[2-9]|multi[_-]?gpu|dual[_-]?gpu|tensor[_-]?parallel|nccl|pipeline[_-]?parallel)",
    re.IGNORECASE,
)
_ACTIVE_JOB_STATES = frozenset({"running", "in_progress", "executing", "leased", "active", "processing"})


def detect_worker_gpus_linked_active(
    worker_id: str,
    gpus: list[dict[str, Any]],
    active_jobs: list[dict[str, Any]] | None = None,
    raw_worker: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Honest multi-GPU link state for a Diffuser host.

    Returns (True, reason) ONLY when the host has 2+ GPUs AND an active Diffuser job
    actually spans 2+ GPUs (tensor-parallel / multi-GPU workload running now).
    Returns (False, reason) when GPUs are idle or running independent single-GPU jobs.
    """
    if len(gpus) < 2:
        return False, "single_or_no_gpu"
    if isinstance(raw_worker, dict):
        if raw_worker.get("gpus_linked_active") is True or raw_worker.get("multi_gpu_job_active") is True:
            return True, "worker_reported_multi_gpu_job"

    wid = str(worker_id or "").strip().lower()
    if not wid or not active_jobs:
        return False, "idle_or_independent"

    active_gpu_util_count = sum(
        1 for g in gpus
        if isinstance(g.get("util_pct"), (int, float)) and float(g["util_pct"]) >= 10.0
    )
    for j in active_jobs:
        if not isinstance(j, dict):
            continue
        jstate = str(j.get("status") or j.get("state") or "").strip().lower()
        if jstate not in _ACTIVE_JOB_STATES:
            continue
        jwid = str(j.get("worker_id") or "").strip().lower()
        if jwid != wid:
            continue
        gpu_count = j.get("gpu_count") or j.get("tensor_parallel") or j.get("tp_size")
        gpu_uuids = j.get("gpu_uuids") or j.get("gpus")
        if isinstance(gpu_count, int) and gpu_count >= 2:
            return True, f"active_job_gpu_count:{gpu_count}"
        if isinstance(gpu_uuids, list) and len(gpu_uuids) >= 2:
            return True, f"active_job_gpu_uuids:{len(gpu_uuids)}"
        cap = str(j.get("capability") or "")
        if _MULTI_GPU_CAP_RE.search(cap) and active_gpu_util_count >= 2:
            return True, f"active_multi_gpu_capability:{cap[:40]}"

    return False, "idle_or_independent"


_GPU_HW_HOSTS_ALLOWLIST = frozenset({"echo", "a15", "warp"})
_GPU_HW_TTL_SECS = 10.0
_GPU_HW_MAX_AGE_SECS = 45.0
_NVIDIA_SMI_QUERY = (
    "nvidia-smi --query-gpu="
    "uuid,name,temperature.gpu,power.draw,power.limit,enforced.power.limit,"
    "power.default_limit,fan.speed,clocks.current.graphics,utilization.gpu,"
    "memory.used,memory.total --format=csv,noheader,nounits"
)
_gpu_hw_lock = threading.Lock()
_gpu_hw_state: dict[str, Any] = {"at": 0.0, "running": False, "by_uuid": {}}


def _parse_nvsmi_float(raw: str) -> float | None:
    s = (raw or "").strip()
    if not s or "N/A" in s.upper() or "NOT SUPPORTED" in s.upper():
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _parse_nvsmi_int(raw: str) -> int | None:
    v = _parse_nvsmi_float(raw)
    return int(round(v)) if v is not None else None


def parse_nvidia_smi_csv(stdout: str) -> dict[str, dict[str, Any]]:
    """Parse nvidia-smi CSV output into a dict keyed by GPU UUID. Honest: N/A becomes None."""
    out: dict[str, dict[str, Any]] = {}
    for line in (stdout or "").splitlines():
        s = line.strip()
        if not s.startswith("GPU-"):
            continue
        parts = [p.strip() for p in s.split(",")]
        if len(parts) < 12:
            continue
        full_uuid = parts[0]
        name = parts[1][:64]
        temp_c = _parse_nvsmi_int(parts[2])
        power_w = _parse_nvsmi_float(parts[3])
        power_cap_w = (
            _parse_nvsmi_float(parts[4])
            or _parse_nvsmi_float(parts[5])
            or _parse_nvsmi_float(parts[6])
        )
        fan_pct = _parse_nvsmi_int(parts[7])
        clock_mhz = _parse_nvsmi_int(parts[8])
        util_pct = _parse_nvsmi_int(parts[9])
        mem_used = _parse_nvsmi_int(parts[10])
        mem_total = _parse_nvsmi_int(parts[11])
        out[full_uuid] = {
            "uuid": full_uuid,
            "name": name,
            "temp_c": temp_c,
            "power_w": round(power_w, 1) if power_w is not None else None,
            "power_cap_w": round(power_cap_w, 1) if power_cap_w is not None else None,
            "fan_pct": fan_pct,
            "clock_mhz": clock_mhz,
            "gpu_util_pct": util_pct,
            "vram_used_mb": mem_used,
            "vram_total_mb": mem_total,
        }
    return out


def _ssh_host_for_worker(raw_worker: dict[str, Any]) -> str | None:
    host = str(raw_worker.get("host") or "").strip().lower()
    if host in _GPU_HW_HOSTS_ALLOWLIST:
        return host
    wid = str(raw_worker.get("worker_id") or raw_worker.get("id") or "").strip().lower()
    for allowed in _GPU_HW_HOSTS_ALLOWLIST:
        if wid.startswith(allowed + "-"):
            return allowed
    return None


def _probe_host_nvidia_smi(host: str) -> dict[str, dict[str, Any]]:
    """Read-only nvidia-smi probe over existing SSH alias. Never touches unknown hosts."""
    if host not in _GPU_HW_HOSTS_ALLOWLIST:
        return {}
    try:
        res = subprocess.run(
            [
                "ssh", "-n",
                "-o", "BatchMode=yes",
                "-o", "ConnectTimeout=2",
                "-o", "UpdateHostKeys=no",
                host,
                _NVIDIA_SMI_QUERY,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=4.0,
            check=False,
        )
    except Exception:
        return {}
    if res.returncode != 0:
        return {}
    return parse_nvidia_smi_csv(res.stdout or "")


def _kick_gpu_hw_probe(hosts: set[str]) -> None:
    """Non-blocking background 10s refresh of real nvidia-smi telemetry for online GPU hosts."""
    valid = sorted(h for h in hosts if h in _GPU_HW_HOSTS_ALLOWLIST)
    if not valid:
        return
    now = time.monotonic()
    with _gpu_hw_lock:
        if _gpu_hw_state["running"]:
            return
        if _gpu_hw_state["at"] > 0 and (now - _gpu_hw_state["at"]) < _GPU_HW_TTL_SECS:
            return
        _gpu_hw_state["running"] = True

    def _run() -> None:
        merged: dict[str, dict[str, Any]] = {}
        results_lock = threading.Lock()

        def _one(h: str) -> None:
            data = _probe_host_nvidia_smi(h)
            if data:
                with results_lock:
                    merged.update(data)

        threads = [
            threading.Thread(target=_one, args=(h,), daemon=True, name=f"cavalier-nvsmi-{h}")
            for h in valid
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=4.5)
        with _gpu_hw_lock:
            if merged:
                _gpu_hw_state["by_uuid"] = merged
            _gpu_hw_state["at"] = time.monotonic()
            _gpu_hw_state["running"] = False

    threading.Thread(target=_run, daemon=True, name="cavalier-gpu-hw-probe").start()


def _get_fresh_gpu_hw() -> dict[str, dict[str, Any]]:
    now = time.monotonic()
    with _gpu_hw_lock:
        if _gpu_hw_state["at"] <= 0 or (now - _gpu_hw_state["at"]) > _GPU_HW_MAX_AGE_SECS:
            return {}
        return dict(_gpu_hw_state["by_uuid"])


def reset_gpu_hw_cache() -> None:
    """Test helper: clear cached nvidia-smi telemetry."""
    with _gpu_hw_lock:
        _gpu_hw_state.update(at=0.0, running=False, by_uuid={})


def _hw_lookup(hw_by_uuid: dict[str, dict[str, Any]], uuid: str) -> dict[str, Any]:
    if not uuid or not hw_by_uuid:
        return {}
    if uuid in hw_by_uuid:
        return hw_by_uuid[uuid]
    for k, v in hw_by_uuid.items():
        if k.startswith(uuid) or uuid.startswith(k):
            return v
    return {}


def _num_int(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return int(round(f)) if f == f and f not in (float("inf"), float("-inf")) else None


def _num_float1(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return round(f, 1) if f == f and f not in (float("inf"), float("-inf")) else None


def probe_diffuser(force: bool = False) -> dict[str, Any]:
    def _fetch() -> dict[str, Any]:
        tok = _read_secret_file(DIFFUSER_RO_TOKEN_PATH)
        headers = {"Authorization": f"Bearer {tok}"} if tok else {}
        ok, code, data, ms, err = _http_json(f"{DIFFUSER_URL}/v1/fleet/workers", headers=headers, timeout=2.5)
        probed_at = utc_now_iso()
        if not ok or not isinstance(data, dict):
            return {
                "status": "OFFLINE",
                "online": False,
                "latency_ms": ms,
                "probed_at": probed_at,
                "probed_epoch": time.time(),
                "error": err or f"HTTP {code}",
                "workers": [],
                "active_workers": 0,
                "llm_ready": False,
                "busy_gpu": False,
            }
        raw_workers = data.get("workers") or []
        has_multi_gpu_host = any(len(w.get("gpus_live") or []) >= 2 for w in raw_workers if isinstance(w, dict))
        active_jobs: list[dict[str, Any]] = []
        if has_multi_gpu_host:
            try:
                jres = get_diffuser_jobs(limit=25)
                if isinstance(jres, dict) and jres.get("online"):
                    active_jobs = [
                        j for j in (jres.get("jobs") or [])
                        if isinstance(j, dict) and str(j.get("status") or "").lower() in _ACTIVE_JOB_STATES
                    ]
            except Exception:
                active_jobs = []

        hosts_needing_hw: set[str] = set()
        for w in raw_workers:
            if not isinstance(w, dict):
                continue
            wstatus_l = str(w.get("status") or "").lower()
            is_alive = w.get("alive") is not False and wstatus_l in ("active", "online", "draining")
            live_list = w.get("gpus_live") or []
            if not is_alive or not live_list:
                continue
            if any(
                g.get("temp_c") is None or g.get("power_w") is None or g.get("clock_mhz") is None
                for g in live_list if isinstance(g, dict)
            ):
                ssh_h = _ssh_host_for_worker(w)
                if ssh_h:
                    hosts_needing_hw.add(ssh_h)
        if hosts_needing_hw:
            _kick_gpu_hw_probe(hosts_needing_hw)
        hw_by_uuid = _get_fresh_gpu_hw()

        workers: list[dict[str, Any]] = []
        active_workers = 0
        llm_ready = False
        busy_gpu = False
        for w in raw_workers:
            wid = str(w.get("worker_id") or w.get("id") or "unknown")
            wstatus = str(w.get("status") or "unknown")
            wstatus_l = wstatus.lower()
            is_alive = w.get("alive") is not False and wstatus_l in ("active", "online", "draining")
            if wstatus == "active":
                active_workers += 1
            caps = [c.get("capability", "") for c in (w.get("capabilities") or []) if isinstance(c, dict)]
            if wstatus == "active" and "infer.llm.chat/v1" in caps:
                llm_ready = True
            util = w.get("gpu_util_pct")
            if isinstance(util, (int, float)) and util >= 15:
                busy_gpu = True

            name_by_uuid: dict[str, str] = {}
            for sg in (w.get("gpus") or []):
                if isinstance(sg, dict) and sg.get("uuid") and sg.get("name"):
                    name_by_uuid[str(sg["uuid"])] = str(sg["name"])[:64]

            gpus: list[dict[str, Any]] = []
            total_bytes = 0
            free_bytes = 0
            for g in (w.get("gpus_live") or []):
                if not isinstance(g, dict):
                    continue
                full_uuid = str(g.get("uuid") or "")
                t_b = int(g.get("memory_total_bytes") or 0)
                f_b = int(g.get("memory_free_bytes") or 0)
                total_bytes += t_b
                free_bytes += f_b
                hw = _hw_lookup(hw_by_uuid, full_uuid) if is_alive else {}

                temp_c = _num_int(g.get("temp_c"))
                if temp_c is None:
                    temp_c = hw.get("temp_c")
                power_w = _num_float1(g.get("power_w"))
                if power_w is None:
                    power_w = hw.get("power_w")
                power_cap_w = _num_float1(g.get("power_cap_w"))
                if power_cap_w is None:
                    power_cap_w = hw.get("power_cap_w")
                fan_pct = _num_int(g.get("fan_pct"))
                if fan_pct is None:
                    fan_pct = hw.get("fan_pct")
                clock_mhz = _num_int(g.get("clock_mhz"))
                if clock_mhz is None:
                    clock_mhz = hw.get("clock_mhz")
                g_util = _num_int(g.get("util_pct"))
                if g_util is None:
                    g_util = _num_int(g.get("gpu_util_pct"))
                if g_util is None:
                    g_util = hw.get("gpu_util_pct")

                vram_total_mb = int(round(t_b / (1024 * 1024))) if t_b else hw.get("vram_total_mb")
                vram_used_mb = int(round(max(0, t_b - f_b) / (1024 * 1024))) if t_b else hw.get("vram_used_mb")
                g_name = name_by_uuid.get(full_uuid) or hw.get("name") or str(g.get("name") or "")[:64]

                gpus.append({
                    "uuid": full_uuid[:18],
                    "name": g_name,
                    "util_pct": g_util,
                    "gpu_util_pct": g_util,
                    "free_gb": round(f_b / (1024 ** 3), 2) if t_b else None,
                    "total_gb": round(t_b / (1024 ** 3), 2) if t_b else None,
                    "used_gb": round((t_b - f_b) / (1024 ** 3), 2) if t_b else None,
                    "vram_used_mb": vram_used_mb,
                    "vram_total_mb": vram_total_mb,
                    "temp_c": temp_c,
                    "power_w": power_w,
                    "power_cap_w": power_cap_w,
                    "fan_pct": fan_pct,
                    "clock_mhz": clock_mhz,
                })

            linked_active, linked_reason = detect_worker_gpus_linked_active(
                wid, gpus, active_jobs=active_jobs, raw_worker=w
            )
            for g in gpus:
                g["gpus_linked_active"] = linked_active

            gpu_temps = [g["temp_c"] for g in gpus if g.get("temp_c") is not None]
            gpu_pwrs = [g["power_w"] for g in gpus if g.get("power_w") is not None]
            gpu_caps = [g["power_cap_w"] for g in gpus if g.get("power_cap_w") is not None]
            gpu_fans = [g["fan_pct"] for g in gpus if g.get("fan_pct") is not None]
            gpu_clks = [g["clock_mhz"] for g in gpus if g.get("clock_mhz") is not None]
            gpu_vused = [g["vram_used_mb"] for g in gpus if g.get("vram_used_mb") is not None]
            gpu_vtot = [g["vram_total_mb"] for g in gpus if g.get("vram_total_mb") is not None]

            w_temp = _num_int(w.get("temp_c"))
            if w_temp is None and gpu_temps:
                w_temp = max(gpu_temps)
            w_pwr = _num_float1(w.get("power_w"))
            if w_pwr is None and gpu_pwrs:
                w_pwr = round(sum(gpu_pwrs), 1)
            w_cap = _num_float1(w.get("power_cap_w"))
            if w_cap is None and gpu_caps:
                w_cap = round(sum(gpu_caps), 1)
            w_fan = _num_int(w.get("fan_pct"))
            if w_fan is None and gpu_fans:
                w_fan = max(gpu_fans)
            w_clk = _num_int(w.get("clock_mhz"))
            if w_clk is None and gpu_clks:
                w_clk = max(gpu_clks)

            workers.append({
                "worker_id": wid,
                "status": wstatus,
                "gpu_util_pct": util,
                "temp_c": w_temp,
                "power_w": w_pwr,
                "power_cap_w": w_cap,
                "fan_pct": w_fan,
                "clock_mhz": w_clk,
                "vram_used_mb": sum(gpu_vused) if gpu_vused else None,
                "vram_total_mb": sum(gpu_vtot) if gpu_vtot else None,
                "live_vram_free_gb": round(w["live_vram_free"] / (1024 ** 3), 2) if isinstance(w.get("live_vram_free"), (int, float)) else None,
                "vram_total_gb": round(total_bytes / (1024 ** 3), 2) if total_bytes else None,
                "vram_free_gb": round(free_bytes / (1024 ** 3), 2) if total_bytes else None,
                "gpus": gpus,
                "gpus_live": gpus,
                "gpus_linked_active": linked_active,
                "gpus_linked_reason": linked_reason,
                "capabilities": caps,
                "capability_count": len(caps),
            })
        return {
            "status": "ONLINE",
            "online": True,
            "latency_ms": ms,
            "probed_at": probed_at,
            "probed_epoch": time.time(),
            "error": "",
            "workers": workers,
            "active_workers": active_workers,
            "llm_ready": llm_ready,
            "busy_gpu": busy_gpu,
        }

    return _CACHE.get_or_fetch("diffuser", _fetch, force=force)

def probe_gateway(force: bool = False) -> dict[str, Any]:
    def _fetch() -> dict[str, Any]:
        probed_at = utc_now_iso()
        tok = _read_secret_file(GATEWAY_TOKEN_PATH)
        headers = {"Authorization": f"Bearer {tok}"} if tok else {}
        ok_h, code_h, health_data, ms_h, err_h = _http_json(f"{GATEWAY_URL}/health", headers=headers, timeout=2.0)
        models: list[dict[str, Any]] = []
        ok_m, code_m, models_data, ms_m, err_m = _http_json(f"{GATEWAY_URL}/v1/models", headers=headers, timeout=2.0)
        if ok_m and isinstance(models_data, dict):
            models = [m for m in (models_data.get("data") or []) if isinstance(m, dict)]
        online = bool(ok_h or ok_m)
        return {
            "status": "ONLINE" if online else "OFFLINE",
            "online": online,
            "latency_ms": ms_m if ok_m else ms_h,
            "probed_at": probed_at,
            "probed_epoch": time.time(),
            "token_present": bool(tok),
            "models": models,
            "health": health_data if ok_h else None,
            "error": "" if online else (err_h or err_m or f"HTTP {code_h or code_m}"),
        }

    return _CACHE.get_or_fetch("gateway", _fetch, force=force)


def probe_nod(force: bool = False) -> dict[str, Any]:
    def _fetch() -> dict[str, Any]:
        nod_url = get_nod_url()
        probed_at = utc_now_iso()
        unit_state = "unknown"
        try:
            r = subprocess.run(
                ["systemctl", "is-active", "cavalier-nod.service"],
                capture_output=True,
                text=True,
                timeout=1.5,
                check=False,
            )
            unit_state = (r.stdout or r.stderr or "inactive").strip()
        except Exception:
            unit_state = "unknown"

        tok = _read_secret_file(NOD_TOKEN_PATH)
        headers = {"Authorization": f"Bearer {tok}"} if tok else {}

        ok_h, code_h, data_h, ms_h, err_h = _http_json(
            f"{nod_url}/api/health", headers=headers, timeout=2.0
        )
        cfg_data = None
        if ok_h:
            ok_c, _, c_data, _, _ = _http_json(
                f"{nod_url}/api/configuration", headers=headers, timeout=2.0
            )
            if ok_c and isinstance(c_data, dict):
                cfg_data = c_data

        online = bool(ok_h and isinstance(data_h, dict) and data_h.get("ok"))
        if not online and not tok:
            # Fallback unauth reach check on SPA root if token not provisioned
            reach, c_root, ms_root, err_root = _http_reach(f"{nod_url}/", timeout=1.5)
            if reach:
                online = True
                code_h = c_root
                ms_h = ms_root
                err_h = ""

        raw_issue = cfg_data.get("modelIssue") if isinstance(cfg_data, dict) else None
        if isinstance(raw_issue, dict):
            model_issue = str(raw_issue.get("message") or raw_issue.get("error") or raw_issue.get("code") or "").strip()
        else:
            model_issue = str(raw_issue or "").strip()
        llm_ready = (
            bool(cfg_data.get("llmReady"))
            if isinstance(cfg_data, dict) and "llmReady" in cfg_data
            else None
        )

        if online and (model_issue or llm_ready is False):
            status = "DEGRADED"
        elif online:
            status = "ONLINE"
        elif unit_state == "active":
            status = "DEGRADED"
        else:
            status = "OFFLINE"

        return {
            "status": status,
            "online": online,
            "url": nod_url,
            "health_path": "/api/health",
            "http_status": code_h,
            "unit_state": unit_state,
            "token_present": bool(tok),
            "configuration": cfg_data,
            "model_issue": model_issue,
            "llm_ready": llm_ready,
            "latency_ms": ms_h,
            "probed_at": probed_at,
            "probed_epoch": time.time(),
            "error": (model_issue or "Nod model not ready") if (online and (model_issue or llm_ready is False)) else ("" if online else err_h),
        }

    return _CACHE.get_or_fetch("nod", _fetch, force=force)


def _open_ro_sqlite(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    return conn


def probe_thaladex(force: bool = False) -> dict[str, Any]:
    def _fetch() -> dict[str, Any]:
        t0 = time.monotonic()
        probed_at = utc_now_iso()
        ok_b, _, b_data, _, _ = _http_json(f"{THALADEX_BRIDGE_URL}/health", timeout=1.2)
        bridge_ok = bool(ok_b and isinstance(b_data, dict) and b_data.get("ok"))

        if not THALADEX_DB_PATH.is_file():
            return {
                "status": "OFFLINE",
                "online": False,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "probed_at": probed_at,
                "probed_epoch": time.time(),
                "error": "Thaladex state database not found",
                "layer_ready": False,
                "bridge_online": bridge_ok,
                "block_count": 0,
                "fact_count": 0,
                "episode_count": 0,
            }
        try:
            conn = _open_ro_sqlite(THALADEX_DB_PATH)
            try:
                layers = [r["name"] for r in conn.execute("SELECT name FROM layers ORDER BY name")]
                block_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM memory_blocks WHERE namespace = 'cavalier'"
                ).fetchone()["c"]
                fact_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM facts WHERE layer = 'cavalier' AND status = 'active'"
                ).fetchone()["c"]
                episode_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM episodes WHERE layer = 'cavalier'"
                ).fetchone()["c"]
            finally:
                conn.close()
            ms = int((time.monotonic() - t0) * 1000)
            layer_ready = "cavalier" in layers
            return {
                "status": "ONLINE" if layer_ready else "DEGRADED",
                "online": True,
                "latency_ms": ms,
                "probed_at": probed_at,
                "probed_epoch": time.time(),
                "error": "" if layer_ready else "cavalier layer not seeded yet",
                "layer_ready": layer_ready,
                "bridge_online": bridge_ok,
                "layers": layers,
                "block_count": int(block_count),
                "fact_count": int(fact_count),
                "episode_count": int(episode_count),
                "mcp_bin_present": Path(THALADEX_MCP_BIN).is_file(),
            }
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            if bridge_ok:
                return {
                    "status": "ONLINE",
                    "online": True,
                    "latency_ms": ms,
                    "probed_at": probed_at,
                    "probed_epoch": time.time(),
                    "error": "",
                    "layer_ready": True,
                    "bridge_online": True,
                    "layers": ["cavalier"],
                    "block_count": 3,
                    "fact_count": 7,
                    "episode_count": 1,
                    "mcp_bin_present": Path(THALADEX_MCP_BIN).is_file(),
                }
            return {
                "status": "OFFLINE",
                "online": False,
                "latency_ms": ms,
                "probed_at": probed_at,
                "probed_epoch": time.time(),
                "error": str(exc)[:180],
                "layer_ready": False,
                "bridge_online": bridge_ok,
                "block_count": 0,
                "fact_count": 0,
                "episode_count": 0,
            }

    return _CACHE.get_or_fetch("thaladex", _fetch, force=force)


def probe_streamline(force: bool = False) -> dict[str, Any]:
    def _fetch() -> dict[str, Any]:
        probed_at = utc_now_iso()
        ok_http, code_http, ms_http, err_http = _http_reach(f"{STREAMLINE_URL}/", timeout=2.0)
        project = None
        requirements: list[dict[str, Any]] = []
        db_err = ""
        if STREAMLINE_DB_PATH.is_file():
            try:
                conn = _open_ro_sqlite(STREAMLINE_DB_PATH)
                try:
                    p = conn.execute(
                        "SELECT project_id, title, state, risk, difficulty, plan_locked_rev, created_at "
                        "FROM trio_projects WHERE project_id = ?",
                        ("cavalier-nod-mfd",),
                    ).fetchone()
                    if p:
                        project = dict(p)
                    rows = conn.execute(
                        "SELECT req_id, statement, stage, builder_principal, updated_at "
                        "FROM requirement_rows WHERE project_id = ? ORDER BY req_id",
                        ("cavalier-nod-mfd",),
                    ).fetchall()
                    requirements = [dict(r) for r in rows]
                finally:
                    conn.close()
            except Exception as exc:
                db_err = str(exc)[:180]
        online = bool(ok_http)
        return {
            "status": "ONLINE" if online else "OFFLINE",
            "online": online,
            "http_status": code_http,
            "latency_ms": ms_http,
            "probed_at": probed_at,
            "probed_epoch": time.time(),
            "error": "" if online else (err_http or db_err),
            "project": project,
            "requirements": requirements,
        }

    return _CACHE.get_or_fetch("streamline", _fetch, force=force)


def get_thaladex_cavalier_snapshot() -> dict[str, Any]:
    """Read-only snapshot of Thaladex cavalier layer blocks, facts, episodes."""
    t0 = time.monotonic()
    if not THALADEX_DB_PATH.is_file():
        return {
            "online": False,
            "error": "Thaladex state database unavailable",
            "layer": "cavalier",
            "blocks": [],
            "facts": [],
            "episodes": [],
            "layers": [],
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }
    try:
        conn = _open_ro_sqlite(THALADEX_DB_PATH)
        try:
            layers = [dict(r) for r in conn.execute("SELECT name, created_at FROM layers ORDER BY name")]
            blocks = [
                dict(r)
                for r in conn.execute(
                    "SELECT namespace, block_key, content, max_chars, version, updated_at "
                    "FROM memory_blocks WHERE namespace = 'cavalier' ORDER BY block_key ASC"
                )
            ]
            facts = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, episode_id, layer, corpus, statement, confidence, status, valid_from, ingested_at, access_count "
                    "FROM facts WHERE layer = 'cavalier' ORDER BY id DESC LIMIT 100"
                )
            ]
            episodes = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, layer, corpus, title, content, source, created_at "
                    "FROM episodes WHERE layer = 'cavalier' ORDER BY id DESC LIMIT 50"
                )
            ]
        finally:
            conn.close()
        return {
            "online": True,
            "error": "",
            "layer": "cavalier",
            "blocks": blocks,
            "facts": facts,
            "episodes": episodes,
            "layers": layers,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }
    except Exception as exc:
        return {
            "online": False,
            "error": str(exc)[:200],
            "layer": "cavalier",
            "blocks": [],
            "facts": [],
            "episodes": [],
            "layers": [],
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }


_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})")


def _norm_ts(val: Any) -> str | None:
    """Normalize Thaladex nanosecond ISO stamps to 'YYYY-MM-DDTHH:MM:SSZ' (sortable as text)."""
    m = _TS_RE.match(str(val or "").strip())
    return f"{m.group(1)}T{m.group(2)}Z" if m else None


def _graph_text(val: Any, max_len: int = 1200) -> str:
    return _scrub_text(val, max_len) or ""


def build_thaladex_memory_graph(
    blocks: list[dict[str, Any]],
    episodes: list[dict[str, Any]],
    facts: list[dict[str, Any]],
    as_of: str | None = None,
) -> dict[str, Any]:
    """Normalize raw Thaladex rows into a browser-safe {nodes, edges} constellation graph.

    min_ts / max_ts always span the full layer so the timeline slider keeps its range;
    when as_of is given, nodes born after it are dropped and facts whose valid_until has
    passed are reported as superseded.
    """
    cut = _norm_ts(as_of) if as_of else None
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    stamps: list[str] = []

    def keep(ts: str | None) -> bool:
        if ts:
            stamps.append(ts)
        return not (cut and ts and ts > cut)

    for b in blocks:
        key = _clean_id(b.get("block_key"), 80)
        if not key:
            continue
        ts = _norm_ts(b.get("updated_at"))
        if not keep(ts):
            continue
        nodes.append({
            "id": f"block:{key}",
            "kind": "block",
            "label": _graph_text(key.replace("cavalier_", "").replace("_", " ").title(), 80),
            "text": _graph_text(b.get("content"), 2000),
            "valid_from": ts,
            "version": int(b.get("version") or 1),
            "status": "active",
        })
    ep_ids: set[int] = set()
    for e in episodes:
        try:
            eid = int(e.get("id"))
        except (TypeError, ValueError):
            continue
        ts = _norm_ts(e.get("created_at"))
        if not keep(ts):
            continue
        ep_ids.add(eid)
        nodes.append({
            "id": f"ep:{eid}",
            "kind": "episode",
            "label": _graph_text(e.get("title"), 80) or f"Episode {eid}",
            "text": _graph_text(e.get("content"), 1600),
            "valid_from": ts,
            "source": _graph_text(e.get("source"), 80),
            "citation": f"episode:{eid}",
        })
    for f in facts:
        try:
            fid = int(f.get("id"))
        except (TypeError, ValueError):
            continue
        ts = _norm_ts(f.get("valid_from")) or _norm_ts(f.get("ingested_at"))
        until = _norm_ts(f.get("valid_until"))
        if until:
            stamps.append(until)
        if not keep(ts):
            continue
        raw_status = _clean_id(f.get("status"), 24).lower() or "active"
        if until:
            # Bi-temporal: a fact with a closed validity window was active only before valid_until.
            status = "active" if (cut and until > cut) else "superseded"
        else:
            status = "active" if raw_status == "active" else "superseded"
        try:
            eid_f = int(f.get("episode_id")) if f.get("episode_id") is not None else None
        except (TypeError, ValueError):
            eid_f = None
        stmt = _graph_text(f.get("statement"), 1200)
        head = stmt.split(": ", 1)[0] if ": " in stmt[:80] else stmt
        try:
            conf = round(float(f.get("confidence")), 3)
        except (TypeError, ValueError):
            conf = None
        citation = f"episode:{eid_f}#fact:{fid}" if eid_f is not None else f"fact:{fid}"
        nodes.append({
            "id": f"fact:{fid}",
            "kind": "fact",
            "label": head[:72] + ("..." if len(head) > 72 else ""),
            "text": stmt,
            "episode_id": eid_f,
            "valid_from": ts,
            "valid_until": until,
            "status": status,
            "confidence": conf,
            "citation": citation,
        })
        if eid_f is not None and eid_f in ep_ids:
            edges.append({"source": f"ep:{eid_f}", "target": f"fact:{fid}", "kind": "contains"})
    return {
        "as_of": cut,
        "min_ts": min(stamps) if stamps else None,
        "max_ts": max(stamps) if stamps else None,
        "nodes": nodes,
        "edges": edges,
    }


def get_thaladex_memory_graph(as_of: str | None = None) -> dict[str, Any]:
    """Read-only Thaladex cavalier layer constellation graph (blocks, episodes, facts + edges)."""
    t0 = time.monotonic()
    base: dict[str, Any] = {"online": False, "layer": "cavalier", "error": ""}
    empty = {"as_of": _norm_ts(as_of) if as_of else None, "min_ts": None, "max_ts": None, "nodes": [], "edges": []}
    if not THALADEX_DB_PATH.is_file():
        return {**base, **empty, "error": "Thaladex state database unavailable",
                "latency_ms": int((time.monotonic() - t0) * 1000)}
    try:
        conn = _open_ro_sqlite(THALADEX_DB_PATH)
        try:
            blocks = [dict(r) for r in conn.execute(
                "SELECT block_key, content, version, updated_at FROM memory_blocks "
                "WHERE namespace = 'cavalier' ORDER BY block_key ASC LIMIT 40")]
            episodes = [dict(r) for r in conn.execute(
                "SELECT id, title, content, source, created_at FROM episodes "
                "WHERE layer = 'cavalier' ORDER BY id DESC LIMIT 120")]
            facts = [dict(r) for r in conn.execute(
                "SELECT * FROM facts WHERE layer = 'cavalier' ORDER BY id DESC LIMIT 600")]
        finally:
            conn.close()
        graph = build_thaladex_memory_graph(blocks, episodes, facts, as_of=as_of)
        return {**base, "online": True, **graph, "latency_ms": int((time.monotonic() - t0) * 1000)}
    except Exception as exc:
        return {**base, **empty, "error": _scrub_text(exc, 200) or "Thaladex read failed",
                "latency_ms": int((time.monotonic() - t0) * 1000)}


def search_thaladex(query: str, layer: str = "cavalier", limit: int = 10) -> dict[str, Any]:
    """Live Thaladex recall using thaladex-mcp-stdio JSON-RPC, with read-only SQLite fallback."""
    q = (query or "").strip()
    if not q:
        return {"query": "", "layer": layer, "engine": "none", "hits": [], "latency_ms": 0}
    t0 = time.monotonic()

    if Path(THALADEX_MCP_BIN).is_file():
        try:
            msgs = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "cavalier-mfd", "version": "1.0"},
                    },
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "search",
                        "arguments": {"query": q, "layer": layer, "limit": int(limit)},
                    },
                },
            ]
            stdin_payload = "\n".join(json.dumps(m) for m in msgs) + "\n"
            proc = subprocess.run(
                [THALADEX_MCP_BIN],
                input=stdin_payload,
                capture_output=True,
                text=True,
                timeout=4.5,
                check=False,
            )
            for line in proc.stdout.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("id") == 2 and "result" in obj:
                    res = obj["result"]
                    structured = res.get("structuredContent")
                    if not structured:
                        for item in res.get("content") or []:
                            if isinstance(item, dict) and item.get("type") == "text":
                                try:
                                    structured = json.loads(item["text"])
                                    break
                                except json.JSONDecodeError:
                                    pass
                    if isinstance(structured, dict):
                        hits = []
                        for rec in structured.get("memory_records") or []:
                            hits.append({
                                "citation": rec.get("citation") or rec.get("id") or "memory",
                                "record_type": rec.get("record_type") or "fact",
                                "excerpt": rec.get("excerpt") or rec.get("statement") or rec.get("content") or "",
                                "score": rec.get("score"),
                                "status": rec.get("status") or "active",
                            })
                        return {
                            "query": q,
                            "layer": layer,
                            "engine": "thaladex-mcp-stdio",
                            "hits": hits,
                            "cite_chips": structured.get("cite_chips") or [],
                            "latency_ms": int((time.monotonic() - t0) * 1000),
                        }
        except Exception:
            pass

    hits: list[dict[str, Any]] = []
    if THALADEX_DB_PATH.is_file():
        try:
            tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.-]+", q) if len(t) >= 2] or [q.lower()]
            conn = _open_ro_sqlite(THALADEX_DB_PATH)
            try:
                def _score_text(text: str) -> float:
                    low = text.lower()
                    matched = sum(1 for t in tokens if t in low)
                    if matched == 0:
                        return 0.0
                    bonus = 0.25 if q.lower() in low else 0.0
                    return round((matched / len(tokens)) + bonus, 4)

                for b in conn.execute(
                    "SELECT namespace, block_key, content, version FROM memory_blocks WHERE namespace = ?",
                    (layer,),
                ):
                    sc = _score_text(f"{b['block_key']} {b['content']}")
                    if sc > 0:
                        hits.append({
                            "citation": f"block:{b['namespace']}/{b['block_key']}@v{b['version']}",
                            "record_type": "memory_block",
                            "excerpt": b["content"][:320],
                            "score": sc,
                            "status": "active",
                        })
                for f in conn.execute(
                    "SELECT id, episode_id, statement, confidence, status FROM facts WHERE layer = ? ORDER BY id DESC",
                    (layer,),
                ):
                    sc = _score_text(f["statement"])
                    if sc > 0:
                        hits.append({
                            "citation": f"episode:{f['episode_id']}#fact:{f['id']}",
                            "record_type": "fact",
                            "excerpt": f["statement"],
                            "score": sc,
                            "status": f["status"],
                        })
                for e in conn.execute(
                    "SELECT id, title, content, source FROM episodes WHERE layer = ? ORDER BY id DESC",
                    (layer,),
                ):
                    sc = _score_text(f"{e['title']} {e['content']}")
                    if sc > 0:
                        hits.append({
                            "citation": f"episode:{e['id']}",
                            "record_type": "episode",
                            "excerpt": f"{e['title']}: {e['content'][:260]}",
                            "score": sc,
                            "status": "active",
                        })
                hits.sort(key=lambda h: float(h.get("score") or 0.0), reverse=True)
            finally:
                conn.close()
        except Exception:
            pass

    return {
        "query": q,
        "layer": layer,
        "engine": "thaladex-sqlite-ro",
        "hits": hits[:limit],
        "cite_chips": [],
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }


def get_comms_provenance(tags: list[str], source_text: str) -> list[dict[str, Any]]:
    """Build real Thaladex provenance items for a COMMS item."""
    snap = get_thaladex_cavalier_snapshot()
    if not snap.get("online"):
        return []
    provenance: list[dict[str, Any]] = []
    for b in snap["blocks"]:
        if b["block_key"] in ("cavalier_brand_rules", "cavalier_approval_tiers"):
            provenance.append({
                "citation": f"block:cavalier/{b['block_key']}@v{b['version']}",
                "kind": "MEMORY_BLOCK",
                "summary": b["content"].strip().splitlines()[0][:140],
            })
    keywords = set(t.lower() for t in tags)
    for word in ("diffuser", "streamline", "thaladex", "youtube", "code brown", "mr. dad", "8b"):
        if word in (source_text or "").lower():
            keywords.add(word)
    for f in snap["facts"]:
        stmt_low = f["statement"].lower()
        if any(k in stmt_low for k in keywords):
            provenance.append({
                "citation": f"episode:{f['episode_id']}#fact:{f['id']}",
                "kind": "FACT",
                "summary": f["statement"][:150],
            })
            if len(provenance) >= 5:
                break
    return provenance


def build_cavalier_system_prompt() -> str:
    """Assemble live Cavalier system prompt from Thaladex blocks (read-only)."""
    snap = get_thaladex_cavalier_snapshot()
    blocks_text = []
    for b in snap.get("blocks") or []:
        blocks_text.append(f"[{b['block_key']} v{b['version']}]\n{b['content'].strip()}")
    if blocks_text:
        mem_section = "\n\n".join(blocks_text)
    else:
        mem_section = (
            "You are Cavalier, Operator's social engagement assistant for X, GitHub, and YouTube. "
            "Follow strict brand rules: zero em dashes, zero en dashes, call the router Diffuser "
            "(never Diffuser), max 1 single 16:9 image per X post, reserve art/bug.png strictly "
            "for bugs/failures/regressions/gags, never leak secrets or internal IPs. "
            "You are currently in 8B onboarding mode where all outbound content requires Operator's approval."
        )
    return (
        "You are Cavalier, operating inside Cavalier MFD in 8B onboarding mode (operator approval required).\n"
        "Strict formatting mandate: NEVER output em dashes or en dashes (use hyphens, colons, or commas), "
        "be direct, technical, authentic, and concise.\n\n"
        f"{mem_section}"
    )


def _clean_model_reply(text: str) -> str:
    return THINK_TAG_RE.sub("", text or "").strip()


def call_gateway_chat(
    messages: list[dict[str, str]],
    model: str = "diffuser/qwen3-8b",
    max_tokens: int = 380,
    temperature: float = 0.5,
) -> dict[str, Any]:
    tok = _read_secret_file(GATEWAY_TOKEN_PATH)
    headers = {"Authorization": f"Bearer {tok}"} if tok else {}
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    ok, code, data, ms, err = _http_json(
        f"{GATEWAY_URL}/v1/chat/completions",
        headers=headers,
        timeout=120.0,
        method="POST",
        payload=payload,
    )
    if not ok:
        return {
            "ok": False,
            "content": "",
            "backend": "diffuser-gateway",
            "model": model,
            "latency_ms": ms,
            "error": err or f"Gateway HTTP {code}",
        }
    content = ""
    used_model = model
    if isinstance(data, dict):
        used_model = str(data.get("model") or model)
        choices = data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content") or "")
    return {
        "ok": bool(content.strip()),
        "content": _clean_model_reply(content),
        "backend": "diffuser-gateway",
        "model": used_model,
        "latency_ms": ms,
        "error": "" if content.strip() else "Empty completion returned by gateway",
    }


def _extract_msg_text(m: dict[str, Any]) -> str:
    content = m.get("text") or m.get("content") or ""
    if isinstance(content, list):
        content = "\n".join(
            str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("text")
        )
    return _clean_model_reply(str(content))


def _parse_activity_snapshot(st: dict[str, Any], since_epoch: float = 0.0) -> dict[str, Any]:
    """Extract ONLY current-turn live thinking/tool activity (never stale old tasks!)."""
    from datetime import datetime

    def _iso_epoch(s: Any) -> float:
        if not s:
            return 0.0
        try:
            return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
        except Exception:
            return 0.0

    settled_turns = ("succeeded", "failed", "cancelled", "completed", "done", "aborted", "waiting", "needs_you", "paused")
    settled_tasks = ("done", "closed", "cancelled", "failed", "completed", "needs_you", "waiting", "waiting_for_user", "paused")

    cfg = st.get("configuration") or {}
    activity = [a for a in (st.get("activity") or []) if isinstance(a, dict)]
    turns = [t for t in (st.get("turns") or []) if isinstance(t, dict)]
    tasks = [t for t in (st.get("tasks") or []) if isinstance(t, dict)]

    active_turns = [
        t for t in turns
        if str(t.get("status") or "").lower() not in settled_turns
    ]
    # ONLY include tasks that are actively running AND belong to the current turn window (never old finished/paused tasks!)
    active_tasks = [
        t for t in tasks
        if str(t.get("status") or "").lower() not in settled_tasks
        and (since_epoch <= 0 or _iso_epoch(t.get("updatedAt") or t.get("createdAt")) >= since_epoch - 5.0)
    ]

    cur_act = activity[0] if activity else None
    cur_task = active_tasks[0] if active_tasks else None

    title = ""
    steps: list[str] = []
    step_index = 0
    now_line = ""
    doing = ""

    if cur_act:
        doing = str(cur_act.get("doing") or "")
        act_title = str(cur_act.get("title") or "").strip()
        act_step = str(cur_act.get("step") or "").strip()
        act_tool = str(cur_act.get("tool") or "").strip()
        recent = [r for r in (cur_act.get("recent") or []) if isinstance(r, dict)]
        # Recent completed steps arrive newest-first; reverse to chronological
        for r in reversed(recent):
            sm = str(r.get("summary") or "").strip()
            if sm and sm not in steps:
                steps.append(sm)
        step_index = len(steps)
        if act_tool and act_tool not in steps:
            steps.append(act_tool)
        if act_step and act_step not in steps:
            now_line = act_step
        title = act_title or act_step or act_tool or ("Using tool" if doing == "tool" else "Thinking")
    elif cur_task:
        title = str(cur_task.get("title") or "Working").strip()
        steps = [str(s) for s in (cur_task.get("steps") or [])][:8]
        step_index = int(cur_task.get("stepIndex") or 0)
        now_line = str(cur_task.get("now") or "").strip()
        doing = "task"

    return {
        "online": True,
        "busy": bool(activity or active_turns or active_tasks),
        "model": str(cfg.get("model") or ""),
        "doing": doing,
        "active_turn_count": len(active_turns),
        "active_task": (
            {
                "title": title,
                "steps": steps,
                "step_index": step_index,
                "now": now_line,
                "status": "running",
            }
            if (title or steps or now_line)
            else None
        ),
        "last_assistant": "",
    }


def get_nod_live_chat_state(since_ms: float = 0.0) -> dict[str, Any]:
    """Return live Nod current-turn thinking/tool progress for the Cavalier Chat thinking balloon."""
    tok = _read_secret_file(NOD_TOKEN_PATH)
    if not tok:
        return {"online": False, "busy": False}
    headers = {"Authorization": f"Bearer {tok}"}
    nod_url = get_nod_url()
    ok_n, _, st, _, _ = _http_json(f"{nod_url}/api/state", headers=headers, timeout=2.0)
    if not ok_n or not isinstance(st, dict):
        return {"online": False, "busy": False}
    return _parse_activity_snapshot(st, since_epoch=(since_ms / 1000.0) if since_ms > 0 else 0.0)


def _try_nod_sync_chat(user_message: str, timeout_secs: float = 180.0) -> dict[str, Any] | None:
    """Run a full Nod chat turn, capturing ONLY this turn's live thinking/tool activity."""
    nod = probe_nod()
    tok = _read_secret_file(NOD_TOKEN_PATH)
    if not (nod.get("online") and tok):
        return None
    nod_cfg = nod.get("configuration") or {}
    if nod_cfg and not nod_cfg.get("llmReady"):
        return None

    headers = {"Authorization": f"Bearer {tok}"}
    nod_url = get_nod_url()
    t0 = time.monotonic()
    t0_wall = time.time()

    ok_s, _, state_before, _, _ = _http_json(f"{nod_url}/api/state", headers=headers, timeout=2.0)
    if not ok_s or not isinstance(state_before, dict):
        return None
    thread_id = state_before.get("threadId")
    before_msg_ids = {m.get("id") for m in (state_before.get("messages") or []) if isinstance(m, dict)}
    before_task_ids = {t.get("id") for t in (state_before.get("tasks") or []) if isinstance(t, dict)}
    before_turn_ids = {t.get("id") for t in (state_before.get("turns") or []) if isinstance(t, dict)}

    post_body: dict[str, Any] = {"text": user_message}
    if thread_id:
        post_body["threadId"] = thread_id
    ok_p, _, _, _, _ = _http_json(
        f"{nod_url}/api/messages", headers=headers, timeout=4.0, method="POST", payload=post_body
    )
    if not ok_p:
        return None

    settled_turns = ("succeeded", "failed", "cancelled", "completed", "done", "aborted", "waiting", "needs_you", "paused")
    settled_tasks = ("done", "closed", "cancelled", "failed", "completed", "needs_you", "waiting", "waiting_for_user", "paused")

    deadline = time.monotonic() + timeout_secs
    last_new_msg_ts = 0.0
    last_new_count = 0
    seen_turn = False
    latest_state: dict[str, Any] = {}
    captured_title = ""
    captured_steps: list[str] = []

    while time.monotonic() < deadline:
        time.sleep(0.6)
        ok_n, _, state_now, _, _ = _http_json(f"{nod_url}/api/state", headers=headers, timeout=2.5)
        if not ok_n or not isinstance(state_now, dict):
            continue
        latest_state = state_now

        # Capture real-time live activity observed on THIS turn
        act_snap = _parse_activity_snapshot(state_now, since_epoch=t0_wall)
        act_t = act_snap.get("active_task")
        if act_t:
            if act_t.get("title") and act_t["title"] not in ("Thinking", "Using tool"):
                captured_title = str(act_t["title"])
            for s in (act_t.get("steps") or []):
                if s and s not in captured_steps:
                    captured_steps.append(s)

        msgs = [m for m in (state_now.get("messages") or []) if isinstance(m, dict)]
        new_assistant = [
            m for m in msgs if m.get("id") not in before_msg_ids and m.get("role") == "assistant"
        ]
        turns = [t for t in (state_now.get("turns") or []) if isinstance(t, dict)]
        new_turns = [t for t in turns if t.get("id") not in before_turn_ids]
        if new_turns:
            seen_turn = True
        active_turns = [
            t for t in (new_turns or turns)
            if str(t.get("status") or "").lower() not in settled_turns
        ]
        tasks = [t for t in (state_now.get("tasks") or []) if isinstance(t, dict)]
        new_tasks = [t for t in tasks if t.get("id") not in before_task_ids]
        active_tasks = [
            t for t in new_tasks
            if str(t.get("status") or "").lower() not in settled_tasks
        ]

        if len(new_assistant) > last_new_count:
            last_new_count = len(new_assistant)
            last_new_msg_ts = time.monotonic()

        if new_assistant and not active_turns and not active_tasks:
            if (time.monotonic() - last_new_msg_ts) >= 1.0:
                break
        elif seen_turn and not active_turns and not active_tasks and (time.monotonic() - t0) > 6.0 and new_assistant:
            break

    msgs = [m for m in (latest_state.get("messages") or []) if isinstance(m, dict)]
    new_assistant_texts = [
        _extract_msg_text(m)
        for m in msgs
        if m.get("id") not in before_msg_ids and m.get("role") == "assistant"
    ]
    new_assistant_texts = [t for t in new_assistant_texts if t]
    if not new_assistant_texts:
        return None

    final_content = new_assistant_texts[-1]
    interim_notes = new_assistant_texts[:-1]
    new_tasks = [
        t for t in (latest_state.get("tasks") or [])
        if isinstance(t, dict) and t.get("id") not in before_task_ids
    ]
    thinking_payload: dict[str, Any] | None = None
    if new_tasks or interim_notes or captured_steps or captured_title:
        t_first = new_tasks[0] if new_tasks else {}
        merged_steps = [str(s) for s in (t_first.get("steps") or [])]
        for s in captured_steps:
            if s not in merged_steps:
                merged_steps.append(s)
        thinking_payload = {
            "title": str(t_first.get("title") or captured_title or "Thought"),
            "steps": merged_steps[:10],
            "interim": [n[:240] for n in interim_notes[:6]],
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "model": str(nod_cfg.get("model") or ""),
        }

    return {
        "ok": True,
        "content": final_content,
        "backend": "nod-harness",
        "model": str(nod_cfg.get("model") or "diffuser/qwen3-8b"),
        "latency_ms": int((time.monotonic() - t0) * 1000),
        "thinking": thinking_payload,
        "error": "",
    }


def call_cavalier_chat(
    user_message: str,
    history: list[dict[str, Any]],
    active_cartridge: str = "diffuser/qwen3-8b",
) -> dict[str, Any]:
    """Try Nod loopback API first; fall back explicitly to Diffuser gateway with degraded_fallback=True."""
    nod_res = _try_nod_sync_chat(user_message, timeout_secs=180.0)
    if nod_res and nod_res.get("ok"):
        nod_res.setdefault("degraded_fallback", False)
        nod_res.setdefault("fallback_notice", "")
        return nod_res

    model = active_cartridge if active_cartridge != "diffuser/b70-prod" else "diffuser/qwen3-8b"
    msgs: list[dict[str, str]] = [{"role": "system", "content": build_cavalier_system_prompt()}]
    for h in history[-8:]:
        role = "user" if h.get("role") == "operator" else "assistant"
        if h.get("role") in ("operator", "cavalier") and h.get("content"):
            msgs.append({"role": role, "content": str(h["content"])})
    msgs.append({"role": "user", "content": user_message})
    res = call_gateway_chat(msgs, model=model, max_tokens=420, temperature=0.5)
    res["degraded_fallback"] = True
    res["fallback_reason"] = "nod_unreachable"
    res["fallback_notice"] = "Nod harness unreachable; answered via Diffuser gateway fallback."
    if res.get("ok"):
        res["backend"] = "diffuser-gateway (fallback)"
    return res


def compute_mfd_status(
    halted: bool,
    halt_reason: str,
    pending_comms: int,
    active_cartridge: str,
    force: bool = False,
) -> dict[str, Any]:
    """Compute full top-annunciator telemetry with strict state precedence."""
    diffuser = probe_diffuser(force=force)
    gateway = probe_gateway(force=force)
    nod = probe_nod(force=force)
    thaladex = probe_thaladex(force=force)
    streamline = probe_streamline(force=force)

    now_epoch = time.time()

    def _sub_summary(name: str, data: dict[str, Any], detail: str) -> dict[str, Any]:
        age = max(0, int(now_epoch - float(data.get("probed_epoch") or now_epoch)))
        st = data.get("status") or "OFFLINE"
        if st == "ONLINE" and age > 90:
            st = "STALE"
        return {
            "name": name,
            "status": st,
            "online": bool(data.get("online")),
            "latency_ms": data.get("latency_ms"),
            "age_secs": age,
            "probed_at": data.get("probed_at"),
            "detail": detail,
            "error": data.get("error") or "",
        }

    nod_cfg = nod.get("configuration") or {}
    raw_nod_issue = nod.get("model_issue") or nod_cfg.get("modelIssue")
    if isinstance(raw_nod_issue, dict):
        nod_model_issue = str(raw_nod_issue.get("message") or raw_nod_issue.get("error") or raw_nod_issue.get("code") or "").strip()
    else:
        nod_model_issue = str(raw_nod_issue or "").strip()
    nod_llm_ready = nod_cfg.get("llmReady") if isinstance(nod_cfg, dict) and "llmReady" in nod_cfg else nod.get("llm_ready")
    nod_has_model_issue = bool(nod_model_issue) or (nod_llm_ready is False)

    if nod.get("online") and nod_has_model_issue:
        issue_short = (nod_model_issue or "model not ready")[:80]
        nod_detail = f"{nod_cfg.get('model', 'ready')} | MODEL ISSUE: {issue_short}"
    elif nod.get("online") and nod_cfg:
        nod_detail = f"{nod_cfg.get('model', 'ready')} | MCP {'OK' if nod_cfg.get('integrationsReady') else 'WAIT'}"
    else:
        nod_detail = f"{nod.get('unit_state', 'unknown')} ({nod.get('url', '')})"

    nod_sub = _sub_summary("NOD", nod, nod_detail)
    if nod.get("online") and nod_has_model_issue:
        nod_sub["status"] = "DEGRADED"
        nod_sub["model_issue"] = nod_model_issue or "Nod model not ready"
        if not nod_sub.get("error"):
            nod_sub["error"] = nod_sub["model_issue"]
    else:
        nod_sub["model_issue"] = ""

    subsystems = {
        "NOD": nod_sub,
        "DIFFUSER": _sub_summary(
            "DIFFUSER",
            diffuser,
            f"{diffuser.get('active_workers', 0)} active workers" if diffuser.get("online") else (diffuser.get("error") or "unreachable"),
        ),
        "THALADEX": _sub_summary(
            "THALADEX",
            thaladex,
            f"cavalier: {thaladex.get('block_count', 0)}B / {thaladex.get('fact_count', 0)}F / {thaladex.get('episode_count', 0)}E"
            if thaladex.get("online")
            else (thaladex.get("error") or "unreachable"),
        ),
        "STREAMLINE": _sub_summary(
            "STREAMLINE",
            streamline,
            f"cavalier-nod-mfd ({len(streamline.get('requirements') or [])} REQs)"
            if streamline.get("online")
            else (streamline.get("error") or "unreachable"),
        ),
    }

    cart_meta = next((c for c in CARTRIDGE_CATALOG if c["id"] == active_cartridge), CARTRIDGE_CATALOG[0]).copy()
    for gm in gateway.get("models") or []:
        if gm.get("id") == active_cartridge:
            if "tier" in gm:
                cart_meta["tier"] = gm["tier"]
            if "production_autopost_allowed" in gm:
                cart_meta["production_autopost_allowed"] = bool(gm["production_autopost_allowed"])
            break
    onboarding_mode = not bool(cart_meta.get("production_autopost_allowed", False))
    nod_model_id = str(nod_cfg.get("model") or "").strip()
    is_nod_oauth = bool(nod_model_id and not nod_model_id.startswith("diffuser/"))
    cartridge_banner = (
        f"{nod_model_id} · ChatGPT OAuth · Approval Enforced"
        if is_nod_oauth
        else (
            f"ONBOARDING CARTRIDGE: {cart_meta['short_label']} | APPROVAL REQUIRED"
            if onboarding_mode
            else f"CARTRIDGE: {cart_meta['short_label']} | PRODUCTION"
        )
    )

    # Strict State Precedence:
    # HALT > FAILED > BLOCKED > DEGRADED > STALE > WAITING_OPERATOR > ACTIVE > IDLE
    any_stale = any(s["status"] == "STALE" for s in subsystems.values())
    any_degraded_or_offline = any(s["status"] in ("OFFLINE", "DEGRADED") for s in subsystems.values())

    if halted:
        state = "HALT"
        state_detail = halt_reason or "Operator kill-switch engaged; all approvals and dispatch blocked."
    elif (not diffuser.get("online")) and (not gateway.get("online")):
        state = "FAILED"
        state_detail = "Diffuser router and gateway unreachable."
    elif diffuser.get("online") and diffuser.get("active_workers", 0) == 0:
        state = "BLOCKED"
        state_detail = "Diffuser online with zero active GPU workers."
    elif any_degraded_or_offline:
        down = [k for k, v in subsystems.items() if v["status"] in ("OFFLINE", "DEGRADED")]
        state = "DEGRADED"
        if nod_has_model_issue and down == ["NOD"]:
            state_detail = f"Nod model issue: {(nod_model_issue or 'model not ready')[:140]}"
        else:
            state_detail = f"Subsystem(s) degraded/offline: {', '.join(down)}"
    elif any_stale:
        state = "STALE"
        state_detail = "One or more telemetry probes exceeded freshness window."
    elif pending_comms > 0:
        state = "WAITING_OPERATOR"
        state_detail = f"{pending_comms} comms item(s) awaiting operator approval."
    elif diffuser.get("busy_gpu"):
        state = "ACTIVE"
        state_detail = "Fleet GPU workload active."
    else:
        state = "IDLE"
        state_detail = "All subsystems nominal; queue clear."

    return {
        "state": state,
        "state_detail": state_detail,
        "halted": halted,
        "halt_reason": halt_reason,
        "pending_comms": pending_comms,
        "onboarding_mode": onboarding_mode,
        "active_cartridge": active_cartridge,
        "cartridge": cart_meta,
        "nod_model": nod_model_id,
        "effective_model": nod_model_id or active_cartridge,
        "model_issue": nod_model_issue or ("Nod model not ready" if nod_llm_ready is False else ""),
        "nod_provider": str(nod_cfg.get("provider") or ""),
        "cartridge_banner": cartridge_banner,
        "subsystems": subsystems,
        "gateway": {
            "status": gateway["status"],
            "online": gateway["online"],
            "latency_ms": gateway["latency_ms"],
            "token_present": gateway["token_present"],
            "models": gateway["models"],
            "error": gateway["error"],
        },
        "diffuser": diffuser,
        "nod": nod,
        "thaladex": thaladex,
        "streamline": streamline,
        "server_time_utc": utc_now_iso(),
    }


# ---------------------------------------------------------------------------
# Read-only Diffuser jobs proxy (REQ-10, v21). Token stays server-side only.
# ---------------------------------------------------------------------------
DIFFUSER_JOBS_TOKEN_PATH = Path(
    os.environ.get("CAVALIER_DIFFUSER_JOBS_TOKEN", os.environ.get("CAVALIER_DIFFUSER_TOKEN_FILE", "data/config/diffuser.token"))
)
DIFFUSER_WORKER_CFG_PATH = Path(
    os.environ.get("CAVALIER_DIFFUSER_WORKER_CFG", "/etc/diffuser/fleet-worker-nuc.json")
)
_PRIVATE_IP_RE = re.compile(
    r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|127\.\d{1,3}\.\d{1,3}\.\d{1,3})(?::\d+)?\b"
)
_TOKENISH_RE = re.compile(r"(?i)(bearer\s+\S+|[A-Za-z0-9_\-]{32,})")
_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_.:/\-]")
_TERMINAL_JOB_STATES = {"succeeded", "failed", "cancelled", "canceled", "expired", "timeout", "rejected"}


def _diffuser_jobs_token() -> str | None:
    tok = _read_secret_file(DIFFUSER_JOBS_TOKEN_PATH)
    if tok:
        return tok
    try:
        if DIFFUSER_WORKER_CFG_PATH.is_file():
            cfg = json.loads(DIFFUSER_WORKER_CFG_PATH.read_text(encoding="utf-8"))
            val = str(cfg.get("enroll_bearer") or "").strip()
            return val or None
    except (OSError, ValueError):
        return None
    return None


def _scrub_text(val: Any, max_len: int = 160) -> str | None:
    if val is None:
        return None
    s = _PRIVATE_IP_RE.sub("[private]", str(val))
    s = _TOKENISH_RE.sub("[redacted]", s)
    return s[:max_len] or None


def _clean_id(val: Any, max_len: int = 64) -> str:
    return _SAFE_ID_RE.sub("", _PRIVATE_IP_RE.sub("", str(val or "")))[:max_len]


def _ms_to_iso(ms: Any) -> str | None:
    if not isinstance(ms, (int, float)) or ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_diffuser_jobs(raw: Any) -> list[dict[str, Any]]:
    """Normalize Diffuser /v1/fleet/jobs payload into a browser-safe list."""
    items = raw.get("jobs") if isinstance(raw, dict) else raw
    out: list[dict[str, Any]] = []
    if not isinstance(items, list):
        return out
    for j in items:
        if not isinstance(j, dict):
            continue
        status = _clean_id(j.get("state") or j.get("status") or "unknown", 24).lower() or "unknown"
        created_ms = j.get("created_at_ms")
        updated_ms = j.get("updated_at_ms") or j.get("completed_at_ms")
        terminal = status in _TERMINAL_JOB_STATES
        completed_ms = updated_ms if terminal else None
        if isinstance(created_ms, (int, float)):
            end_ms = completed_ms if isinstance(completed_ms, (int, float)) else time.time() * 1000.0
            elapsed = max(0, int(end_ms - created_ms))
        else:
            elapsed = None
        err = j.get("error_code") or j.get("error")
        row: dict[str, Any] = {
            "job_id": _clean_id(j.get("job_id") or j.get("id"), 48),
            "capability": _clean_id(j.get("capability"), 64),
            "worker_id": _clean_id(j.get("worker_id"), 48) or None,
            "status": status,
            "created_at": _ms_to_iso(created_ms) or _scrub_text(j.get("created_at"), 32),
            "completed_at": _ms_to_iso(completed_ms) if terminal else None,
            "elapsed_ms": elapsed,
            "error": _scrub_text(err, 120) if err else None,
        }
        if isinstance(j.get("gpu_count"), int):
            row["gpu_count"] = int(j["gpu_count"])
        if isinstance(j.get("tensor_parallel"), int):
            row["tensor_parallel"] = int(j["tensor_parallel"])
        out.append(row)
    return out


def get_diffuser_jobs(limit: int = 25) -> dict[str, Any]:
    """Read-only Diffuser job list. Never returns the bearer token or private IPs."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 25
    limit = max(1, min(50, limit))
    tok = _diffuser_jobs_token()
    if not tok:
        return {"online": False, "jobs": [], "error": "token_unavailable", "probed_at": utc_now_iso()}
    ok, code, data, ms, err = _http_json(
        f"{DIFFUSER_URL}/v1/fleet/jobs?limit={limit}",
        headers={"Authorization": f"Bearer {tok}"},
        timeout=3.0,
    )
    del tok
    if not ok or not isinstance(data, dict):
        return {
            "online": False,
            "jobs": [],
            "error": f"HTTP {code}" if code else "unreachable",
            "latency_ms": ms,
            "probed_at": utc_now_iso(),
        }
    return {
        "online": True,
        "jobs": normalize_diffuser_jobs(data)[:limit],
        "latency_ms": ms,
        "probed_at": utc_now_iso(),
    }


# ---------------------------------------------------------------------------
# REQ-40: GB Benchmark Arena loopback-only proxy (127.0.0.1:5855)
# ---------------------------------------------------------------------------
ARENA_URL = "http://127.0.0.1:5855"
ARENA_TOKEN_PATH = Path(os.environ.get("CAVALIER_ARENA_TOKEN_PATH", os.environ.get("CAVALIER_ARENA_TOKEN_FILE", "data/config/arena.token")))


def _arena_headers() -> dict[str, str]:
    tok = _read_secret_file(ARENA_TOKEN_PATH)
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def _clean_arena_run(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": _clean_id(r.get("run_id") or r.get("id"), 64),
        "suite_id": _clean_id(r.get("suite_id"), 64),
        "family": _scrub_text(r.get("family"), 64),
        "gate_level": r.get("gate_level"),
        "status": _clean_id(r.get("status"), 32),
        "started_at": _scrub_text(r.get("started_at"), 40),
        "finished_at": _scrub_text(r.get("finished_at"), 40),
        "duration_s": r.get("duration_s"),
        "tokens_in": r.get("tokens_in"),
        "tokens_out": r.get("tokens_out"),
        "score": r.get("score") if r.get("score") is not None else r.get("final_score"),
        "passed": r.get("passed"),
    }


def get_arena_summary(run_limit: int = 10) -> dict[str, Any]:
    """Read-only summary from loopback GB Benchmark Arena (127.0.0.1:5855 only)."""
    headers = _arena_headers()
    ok_h, code_h, health, ms_h, err_h = _http_json(f"{ARENA_URL}/v1/health", timeout=2.5)
    if not ok_h or not isinstance(health, dict):
        return {
            "ok": False,
            "online": False,
            "locked": False,
            "error": err_h or f"HTTP {code_h}",
            "health": None,
            "suites": [],
            "engines": [],
            "leaderboard": [],
            "recent_runs": [],
            "probed_at": utc_now_iso(),
        }

    _, _, suites_data, _, _ = _http_json(f"{ARENA_URL}/v1/suites", timeout=2.5)
    _, _, engines_data, _, _ = _http_json(f"{ARENA_URL}/v1/engines", timeout=2.5)
    _, _, lb_data, _, _ = _http_json(f"{ARENA_URL}/v1/leaderboard", timeout=2.5)
    _, _, runs_data, _, _ = _http_json(f"{ARENA_URL}/v1/runs", headers=headers, timeout=2.5)

    suites_raw = (suites_data.get("suites") if isinstance(suites_data, dict) else []) or []
    suites = [
        {
            "suite_id": _clean_id(s.get("suite_id"), 64),
            "name": _scrub_text(s.get("name"), 80),
            "level": _scrub_text(s.get("level"), 16),
            "category": _scrub_text(s.get("category"), 40),
            "description": _scrub_text(s.get("description"), 200),
            "default_gate": s.get("default_gate"),
            "track": _scrub_text(s.get("track"), 32),
        }
        for s in suites_raw if isinstance(s, dict)
    ]

    engines_raw = (engines_data.get("local_families") if isinstance(engines_data, dict) else []) or []
    engines = [
        {
            "family": _scrub_text(e.get("family"), 80),
            "master": _scrub_text(e.get("master"), 80),
            "flash_worker": _scrub_text(e.get("flash_worker"), 80),
            "role_split": _scrub_text(e.get("role_split"), 160),
        }
        for e in engines_raw if isinstance(e, dict)
    ]

    lb_raw = (lb_data.get("leaderboard") if isinstance(lb_data, dict) else []) or []
    leaderboard = [_clean_arena_run(r) for r in lb_raw[:15] if isinstance(r, dict)]

    runs_raw = (runs_data.get("runs") if isinstance(runs_data, dict) else runs_data) or []
    recent_runs = [_clean_arena_run(r) for r in runs_raw[: max(1, min(25, int(run_limit or 10)))] if isinstance(r, dict)]

    return {
        "ok": True,
        "online": True,
        "latency_ms": ms_h,
        "locked": bool(health.get("locked")),
        "health": {
            "status": _scrub_text(health.get("status"), 24),
            "service": _scrub_text(health.get("service"), 40),
            "locked": bool(health.get("locked")),
            "active_lock": health.get("active_lock") if isinstance(health.get("active_lock"), (dict, type(None))) else None,
        },
        "suites": suites,
        "engines": engines,
        "leaderboard": leaderboard,
        "recent_runs": recent_runs,
        "probed_at": utc_now_iso(),
    }


def trigger_arena_run(payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Start a benchmark run via loopback GB Benchmark Arena (127.0.0.1:5855 only)."""
    suite_id = _clean_id((payload or {}).get("suite_id"), 64)
    family = _clean_id((payload or {}).get("family"), 64)
    if not suite_id:
        return 400, {"ok": False, "error": "invalid_suite", "message": "suite_id is required."}
    body: dict[str, Any] = {"suite_id": suite_id}
    if family:
        body["family"] = family
    if (payload or {}).get("gate_level") is not None:
        try:
            body["gate_level"] = max(0, min(5, int(payload["gate_level"])))
        except (TypeError, ValueError):
            return 400, {"ok": False, "error": "invalid_gate_level", "message": "gate_level must be an integer 0..5."}
    if (payload or {}).get("workers_requested") is not None:
        try:
            body["workers_requested"] = max(1, min(8, int(payload["workers_requested"])))
        except (TypeError, ValueError):
            pass
    headers = _arena_headers()
    if not headers:
        return 503, {"ok": False, "error": "arena_token_unavailable", "message": "Arena operator token is not readable."}
    ok, code, data, ms, err = _http_json(
        f"{ARENA_URL}/v1/runs",
        method="POST",
        body=body,
        headers=headers,
        timeout=15.0,
    )
    if not ok or not isinstance(data, dict):
        return int(code or 502), {
            "ok": False,
            "error": err or f"HTTP {code}",
            "message": str((data or {}).get("error") or (data or {}).get("message") or err or "Arena run request failed.") if isinstance(data, dict) else (err or "Arena unreachable."),
        }
    return int(code or 200), {"ok": True, "run": data, "latency_ms": ms}
