#!/usr/bin/env python3
"""
analyze_results.py — Post-Experiment Analysis & Table Generator
================================================================
Reads all CSV files in a results/v{N}/ directory and produces:
  1. Latency summary table (mean, median, stddev, p95, p99)
  2. Node routing distribution table (from scheduler CSVs)
  3. Temperature summary (from temps_*.csv)
  4. Markdown report → results/v{N}/analysis_report.md

Usage:
  python3 analyze_results.py --results-dir results/v6
  python3 analyze_results.py --results-dir results/v6 --compare results/v3
"""

import argparse
import csv
import statistics
from pathlib import Path

CONDITIONS = ["baseline", "stressed", "thermal"]
MODES      = ["scheduler", "roundrobin", "random"]


# ─── CSV readers ──────────────────────────────────────────────────────────────

def read_latencies(csv_path: Path) -> list[float]:
    """Return list of latency_ms values from a result CSV."""
    latencies = []
    try:
        with open(csv_path) as f:
            reader = csv.DictReader(f)
            for row in reader:
                try:
                    if row.get("success", "True") in ("True", "1", "true"):
                        latencies.append(float(row["latency_ms"]))
                except (KeyError, ValueError):
                    pass
    except Exception as e:
        print(f"  Warning: could not read {csv_path}: {e}")
    return latencies


def compute_stats(latencies: list[float]) -> dict:
    if not latencies:
        return dict(n=0, mean=None, median=None, stddev=None, p95=None, p99=None)
    s = sorted(latencies)
    n = len(s)
    return {
        "n":      n,
        "mean":   round(statistics.mean(s), 1),
        "median": round(statistics.median(s), 1),
        "stddev": round(statistics.stdev(s), 1) if n > 1 else 0.0,
        "p95":    round(s[int(0.95 * n)], 1),
        "p99":    round(s[int(0.99 * n)], 1),
    }


def read_routing(csv_path: Path) -> dict:
    """Return {node: count} from a scheduler CSV (column 'node' or 'selected_node')."""
    routing = {}
    try:
        with open(csv_path) as f:
            reader = csv.DictReader(f)
            node_col = None
            for row in reader:
                if node_col is None:
                    node_col = next(
                        (k for k in row if "node" in k.lower()), None
                    )
                if node_col and row.get(node_col):
                    n = row[node_col]
                    routing[n] = routing.get(n, 0) + 1
    except Exception:
        pass
    return routing


def read_temps(csv_path: Path) -> dict:
    """Return {node: [temps]} from a temps_*.csv file."""
    node_temps: dict[str, list[float]] = {}
    try:
        with open(csv_path) as f:
            reader = csv.DictReader(f)
            for row in reader:
                for key, val in row.items():
                    if key.startswith("ubnt"):
                        try:
                            t = float(val)
                            if t > 0:
                                node_temps.setdefault(key, []).append(t)
                        except ValueError:
                            pass
    except Exception:
        pass
    return node_temps


# ─── Report generators ────────────────────────────────────────────────────────

def latency_table(results_dir: Path) -> str:
    lines = []
    lines.append("## Table 1: End-to-End Latency by Policy and Condition\n")
    lines.append(
        f"| {'Condition':<10} | {'Policy':<10} | {'N':>5} | {'Mean':>8} | "
        f"{'Median':>8} | {'StdDev':>8} | {'P95':>8} | {'P99':>8} |"
    )
    lines.append("|" + "-" * 12 + "|" + "-" * 12 + "|" + "-" * 7 + "|" + ("-" * 10 + "|") * 5)

    for condition in CONDITIONS:
        for mode in MODES:
            cond_dir = results_dir / condition
            matches = sorted(cond_dir.glob(f"{mode}_{condition}*.csv")) if cond_dir.exists() else []
            if not matches:
                lines.append(f"| {condition:<10} | {mode:<10} | {'N/A':>5} | {'—':>8} | {'—':>8} | {'—':>8} | {'—':>8} | {'—':>8} |")
                continue
            lat = read_latencies(matches[-1])
            s = compute_stats(lat)
            lines.append(
                f"| {condition:<10} | {mode:<10} | {s['n']:>5} | "
                f"{str(s['mean']):>8} | {str(s['median']):>8} | "
                f"{str(s['stddev']):>8} | {str(s['p95']):>8} | {str(s['p99']):>8} |"
            )
    return "\n".join(lines)


def routing_table(results_dir: Path) -> str:
    """Compare scheduler routing between baseline and thermal conditions."""
    lines = ["## Table 2: Scheduler Node Routing Distribution\n"]

    baseline_csv = sorted((results_dir / "baseline").glob("scheduler_baseline*.csv"))
    thermal_csv  = sorted((results_dir / "thermal").glob("scheduler_thermal*.csv"))

    bl_routing = read_routing(baseline_csv[-1]) if baseline_csv else {}
    th_routing = read_routing(thermal_csv[-1])  if thermal_csv  else {}

    all_nodes = sorted(set(bl_routing) | set(th_routing))
    if not all_nodes:
        return "## Table 2: Node routing data not available (scheduler CSVs missing 'node' column)\n"

    bl_total = sum(bl_routing.values()) or 1
    th_total = sum(th_routing.values()) or 1

    lines.append(f"| {'Node':<8} | {'Baseline %':>10} | {'Thermal %':>10} | {'Δ (pp)':>8} |")
    lines.append("|" + "-" * 10 + "|" + ("-" * 12 + "|") * 3)
    for node in all_nodes:
        bl_pct = round(100 * bl_routing.get(node, 0) / bl_total, 1)
        th_pct = round(100 * th_routing.get(node, 0) / th_total, 1)
        delta  = round(th_pct - bl_pct, 1)
        sign   = "+" if delta >= 0 else ""
        lines.append(f"| {node:<8} | {bl_pct:>10} | {th_pct:>10} | {sign+str(delta):>8} |")
    return "\n".join(lines)


def temp_table(results_dir: Path) -> str:
    lines = ["## Table 3: Node Temperatures During Thermal Run\n"]
    temp_files = sorted(results_dir.glob("temps_*.csv"))
    if not temp_files:
        return "## Table 3: Temperature log not found\n"

    node_temps = read_temps(temp_files[-1])
    if not node_temps:
        return "## Table 3: Temperature log empty or unreadable\n"

    lines.append(f"| {'Node':<8} | {'Min °C':>8} | {'Mean °C':>8} | {'Max °C':>8} |")
    lines.append("|" + "-" * 10 + "|" + ("-" * 10 + "|") * 3)
    for node in sorted(node_temps):
        vals = node_temps[node]
        lines.append(
            f"| {node:<8} | {min(vals):>8.1f} | "
            f"{statistics.mean(vals):>8.1f} | {max(vals):>8.1f} |"
        )
    return "\n".join(lines)


def key_claims(results_dir: Path) -> str:
    """Generate key claims from the data."""
    lines = ["## Key Claims\n"]

    def get_stats(condition, mode):
        cond_dir = results_dir / condition
        matches = sorted(cond_dir.glob(f"{mode}_{condition}*.csv")) if cond_dir.exists() else []
        if not matches:
            return None
        return compute_stats(read_latencies(matches[-1]))

    bl_sched = get_stats("baseline", "scheduler")
    bl_rr    = get_stats("baseline", "roundrobin")
    th_sched = get_stats("thermal", "scheduler")
    th_rr    = get_stats("thermal", "roundrobin")
    st_sched = get_stats("stressed", "scheduler")
    st_rr    = get_stats("stressed", "roundrobin")

    if all([bl_sched, bl_rr, th_sched, th_rr]):
        th_delta_sched = round((th_sched["mean"] or 0) - (bl_sched["mean"] or 0), 1)
        th_delta_rr    = round((th_rr["mean"] or 0) - (bl_rr["mean"] or 0), 1)
        lines.append(
            f"1. **Thermal resilience**: Scheduler mean latency changes "
            f"{'+' if th_delta_sched >= 0 else ''}{th_delta_sched} ms under thermal stress "
            f"({bl_sched['mean']}→{th_sched['mean']} ms); "
            f"round-robin changes {'+' if th_delta_rr >= 0 else ''}{th_delta_rr} ms "
            f"({bl_rr['mean']}→{th_rr['mean']} ms)."
        )

    if all([bl_rr, st_rr, bl_sched, st_sched]):
        st_delta_rr    = round((st_rr["mean"] or 0) - (bl_rr["mean"] or 0), 1)
        st_delta_sched = round((st_sched["mean"] or 0) - (bl_sched["mean"] or 0), 1)
        lines.append(
            f"2. **CPU stress resilience**: Round-robin mean latency rises "
            f"{'+' if st_delta_rr >= 0 else ''}{st_delta_rr} ms under CPU stress; "
            f"scheduler rises {'+' if st_delta_sched >= 0 else ''}{st_delta_sched} ms."
        )

    return "\n".join(lines)


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Analyze experiment results")
    parser.add_argument("--results-dir", type=Path, required=True,
                        help="Path to results/vN/ directory")
    parser.add_argument("--compare", type=Path, default=None,
                        help="Optional second results dir to compare against")
    args = parser.parse_args()

    results_dir = args.results_dir
    if not results_dir.exists():
        print(f"Error: {results_dir} does not exist")
        raise SystemExit(1)

    report_path = results_dir / "analysis_report.md"
    sections = [
        f"# Experiment Analysis — {results_dir.name}\n",
        f"Generated: {__import__('datetime').datetime.now().isoformat(timespec='seconds')}\n",
        latency_table(results_dir),
        "",
        routing_table(results_dir),
        "",
        temp_table(results_dir),
        "",
        key_claims(results_dir),
    ]
    report = "\n".join(sections)
    print(report)
    report_path.write_text(report)
    print(f"\nReport saved → {report_path}")


if __name__ == "__main__":
    main()
