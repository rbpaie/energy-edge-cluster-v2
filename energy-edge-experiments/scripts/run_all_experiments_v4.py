#!/usr/bin/env python3
"""
run_all_experiments_v4.py — Energy-Aware Edge Scheduler: Full Experiment Suite
==============================================================================
Version : v4 (Mar 2026)
Results : results/v{VERSION}/ (default: v6; override with --version)
Cluster : ubnt1 (controller, 192.168.0.111) + ubnt2–ubnt7 (workers, .112–.117)
Author  : Ramesh Babu Paramkusham, Ph.D
GitHub  : github.com/rbpaie/Energy-Aware-Edge-Cluster

WHAT THIS SCRIPT DOES
---------------------
Runs all 9 experiment combinations:
  3 scheduling modes  × 3 cluster conditions
  ─────────────────────────────────────────
  Modes:      scheduler | roundrobin | random
  Conditions: baseline  | stressed   | thermal

For each combination, sends N inference requests, records per-request
latency in a CSV, and saves to results/v{VERSION}/{condition}/{mode}.csv.

A background TempLogger thread samples all 6 worker node temperatures
every TEMP_LOG_INTERVAL seconds and writes to results/v{VERSION}/temps_{ts}.csv.

HEALTH CHECKS
-------------
Run health_check() before experiments:
  • ping all nodes
  • verify node_exporter is running (port 9100)
  • verify scheduler gateway is up (port 8000)
  • verify prometheus is reachable (port 9090)

THERMAL STRESS
--------------
For the "thermal" condition, a Python CPU stressor is deployed to
THERMAL_NODES (ubnt3, ubnt4) via SSH, spinning 4 forked processes to
raise CPU temperature to THERMAL_TARGET_C (°C) before experiment starts.
Stressor is stopped cleanly after the thermal experiment completes.

USAGE
-----
  python3 run_all_experiments_v4.py [OPTIONS]

  Options:
    --version VERSION   Results folder version (default: 6 → results/v6/)
    --n N               Requests per combination (default: 500)
    --skip-health       Skip pre-run health checks
    --modes M [M ...]   Subset of modes to run (scheduler roundrobin random)
    --conditions C [C ...] Subset of conditions (baseline stressed thermal)
    --dry-run           Print what would run without executing

DEPENDENCIES
------------
  pip install requests paramiko  (or: pip install -r requirements.txt)

FOLDER STRUCTURE
----------------
  energy-edge-experiments/
  ├── scripts/
  │   ├── run_all_experiments_v4.py   ← this file
  │   ├── run_experiment.py           ← single-combination runner (v3 baseline)
  │   ├── health_check.py             ← standalone health check utility
  │   └── analyze_results.py          ← post-run analysis / table generator
  ├── results/
  │   ├── v3/  (primary dataset, Feb 27 2026)
  │   │   ├── baseline/
  │   │   │   ├── scheduler_baseline.csv
  │   │   │   ├── roundrobin_baseline.csv
  │   │   │   └── random_baseline.csv
  │   │   ├── stressed/
  │   │   └── thermal/
  │   ├── v6/  (thermal confirmation, Mar 1 2026)
  │   │   ├── baseline/
  │   │   ├── stressed/
  │   │   ├── thermal/
  │   │   └── temps_TIMESTAMP.csv
  │   └── v7/  ← next run will save here (--version 7)
  └── docker-compose.yml
"""

import argparse
import csv
import datetime
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import requests

# ─────────────────────────────────────────────────────────────────────────────
# CLUSTER CONFIGURATION
# ─────────────────────────────────────────────────────────────────────────────

CONTROLLER_HOST = "ubnt1.local"          # scheduler gateway host
CONTROLLER_IP   = "192.168.0.111"        # fallback IP
SCHEDULER_PORT  = 8000                   # FastAPI scheduler
PROMETHEUS_PORT = 9090                   # Prometheus
GRAFANA_PORT    = 3000                   # Grafana (health check only)
NODE_EXPORTER_PORT = 9100               # node_exporter on each worker

WORKER_NODES = {
    "ubnt2": "192.168.0.112",
    "ubnt3": "192.168.0.113",
    "ubnt4": "192.168.0.114",
    "ubnt5": "192.168.0.115",
    "ubnt6": "192.168.0.116",
    "ubnt7": "192.168.0.117",
}
WORKER_INFERENCE_PORT = 8080            # direct inference endpoint on workers
SSH_USER = "ubnt"                       # SSH username on all cluster nodes
SSH_KEY  = os.path.expanduser("~/.ssh/id_ed25519")

# ─────────────────────────────────────────────────────────────────────────────
# EXPERIMENT PARAMETERS
# ─────────────────────────────────────────────────────────────────────────────

DEFAULT_N       = 500                   # requests per combination
DEFAULT_VERSION = 6                     # results/v{VERSION}/

MODES      = ["scheduler", "roundrobin", "random"]
CONDITIONS = ["baseline", "stressed", "thermal"]

# Thermal stress parameters
THERMAL_NODES      = ["ubnt3", "ubnt4"]   # nodes to stress thermally
THERMAL_TARGET_C   = 75                   # °C — wait until nodes reach this temp
THERMAL_MAX_WAIT   = 300                  # seconds — max wait for warmup
THERMAL_TIMEOUT    = 900                  # seconds — max total thermal runtime
TEMP_LOG_INTERVAL  = 10                  # seconds between temperature samples

# CPU stress parameters (stressed condition — ubnt2 through ubnt7)
CPU_STRESS_NODES = list(WORKER_NODES.keys())

# ─────────────────────────────────────────────────────────────────────────────
# PYTHON CPU STRESSOR (no external dependencies)
# ─────────────────────────────────────────────────────────────────────────────

STRESSOR_SCRIPT = """import os, signal, sys, time

def cpu_burn():
    while True:
        sum(i * i for i in range(100000))

pids = []
for _ in range(4):
    pid = os.fork()
    if pid == 0:
        signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))
        cpu_burn()
    else:
        pids.append(pid)

try:
    time.sleep(int(sys.argv[1]) if len(sys.argv) > 1 else 900)
finally:
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except Exception:
            pass
"""


# ─────────────────────────────────────────────────────────────────────────────
# TEMPERATURE LOGGER (background thread)
# ─────────────────────────────────────────────────────────────────────────────

class TempLogger(threading.Thread):
    """Samples CPU temperature from all worker nodes every TEMP_LOG_INTERVAL s.

    Writes rows to a CSV:
      timestamp, elapsed_s, condition, mode, ubnt2, ubnt3, ubnt4, ubnt5, ubnt6, ubnt7
    """

    def __init__(self, out_path: Path):
        super().__init__(daemon=True)
        self.out_path = out_path
        self._stop_evt = threading.Event()
        self._condition = "unknown"
        self._mode = "unknown"
        self._start_time = time.time()
        self._lock = threading.Lock()

    def set_context(self, condition: str, mode: str):
        with self._lock:
            self._condition = condition
            self._mode = mode

    def stop(self):
        self._stop_evt.set()

    def _read_temp(self, node: str) -> float:
        """Return node CPU temperature in °C, or -1.0 on failure."""
        try:
            ip = WORKER_NODES[node]
            cmd = [
                "ssh", "-i", SSH_KEY,
                "-o", "StrictHostKeyChecking=no",
                "-o", "ConnectTimeout=3",
                f"{SSH_USER}@{ip}",
                "cat /sys/class/thermal/thermal_zone0/temp",
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            raw = result.stdout.strip()
            return round(int(raw) / 1000.0, 1) if raw.isdigit() else -1.0
        except Exception:
            return -1.0

    def run(self):
        self.out_path.parent.mkdir(parents=True, exist_ok=True)
        write_header = not self.out_path.exists()

        with open(self.out_path, "a", newline="") as f:
            writer = csv.writer(f)
            if write_header:
                writer.writerow(
                    ["timestamp", "elapsed_s", "condition", "mode"]
                    + list(WORKER_NODES.keys())
                )

            while not self._stop_evt.is_set():
                ts = datetime.datetime.now().isoformat(timespec="seconds")
                elapsed = round(time.time() - self._start_time, 1)
                with self._lock:
                    cond = self._condition
                    mode = self._mode
                temps = [self._read_temp(n) for n in WORKER_NODES]
                writer.writerow([ts, elapsed, cond, mode] + temps)
                f.flush()
                self._stop_evt.wait(TEMP_LOG_INTERVAL)


# ─────────────────────────────────────────────────────────────────────────────
# SSH HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _ssh_run(node: str, command: str, timeout: int = 30) -> tuple[int, str, str]:
    """Run a shell command on a worker node via SSH. Returns (rc, stdout, stderr)."""
    ip = WORKER_NODES[node]
    cmd = [
        "ssh", "-i", SSH_KEY,
        "-o", "StrictHostKeyChecking=no",
        "-o", "ConnectTimeout=5",
        f"{SSH_USER}@{ip}",
        command,
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except subprocess.TimeoutExpired:
        return -1, "", "SSH timeout"
    except Exception as e:
        return -1, "", str(e)


def deploy_stressor(node: str, duration_s: int = THERMAL_TIMEOUT) -> bool:
    """Write STRESSOR_SCRIPT to /tmp/cpu_stressor.py and launch with nohup."""
    ip = WORKER_NODES[node]
    # pipe script via stdin to avoid scp dependency
    cmd = [
        "ssh", "-i", SSH_KEY,
        "-o", "StrictHostKeyChecking=no",
        "-o", "ConnectTimeout=5",
        f"{SSH_USER}@{ip}",
        f"cat > /tmp/cpu_stressor.py && nohup python3 /tmp/cpu_stressor.py {duration_s} > /tmp/cpu_stressor.log 2>&1 &",
    ]
    try:
        result = subprocess.run(
            cmd, input=STRESSOR_SCRIPT, text=True, capture_output=True, timeout=15
        )
        return result.returncode == 0
    except Exception as e:
        print(f"  [WARN] Failed to deploy stressor to {node}: {e}")
        return False


def stop_stressor(node: str):
    """Kill all cpu_stressor.py processes on a node."""
    rc, out, err = _ssh_run(node, "pkill -f cpu_stressor.py; echo stopped", timeout=10)
    return rc == 0


def read_temp(node: str) -> float:
    """Return current CPU temperature (°C) for a worker node."""
    rc, out, err = _ssh_run(
        node, "cat /sys/class/thermal/thermal_zone0/temp", timeout=5
    )
    if rc == 0 and out.isdigit():
        return round(int(out) / 1000.0, 1)
    return -1.0


def wait_for_temp(nodes: list[str], target_c: float, max_wait_s: int) -> bool:
    """Block until all listed nodes reach target_c °C, or timeout. Returns True on success."""
    deadline = time.time() + max_wait_s
    print(f"  Waiting for {nodes} to reach {target_c}°C (timeout {max_wait_s}s)…")
    while time.time() < deadline:
        temps = {n: read_temp(n) for n in nodes}
        status = ", ".join(f"{n}={t}°C" for n, t in temps.items())
        print(f"    Temps: {status}")
        if all(t >= target_c for t in temps.values() if t > 0):
            print(f"  ✓ All thermal nodes reached {target_c}°C")
            return True
        time.sleep(10)
    print(f"  ✗ Thermal warmup timed out after {max_wait_s}s")
    return False


# ─────────────────────────────────────────────────────────────────────────────
# HEALTH CHECKS
# ─────────────────────────────────────────────────────────────────────────────

def _http_ok(url: str, timeout: int = 5) -> bool:
    try:
        r = requests.get(url, timeout=timeout)
        return r.status_code < 500
    except Exception:
        return False


def _ping_ok(host: str) -> bool:
    result = subprocess.run(
        ["ping", "-c", "1", "-W", "2", host],
        capture_output=True,
    )
    return result.returncode == 0


def health_check(verbose: bool = True) -> bool:
    """Run pre-flight checks on all cluster components.

    Returns True if all checks pass.
    Prints a summary table to stdout.
    """
    if verbose:
        print("\n" + "=" * 60)
        print("PRE-RUN HEALTH CHECK")
        print("=" * 60)

    all_ok = True
    results = []

    # ── Controller ────────────────────────────────────────────────
    ctrl_host = CONTROLLER_IP  # use IP for VM compatibility
    scheduler_url = f"http://{ctrl_host}:{SCHEDULER_PORT}/health"
    prometheus_url = f"http://{ctrl_host}:{PROMETHEUS_PORT}/-/healthy"
    grafana_url    = f"http://{ctrl_host}:{GRAFANA_PORT}/api/health"

    results.append(("ubnt1 ping",       _ping_ok(ctrl_host)))
    results.append(("scheduler /health", _http_ok(scheduler_url)))
    results.append(("prometheus",        _http_ok(prometheus_url)))
    results.append(("grafana",           _http_ok(grafana_url)))

    # ── Worker nodes ──────────────────────────────────────────────
    for node, ip in WORKER_NODES.items():
        results.append((f"{node} ping",          _ping_ok(ip)))
        results.append((f"{node} node_exporter", _http_ok(f"http://{ip}:{NODE_EXPORTER_PORT}/metrics")))
        results.append((f"{node} inference",      _http_ok(f"http://{ip}:{WORKER_INFERENCE_PORT}/health")))

    # ── Print table ───────────────────────────────────────────────
    if verbose:
        col = max(len(label) for label, _ in results) + 2
        for label, ok in results:
            symbol = "✓" if ok else "✗"
            status = "OK" if ok else "FAIL"
            print(f"  {symbol} {label:<{col}} {status}")

    failed = [(l, v) for l, v in results if not v]
    if failed:
        all_ok = False
        if verbose:
            print(f"\n  ⚠  {len(failed)} check(s) failed — review before running experiments")
    else:
        if verbose:
            print("\n  All checks passed ✓")

    if verbose:
        print("=" * 60 + "\n")

    return all_ok


def mid_run_health_check(node_name: str = None) -> dict:
    """Quick mid-run check: return dict of {node: temp_c} for all workers.
    Optionally check a specific node.
    """
    nodes = [node_name] if node_name else list(WORKER_NODES.keys())
    return {n: read_temp(n) for n in nodes}


def post_run_check(results_dir: Path) -> bool:
    """Verify all expected CSV files exist and have the expected row count.
    Returns True if validation passes.
    """
    print("\n" + "=" * 60)
    print("POST-RUN VALIDATION")
    print("=" * 60)
    all_ok = True

    for condition in CONDITIONS:
        for mode in MODES:
            csv_path = results_dir / condition / f"{mode}_{condition}.csv"
            if not csv_path.exists():
                print(f"  ✗ MISSING  {csv_path.relative_to(results_dir)}")
                all_ok = False
                continue
            with open(csv_path) as f:
                rows = sum(1 for _ in f) - 1  # subtract header
            ok = rows > 0
            symbol = "✓" if ok else "✗"
            print(f"  {symbol} {csv_path.relative_to(results_dir)}  ({rows} rows)")
            if not ok:
                all_ok = False

    # Check temperature log
    temp_files = list(results_dir.glob("temps_*.csv"))
    if temp_files:
        print(f"  ✓ temp log: {temp_files[-1].name}")
    else:
        print("  ✗ No temperature log found")

    print("=" * 60 + "\n")
    return all_ok


# ─────────────────────────────────────────────────────────────────────────────
# INFERENCE REQUEST
# ─────────────────────────────────────────────────────────────────────────────

def _make_endpoint(mode: str, worker_idx: int, ctrl_host: str) -> str:
    """Return the inference URL for the given mode."""
    if mode == "scheduler":
        return f"http://{ctrl_host}:{SCHEDULER_PORT}/infer"
    else:
        # round-robin and random cycle through workers directly
        nodes = list(WORKER_NODES.values())
        ip = nodes[worker_idx % len(nodes)]
        return f"http://{ip}:{WORKER_INFERENCE_PORT}/infer"


def send_request(url: str, payload: dict, timeout: int = 30) -> tuple[float, bool]:
    """Send one inference request. Returns (latency_ms, success)."""
    t0 = time.time()
    try:
        r = requests.post(url, json=payload, timeout=timeout)
        latency_ms = (time.time() - t0) * 1000
        return latency_ms, r.status_code == 200
    except Exception:
        latency_ms = (time.time() - t0) * 1000
        return latency_ms, False


# ─────────────────────────────────────────────────────────────────────────────
# SINGLE COMBINATION RUNNER
# ─────────────────────────────────────────────────────────────────────────────

def run_combination(
    mode: str,
    condition: str,
    n: int,
    results_dir: Path,
    ctrl_host: str,
    temp_logger: TempLogger,
) -> dict:
    """Run one mode × condition combination, save CSV, return summary stats."""

    temp_logger.set_context(condition, mode)

    out_dir = results_dir / condition
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"{mode}_{condition}_{ts}.csv"

    print(f"\n  ▶ Running {mode} / {condition}  (n={n})")
    print(f"    Output → {csv_path}")

    latencies = []
    errors = 0
    payload = {"model": "mobilenet", "data": "dummy_input"}

    with open(csv_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["request_id", "timestamp", "mode", "condition", "latency_ms", "success"])

        for i in range(n):
            url = _make_endpoint(mode, i, ctrl_host)
            latency_ms, success = send_request(url, payload)
            ts_req = datetime.datetime.now().isoformat(timespec="milliseconds")
            writer.writerow([i + 1, ts_req, mode, condition, round(latency_ms, 3), success])

            if success:
                latencies.append(latency_ms)
            else:
                errors += 1

            if (i + 1) % 50 == 0:
                so_far = sorted(latencies)
                mean_ms = sum(so_far) / len(so_far) if so_far else 0
                print(f"    [{i+1}/{n}] mean={mean_ms:.1f}ms  errors={errors}")

    import statistics
    sorted_lat = sorted(latencies)
    n_lat = len(sorted_lat)
    stats = {
        "mode": mode,
        "condition": condition,
        "n": n,
        "errors": errors,
        "mean_ms":   round(statistics.mean(sorted_lat), 1) if n_lat else None,
        "median_ms": round(statistics.median(sorted_lat), 1) if n_lat else None,
        "stddev_ms": round(statistics.stdev(sorted_lat), 1) if n_lat > 1 else None,
        "p95_ms":    round(sorted_lat[int(0.95 * n_lat)], 1) if n_lat else None,
        "p99_ms":    round(sorted_lat[int(0.99 * n_lat)], 1) if n_lat else None,
        "csv_path":  str(csv_path),
    }
    print(
        f"    Done — mean={stats['mean_ms']}ms  "
        f"p95={stats['p95_ms']}ms  errors={stats['errors']}"
    )
    return stats


# ─────────────────────────────────────────────────────────────────────────────
# STRESS MANAGEMENT
# ─────────────────────────────────────────────────────────────────────────────

def start_cpu_stress(nodes: list[str], duration_s: int = 3600) -> bool:
    """Deploy CPU stressor to all listed nodes. Returns True if all deployed."""
    print(f"  Deploying CPU stressor to: {nodes}")
    ok_all = True
    for node in nodes:
        ok = deploy_stressor(node, duration_s)
        status = "✓" if ok else "✗ FAILED"
        print(f"    {node}: {status}")
        ok_all = ok_all and ok
    return ok_all


def stop_cpu_stress(nodes: list[str]):
    """Stop CPU stressor on all listed nodes."""
    print(f"  Stopping CPU stressor on: {nodes}")
    for node in nodes:
        ok = stop_stressor(node)
        status = "✓ stopped" if ok else "✗ stop failed (may already be stopped)"
        print(f"    {node}: {status}")


# ─────────────────────────────────────────────────────────────────────────────
# MAIN EXPERIMENT RUNNER
# ─────────────────────────────────────────────────────────────────────────────

def run_all(
    n: int,
    version: int,
    modes: list[str],
    conditions: list[str],
    skip_health: bool,
    dry_run: bool,
    ctrl_host: str,
):
    results_dir = Path(__file__).parent.parent / "results" / f"v{version}"
    results_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"Energy-Aware Scheduler — Experiment Suite v4")
    print(f"  Results directory : {results_dir}")
    print(f"  N per combination : {n}")
    print(f"  Modes             : {modes}")
    print(f"  Conditions        : {conditions}")
    print(f"  Controller        : {ctrl_host}:{SCHEDULER_PORT}")
    print(f"{'='*60}\n")

    # ── 0. Health check ───────────────────────────────────────────
    if not skip_health:
        ok = health_check(verbose=True)
        if not ok:
            resp = input("Health check failed. Continue anyway? [y/N] ").strip().lower()
            if resp != "y":
                print("Aborted.")
                sys.exit(1)

    if dry_run:
        print("DRY RUN — would run:")
        for cond in conditions:
            for mode in modes:
                print(f"  {mode:12s} / {cond}")
        return

    # ── 1. Start temperature logger ───────────────────────────────
    ts_label = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    temp_log_path = results_dir / f"temps_{ts_label}.csv"
    temp_logger = TempLogger(temp_log_path)
    temp_logger.start()
    print(f"Temperature logger started → {temp_log_path}")

    all_stats = []

    try:
        for condition in conditions:
            print(f"\n{'─'*60}")
            print(f"CONDITION: {condition.upper()}")
            print(f"{'─'*60}")

            # ── Setup for condition ───────────────────────────────
            if condition == "stressed":
                print("Starting CPU stress on all worker nodes…")
                start_cpu_stress(CPU_STRESS_NODES, duration_s=3600)
                print("Waiting 30s for load to stabilise…")
                time.sleep(30)

            elif condition == "thermal":
                print("Starting thermal stress on THERMAL_NODES…")
                start_cpu_stress(THERMAL_NODES, duration_s=THERMAL_TIMEOUT)
                warm_ok = wait_for_temp(
                    THERMAL_NODES, THERMAL_TARGET_C, THERMAL_MAX_WAIT
                )
                if not warm_ok:
                    print("  WARNING: Proceeding despite incomplete warmup")

            # ── Run all modes for this condition ──────────────────
            for mode in modes:
                stats = run_combination(
                    mode, condition, n, results_dir, ctrl_host, temp_logger
                )
                all_stats.append(stats)

                # Mid-run health snapshot
                temps = mid_run_health_check()
                hot = {k: v for k, v in temps.items() if v > 70}
                if hot:
                    hot_str = ", ".join(f"{k}={v}°C" for k, v in hot.items())
                    print(f"  [TEMP] Hot nodes: {hot_str}")

            # ── Teardown for condition ────────────────────────────
            if condition in ("stressed", "thermal"):
                print(f"\nStopping CPU stressor after {condition} condition…")
                nodes_to_stop = (
                    THERMAL_NODES if condition == "thermal" else CPU_STRESS_NODES
                )
                stop_cpu_stress(nodes_to_stop)
                if condition == "thermal":
                    print("Waiting 60s for nodes to cool down…")
                    time.sleep(60)

    finally:
        temp_logger.stop()
        temp_logger.join(timeout=15)
        print(f"\nTemperature log closed → {temp_log_path}")

    # ── Post-run validation ───────────────────────────────────────
    post_run_check(results_dir)

    # ── Print summary table ───────────────────────────────────────
    print("\n" + "=" * 70)
    print("RESULTS SUMMARY")
    print("=" * 70)
    header = f"{'Condition':<12} {'Mode':<12} {'Mean':>8} {'P95':>8} {'P99':>8} {'Errors':>7}"
    print(header)
    print("─" * 70)
    for s in all_stats:
        print(
            f"{s['condition']:<12} {s['mode']:<12} "
            f"{str(s['mean_ms']):>8} {str(s['p95_ms']):>8} "
            f"{str(s['p99_ms']):>8} {s['errors']:>7}"
        )
    print("=" * 70)
    print(f"\nAll results saved to: {results_dir}\n")


# ─────────────────────────────────────────────────────────────────────────────
# CLI ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Energy-Aware Scheduler — Full Experiment Suite v4",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--version", type=int, default=DEFAULT_VERSION,
                        help=f"Results folder version (default: {DEFAULT_VERSION})")
    parser.add_argument("--n", type=int, default=DEFAULT_N,
                        help=f"Requests per combination (default: {DEFAULT_N})")
    parser.add_argument("--skip-health", action="store_true",
                        help="Skip pre-run health checks")
    parser.add_argument("--modes", nargs="+", default=MODES,
                        choices=MODES, metavar="MODE",
                        help="Subset of modes to run")
    parser.add_argument("--conditions", nargs="+", default=CONDITIONS,
                        choices=CONDITIONS, metavar="COND",
                        help="Subset of conditions to run")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print what would run without executing")
    parser.add_argument("--controller", default=CONTROLLER_IP,
                        help=f"Controller host/IP (default: {CONTROLLER_IP})")
    args = parser.parse_args()

    run_all(
        n=args.n,
        version=args.version,
        modes=args.modes,
        conditions=args.conditions,
        skip_health=args.skip_health,
        dry_run=args.dry_run,
        ctrl_host=args.controller,
    )


if __name__ == "__main__":
    main()
