"""Record what limits a measurement on this host: frequency, heat, memory pressure and limits.

Reads only files that any user may read. Run it while the workload of interest is running.
"""

from __future__ import annotations

import json
import os
import resource
import statistics
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parents[1]
CPUS = Path("/sys/devices/system/cpu")
SECONDS = 20


def number(path: Path) -> int:
    return int(path.read_text())


def counters() -> dict[str, int]:
    memory = dict(line.split() for line in Path("/proc/vmstat").read_text().splitlines())
    return {
        "major_page_faults": int(memory["pgmajfault"]), "pages_swapped_out": int(memory["pswpout"]),
        "throttle_events": number(CPUS / "cpu0/thermal_throttle/package_throttle_count"),
    }  # fmt: skip


def temperature() -> float:
    zones = Path("/sys/class/thermal").glob("thermal_zone*")
    package = next(z for z in zones if (z / "type").read_text().strip() == "x86_pkg_temp")
    return number(package / "temp") / 1000


def main() -> None:
    before = counters()
    megahertz, heat = [], []
    for _ in range(SECONDS):
        megahertz += [number(p) / 1000 for p in CPUS.glob("cpu[0-9]*/cpufreq/scaling_cur_freq")]
        heat.append(temperature())
        time.sleep(1)
    after = counters()
    frequency = CPUS / "cpu0/cpufreq"
    pressure = Path("/proc/pressure/memory").read_text().split()
    mounts = {str(p): os.statvfs(p) for p in (Path("/"), ROOT)}
    memory = {k: int(v.split()[0]) // 1024 for k, v in (
        line.split(":") for line in Path("/proc/meminfo").read_text().splitlines())}  # fmt: skip
    commit = ["git", "describe", "--always", "--dirty"]
    result: dict[str, Any] = {
        "at": f"{datetime.now(UTC):%Y-%m-%dT%H:%MZ}", "seconds": SECONDS,
        "load_average": round(os.getloadavg()[0], 2),
        "governor": (frequency / "scaling_governor").read_text().strip(),
        "highest_mhz": number(frequency / "cpuinfo_max_freq") // 1000,
        "mhz_median": round(statistics.median(megahertz)), "mhz_lowest": round(min(megahertz)),
        "package_celsius_median": statistics.median(heat), "package_celsius_highest": max(heat),
        "during": {k: after[k] - before[k] for k in before},
        "memory_pressure_some_avg60": float(pressure[2].split("=")[1]),
        "memory_available_mib": memory["MemAvailable"], "swap_free_mib": memory["SwapFree"],
        "cpus_allowed": len(os.sched_getaffinity(0)),
        "open_files_soft": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
        "perf_event_paranoid": number(Path("/proc/sys/kernel/perf_event_paranoid")),
        "disk": {("/" if p == "/" else "home"): {
            "free_gib": round(s.f_bavail * s.f_frsize / 2**30, 1),
            "inodes_free_percent": round(100 * s.f_favail / s.f_files),
        } for p, s in mounts.items()},
        "commit": subprocess.run(commit, cwd=ROOT, capture_output=True, text=True, check=True)
        .stdout.strip(),
    }  # fmt: skip
    (ROOT / "evidence/host-state.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
