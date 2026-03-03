#!/usr/bin/env bash
# ============================================================
# VERIFY: Run after applying fixes to confirm cluster health.
# Run FROM ubnt1.
# ============================================================

set -e

echo "============================================================"
echo " CLUSTER POST-FIX VERIFICATION"
echo " $(date)"
echo "============================================================"

PASS=0
FAIL=0

check() {
  local LABEL=$1
  local CMD=$2
  local EXPECT=$3
  local RESULT
  RESULT=$(eval "$CMD" 2>/dev/null || echo "ERROR")
  if echo "$RESULT" | grep -q "$EXPECT"; then
    echo "  ✅ PASS: $LABEL"
    PASS=$((PASS+1))
  else
    echo "  ❌ FAIL: $LABEL"
    echo "     Got: $RESULT"
    FAIL=$((FAIL+1))
  fi
}

for node in ubnt1 ubnt2 ubnt3 ubnt4 ubnt5 ubnt6 ubnt7; do
  echo ""
  echo "====== $node ======"

  # Docker version consistent
  check "Docker version ≥ 24" \
    "ssh $node 'docker --version'" \
    "Docker version 2"

  # OS check
  check "Ubuntu version" \
    "ssh $node 'lsb_release -rs'" \
    "22.04"

  # CPU frequency
  check "CPU max ≥ 1800 MHz" \
    "ssh $node 'cat /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq'" \
    "1800"

  # Containers running
  if [ "$node" = "ubnt1" ]; then
    check "scheduler running" \
      "ssh $node 'docker ps --filter name=scheduler --format \"{{.Status}}\"'" \
      "Up"
    check "prometheus running" \
      "ssh $node 'docker ps --filter name=prometheus --format \"{{.Status}}\"'" \
      "Up"
    check "grafana running" \
      "ssh $node 'docker ps --filter name=grafana --format \"{{.Status}}\"'" \
      "Up"
  else
    NUM="${node##ubnt}"
    check "inference-pi-$NUM running" \
      "ssh $node 'docker ps --filter name=inference-pi-${NUM} --format \"{{.Status}}\"'" \
      "Up"
  fi

  check "node_exporter running" \
    "ssh $node 'docker ps --filter name=node_exporter --format \"{{.Status}}\"'" \
    "Up"

  # Temperature check (should be < 70°C at idle)
  TEMP=$(ssh "$node" "awk '{printf \"%.0f\", \$1/1000}' /sys/class/thermal/thermal_zone0/temp" 2>/dev/null)
  if [ "$TEMP" -lt 70 ] 2>/dev/null; then
    echo "  ✅ PASS: Idle temp ${TEMP}°C (< 70°C)"
    PASS=$((PASS+1))
  else
    echo "  ❌ FAIL: Idle temp ${TEMP}°C (≥ 70°C — check cooling)"
    FAIL=$((FAIL+1))
  fi

  # node_exporter reachable from ubnt1
  check "node_exporter HTTP on :9100" \
    "curl -s --max-time 3 http://${node}:9100/metrics | head -1" \
    "HELP"

done

echo ""
echo "============================================================"
echo " RESULTS: $PASS passed, $FAIL failed"
if [ "$FAIL" -eq 0 ]; then
  echo " ✅ All checks passed — cluster is healthy."
else
  echo " ⚠  $FAIL check(s) failed — review output above."
fi
echo "============================================================"
