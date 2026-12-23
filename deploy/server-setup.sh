#!/usr/bin/env bash
# One-time (idempotent) server preparation for Ubuntu on Oracle Cloud. Run with sudo.
set -euo pipefail

if ! command -v docker >/dev/null 2>&1; then
  echo ">> installing Docker"
  curl -fsSL https://get.docker.com | sh
fi
usermod -aG docker "${SUDO_USER:-ubuntu}" 2>/dev/null || true
systemctl enable --now docker

echo ">> opening ports 80/443 in the VM firewall"
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp; ufw allow 443/tcp; ufw allow 443/udp
fi
if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-service=http --add-service=https && firewall-cmd --reload
fi
# Oracle's Ubuntu images ship iptables rules that reject everything except SSH.
if command -v iptables >/dev/null 2>&1; then
  for rule in "-p tcp --dport 80" "-p tcp --dport 443" "-p udp --dport 443"; do
    # shellcheck disable=SC2086
    iptables -C INPUT $rule -j ACCEPT 2>/dev/null || iptables -I INPUT 1 $rule -j ACCEPT
  done
  if command -v netfilter-persistent >/dev/null 2>&1; then
    netfilter-persistent save
  fi
fi

# A little swap helps FFmpeg on small machines (harmless on the 24 GB ARM VM).
if ! swapon --show | grep -q .; then
  echo ">> adding 2 GB swap"
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
echo ">> server ready"
