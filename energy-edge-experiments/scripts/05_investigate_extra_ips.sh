#!/usr/bin/env bash
# ============================================================
# FIX 5: Investigate extra IPs on ubnt1 (192.168.0.21) and
#         ubnt2 (10.0.0.209) — identify the interfaces and
#         determine if they should be kept, documented, or removed.
#
# Run FROM ubnt1.
# ============================================================

set -e

echo "============================================================"
echo " NETWORK INTERFACE INVESTIGATION"
echo "============================================================"

investigate_node() {
  local NODE=$1
  echo ""
  echo "====== $NODE ======"
  ssh "$NODE" bash -s <<'REMOTE'

echo "--- All network interfaces ---"
ip addr show

echo ""
echo "--- Routing table ---"
ip route show

echo ""
echo "--- Interface statistics (bytes in/out) ---"
ip -s link show | grep -A2 "^[0-9]"

echo ""
echo "--- WiFi interfaces (if any) ---"
iwconfig 2>/dev/null || echo "(iwconfig not found — likely no WiFi)"

echo ""
echo "--- Active network connections ---"
ss -tlnp | head -20

echo ""
echo "--- /etc/network/interfaces (if exists) ---"
cat /etc/network/interfaces 2>/dev/null || echo "(not found)"

echo ""
echo "--- Netplan configs ---"
ls /etc/netplan/ 2>/dev/null && cat /etc/netplan/*.yaml 2>/dev/null || echo "(no netplan config)"

echo ""
echo "--- DHCP leases (if any) ---"
cat /var/lib/dhcp/dhclient.*.leases 2>/dev/null | grep -E "(interface|fixed-address|expire)" | head -20 || echo "(no lease files)"

REMOTE
}

investigate_node "ubnt1"
investigate_node "ubnt2"

echo ""
echo "============================================================"
echo " SUMMARY — Look for:"
echo "   ubnt1: What interface holds 192.168.0.21?"
echo "          (eth1? wlan0? old lease on eth0?)"
echo "   ubnt2: What interface holds 10.0.0.209?"
echo "          (eth1? VPN? old lease?)"
echo ""
echo " To remove a stale IP from an interface (example):"
echo "   sudo ip addr del 192.168.0.21/24 dev eth0"
echo ""
echo " To make permanent, edit /etc/netplan/*.yaml and run:"
echo "   sudo netplan apply"
echo "============================================================"
