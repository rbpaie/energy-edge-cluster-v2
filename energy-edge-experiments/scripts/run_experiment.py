#!/usr/bin/env python3
import argparse, csv, os, random, time
from datetime import datetime
import requests

SCHEDULER_URL = "http://localhost:8000/infer"
WORKER_IPS = {
    "ubnt2": "192.168.0.112", "ubnt3": "192.168.0.113",
    "ubnt4": "192.168.0.114", "ubnt5": "192.168.0.115",
    "ubnt6": "192.168.0.116", "ubnt7": "192.168.0.117",
}
WORKER_PORT = 8080
WORKER_NODES = list(WORKER_IPS.keys())
MODEL_NAME = "mobilenet_v3"
TIMEOUT = 30
CSV_FIELDS = ["task_id","mode","model","selected_node","policy",
              "e2e_latency_ms","infer_latency_ms","score",
              "temperature_c","cpu_util","power_w","e_hat","l_hat","error"]

def make_payload():
    return {"text": "sample input text for inference"}

def run_scheduler(task_id, payload):
    body = {"task_id": task_id, "model": MODEL_NAME, "payload": payload}
    t0 = time.time()
    try:
        resp = requests.post(SCHEDULER_URL, json=body, timeout=TIMEOUT)
        e2e_ms = (time.time() - t0) * 1000
        resp.raise_for_status()
        d = resp.json()
        m = d.get("metrics", {})
        r = d.get("result", {})
        return {
            "selected_node":    d.get("node", d.get("selected_node", "")),
            "policy":           d.get("policy", "energy"),
            "e2e_latency_ms":   round(e2e_ms, 3),
            "infer_latency_ms": round(r.get("latency_ms", d.get("latency_ms", 0)), 3),
            "score":            m.get("score", ""),
            "temperature_c":    m.get("T", m.get("temperature_c", "")),
            "cpu_util":         m.get("u", m.get("cpu_util", "")),
            "power_w":          m.get("P", m.get("power_w", "")),
            "e_hat":            m.get("E_hat", d.get("e_hat", "")),
            "l_hat":            m.get("L_hat", d.get("l_hat", "")),
            "error":            "",
        }
    except Exception as exc:
        e2e_ms = (time.time() - t0) * 1000
        return {"selected_node":"","policy":"energy","e2e_latency_ms":round(e2e_ms,3),
                "infer_latency_ms":"","score":"","temperature_c":"","cpu_util":"",
                "power_w":"","e_hat":"","l_hat":"","error":str(exc)}

def run_direct(node_name, payload):
    ip = WORKER_IPS[node_name]
    url = f"http://{ip}:{WORKER_PORT}/infer"
    body = {"task_id": "direct", "model": MODEL_NAME, "payload": payload}
    t0 = time.time()
    try:
        resp = requests.post(url, json=body, timeout=TIMEOUT)
        e2e_ms = (time.time() - t0) * 1000
        resp.raise_for_status()
        d = resp.json()
        return {
            "selected_node":    node_name,
            "policy":           "direct",
            "e2e_latency_ms":   round(e2e_ms, 3),
            "infer_latency_ms": round(d.get("latency_ms", e2e_ms), 3),
            "score":            "", "temperature_c": "", "cpu_util": "",
            "power_w":          "", "e_hat":         "", "l_hat":    "",
            "error":            "",
        }
    except Exception as exc:
        e2e_ms = (time.time() - t0) * 1000
        return {"selected_node":node_name,"policy":"direct","e2e_latency_ms":round(e2e_ms,3),
                "infer_latency_ms":"","score":"","temperature_c":"","cpu_util":"",
                "power_w":"","e_hat":"","l_hat":"","error":str(exc)}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode",      required=True, choices=["scheduler","roundrobin","random"])
    parser.add_argument("--condition", required=True, choices=["baseline","stressed","thermal"])
    parser.add_argument("--n",         type=int, default=500)
    args = parser.parse_args()

    out_dir = os.path.join("results", "v3", args.condition)
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(out_dir, f"{args.mode}_{ts}.csv")
    payload = make_payload()
    errors = 0

    print(f"\n{'='*60}")
    print(f"  v3  mode={args.mode}  condition={args.condition}  n={args.n}")
    print(f"  Output: {out_path}")
    print(f"{'='*60}\n")

    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for i in range(args.n):
            task_id = f"{args.mode}_{args.condition}_{i:04d}"
            if args.mode == "scheduler":
                result = run_scheduler(task_id, payload)
            elif args.mode == "roundrobin":
                node = WORKER_NODES[i % len(WORKER_NODES)]
                result = run_direct(node, payload)
            else:
                node = random.choice(WORKER_NODES)
                result = run_direct(node, payload)
            row = {"task_id": task_id, "mode": args.mode, "model": MODEL_NAME}
            row.update(result)
            writer.writerow(row)
            if result["error"]:
                errors += 1
            if (i + 1) % 50 == 0 or i == 0:
                print(f"  [{i+1:4d}/{args.n}]  node={str(row['selected_node']):<8}  "
                      f"e2e={str(row['e2e_latency_ms']):>8}ms  errors={errors}")

    print(f"\nDone. {args.n} requests, {errors} errors.")
    print(f"Results: {out_path}\n")

if __name__ == "__main__":
    main()
