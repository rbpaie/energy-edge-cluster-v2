#!/usr/bin/env python3
"""
health_check.py — Cluster Health Check Utility
================================================
Standalone health check for the 7-node Raspberry Pi 4 cluster.
Can be run independently at any time:
  - Before experiments  (pre-flight)
  - During experiments  (mid-run snapshot)
  - After experiments   (post-run validation)

Usage:
  python3 health_check.py [--mode pre|mid|post] [--results-dir PATH]

Examples:
  python3 health_check.py                        # default: pre-run check
  python3 health_check.py --mode mid             # quick temp snapshot
  python3 health_check.py --mode post --results-dir results/v6
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

import requests

# ─── Cluster config ───────────────────────────────────────────────────────────

CONTROLLER_IP      = "192.168.0.111"
SCHEDULER_PORT     = 8000
PROMETHEUS_PORT    = 9090
GRAFANA_PORT       = 3000
NODE_EXPORTER_PORT = 9100
WORKER_INFERENCE_PORT = 8080
SSH_USER = "ubnt"

WORKER_NODES = {
    "ubnt2": "192.168.0.112",
    "ubnt3": "192.168.0.113",
    "ubnt4": "192.168.0.114",
    "ubnt5": "192.168.0.115",
    "ubnt6": "192.168.0.116",
    "ubnt7": "192.168.0.117",
}

CONDITIONS  = ["baseline", "stressed", "thermal"]
MODES       = ["scheduler", "roundrobin", "random"]


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _ping(host: str) -> bool:
    return subprocess.run(["ping", "-c", "1", "-W", "2", host],
                          capture_output=True).returncode == 0


def _http(url: str, timeout: int = 5) -> tuple[bool, int]:
    try:
        r = requests.get(url, timeout=timeout)
        return r.status_code < 500, r.status_code
    except Exception:
        return False, -1


def _ssh_temp(node: str, ip: str) -> float:
    try:
        r = subprocess.run(
            ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=3",
             f"{SSH_USER}@{ip}", "cat /sys/class/thermal/thermal_zone0/temp"],
            capture_output=True, text=True, timeout=6,
        )
        raw = r.stdout.strip()
        return round(int(raw) / 1000.0, 1) if raw.isdigit() else -1.0
    except Exception:
        return -1.0


def _check(label: str, ok: bool, detail: str = ""):
    sym = "✓" if ok else "✗"
    print(f"  {sym}  {label:<40} {'OK' if ok else 'FAIL'}  {detail}")
    return ok


# ─── Check modes ──────────────────────────────────────────────────────────────

def pre_run_check() -> bool:
    """Full preflight: ping, HTTP services, node_exporter, inference servers."""
    print("\n" + "═" * 60)
    print("PRE-RUN HEALTH CHECK")
    print("═" * 60)
    all_ok = True

    # Controller
    print("\n[ Controller — ubnt1 ]")
    all_ok &= _check("ubnt1 ping",             _ping(CONTROLLER_IP))
    ok, code = _http(f"http://{CONTROLLER_IP}:{SCHEDULER_PORT}/health")
    all_ok &= _check("Scheduler /health",       ok, f"HTTP {code}" if code > 0 else "")
    ok, code = _http(f"http://{CONTROLLER_IP}:{PROMETHEUS_PORT}/-/healthy")
    all_ok &= _check("Prometheus /-/healthy",   ok, f"HTTP {code}" if code > 0 else "")
    ok, code = _http(f"http://{CONTROLLER_IP}:{GRAFANA_PORT}/api/health")
    all_ok &= _check("Grafana /api/health",     ok, f"HTTP {code}" if code > 0 else "")

    # Workers
    print("\n[ Worker Nodes ]")
    for node, ip in WORKER_NODES.items():
        all_ok &= _check(f"{node} ({ip}) ping",       _ping(ip))
        ok, code = _http(f"http://{ip}:{NODE_EXPORTER_PORT}/metrics")
        all_ok &= _check(f"{node} node_exporter :9100", ok, f"HTTP {code}" if code > 0 else "")
        ok, code = _http(f"http://{ip}:{WORKER_INFERENCE_PORT}/health")
        _check(f"{node} inference :8080",              ok,
               f"HTTP {code}" if code > 0 else "(optional)")

    # Temperatures
    print("\n[ Current CPU Temperatures ]")
    for node, ip in WORKER_NODES.items():
        temp = _ssh_temp(node, ip)
        label = f"{node} temperature"
        warn  = "⚠ HOT" if temp > 70 else ""
        _check(label, temp > 0, f"{temp}°C {warn}" if temp > 0 else "SSH failed")

    print("\n" + ("═" * 60))
    if all_ok:
        print("All critical checks PASSED ✓  — safe to run experiments")
    else:
        print("⚠  Some checks FAILED — review above before running")
    print("═" * 60 + "\n")
    return all_ok


def mid_run_snapshot() -> dict:
    """Quick mid-run check: return current temperatures for all workers."""
    print("\n[ Mid-Run Temperature Snapshot ]")
    temps = {}
    for node, ip in WORKER_NODES.items():
        t = _ssh_temp(node, ip)
        temps[node] = t
        warn = " ⚠ HOT" if t > 70 else ""
        print(f"  {node}: {t}°C{warn}")

    # Also verify scheduler is still up
    ok, code = _http(f"http://{CONTROLLER_IP}:{SCHEDULER_PORT}/health")
    sym = "✓" if ok else "✗"
    print(f"  {sym} Scheduler: {'OK' if ok else 'FAIL'} (HTTP {code})")
    return temps


def post_run_check(results_dir: Path, n_expected: int = 500) -> bool:
    """Validate that all 9 CSVs exist and contain expected row counts."""
    print("\n" + "═" * 60)
    print(f"POST-RUN VALIDATION — {results_dir}")
    print("═" * 60)
    all_ok = True
    found = 0

    for condition in CONDITIONS:
        print(f"\n  Condition: {condition}")
        for mode in MODES:
            # Accept any CSV matching {mode}_{condition}*.csv
            cond_dir = results_dir / condition
            matches = sorted(cond_dir.glob(f"{mode}_{condition}*.csv")) if cond_dir.exists() else []
            if not matches:
                _check(f"  {mode:12s} CSV exists", False)
                all_ok = False
                continue
            csv_path = matches[-1]  # latest file
            with open(csv_path) as f:
                rows = sum(1 for _ in f) - 1  # subtract header
            ok = rows >= n_expected * 0.95     # allow 5% tolerance
            _check(f"  {mode:12s} {csv_path.name}", ok,
                   f"{rows} rows (expected ≥{int(n_expected*0.95)})")
            if ok:
                found += 1
            else:
                all_ok = False

    # Temp log
    print()
    temp_files = sorted(results_dir.glob("temps_*.csv"))
    if temp_files:
        tf = temp_files[-1]
        with open(tf) as f:
            trows = sum(1 for _ in f) - 1
        _check(f"Temperature log  {tf.name}", trows > 0, f"{trows} samples")
    else:
        _check("Temperature log", False, "not found")

    print("\n" + "═" * 60)
    print(f"  {found}/9 combinations complete {'✓' if all_ok else '⚠'}")
    print("═" * 60 + "\n")
    return all_ok


# ─── Entry point ──────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Cluster Health Check Utility")
    parser.add_argument("--mode", choices=["pre", "mid", "post"], default="pre",
                        help="Check mode: pre (default) | mid | post")
    parser.add_argument("--results-dir", type=Path, default=None,
                        help="Results directory for post-run check (e.g. results/v6)")
    parser.add_argument("--n", type=int, default=500,
                        help="Expected rows per CSV for post-run check (default: 500)")
    args = parser.parse_args()

    if args.mode == "pre":
        ok = pre_run_check()
        sys.exit(0 if ok else 1)

    elif args.mode == "mid":
        mid_run_snapshot()

    elif args.mode == "post":
        results_dir = args.results_dir
        if results_dir is None:
            print("ERROR: --results-dir required for post-run check")
            sys.exit(1)
        ok = post_run_check(results_dir, args.n)
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
