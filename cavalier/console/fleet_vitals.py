"""Hardware & fleet vitals collector driven solely by local sysfs and Diffuser API."""

from __future__ import annotations

import os
from typing import Any

from .integrations import Integrations


def collect_vitals(integrations: Integrations) -> dict[str, Any]:
    load1, load5, load15 = (0.0, 0.0, 0.0)
    try:
        load1, load5, load15 = os.getloadavg()
    except OSError:
        pass
    mem_total_mb = 0
    mem_avail_mb = 0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    mem_total_mb = int(line.split()[1]) // 1024
                elif line.startswith("MemAvailable:"):
                    mem_avail_mb = int(line.split()[1]) // 1024
    except OSError:
        pass
    fleet = integrations.fleet_workers()
    return {
        "ok": True,
        "load": {"1m": round(load1, 2), "5m": round(load5, 2), "15m": round(load15, 2)},
        "memory": {"total_mb": mem_total_mb, "available_mb": mem_avail_mb},
        "workers": fleet.get("workers") or [],
        "fleet_online": bool(fleet.get("ok")),
    }
