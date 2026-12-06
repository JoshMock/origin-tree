---
name: origin-tree-status-link-watch
description: Report a changed Cloudflare quick-tunnel URL for the Origin Tree status page. Use when the tunnel URL may have changed and you need the new one.
---
# Origin Tree Status Link Watch

This skill detects and reports when the Cloudflare quick-tunnel URL for the status page changes.

## When to use

- After restarting the status page server
- When the tunnel appears to have dropped
- Periodic check for URL changes

## Procedure

1. Get the current tunnel URL from the cloudflared process or logs
2. Compare against the last known URL (stored in a local file or the previous run's output)
3. If changed, report the new URL

## Implementation

The scheduled job runs a script `tunnel_url_watch.sh` every 15 minutes. For manual use:

```bash
# Check cloudflared logs for the current URL
grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' /path/to/cloudflared.log | tail -1
```

## Notes

- The scheduled job uses a script that tracks the last seen URL and only reports on change.
- This skill documents the manual equivalent.
- The tunnel URL is ephemeral and changes on each cloudflared restart.