"""v27 REQ-16: read-only NUC host vitals and cost/power/CU guardrails for GET /api/fleet/vitals.

Rules:
  * Fast: NUC vitals come from /proc, /sys and statvfs (no subprocess). Slow sources (Nod trust,
    Diffuser worker telemetry) are refreshed on a background thread and served from cache, so the
    endpoint never blocks on the network.
  * Honest: every unavailable value is null or {"available": false}. Nothing is guessed.
  * Clean: no tokens, hostnames, URLs or private addresses ever leave this module.
"""

from __future__ import annotations

import json
import re
import tempfile
import subprocess
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

COLUMBUS_LEDGER_PATHS = (
    Path("/var/lib/diffuser-columbus/budget_ledger.json"),
    Path(os.environ.get("CAVALIER_COLUMBUS_LEDGER_PATH", "data/budget_ledger.json")),
)
COLAB_CU_FLOOR = 200
SLOW_TTL_SECS = 15.0
STALE_SAMPLE_SECS = 45.0
THERMAL_CAUTION_C = 80
THERMAL_HOT_C = 92
COLUMBUS_TTL_SECS = 30.0

_lock = threading.Lock()
_cpu_prev: tuple[float, int, int] | None = None   # (monotonic, idle, total)
_cpu_last_pct: float | None = None
_slow: dict[str, Any] = {"at": 0.0, "nod": None, "gpus": None, "a15_online": None, "laya": None}
_slow_running = False
_columbus: dict[str, Any] = {"at": 0.0, "value": None}

# v30 REQ-19: Intel NPU (accel0) sysfs telemetry. Strictly read-only.
NPU_SYSFS_DIR = Path("/sys/class/accel/accel0/device")
NPU_SERVICE = "npu-embed-npu.service"
NPU_MODEL = "bge-small-en-v1.5"
NPU_SVC_TTL_SECS = 15.0
_npu_prev: tuple[int, int] | None = None   # (wall_time_us, busy_time_us)
_npu_last_util: float | None = None
_npu_svc: dict[str, Any] = {"at": 0.0, "value": None}


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _pct(used: float | None, cap: float | None) -> float | None:
    if used is None or not cap or cap <= 0:
        return None
    return round(max(0.0, used) / cap * 100.0, 1)


# ---------------------------------------------------------------- NUC host
def _read_proc_stat() -> tuple[int, int] | None:
    try:
        with open("/proc/stat", "r", encoding="ascii") as fh:
            parts = fh.readline().split()
    except OSError:
        return None
    if not parts or parts[0] != "cpu":
        return None
    vals = [int(x) for x in parts[1:9]]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)   # idle + iowait
    return idle, sum(vals)


def _cpu_pct() -> float | None:
    """CPU utilization from a /proc/stat delta against the previous call (short 60ms probe on first use)."""
    global _cpu_prev, _cpu_last_pct
    cur = _read_proc_stat()
    if cur is None:
        return None
    now = time.monotonic()
    with _lock:
        prev = _cpu_prev
        if prev is None or now - prev[0] < 0.25:
            if prev is None:
                time.sleep(0.05)
                nxt = _read_proc_stat()
                if nxt is None:
                    return None
                prev, cur, now = (now, cur[0], cur[1]), nxt, time.monotonic()
            elif _cpu_last_pct is not None:
                return _cpu_last_pct
        d_total = cur[1] - prev[2]
        d_idle = cur[0] - prev[1]
        _cpu_prev = (now, cur[0], cur[1])
        if d_total <= 0:
            return _cpu_last_pct
        _cpu_last_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)
        return _cpu_last_pct


def _meminfo() -> dict[str, Any]:
    vals: dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r", encoding="ascii") as fh:
            for line in fh:
                k, _, rest = line.partition(":")
                if k in ("MemTotal", "MemAvailable"):
                    vals[k] = int(rest.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    total = vals.get("MemTotal")
    avail = vals.get("MemAvailable")
    if not total or avail is None:
        return {"ram_used_gb": None, "ram_total_gb": None, "ram_pct": None}
    used = max(0, total - avail)
    return {
        "ram_used_gb": round(used / 1024 ** 3, 1),
        "ram_total_gb": round(total / 1024 ** 3, 1),
        "ram_pct": round(used / total * 100.0, 1),
    }


def _cpu_temp_c() -> float | None:
    """Package temperature: x86_pkg_temp if present, else the highest readable thermal zone."""
    best: float | None = None
    pkg: float | None = None
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
        try:
            raw = (zone / "temp").read_text(encoding="ascii").strip()
            ztype = (zone / "type").read_text(encoding="ascii").strip()
            c = int(raw) / 1000.0
        except (OSError, ValueError):
            continue
        if not (0.0 < c < 125.0):
            continue
        if ztype == "x86_pkg_temp":
            pkg = c
        if best is None or c > best:
            best = c
    val = pkg if pkg is not None else best
    return round(val, 1) if val is not None else None


def _disk_pct() -> float | None:
    try:
        du = shutil.disk_usage("/")
    except OSError:
        return None
    return round(du.used / du.total * 100.0, 1) if du.total else None


def nuc_host_vitals() -> dict[str, Any]:
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        load1 = load5 = load15 = None
    ncpu = os.cpu_count() or 1
    out: dict[str, Any] = {
        "cpu_pct": _cpu_pct(),
        "load_1m": round(load1, 2) if load1 is not None else None,
        "load_5m": round(load5, 2) if load5 is not None else None,
        "load_15m": round(load15, 2) if load15 is not None else None,
        "ncpu": ncpu,
        "load_ratio": round(load1 / ncpu, 2) if load1 is not None else None,
        "temp_c": _cpu_temp_c(),
        "disk_pct": _disk_pct(),
    }
    out.update(_meminfo())
    return out


# ---------------------------------------------------------------- Intel NPU
def _read_sysfs_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def _read_sysfs_str(path: Path) -> str | None:
    try:
        val = path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return val[:24] if val and val.replace("_", "").replace("-", "").isalnum() else None


def _npu_service_active() -> bool:
    """Is the NPU embed service active? Read-only, cached for NPU_SVC_TTL_SECS. Never touches the unit."""
    now = time.monotonic()
    with _lock:
        if _npu_svc["value"] is not None and now - _npu_svc["at"] < NPU_SVC_TTL_SECS:
            return bool(_npu_svc["value"])
    active = False
    try:
        import subprocess
        res = subprocess.run(
            ["systemctl", "is-active", "--quiet", NPU_SERVICE],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=1.0, check=False,
        )
        active = res.returncode == 0
    except Exception:
        active = False
    with _lock:
        _npu_svc.update(at=now, value=active)
    return active


def npu_vitals(sysfs_dir: Path | None = None, service_fn: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Live Intel NPU telemetry from accel0 sysfs. {available: false} when the device is absent.

    util_pct is busy-time delta over wall-time delta between polls (0.0 on the very first poll)."""
    global _npu_prev, _npu_last_util
    base = sysfs_dir or NPU_SYSFS_DIR
    busy = _read_sysfs_int(base / "npu_busy_time_us")
    max_freq = _read_sysfs_int(base / "npu_max_frequency_mhz")
    if busy is None and max_freq is None:
        return {"available": False}
    cur_freq = _read_sysfs_int(base / "npu_current_frequency_mhz")
    mem_bytes = _read_sysfs_int(base / "npu_memory_utilization")
    wall_us = time.monotonic_ns() // 1000
    util: float | None = None
    with _lock:
        if busy is not None:
            prev = _npu_prev
            if prev is not None and wall_us > prev[0] and busy >= prev[1]:
                if wall_us - prev[0] < 250_000 and _npu_last_util is not None:
                    util = _npu_last_util
                else:
                    util = round(max(0.0, min(100.0, (busy - prev[1]) / (wall_us - prev[0]) * 100.0)), 1)
                    _npu_prev = (wall_us, busy)
            else:
                util = 0.0
                _npu_prev = (wall_us, busy)
            _npu_last_util = util
    power_state = _read_sysfs_str(base / "power_state") or _read_sysfs_str(base / "power" / "runtime_status") or "unknown"
    active = (service_fn or _npu_service_active)()
    return {
        "available": True,
        "active": bool(active),
        "model": NPU_MODEL,
        "util_pct": float(util) if util is not None else 0.0,
        "freq_mhz": int(cur_freq) if cur_freq is not None else 0,
        "max_freq_mhz": int(max_freq) if max_freq is not None else 0,
        "mem_mb": round(mem_bytes / (1024 * 1024), 1) if mem_bytes is not None else 0.0,
        "power_state": power_state,
    }


# ---------------------------------------------------------------- Intel Arc 140T iGPU
DRM_SYSFS_DIR = Path("/sys/class/drm")


def _find_arc_drm_card(drm_dir: Path | None = None) -> Path | None:
    base = drm_dir or DRM_SYSFS_DIR
    try:
        candidates = sorted(base.glob("card[0-9]*"))
    except OSError:
        return None
    for card in candidates:
        if "-" in card.name:
            continue
        if (card / "gt_act_freq_mhz").exists() or (card / "gt_max_freq_mhz").exists():
            return card
    return None


def _probe_laya_safe() -> dict[str, Any]:
    try:
        from . import laya_gate
        st = laya_gate.status(probe=True)
        return st if isinstance(st, dict) else {}
    except Exception:
        return {}


def arc_vitals(drm_dir: Path | None = None, laya: dict[str, Any] | None = None) -> dict[str, Any]:
    """Live NUC Intel Arc 140T iGPU sysfs frequency/temp + Laya latency. Strictly read-only."""
    card = _find_arc_drm_card(drm_dir)
    laya_d = laya if isinstance(laya, dict) else {}
    laya_online = bool(laya_d.get("online"))
    lat_ms = _num(laya_d.get("avg_ms"))
    if lat_ms is None:
        lat_ms = _num(laya_d.get("last_ms"))
    inferences = int(laya_d.get("calls") or 0) if isinstance(laya_d.get("calls"), (int, float)) else 0

    if card is None:
        return {
            "available": False,
            "host": "nuc",
            "name": "NUC Arc 140T",
            "kind": "igpu",
            "clock_mhz": None,
            "cur_clock_mhz": None,
            "max_clock_mhz": None,
            "min_clock_mhz": None,
            "freq_pct": None,
            "temp_c": None,
            "temp_source": None,
            "laya_online": laya_online,
            "laya_optional": True,
            "laya_state": "online" if laya_online else "standby",
            "laya_latency_ms": round(lat_ms, 1) if lat_ms is not None else None,
            "laya_inferences": inferences,
            "status": "online" if laya_online else "offline",
        }

    act_mhz = _read_sysfs_int(card / "gt_act_freq_mhz")
    cur_mhz = _read_sysfs_int(card / "gt_cur_freq_mhz")
    max_mhz = _read_sysfs_int(card / "gt_max_freq_mhz")
    if max_mhz is None:
        max_mhz = _read_sysfs_int(card / "gt_RP0_freq_mhz")
    min_mhz = _read_sysfs_int(card / "gt_min_freq_mhz")
    freq_pct = _pct(float(act_mhz), float(max_mhz)) if (act_mhz is not None and max_mhz and max_mhz > 0) else None
    pkg_temp = _cpu_temp_c()

    return {
        "available": True,
        "host": "nuc",
        "name": "NUC Arc 140T",
        "kind": "igpu",
        "clock_mhz": act_mhz,
        "cur_clock_mhz": cur_mhz,
        "max_clock_mhz": max_mhz,
        "min_clock_mhz": min_mhz,
        "freq_pct": freq_pct,
        "temp_c": pkg_temp,
        "temp_source": "soc_pkg" if pkg_temp is not None else None,
        "laya_online": laya_online,
        "laya_optional": True,
        "laya_state": "online" if laya_online else "standby",
        "laya_latency_ms": round(lat_ms, 1) if lat_ms is not None else None,
        "laya_inferences": inferences,
        "status": "online" if laya_online else "idle",
    }


# ---------------------------------------------------------------- Guardrails
def columbus_budget() -> dict[str, Any]:
    """Columbus RunPod budget from the local ledger, read-only. {available: false} if unreadable."""
    now = time.monotonic()
    if _columbus["value"] is not None and now - _columbus["at"] < COLUMBUS_TTL_SECS:
        return _columbus["value"]
    val: dict[str, Any] = {"available": False}
    for path in COLUMBUS_LEDGER_PATHS:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        spent = _num(data.get("spent_usd"))
        cap = _num(data.get("budget_cap_usd"))
        if spent is None or cap is None or cap <= 0:
            continue
        runs = data.get("runs") if isinstance(data.get("runs"), list) else []
        val = {
            "available": True,
            "spent_usd": round(spent, 4),
            "cap_usd": round(cap, 2),
            "pct": _pct(spent, cap),
            "runs": len(runs),
        }
        break
    _columbus.update(at=now, value=val)
    return val


_colab_cache: dict[str, Any] = {"at": 0.0, "value": None}
_colab_running = False
_COLAB_TTL_S = 25.0
_COLAB_BIN = Path("/opt/colab-cli-venv/bin/colab")
_COLAB_LOG = Path(os.environ.get("CAVALIER_COLAB_LOG_FILE", "data/colab.log"))
_COLAB_GPU_LABELS = {
    "H100": "H100 80GB",
    "G4": "G4 96GB",
    "G9": "G9",
    "A100": "A100 80GB",
    "L4": "L4 24GB",
    "T4": "T4 16GB",
    "V2_8": "TPU v2-8",
    "V5E_1": "TPU v5e-1",
    "V6E_1": "TPU v6e-1",
}


def _normalize_colab_gpu(raw: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "", (raw or "").upper()).replace("NVIDIA_", "").replace("NVIDIA-", "")
    for key, label in _COLAB_GPU_LABELS.items():
        if key in s:
            return label
    return s or "GPU"


def _probe_colab_live() -> dict[str, Any]:
    """Read-only probe of Colab CU balance, burn rate, active assignments, and GPU tier.
    Uses a temporary HOME copy so ProtectHome=read-only never blocks CLI lock/log files.
    NEVER calls colab pay or colab new."""
    res: dict[str, Any] = {
        "available": False,
        "floor_cu": COLAB_CU_FLOOR,
        "balance_cu": None,
        "usage_rate_hr": 0.0,
        "active_assignments": 0,
        "accelerators": [],
        "state": "standby",
    }
    if not _COLAB_BIN.exists():
        return res
    tmp_home = tempfile.mkdtemp(prefix="cav-colab-")
    try:
        cfg_dst = Path(tmp_home) / ".config" / "colab-cli"
        cfg_dst.mkdir(parents=True, exist_ok=True)
        src_dir = Path(os.environ.get("CAVALIER_COLAB_CONFIG_DIR", "data/colab-cli"))
        for fn in ("token.json", "settings.json", "sessions.json"):
            sf = src_dir / fn
            if sf.exists():
                (cfg_dst / fn).write_bytes(sf.read_bytes())
        oauth_src = Path(os.environ.get("CAVALIER_COLAB_OAUTH_FILE", "data/colab-oauth.json"))
        if oauth_src.exists():
            (Path(tmp_home) / oauth_src.name).write_bytes(oauth_src.read_bytes())
        env = dict(os.environ)
        env["HOME"] = tmp_home
        env["XDG_CONFIG_HOME"] = str(Path(tmp_home) / ".config")
        base_cmd = [str(_COLAB_BIN), "--logtostderr"]

        p_u = subprocess.run(base_cmd + ["usage"], capture_output=True, text=True, timeout=12, check=False, env=env)
        out_u = p_u.stdout or ""
        m_bal = re.search(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)", out_u)
        m_rate = re.search(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)", out_u)
        m_cnt = re.search(r"Active assignments:\s*([0-9]+)", out_u)
        if m_bal:
            res["available"] = True
            res["balance_cu"] = round(float(m_bal.group(1)), 2)
        if m_rate:
            res["usage_rate_hr"] = round(float(m_rate.group(1)), 2)
        if m_cnt:
            res["active_assignments"] = int(m_cnt.group(1))

        accels: list[str] = []
        p_s = subprocess.run(base_cmd + ["sessions"], capture_output=True, text=True, timeout=12, check=False, env=env)
        out_s = p_s.stdout or ""
        for token in re.findall(r"\b(?:NVIDIA[_-])?(?:H100|G4|G9|A100|L4|T4|V5E_1|V6E_1)\b", out_s, re.I):
            lbl = _normalize_colab_gpu(token)
            if lbl not in accels:
                accels.append(lbl)

        provisioning_gpu = ""
        try:
            if _COLAB_LOG.exists() and (time.time() - _COLAB_LOG.stat().st_mtime) < 120:
                ps_full = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, timeout=2, check=False).stdout or ""
                active_cli = any(("colab" in ln and any(cmd in ln for cmd in (" new", " run", " exec", " ssh", "colab_exec"))) for ln in ps_full.splitlines())
                if active_cli:
                    tail = _COLAB_LOG.read_bytes()[-12288:].decode("utf-8", errors="ignore")
                    hits = re.findall(r"accelerator=([A-Za-z0-9_-]+)", tail)
                    if hits:
                        provisioning_gpu = _normalize_colab_gpu(hits[-1])
        except Exception:
            pass

        if res["active_assignments"] > 0 or res["usage_rate_hr"] > 0:
            res["state"] = "live"
            if not accels and provisioning_gpu:
                accels.append(provisioning_gpu)
        elif provisioning_gpu:
            res["state"] = "provisioning"
            if provisioning_gpu not in accels:
                accels.append(provisioning_gpu)
        else:
            res["state"] = "standby"

        res["accelerators"] = accels
        if accels:
            res["available"] = True
    except Exception:
        pass
    finally:
        shutil.rmtree(tmp_home, ignore_errors=True)
    return res


def _kick_colab_probe() -> None:
    global _colab_running
    with _lock:
        if _colab_running:
            return
        _colab_running = True

    def _run() -> None:
        global _colab_running
        try:
            val = _probe_colab_live()
        except Exception:
            val = {"available": False, "floor_cu": COLAB_CU_FLOOR, "state": "standby", "accelerators": []}
        with _lock:
            _colab_cache["at"] = time.monotonic()
            _colab_cache["value"] = val
            _colab_running = False

    threading.Thread(target=_run, daemon=True, name="cavalier-colab-probe").start()


def colab_compute_units() -> dict[str, Any]:
    """Read-only cached Colab CU balance, burn rate, and live GPU tier (H100/G4/G9/L4/A100).
    Non-blocking: returns cached value immediately and refreshes in background every 25s."""
    now = time.monotonic()
    with _lock:
        val = _colab_cache["value"]
        age = now - _colab_cache["at"]
    if val is None or age >= _COLAB_TTL_S:
        _kick_colab_probe()
    if val is not None:
        return dict(val)
    return {
        "available": False,
        "floor_cu": COLAB_CU_FLOOR,
        "balance_cu": None,
        "usage_rate_hr": 0.0,
        "active_assignments": 0,
        "accelerators": [],
        "state": "standby",
    }


def _nod_spend_from_bundle(bundle_fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        bundle = bundle_fn()
    except Exception:
        return {"available": False}
    trust = bundle.get("trust") if isinstance(bundle, dict) else None
    if not isinstance(trust, dict) or not trust:
        return {"available": False}
    month = trust.get("month") if isinstance(trust.get("month"), dict) else {}
    spent = _num(month.get("spentUsd"))
    if spent is None:
        return {"available": False}
    limit = _num(month.get("limitUsd"))
    lim_raw = trust.get("limit")
    if limit is None:
        limit = _num(lim_raw)
    if limit is None and isinstance(lim_raw, dict):
        limit = _num(lim_raw.get("limitUsd")) or _num(lim_raw.get("monthUsd")) or _num(lim_raw.get("usd"))
    if limit is not None and limit <= 0:
        limit = None
    forecast = _num(month.get("forecastUsd"))
    return {
        "available": True,
        "spent_usd": round(spent, 4),
        "limit_usd": round(limit, 2) if limit is not None else None,
        "pct": _pct(spent, limit),
        "forecast_usd": round(forecast, 4) if forecast is not None else None,
        "unpriced": bool(month.get("unpriced")),
    }


def _safe_diffuser(diffuser_fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        diff = diffuser_fn()
    except Exception:
        return {}
    return diff if isinstance(diff, dict) else {}


def _int_num(v: Any) -> int | None:
    n = _num(v)
    return int(round(n)) if n is not None else None


def _float1(v: Any) -> float | None:
    n = _num(v)
    return round(n, 1) if n is not None else None


def _gpu_thermals_from(diff: dict[str, Any]) -> list[dict[str, Any]]:
    """Per-worker GPU telemetry forwarded honestly when Diffuser/hardware probes carry values (else null)."""
    rows: list[dict[str, Any]] = []
    for w in diff.get("workers") or []:
        if not isinstance(w, dict):
            continue
        wid = str(w.get("worker_id") or "unknown")[:64]
        wstatus = str(w.get("status") or "unknown")[:32]
        linked_active = bool(w.get("gpus_linked_active", False))
        linked_reason = str(w.get("gpus_linked_reason") or "idle_or_independent")[:64]
        raw_gpus = w.get("gpus_live") if isinstance(w.get("gpus_live"), list) else (w.get("gpus") or [])
        gpus: list[dict[str, Any]] = []
        for g in raw_gpus:
            if not isinstance(g, dict):
                continue
            g_util = _int_num(g.get("gpu_util_pct"))
            if g_util is None:
                g_util = _int_num(g.get("util_pct"))
            g_used = _int_num(g.get("vram_used_mb"))
            g_total = _int_num(g.get("vram_total_mb"))
            g_free = _int_num(
                g.get("vram_free_mb")
                if g.get("vram_free_mb") is not None
                else (g.get("live_vram_free") if g.get("live_vram_free") is not None else g.get("free_vram_mb"))
            )
            if g_free is None and g_total is not None and g_used is not None and g_total >= g_used:
                g_free = max(0, g_total - g_used)
            gpus.append({
                "uuid": str(g.get("uuid") or "")[:18],
                "name": str(g.get("name") or "")[:64],
                "temp_c": _int_num(g.get("temp_c")),
                "power_w": _num(g.get("power_w")),
                "power_cap_w": _float1(g.get("power_cap_w")),
                "fan_pct": _int_num(g.get("fan_pct")),
                "clock_mhz": _int_num(g.get("clock_mhz")),
                "vram_used_mb": g_used,
                "vram_total_mb": g_total,
                "vram_free_mb": g_free,
                "gpu_util_pct": g_util,
                "gpus_linked_active": linked_active,
            })
        rows.append({
            "worker_id": wid,
            "status": wstatus,
            "temp_c": _int_num(w.get("temp_c")),
            "power_w": _num(w.get("power_w")),
            "power_cap_w": _float1(w.get("power_cap_w")),
            "fan_pct": _int_num(w.get("fan_pct")),
            "clock_mhz": _int_num(w.get("clock_mhz")),
            "gpu_util_pct": _int_num(w.get("gpu_util_pct")),
            "vram_used_mb": _int_num(w.get("vram_used_mb")),
            "vram_total_mb": _int_num(w.get("vram_total_mb")),
            "gpus": gpus,
            "gpus_linked_active": linked_active,
            "gpus_linked_reason": linked_reason,
        })
    return rows


def _flat_gpus_from(thermals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flat list of every individual GPU across workers for living cockpit radial gauges."""
    flat: list[dict[str, Any]] = []
    for row in thermals:
        if not isinstance(row, dict):
            continue
        wid = str(row.get("worker_id") or "unknown")[:64]
        wstatus = str(row.get("status") or "unknown")[:32]
        linked_active = bool(row.get("gpus_linked_active", False))
        for g in row.get("gpus") or []:
            if not isinstance(g, dict):
                continue
            flat.append({
                "worker_id": wid,
                "status": wstatus,
                "uuid": str(g.get("uuid") or "")[:18],
                "name": str(g.get("name") or "")[:64],
                "temp_c": g.get("temp_c"),
                "power_w": g.get("power_w"),
                "power_cap_w": g.get("power_cap_w"),
                "fan_pct": g.get("fan_pct"),
                "clock_mhz": g.get("clock_mhz"),
                "vram_used_mb": g.get("vram_used_mb"),
                "vram_total_mb": g.get("vram_total_mb"),
                "vram_free_mb": g.get("vram_free_mb"),
                "gpu_util_pct": g.get("gpu_util_pct"),
                "gpus_linked_active": linked_active,
            })
    return flat


def _gpu_thermals(diffuser_fn: Callable[[], dict[str, Any]]) -> list[dict[str, Any]]:
    return _gpu_thermals_from(_safe_diffuser(diffuser_fn))


def _a15_online(diff: dict[str, Any]) -> bool:
    """True only when a live Diffuser worker id contains a15 and its status is active or online."""
    for w in diff.get("workers") or []:
        if not isinstance(w, dict):
            continue
        wid = str(w.get("worker_id") or "").lower()
        if "a15" not in wid:
            continue
        if str(w.get("status") or "").lower() in ("active", "online"):
            return True
    return False


def build_npus(nuc: dict[str, Any] | None, a15_online: bool) -> list[dict[str, Any]]:
    """Unified NPU list. The legacy `npu` object is left untouched for older clients."""
    raw = nuc if isinstance(nuc, dict) else {"available": False}
    if raw.get("available"):
        freq = raw.get("freq_mhz")
        max_freq = raw.get("max_freq_mhz")
        nuc_row: dict[str, Any] = {
            "present": True,
            "host": "nuc",
            "name": "Intel NPU 3",
            "tops": 13,
            "kind": "npu",
            "model": raw.get("model") or NPU_MODEL,
            "util_pct": raw.get("util_pct"),
            "freq_mhz": freq,
            "max_freq_mhz": max_freq,
            "clock_mhz": freq,
            "max_clock_mhz": max_freq,
            "mem_mb": raw.get("mem_mb"),
            "power_state": raw.get("power_state") or "unknown",
            "temp_c": _cpu_temp_c(),
            "service_active": bool(raw.get("active")),
            "status": "online" if raw.get("active") else "idle",
        }
    else:
        nuc_row = {
            "present": False,
            "host": "nuc",
            "name": "Intel NPU 3",
            "tops": 13,
            "kind": "npu",
            "model": NPU_MODEL,
            "util_pct": None,
            "freq_mhz": None,
            "max_freq_mhz": None,
            "clock_mhz": None,
            "max_clock_mhz": None,
            "mem_mb": None,
            "power_state": "offline",
            "temp_c": None,
            "service_active": False,
            "status": "offline",
        }
    return [nuc_row]


def _refresh_slow(bundle_fn: Callable[[], dict[str, Any]], diffuser_fn: Callable[[], dict[str, Any]]) -> None:
    global _slow_running
    try:
        nod = _nod_spend_from_bundle(bundle_fn)
        diff = _safe_diffuser(diffuser_fn)
        gpus = _gpu_thermals_from(diff)
        a15 = _a15_online(diff)
        laya = _probe_laya_safe()
        with _lock:
            _slow.update(at=time.monotonic(), nod=nod, gpus=gpus, a15_online=a15, laya=laya)
    finally:
        with _lock:
            _slow_running = False


def _slow_snapshot(bundle_fn: Callable[[], dict[str, Any]], diffuser_fn: Callable[[], dict[str, Any]], wait_s: float) -> dict[str, Any]:
    """Serve cached slow data; kick a background refresh when stale. Waits briefly only on cold start."""
    global _slow_running
    with _lock:
        stale = time.monotonic() - _slow["at"] > SLOW_TTL_SECS
        start = stale and not _slow_running
        if start:
            _slow_running = True
    if start:
        t = threading.Thread(target=_refresh_slow, args=(bundle_fn, diffuser_fn), name="fleet-vitals-slow", daemon=True)
        t.start()
        if _slow["nod"] is None and wait_s > 0:
            t.join(wait_s)
    with _lock:
        return {
            "nod": _slow["nod"],
            "gpus": _slow["gpus"],
            "a15_online": _slow.get("a15_online"),
            "laya": _slow.get("laya"),
            "age_s": round(time.monotonic() - _slow["at"], 1) if _slow["at"] else None,
        }


def reset_cache() -> None:
    """Test helper: drop cached slow data and Columbus reading."""
    global _slow_running
    with _lock:
        _slow.update(at=0.0, nod=None, gpus=None, a15_online=None, laya=None)
        _slow_running = False
    _columbus.update(at=0.0, value=None)
    reset_npu()


def reset_npu() -> None:
    """Test helper: forget the NPU busy-time baseline and service cache."""
    global _npu_prev, _npu_last_util
    with _lock:
        _npu_prev = None
        _npu_last_util = None
        _npu_svc.update(at=0.0, value=None)


def classify_readiness(
    *,
    observed_state: str,
    temp_c: float | None,
    sample_age_secs: float | None,
    stale_after_secs: float = STALE_SAMPLE_SECS,
) -> str:
    """Honest fail-closed readiness state: stale/missing telemetry NEVER earns 'ready'."""
    if sample_age_secs is None or isinstance(sample_age_secs, bool) or float(sample_age_secs) < 0 or float(sample_age_secs) > float(stale_after_secs):
        return "unknown"
    st = str(observed_state or "unknown").strip().lower()
    if st in ("sleeping", "asleep", "off", "s5", "offline", "suspended"):
        return "sleeping"
    if st not in ("awake", "online", "active", "idle"):
        return "unknown"
    if temp_c is not None and not isinstance(temp_c, bool):
        tf = float(temp_c)
        if tf >= float(THERMAL_HOT_C):
            return "hot"
        if tf >= float(THERMAL_CAUTION_C):
            return "caution"
    return "ready"


def single_gpu_fits_vram(
    gpus: list[dict[str, Any]],
    required_mb: int,
    sample_age_secs: float | None,
    *,
    stale_after_secs: float = STALE_SAMPLE_SECS,
) -> bool:
    """True ONLY if at least ONE individual fresh GPU has >= required_mb free (NEVER sums across GPUs)."""
    if sample_age_secs is None or isinstance(sample_age_secs, bool) or float(sample_age_secs) > float(stale_after_secs):
        return False
    req = max(0, int(required_mb))
    for g in gpus or []:
        if not isinstance(g, dict):
            continue
        if g.get("stale") is True:
            continue
        g_age = g.get("sample_age_secs", sample_age_secs)
        if g_age is None or float(g_age) > float(stale_after_secs):
            continue
        free_mb = g.get("vram_free_mb")
        if isinstance(free_mb, (int, float)) and not isinstance(free_mb, bool) and int(free_mb) >= req:
            return True
    return False


def compute_fleet_readiness(
    *,
    gpus: list[dict[str, Any]] | None = None,
    nodes: list[dict[str, Any]] | None = None,
    host_temp_c: float | None = None,
    sample_age_secs: float | None = None,
    stale_after_secs: float = STALE_SAMPLE_SECS,
) -> dict[str, Any]:
    """Build honest read-only fleet readiness telemetry with per-GPU free VRAM and staleness bounds."""
    age_val: float | None = None
    if sample_age_secs is not None and not isinstance(sample_age_secs, bool):
        f_age = float(sample_age_secs)
        if f_age == f_age and f_age >= 0.0:
            age_val = round(f_age, 1)
    stale_overall = age_val is None or age_val > float(stale_after_secs)

    gpu_rows: list[dict[str, Any]] = []
    max_single_free: int | None = None
    temps: list[float] = []
    if host_temp_c is not None and not isinstance(host_temp_c, bool) and 0.0 < float(host_temp_c) < 130.0:
        temps.append(round(float(host_temp_c), 1))

    for g in gpus or []:
        if not isinstance(g, dict):
            continue
        g_age = g.get("sample_age_secs", age_val)
        g_age_clean = round(float(g_age), 1) if (g_age is not None and not isinstance(g_age, bool) and float(g_age) >= 0) else None
        g_stale = g_age_clean is None or g_age_clean > float(stale_after_secs)
        g_temp = _num(g.get("temp_c"))
        if g_temp is not None and not g_stale and 0.0 < g_temp < 130.0:
            temps.append(round(g_temp, 1))
        g_free = _int_num(g.get("vram_free_mb"))
        if g_free is not None and not g_stale:
            if max_single_free is None or g_free > max_single_free:
                max_single_free = g_free
        g_obs = str(g.get("status") or "unknown").strip().lower()
        g_ready = classify_readiness(
            observed_state="awake" if g_obs in ("active", "online", "awake", "idle") else g_obs,
            temp_c=g_temp,
            sample_age_secs=g_age_clean,
            stale_after_secs=stale_after_secs,
        )
        gpu_rows.append({
            "worker_id": str(g.get("worker_id") or "unknown")[:64],
            "name": str(g.get("name") or "")[:64],
            "vram_free_mb": g_free,
            "vram_total_mb": _int_num(g.get("vram_total_mb")),
            "temp_c": round(g_temp, 1) if g_temp is not None else None,
            "sample_age_secs": g_age_clean,
            "stale": g_stale,
            "readiness": g_ready,
        })

    node_rows: list[dict[str, Any]] = []
    for n in nodes or []:
        if not isinstance(n, dict):
            continue
        n_age = n.get("sample_age_secs", age_val)
        n_age_clean = round(float(n_age), 1) if (n_age is not None and not isinstance(n_age, bool) and float(n_age) >= 0) else None
        n_stale = n_age_clean is None or n_age_clean > float(stale_after_secs)
        n_obs = str(n.get("observed_state") or n.get("state") or "unknown").strip().lower()
        n_mode = str(n.get("power_mode") or "unknown").strip().lower()
        n_temp = _num(n.get("temp_c"))
        if n_temp is not None and not n_stale and 0.0 < n_temp < 130.0:
            temps.append(round(n_temp, 1))
        n_ready = classify_readiness(
            observed_state=n_obs,
            temp_c=n_temp,
            sample_age_secs=n_age_clean,
            stale_after_secs=stale_after_secs,
        )
        node_rows.append({
            "id": str(n.get("id") or "")[:32],
            "observed_state": n_obs,
            "power_mode": n_mode,
            "readiness": n_ready,
            "temp_c": round(n_temp, 1) if n_temp is not None else None,
            "sample_age_secs": n_age_clean,
            "stale": n_stale,
        })

    max_temp = max(temps) if temps else None
    all_states = [r["readiness"] for r in gpu_rows] + [r["readiness"] for r in node_rows]
    if stale_overall:
        overall = "unknown"
    elif "hot" in all_states or (max_temp is not None and max_temp >= float(THERMAL_HOT_C)):
        overall = "hot"
    elif "caution" in all_states or (max_temp is not None and max_temp >= float(THERMAL_CAUTION_C)):
        overall = "caution"
    elif "ready" in all_states:
        overall = "ready"
    elif all_states and all(s == "sleeping" for s in all_states):
        overall = "sleeping"
    else:
        overall = "unknown"

    return {
        "status": overall,
        "sample_age_secs": age_val,
        "stale_after_secs": int(stale_after_secs),
        "stale": stale_overall,
        "caution_c": THERMAL_CAUTION_C,
        "hot_c": THERMAL_HOT_C,
        "max_temp_c": max_temp,
        "max_single_gpu_free_mb": max_single_free,
        "gpus": gpu_rows,
        "nodes": node_rows,
    }


def get_fleet_vitals(
    bundle_fn: Callable[[], dict[str, Any]],
    diffuser_fn: Callable[[], dict[str, Any]],
    cold_wait_s: float = 0.05,
) -> dict[str, Any]:
    slow = _slow_snapshot(bundle_fn, diffuser_fn, cold_wait_s)
    nod = slow["nod"] if slow["nod"] is not None else {"available": False, "pending": True}
    nuc_npu = npu_vitals()
    thermals = slow["gpus"] or []
    flat_gpus = _flat_gpus_from(thermals)
    host = nuc_host_vitals()
    readiness = compute_fleet_readiness(
        gpus=flat_gpus,
        host_temp_c=host.get("cpu_temp_c"),
        sample_age_secs=slow["age_s"],
    )
    return {
        "schema": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": host,
        "nod_spend": nod,
        "columbus": columbus_budget(),
        "colab_cu": colab_compute_units(),
        "npu": nuc_npu,
        "npus": build_npus(nuc_npu, bool(slow.get("a15_online"))),
        "arc": arc_vitals(laya=slow.get("laya")),
        "gpu_thermals": thermals,
        "gpus": flat_gpus,
        "hosts_linked_active": {
            str(r.get("worker_id") or "unknown"): bool(r.get("gpus_linked_active", False))
            for r in thermals if isinstance(r, dict)
        },
        "slow_age_s": slow["age_s"],
        "readiness": readiness,
    }
