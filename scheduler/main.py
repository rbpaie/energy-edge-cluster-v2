from fastapi import FastAPI, HTTPException
import requests, yaml, time, math, os
from pydantic import BaseModel
import numpy as np
from adaptive_policy import AdaptivePolicy
from energy_model import EnergyModel

app = FastAPI()
CONFIG = yaml.safe_load(open("config.yaml"))
PROM_URL = CONFIG["prometheus"]["url"]

policy_engine = AdaptivePolicy()
energy_model = EnergyModel()
energy_model.load()

class Task(BaseModel):
    task_id: str
    model: str
    payload: dict

def query_prometheus(query: str):
    res = requests.get(f"{PROM_URL}/api/v1/query", params={"query": query})
    data = res.json()
    if data["status"] != "success":
        raise HTTPException(status_code=500, detail="Prometheus query failed")
    return data["data"]["result"]

def get_latest_value(metric: str, node: str):
    q = f'{metric}{{instance="{node}"}}'
    r = query_prometheus(q)
    if len(r) == 0:
        return None
    return float(r[0]["value"][1])

def get_node_type(node_name):
    for n in CONFIG["nodes"]:
        if n["name"] == node_name:
            return n["type"]
    return "pi"

DEVICE_PRIORITIES = {"pi": 1.0, "jetson": 0.8, "nuc": 0.6}

def get_global_metrics():
    try:
        avg_temp = float(query_prometheus('avg(node_hwmon_temp_celsius)')[0]["value"][1])
    except Exception:
        avg_temp = 50.0
    try:
        p95_latency = float(query_prometheus('histogram_quantile(0.95, sum(rate(ai_task_latency_ms_bucket[5m])) by (le))')[0]["value"][1])
    except Exception:
        p95_latency = 100.0
    return avg_temp, p95_latency

def score_node(node_name: str, task: Task, policy: str):
    u = get_latest_value("node_cpu_utilization", node_name) or 0.3
    T = get_latest_value("node_hwmon_temp_celsius", node_name) or 50.0
    f = get_latest_value("node_cpu_scaling_frequency_hertz", node_name) or 1500000000.0
    f = f / 1e6  # convert Hz to MHz
    q = get_latest_value("node_queue_length", node_name) or 0.0
    n = get_latest_value("node_network_rtt_ms", node_name) or 1.0
    P = get_latest_value("node_power_watts", node_name) or 3.4

    r_t = 80.0 if task.model == "mobilenet_v3" else 120.0

    if policy == "latency":
        wE, wL, wT = 0.2, 0.7, 0.1
    elif policy == "temp_aware":
        wE, wL, wT = 0.3, 0.3, 0.4
    else:
        wE, wL, wT = 0.6, 0.3, 0.1

    X = np.array([[u, T, q, f, P]])
    E_hat = energy_model.predict(X)[0]
    L_hat = n + (r_t / max(f, 1.0)) * (1 + q)

    Tmax = CONFIG["scheduler"]["Tmax_c"]
    device_bias = DEVICE_PRIORITIES.get(get_node_type(node_name), 1.0)

    score = (wE*E_hat + wL*L_hat + wT*(T/Tmax)) * device_bias

    return {
        "score": score,
        "E_hat": E_hat,
        "L_hat": L_hat,
        "T": T,
        "u": u,
        "q": q,
        "n": n,
        "P": P,
        "Lmax": CONFIG["scheduler"]["Lmax_ms"]
    }

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.post("/infer")
async def infer(task: Task):
    avg_temp, p95_latency = get_global_metrics()
    policy = policy_engine.decide(avg_temp, p95_latency)

    candidates = []
    for n in CONFIG["nodes"]:
        try:
            sc = score_node(n["name"], task, policy)
            candidates.append((n["name"], sc, n["url"]))
        except Exception as e:
            pass  # skip nodes that fail scoring

    if not candidates:
        raise HTTPException(status_code=503, detail="No available nodes")

    selected = min(candidates, key=lambda x: x[1]["score"])

    try:
        res = requests.post(selected[2], json=task.dict(), timeout=10)
        if res.status_code != 200:
            raise HTTPException(status_code=502, detail=f"Inference node {selected[0]} returned {res.status_code}")
        return {"node": selected[0], "policy": policy, "metrics": selected[1], "result": res.json()}
    except requests.exceptions.RequestException as e:
        raise HTTPException(status_code=502, detail=f"Inference node {selected[0]} unreachable: {str(e)}")
