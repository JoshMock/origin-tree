---
name: origin-tree-status-page-keeper
description: Keep the Origin Tree status page server alive on port 8765. Restarts the server if it's down. Use when the status page needs to be running.
---
# Origin Tree Status Page Keeper

This skill ensures the status page server stays running on port 8765.

## When to use

- Manual health check / restart of the status page
- After a reboot or when the tunnel drops

## Procedure

1. Check if the server is responding on port 8765:
   ```bash
   curl -sf http://localhost:8765/health >/dev/null 2>&1 && echo "up" || echo "down"
   ```
2. If down, restart it:
   ```bash
   cd /opt/data/home/Code/origin-tree
   # The server script is at scripts/status_server.py or similar
   # Check what's in the repo first
   python3 scripts/status_server.py &
   ```
3. Verify it's up

## Notes

- The scheduled job runs every 10 minutes via cron and only prints when it restarts the server; silence means it was already up.
- This skill is a manual equivalent — run it when you need to ensure the page is up.
- The Cloudflare quick-tunnel URL changes on restart; see `origin-tree-status-link-watch` for reporting URL changes.