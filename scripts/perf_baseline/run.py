"""Reproducible platform performance baseline (#2678).

Sections (run any subset; default is all):

    python scripts/perf_baseline/run.py --api-python apps/api/.venv/bin/python \\
        --cli-python <venv>/bin/python --scratch-home <dir> [--section decision|api|cli]

* decision: reuses scripts/guard_bench (offline Guard decision latency/throughput).
* api: API process RSS after import, idle (uvicorn, one worker) and under load,
  with and without the LiteLLM preload the gateway service enables.
  Needs DATABASE_URL (and ENCRYPTION_KEY) in the environment (never printed). Runs
  with AUTH_MODE=development, a local-only mode, against a local test database.
* cli: install size and cold-start of the CLI. HOME is forced to --scratch-home.

Output is JSON on stdout. No network beyond 127.0.0.1; no production calls.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import constants as C  # noqa: E402


def rss_mb(pid: int) -> float:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True)
    return int(out.stdout.strip() or 0) / 1024.0


def _env_info(api_python: str) -> dict:
    ver = subprocess.run([api_python, "-V"], capture_output=True, text=True).stdout.strip()
    return {"os": f"{platform.system()} {platform.release()} {platform.machine()}",
            "api_python": ver, "cpu_count": os.cpu_count()}


def decision(api_python: str) -> dict:
    out = Path(tempfile.mkdtemp(prefix="perfbase-")) / "bench.json"
    subprocess.run([api_python, "-m", "scripts.guard_bench.run", "--out", str(out)],
                   cwd=C.API_ROOT, check=True, capture_output=True)
    return json.loads(out.read_text())


def _serve_and_measure(api_python: str, preload: bool) -> dict:
    env = dict(os.environ, WEB_CONCURRENCY="1", AUTH_MODE="development", ENVIRONMENT="development")
    env["GATEWAY_PRELOAD_LITELLM"] = "true" if preload else "false"
    port = 18000 + (1 if preload else 0)
    # ru_maxrss (from wait4) is the process high-water mark; unlike `ps` RSS on macOS
    # it is not reduced by memory compression.
    proc = subprocess.Popen(
        [api_python, "-m", "uvicorn", "app.main:app", "--host", C.SERVER_HOST, "--port", str(port),
         "--log-level", "warning"], cwd=C.API_ROOT, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://{C.SERVER_HOST}:{port}{C.HEALTH_PATH}"
    try:
        t0 = time.time()
        while True:
            try:
                urllib.request.urlopen(url, timeout=2).read()
                break
            except Exception:
                if proc.poll() is not None or time.time() - t0 > C.STARTUP_TIMEOUT_S:
                    return {"error": "server did not start"}
                time.sleep(0.25)
        startup_s = time.time() - t0
        time.sleep(C.IDLE_SETTLE_S)
        idle = rss_mb(proc.pid)
        peak = [idle]
        stop = threading.Event()

        def sampler():
            while not stop.is_set():
                peak.append(rss_mb(proc.pid))
                time.sleep(C.RSS_SAMPLE_INTERVAL_S)

        th = threading.Thread(target=sampler)
        th.start()
        lat: list[float] = []

        def hit(_):
            s = time.perf_counter()
            urllib.request.urlopen(url, timeout=10).read()
            lat.append((time.perf_counter() - s) * 1000)

        w0 = time.perf_counter()
        with ThreadPoolExecutor(C.LOAD_CONCURRENCY) as ex:
            list(ex.map(hit, range(C.LOAD_REQUESTS)))
        wall = time.perf_counter() - w0
        stop.set()
        th.join()
        lat.sort()
        after_load = rss_mb(proc.pid)
        stop_peak = None
        proc.terminate()
        _, _, ru = os.wait4(proc.pid, 0)
        proc.returncode = 0
        if ru.ru_maxrss:
            raw = ru.ru_maxrss
            # Linux reports KiB, macOS bytes.
            stop_peak = raw / 1024 if platform.system() == "Linux" else raw / 1048576
        return {"litellm_preload": preload, "startup_s": round(startup_s, 1),
                "rss_idle_mb": round(idle, 1), "rss_peak_under_load_mb": round(max(peak), 1),
                "rss_after_load_mb": round(after_load, 1),
                "maxrss_high_water_mb": round(stop_peak, 1) if stop_peak else None,
                "health_requests": C.LOAD_REQUESTS, "concurrency": C.LOAD_CONCURRENCY,
                "health_rps": round(C.LOAD_REQUESTS / wall, 1),
                "health_p50_ms": round(statistics.median(lat), 2),
                "health_p95_ms": round(lat[int(len(lat) * 0.95)], 2),
                "gateway_limit_mb": C.GATEWAY_MEMORY_LIMIT_MB}
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(10)


def api(api_python: str) -> dict:
    imp = subprocess.run(
        [api_python, "-c",
         "import resource,sys,app.main;print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)"],
        cwd=C.API_ROOT, capture_output=True, text=True)
    import_rss = int(imp.stdout.strip().splitlines()[-1]) / (1024 * 1024) if imp.returncode == 0 else None
    return {"import_app_main_peak_rss_mb": round(import_rss, 1) if import_rss else None,
            "api_only": _serve_and_measure(api_python, False),
            "gateway_profile": _serve_and_measure(api_python, True)}


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def _time_cmd(cmd: list[str], env: dict, runs: int) -> dict:
    ts = []
    for _ in range(runs):
        s = time.perf_counter()
        subprocess.run(cmd, env=env, capture_output=True, check=False, cwd=env["HOME"])
        ts.append((time.perf_counter() - s) * 1000)
    ts.sort()
    return {"p50_ms": round(statistics.median(ts)), "min_ms": round(ts[0]), "max_ms": round(ts[-1]),
            "runs": runs}


def cli(cli_python: str, home: str) -> dict:
    Path(home).mkdir(parents=True, exist_ok=True)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": home, "PYTHONPATH": str(C.CLI_SRC),
           "CONDUCT_NO_UPDATE": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    ver = subprocess.run([cli_python, "-V"], capture_output=True, text=True).stdout.strip()
    site = subprocess.run([cli_python, "-c", "import site;print(site.getsitepackages()[0])"],
                          capture_output=True, text=True).stdout.strip()
    freeze = subprocess.run([cli_python, "-m", "pip", "list", "--format=json"],
                            capture_output=True, text=True)
    pkgs = len(json.loads(freeze.stdout)) if freeze.returncode == 0 else None
    empty = Path(home) / "empty-scan-dir"
    empty.mkdir(exist_ok=True)
    return {"cli_python": ver, "source_tree_kb": round(_dir_size(C.CLI_SRC / "conduct_cli") / 1024),
            "venv_site_packages_mb": round(_dir_size(Path(site)) / 1048576, 1),
            "venv_package_count": pkgs,
            "help_cold": _time_cmd([cli_python, "-m", "conduct_cli.main", "--help"], env, C.CLI_RUNS),
            "scan_empty_dir": _time_cmd([cli_python, "-m", "conduct_cli.main", "scan", "--project", str(empty)],
                                        env, C.CLI_RUNS),
            "import_time_note": "python -X importtime available for breakdown"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--api-python", required=True)
    ap.add_argument("--cli-python")
    ap.add_argument("--scratch-home")
    ap.add_argument("--section", choices=["decision", "api", "cli", "all"], default="all")
    a = ap.parse_args()
    res: dict = {"environment": _env_info(a.api_python)}
    if a.section in ("decision", "all"):
        res["decision"] = decision(a.api_python)
    if a.section in ("api", "all"):
        res["api"] = api(a.api_python)
    if a.section in ("cli", "all"):
        if not (a.cli_python and a.scratch_home):
            ap.error("--cli-python and --scratch-home are required for the cli section")
        res["cli"] = cli(a.cli_python, a.scratch_home)
    json.dump(res, sys.stdout, indent=2, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
