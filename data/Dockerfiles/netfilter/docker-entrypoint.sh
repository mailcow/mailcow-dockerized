#!/bin/sh

backend=nftables

# nftables may keep its filter table in the ip, ip6 or inet family (e.g. an
# inet table covers both IPv4 and IPv6). Any of them means nftables is in use.
nft list table ip filter &>/dev/null || nft list table ip6 filter &>/dev/null || nft list table inet filter &>/dev/null
nftables_found=$?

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
