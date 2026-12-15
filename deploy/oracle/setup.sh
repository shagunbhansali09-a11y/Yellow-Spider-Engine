#!/usr/bin/env bash
# One-time setup for the daily Blinkit crawl on an Oracle Cloud Always Free VM (Ubuntu, ARM or AMD).
# Run as root:  sudo bash setup.sh        Needs /etc/blinkit-crawl.env first (see env.example).
# Undo:  systemctl disable --now blinkit-crawl.timer blinkit-crawl.service tailscaled-crawl; rm -rf /opt/blinkit-crawl /etc/systemd/system/blinkit-crawl.* /etc/systemd/system/tailscaled-crawl.service
set -euo pipefail
[ -f /etc/blinkit-crawl.env ] || { echo "Create /etc/blinkit-crawl.env first (copy env.example)"; exit 1; }
set -a; . /etc/blinkit-crawl.env; set +a
apt-get update -y && apt-get install -y python3 python3-pip python3-venv curl git
# Tailscale in userspace mode: only the crawler uses the exit node (through a local SOCKS proxy),
# so SSH to this VM keeps working. The crawler never changes the VM's own routing.
curl -fsSL https://tailscale.com/install.sh | sh
systemctl disable --now tailscaled || true
cat > /etc/systemd/system/tailscaled-crawl.service <<EOT
[Unit]
Description=Tailscale (userspace, SOCKS5 on 127.0.0.1:1055)
After=network-online.target
[Service]
ExecStart=/usr/sbin/tailscaled --tun=userspace-networking --socks5-server=127.0.0.1:1055 --state=/var/lib/tailscale/crawl.state --socket=/var/run/tailscale/crawl.sock
Restart=always
[Install]
WantedBy=multi-user.target
EOT
systemctl daemon-reload && systemctl enable --now tailscaled-crawl
sleep 5
tailscale --socket=/var/run/tailscale/crawl.sock up --authkey="$TS_AUTHKEY" --hostname=blinkit-crawler --advertise-tags=tag:ci --exit-node="$TS_EXIT_NODE" --accept-routes=false
# code
mkdir -p /opt/blinkit-crawl && cd /opt/blinkit-crawl
[ -d engine ] || git clone --depth 1 https://github.com/shagunbhansali09-a11y/Yellow-Spider-Engine engine
python3 -m venv venv && ./venv/bin/pip install -q requests "requests[socks]"
install -m 755 engine/deploy/oracle/run_daily.sh /opt/blinkit-crawl/run_daily.sh
cat > /etc/systemd/system/blinkit-crawl.service <<EOT
[Unit]
Description=Daily Blinkit crawl
After=tailscaled-crawl.service network-online.target
[Service]
Type=oneshot
EnvironmentFile=/etc/blinkit-crawl.env
ExecStart=/opt/blinkit-crawl/run_daily.sh
TimeoutStartSec=26h
EOT
cat > /etc/systemd/system/blinkit-crawl.timer <<EOT
[Unit]
Description=Start the Blinkit crawl every day at 07:00 IST (01:30 UTC)
[Timer]
OnCalendar=*-*-* 01:30:00 UTC
Persistent=true
[Install]
WantedBy=timers.target
EOT
systemctl daemon-reload && systemctl enable --now blinkit-crawl.timer
echo "Done. Test with:  sudo systemctl start blinkit-crawl.service   (LIMIT_STORES=5 in the env file for a short test)"
