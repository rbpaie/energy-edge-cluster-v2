#!/bin/bash
# Find and patch the temperature metric in the scheduler for RPi4.
# Run on ubnt1:  bash scripts/fix_temp_metric.sh [scheduler-dir]
SCHED="${1:-$HOME/energy-edge}"
echo "=== Searching for temperature metric ==="
grep -rn "thermal_zone\|node_temp\|temperature\|hwmon" "$SCHED" \
  --include="*.py" --include="*.js" --include="*.ts" 2>/dev/null | grep -v ".git"
echo ""
echo "RPi4 correct metric: node_hwmon_temp_celsius"
echo "Patch: sed -i 's/node_thermal_zone_temp/node_hwmon_temp_celsius/g' <file>"
