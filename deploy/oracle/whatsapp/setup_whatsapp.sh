#!/usr/bin/env bash
# Run as root after setup.sh and after adding the WA_* values to /etc/blinkit-crawl.env.
# Undo: systemctl disable --now blinkit-whatsapp; rm /etc/systemd/system/blinkit-whatsapp.service; tailscale --socket=/var/run/tailscale/crawl.sock funnel reset
set -euo pipefail
cd /opt/blinkit-crawl
git -C engine pull -q --ff-only || true
install -m 755 engine/deploy/oracle/run_adhoc.sh run_adhoc.sh
mkdir -p whatsapp && cp engine/deploy/oracle/whatsapp/*.py whatsapp/
apt-get install -y python3-openpyxl >/dev/null 2>&1 || true   # only needed for the xlsx option
cat > /etc/systemd/system/blinkit-whatsapp.service <<EOT
[Unit]
Description=WhatsApp trigger for ad-hoc Blinkit crawls
After=tailscaled-crawl.service network-online.target
[Service]
EnvironmentFile=/etc/blinkit-crawl.env
ExecStart=/usr/bin/python3 /opt/blinkit-crawl/whatsapp/bot.py
Restart=always
[Install]
WantedBy=multi-user.target
EOT
systemctl daemon-reload && systemctl enable --now blinkit-whatsapp
tailscale --socket=/var/run/tailscale/crawl.sock funnel --bg 8787
tailscale --socket=/var/run/tailscale/crawl.sock funnel status
echo "Callback URL = the https://....ts.net URL above + /   (Meta webhook settings)"
