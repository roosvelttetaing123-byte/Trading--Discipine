#!/usr/bin/env python3
"""
Trading Discipline desktop blocker.

* Serves the web app at http://127.0.0.1:8765
* The web app tells this script, every few seconds, whether you are allowed to
  trade right now (market session open, check-in passed, daily limits OK).
* Outside that window, this script closes your trading apps (MT4/MT5,
  TradingView, cTrader, ...) and can optionally block trading websites.

No pass, or an expired pass, means BLOCKED (fail closed).
Standard library only. Python 3.8+.
"""
import argparse
import json
import os
import platform
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE.parent / "web"
CONFIG_PATH = HERE / "config.json"
STATE_PATH = HERE / "pass.json"
HOSTS_BEGIN = "# >>> trading-discipline block >>>"
HOSTS_END = "# <<< trading-discipline block <<<"
OS = platform.system().lower()  # 'windows', 'darwin', 'linux'

DEFAULT_CONFIG = {
    "port": 8765,
    "check_every_seconds": 3,
    "apps": {
        "windows": ["terminal64.exe", "terminal.exe", "TradingView.exe", "cTrader.exe", "NinjaTrader.exe"],
        "darwin": ["MetaTrader 5", "MetaTrader 4", "TradingView", "cTrader"],
        "linux": ["terminal64.exe", "terminal.exe", "tradingview"],
    },
    "block_websites": False,
    "websites": [
        "tradingview.com", "www.tradingview.com",
        "web.metatrader.app", "trade.metatrader5.com", "trade.metatrader4.com",
    ],
    "allowed_origins": [],
    "open_dashboard_on_block": True,
}


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cfg.update(user)
    return cfg


# ---------------- pass state ----------------

class PassState:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {"allowed": False, "until": 0, "mode": "locked", "reasons": [], "updated": 0}
        if STATE_PATH.exists():
            try:
                self.data.update(json.loads(STATE_PATH.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                pass

    def set(self, body):
        clean = {
            "allowed": bool(body.get("allowed")),
            "until": int(body.get("until") or 0),
            "mode": str(body.get("mode") or "locked")[:20],
            "reasons": [str(r)[:200] for r in (body.get("reasons") or [])][:10],
            "market": [str(m)[:40] for m in (body.get("market") or [])][:5],
            "updated": int(time.time() * 1000),
        }
        with self.lock:
            self.data = clean
            try:
                STATE_PATH.write_text(json.dumps(clean), encoding="utf-8")
            except OSError:
                pass

    def allowed_now(self):
        with self.lock:
            return bool(self.data["allowed"]) and time.time() * 1000 < self.data["until"]

    def snapshot(self):
        with self.lock:
            d = dict(self.data)
        d["allowed_now"] = self.allowed_now()
        return d


# ---------------- process control ----------------

def running_processes():
    """Return a set of lower-cased process names."""
    try:
        if OS == "windows":
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            names = set()
            for line in out.splitlines():
                if line.startswith('"'):
                    names.add(line.split('","')[0].strip('"').lower())
            return names
        out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True).stdout
        names = set()
        for line in out.splitlines():
            line = line.strip()
            if line:
                names.add(os.path.basename(line).lower())
        return names
    except OSError as e:
        log(f"could not list processes: {e}")
        return set()


def kill(name, dry_run=False):
    if dry_run:
        log(f"[dry-run] would close {name}")
        return
    if OS == "windows":
        subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        subprocess.run(["pkill", "-x", name], capture_output=True)
    log(f"closed {name}")


def enforce_apps(cfg, dry_run=False):
    targets = cfg["apps"].get(OS, [])
    running = running_processes()
    killed = []
    for name in targets:
        if name.lower() in running:
            kill(name, dry_run)
            killed.append(name)
    return killed


# ---------------- website blocking (needs admin) ----------------

def hosts_path():
    if OS == "windows":
        return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "etc" / "hosts"
    return Path("/etc/hosts")


def set_sites_blocked(cfg, blocked, dry_run=False):
    path = hosts_path()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        log(f"cannot read hosts file: {e}")
        return
    # strip our previous block
    lines, skip = [], False
    for line in text.splitlines():
        if line.strip() == HOSTS_BEGIN:
            skip = True
            continue
        if line.strip() == HOSTS_END:
            skip = False
            continue
        if not skip:
            lines.append(line)
    if blocked:
        lines.append(HOSTS_BEGIN)
        for site in cfg["websites"]:
            lines.append(f"0.0.0.0 {site}")
            lines.append(f"::0 {site}")
        lines.append(HOSTS_END)
    new = "\n".join(lines) + "\n"
    if new == text:
        return
    if dry_run:
        log(f"[dry-run] would {'block' if blocked else 'unblock'} websites in {path}")
        return
    try:
        path.write_text(new, encoding="utf-8")
        log(f"websites {'BLOCKED' if blocked else 'unblocked'}")
    except PermissionError:
        log("website blocking needs admin rights (run as Administrator / with sudo), skipping")


# ---------------- HTTP server ----------------

def make_handler(state, cfg):
    allowed_origins = set(cfg.get("allowed_origins") or [])

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(WEB_DIR), **kw)

        def log_message(self, *_):
            pass  # keep the console readable

        def _cors(self):
            origin = self.headers.get("Origin")
            if origin and origin in allowed_origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Vary", "Origin")

        def _origin_ok(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True
            port = cfg["port"]
            same = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            return origin in same or origin in allowed_origins

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204 if self._origin_ok() else 403)
            self._cors()
            self.end_headers()

        def do_GET(self):
            if self.path.startswith("/api/status"):
                return self._json(200, state.snapshot())
            return super().do_GET()

        def do_POST(self):
            if not self.path.startswith("/api/pass"):
                return self._json(404, {"error": "not found"})
            if not self._origin_ok():
                return self._json(403, {"error": "origin not allowed"})
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 10000)
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, TypeError):
                return self._json(400, {"error": "bad json"})
            state.set(body)
            return self._json(200, state.snapshot())

    return Handler


# ---------------- main loop ----------------

def run(args):
    cfg = load_config()
    state = PassState()
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    server = ThreadingHTTPServer((host, cfg["port"]), make_handler(state, cfg))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{cfg['port']}/#today"
    log(f"Trading Discipline blocker running. Dashboard: {url}")
    log(f"Watching apps: {', '.join(cfg['apps'].get(OS, [])) or '(none for this OS)'}")
    if args.lan:
        log("LAN mode: phones on your Wi-Fi can open the dashboard at http://<this-computer-ip>:%d" % cfg["port"])
    if not args.no_browser:
        webbrowser.open(url)

    last_allowed = None
    last_popup = 0.0
    try:
        while True:
            allowed = state.allowed_now()
            if allowed != last_allowed:
                snap = state.snapshot()
                if allowed:
                    log(f"UNLOCKED ({snap['mode']}) until {time.strftime('%H:%M', time.localtime(snap['until'] / 1000))}")
                else:
                    log("LOCKED: " + ("; ".join(snap.get("reasons") or []) or "no valid pass from the app"))
                if cfg.get("block_websites"):
                    set_sites_blocked(cfg, not allowed, args.dry_run)
                last_allowed = allowed
            if not allowed:
                killed = enforce_apps(cfg, args.dry_run)
                if killed and cfg.get("open_dashboard_on_block") and time.time() - last_popup > 120:
                    last_popup = time.time()
                    webbrowser.open(url)
            if args.once:
                break
            time.sleep(cfg.get("check_every_seconds", 3))
    except KeyboardInterrupt:
        log("stopped")
    finally:
        server.shutdown()


def main():
    p = argparse.ArgumentParser(description="Trading Discipline desktop blocker")
    p.add_argument("--dry-run", action="store_true", help="log what would be closed, don't close anything")
    p.add_argument("--once", action="store_true", help="check once and exit (for testing)")
    p.add_argument("--no-browser", action="store_true", help="don't open the dashboard on start")
    p.add_argument("--lan", action="store_true", help="also serve the dashboard to devices on your Wi-Fi")
    p.add_argument("--unblock-sites", action="store_true", help="remove website blocks from the hosts file and exit")
    args = p.parse_args()
    if args.unblock_sites:
        set_sites_blocked(load_config(), False)
        return
    if not WEB_DIR.exists():
        sys.exit(f"web folder not found at {WEB_DIR}")
    run(args)


if __name__ == "__main__":
    main()
