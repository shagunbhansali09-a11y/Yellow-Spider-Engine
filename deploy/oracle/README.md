# Daily crawl on an Oracle Cloud Always Free VM

Free-only plan: the daily pass runs here (about 21 h, about 2.5 requests/s, about 10 GB/day). Traffic leaves
through the home PC (Tailscale exit node), so Blinkit sees an Indian home connection. GitHub holds only code
and data (private repo releases). GitHub Actions is for short manual tests.

Setup: see the steps given in the project thread, then `sudo bash setup.sh`. Files:
- `env.example` - the settings and secrets to put in `/etc/blinkit-crawl.env` (never commit it)
- `setup.sh` - installs Tailscale (userspace mode, SOCKS5 on 127.0.0.1:1055), the code, a systemd timer (07:00 IST)
- `run_daily.sh` - pulls inputs, starts WORKERS slices, uploads CSVs, exits 3 if Blinkit blocked a slice

Block handling: each worker slows itself down after 403/429 and a slice stops after 3 blocked stores in a row.
Check `journalctl -u blinkit-crawl` for "ALERT".
Note: Oracle may reclaim an Always Free VM that stays idle for 7 days; this VM is busy daily.
