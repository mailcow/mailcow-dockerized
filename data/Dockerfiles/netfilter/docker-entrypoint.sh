#!/bin/sh

backend=nftables

# The filter table may live in the ip, ip6 or inet family: Docker's
# nftables firewall backend and IPv6-only setups have no "ip filter"
# table, so probe all three families before deciding nftables is absent.
nftables_found=1
for family in ip ip6 inet; do
  if nft list table "$family" filter >/dev/null 2>&1; then
    nftables_found=0
    break
  fi
done

iptables -L -n &>/dev/null
iptables_found=$?

if [ $nftables_found -lt $iptables_found ]; then
  backend=nftables
fi

if [ $nftables_found -gt $iptables_found ]; then
  backend=iptables
fi

if [ $nftables_found -eq 0 ] && [ $nftables_found -eq $iptables_found ]; then
  nftables_lines=$(nft list ruleset 2>/dev/null | wc -l)
  iptables_lines=$(iptables-save 2>/dev/null | wc -l)
  if [ $nftables_lines -gt $iptables_lines ]; then
    backend=nftables
  else
    backend=iptables
  fi
fi

exec python -u /app/main.py $backend
