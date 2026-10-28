#!/usr/bin/env python3
"""Serve the status page over HTTP, regenerating it when the cache goes stale.

``scripts/status.py`` writes a static page. This keeps it current: on every request it
checks the file's age and re-runs the generator when it is older than ``--ttl`` seconds.
One HTML file, no assets, no JavaScript.

Usage::

    python3 scripts/serve_status.py                    # port 8765, ttl 120s
    python3 scripts/serve_status.py --port 9000 --ttl 30

Prints every reachable URL on startup so a phone on the same network can open one.
"""

from __future__ import annotations

import argparse
import contextlib
import socket
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GENERATOR = ROOT / "scripts" / "status.py"
PAGE = ROOT / "site" / "status.html"


def reachable_addresses() -> list[str]:
    """Best-effort list of addresses this host answers on."""
    addresses: list[str] = []
    with contextlib.suppress(OSError):
        addresses.extend(
            {
                str(info[4][0])
                for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
            }
        )
    # A UDP connect sends no packets; it only asks the kernel which source address it
    # would use, which is the one a phone on the same network can reach.
    for probe in ("8.8.8.8", "1.1.1.1"):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect((probe, 80))
            addresses.append(sock.getsockname()[0])
        except OSError:
            continue
        finally:
            sock.close()
    seen: list[str] = []
    for address in addresses:
        if address not in seen and not address.startswith("127."):
            seen.append(address)
    return seen or ["127.0.0.1"]


def regenerate() -> tuple[bool, str]:
    """Run the generator. Returns (ok, message)."""
    try:
        done = subprocess.run(
            [sys.executable, str(GENERATOR)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "generator timed out after 300s"
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or "").strip().splitlines()[-3:]
        return False, " | ".join(detail) or f"exit {done.returncode}"
    return True, ""


class Handler(BaseHTTPRequestHandler):
    """Serves the page, regenerating first if the file is stale."""

    ttl: int = 120
    server_version = "status/1.0"

    def do_GET(self) -> None:
        if self.path not in {"/", "/index.html", "/status.html"}:
            self.send_error(404, "not found")
            return

        stale = not PAGE.exists() or (time.time() - PAGE.stat().st_mtime) > self.ttl
        ok, message = (True, "")
        if stale:
            ok, message = regenerate()

        if not PAGE.exists():
            body = f"status page unavailable: {message}".encode()
            self.send_response(503)
        else:
            body = PAGE.read_bytes()
            self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if not ok:
            self.send_header("X-Generator-Error", message[:200].replace("\n", " "))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        """Log one line per request, with the time, to stdout."""
        sys.stdout.write(f"{self.log_date_time_string()} {format % args}\n")
        sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve the status page.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--ttl", type=int, default=120, help="seconds before regenerating")
    args = parser.parse_args(argv)

    Handler.ttl = args.ttl
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"serving {PAGE} on {args.bind}:{args.port} (ttl {args.ttl}s)", flush=True)
    for address in reachable_addresses():
        print(f"  http://{address}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
