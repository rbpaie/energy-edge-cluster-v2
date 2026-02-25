#!/usr/bin/env bash
set -euo pipefail

SSH_USER="ubnt"
REPO_PATH="/home/ubnt/energy-edge/Energy-Aware-Edge-Cluster"
MODELS_DIR="/home/ubnt/energy-edge/models"

declare -A NODES=(
    [pi-1]="ubnt1"
    [pi-2]="ubnt2"
    [pi-3]="ubnt3"
    [pi-4]="ubnt4"
    [pi-5]="ubnt5"
    [pi-6]="ubnt6"
    [pi-7]="ubnt7"
)

CONTROL_NODE="pi-1"
CONTROL_HOST="${NODES[$CONTROL_NODE]}"

run_ssh() { local id="$1"; local host="$2"; shift 2; echo "  [${id}] $*"; ssh "${SSH_USER}@${host}" "$@"; }
copy_file() { local host="$1"; local src="$2"; local dst="$3"; scp -q "${src}" "${SSH_USER}@${host}:${dst}"; }

echo "======================================================"
echo " Energy-Aware Edge Cluster — Hardware Deployment"
echo " Control: ${CONTROL_NODE} (${CONTROL_HOST})"
echo "======================================================"

echo "[1/4] Syncing files to all nodes..."
for node_id in "${!NODES[@]}"; do
    host="${NODES[$node_id]}"
    run_ssh "${node_id}" "${host}" "mkdir -p ${REPO_PATH}/deploy ${REPO_PATH}/infra/prometheus ${REPO_PATH}/scheduler ${REPO_PATH}/inference"
    copy_file "${host}" "$(dirname "$0")/docker-compose.node.yml"                 "${REPO_PATH}/deploy/docker-compose.node.yml"
    copy_file "${host}" "$(dirname "$0")/../infra/prometheus/prometheus.real.yml" "${REPO_PATH}/infra/prometheus/prometheus.real.yml"
    copy_file "${host}" "$(dirname "$0")/../scheduler/config.real.yaml"           "${REPO_PATH}/scheduler/config.real.yaml"
    copy_file "${host}" "$(dirname "$0")/../inference/Dockerfile.arm64"           "${REPO_PATH}/inference/Dockerfile.arm64"
    copy_file "${host}" "$(dirname "$0")/../inference/requirements.arm64.txt"     "${REPO_PATH}/inference/requirements.arm64.txt"
    copy_file "${host}" "$(dirname "$0")/../inference/app.py"                     "${REPO_PATH}/inference/app.py"
    copy_file "${host}" "$(dirname "$0")/../inference/onnx_infer.py"              "${REPO_PATH}/inference/onnx_infer.py"
done
echo "  ✓ Sync complete."

echo "[2/4] Building ARM64 inference image on all nodes (parallel)..."
pids=()
for node_id in "${!NODES[@]}"; do
    host="${NODES[$node_id]}"
    ( run_ssh "${node_id}" "${host}" "cd ${REPO_PATH}/inference && docker build -f Dockerfile.arm64 -t energy-edge/inference:arm64 . 2>&1 | tail -3" && echo "  ✓ ${node_id} built." ) &
    pids+=($!)
done
for pid in "${pids[@]}"; do wait "${pid}"; done
echo "  ✓ All images built."

echo "[3/4] Starting inference + node_exporter on all nodes..."
for node_id in "${!NODES[@]}"; do
    host="${NODES[$node_id]}"
    run_ssh "${node_id}" "${host}" "cd ${REPO_PATH}/deploy && NODE_ID=${node_id} MODELS_DIR=${MODELS_DIR} docker compose -f docker-compose.node.yml up -d --remove-orphans"
done
echo "  ✓ Inference running on all 8 nodes."

echo "[4/4] Starting control plane on ${CONTROL_HOST}..."
run_ssh "${CONTROL_NODE}" "${CONTROL_HOST}" "cd ${REPO_PATH}/deploy && docker compose -f docker-compose.control.yml up -d --remove-orphans"
echo "  ✓ Control plane up."

echo "======================================================"
sleep 5
for node_id in "${!NODES[@]}"; do
    host="${NODES[$node_id]}"
    STATUS=$(curl -s -o /dev/null -w "%{http_code}" "http://${host}:8080/health" 2>/dev/null || echo "ERR")
    echo "  ${node_id} (${host}) → HTTP ${STATUS}"
done
echo ""
echo "  Prometheus → http://${CONTROL_HOST}:9090"
echo "  Grafana    → http://${CONTROL_HOST}:3000  (admin/admin)"
echo "  Scheduler  → http://${CONTROL_HOST}:8000"
echo "  ✅  Done."
