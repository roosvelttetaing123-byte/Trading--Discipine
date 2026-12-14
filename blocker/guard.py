#!/usr/bin/env python3
"""
Trading Discipline desktop guard.

* Serves the dashboard at http://127.0.0.1:8765
* Reads your real balance, equity and trades from MT5 through the
  TradingDiscipline helper (mt5/TradingDiscipline.mq5).
* Owns the daily locks: profit target, give-back, max daily loss, max trades.
  Once the day is locked it stays locked until the next day starts
  (05:00 by default). There is no unlock button and no same-day override.
* When locked: tells the helper to close every position, then closes MT5 and
  your other trading apps, and keeps closing them if you reopen them.
* Also closes MT5 if the helper isn't running (it can't see your trades), and
  trading apps when the dashboard check-in isn't valid.

Rules live in blocker/rules.json. Edits take effect at the next day start.
Standard library only. Python 3.8+.
"""
import argparse
import json
import os
import platform
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import daylock  # noqa: E402
import journal  # noqa: E402

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE.parent / "web"
CONFIG_PATH = HERE / "config.json"
RULES_PATH = HERE / "rules.json"
DATA_DIR = HERE / "data"
PASS_PATH = DATA_DIR / "pass.json"
DAY_PATH = DATA_DIR / "day.json"
JOURNAL_PATH = DATA_DIR / "journal.json"
SHOTS_DIR = DATA_DIR / "shots"
SHOT_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
MAX_SHOT_BYTES = 6 * 1024 * 1024
HOSTS_BEGIN = "# >>> trading-discipline block >>>"
HOSTS_END = "# <<< trading-discipline block <<<"
OS = platform.system().lower()  # 'windows', 'darwin', 'linux'

DEFAULT_CONFIG = {
    "port": 8765,
    "check_every_seconds": 2,
    "apps": {
        "windows": ["terminal64.exe", "terminal.exe", "TradingView.exe", "cTrader.exe", "NinjaTrader.exe"],
        "darwin": ["MetaTrader 5", "MetaTrader 4", "TradingView", "cTrader"],
        "linux": ["terminal64.exe", "terminal.exe", "tradingview"],
    },
    # MT5 process names. MT5 is only allowed to run while the helper reports.
    "mt5_apps": {
        "windows": ["terminal64.exe"],
        "darwin": ["MetaTrader 5"],
        "linux": ["terminal64.exe"],
    },
    # Where MT5 keeps "Common\\Files". Empty = the standard Windows location.
    "mt5_common_files": "",
    "helper_grace_seconds": 90,   # MT5 may run this long without the helper reporting
    "flatten_grace_seconds": 30,  # after a lock, time for the helper to close positions
    "require_checkin": True,      # trading apps need a valid check-in from the dashboard
    "require_tagging": True,      # tag your last closed trade before the next one
    "require_weekly_review": True,  # review last week before trading on Monday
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


def load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    """Atomic write. Returns False if the file is busy (retried next tick)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg.update(load_json(CONFIG_PATH, {}) or {})
    return cfg


def mt5_dir(cfg):
    if cfg.get("mt5_common_files"):
        base = Path(os.path.expandvars(os.path.expanduser(cfg["mt5_common_files"])))
    else:
        base = Path(os.environ.get("APPDATA", str(Path.home()))) / "MetaQuotes" / "Terminal" / "Common" / "Files"
    return base / "TradingDiscipline"


# ---------------- state ----------------

class Guard:
    """Day state (owned here, not in the browser) plus the check-in pass."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.day = load_json(DAY_PATH)
        self.pass_ = load_json(PASS_PATH, {}) or {}
        self.feed_at = 0.0          # when we last got a fresh helper report
        self.page_seen_at = 0.0     # when an open dashboard tab last talked to us
        self.open_positions = 0
        self.keep = []
        self.close = []
        self.journal = journal.fix_store(load_json(JOURNAL_PATH))
        if not JOURNAL_PATH.exists():
            write_json(JOURNAL_PATH, self.journal)
        self.roll()

    # --- day ---
    def roll(self, now=None):
        now = now or time.time()
        with self.lock:
            self.day, rolled = daylock.roll(self.day, load_json(RULES_PATH, {}), datetime.fromtimestamp(now), now)
            if rolled:
                write_json(DAY_PATH, self.day)
                log(f"new trading day {self.day['day']}: target +{self.day['rules']['daily_target_pct']:g}%, "
                    f"max loss -{self.day['rules']['max_daily_loss_pct']:g}%, "
                    f"max {self.day['rules']['max_trades_per_day']} trades")

    def apply_feed(self, feed, now):
        with self.lock:
            was = self.day["locked"]
            out = daylock.evaluate(self.day, feed, now)
            self.keep = out["keep"]
            self.close = out["close"]
            if out["close"]:
                log(f"closing (stop loss / risk rule): {', '.join(out['close'])}")
            self.open_positions = len(feed.get("positions") or [])
            self.feed_at = now
            write_json(DAY_PATH, self.day)
            seen = len(self.journal["risk_seen"])
            journal.note_open_risk(self.journal, str(feed.get("login") or "?"), feed.get("pos_info"))
            if len(self.journal["risk_seen"]) != seen:
                write_json(JOURNAL_PATH, self.journal)
            if self.day["locked"] and not was:
                log(f"DAY LOCKED: {daylock.HEADLINE[self.day['lock_kind']]} {self.day['lock_reason']}")

    # --- journal ---
    def apply_history(self, history):
        with self.lock:
            added = journal.merge(self.journal, history)
            write_json(JOURNAL_PATH, self.journal)
        if added:
            log(f"journal: {added} closed trade(s) logged")

    def journal_public(self):
        with self.lock:
            out = journal.public(self.journal)
            out["review"] = journal.review_status(self.journal, self.day["day"], self.day["rules"]["day_starts_at"])
        return out

    def journal_tag(self, body):
        with self.lock:
            v = journal.tag(self.journal, body)
            write_json(JOURNAL_PATH, self.journal)
        return v

    def journal_review(self, body):
        with self.lock:
            r = journal.save_review(self.journal, self.day["day"], body, self.day["rules"]["day_starts_at"])
            write_json(JOURNAL_PATH, self.journal)
        return r

    def journal_setups(self, body):
        with self.lock:
            for k in ("setups", "mistakes"):
                if isinstance(body.get(k), list):
                    clean = []
                    for x in body[k]:
                        x = str(x).strip()[:60]
                        if x and x not in clean:
                            clean.append(x)
                    self.journal[k] = clean[:40]
            write_json(JOURNAL_PATH, self.journal)

    def save_shot(self, trade_id, ctype, data):
        ext = SHOT_TYPES.get(ctype)
        if not ext:
            raise ValueError("Screenshots must be PNG, JPG or WebP.")
        with self.lock:
            t = self.journal["trades"].get(trade_id)
            if t is None:
                raise KeyError(trade_id)
            name = "".join(c if c.isalnum() else "_" for c in trade_id) + ext
            SHOTS_DIR.mkdir(parents=True, exist_ok=True)
            for old in SHOTS_DIR.glob(name.rsplit(".", 1)[0] + ".*"):
                old.unlink()
            (SHOTS_DIR / name).write_bytes(data)
            t["shot"] = name
            write_json(JOURNAL_PATH, self.journal)

    def helper_command(self):
        with self.lock:
            d = self.day
            return {
                "locked": d["locked"],
                "max_reached": len(d["trades"]) >= d["rules"]["max_trades_per_day"],
                "keep": self.keep,
                "close": self.close,
                "reason": daylock.HEADLINE.get(d["lock_kind"], ""),
                "day_start": int(d["day_start"]),
                "written": int(time.time()),
            }

    # --- check-in pass from the dashboard ---
    def set_pass(self, body):
        clean = {
            "allowed": bool(body.get("allowed")),
            "until": int(body.get("until") or 0),
            "reasons": [str(r)[:200] for r in (body.get("reasons") or [])][:10],
            "updated": int(time.time() * 1000),
        }
        with self.lock:
            self.pass_ = clean
            write_json(PASS_PATH, clean)

    def checkin_ok(self):
        if not self.cfg.get("require_checkin", True):
            return True
        with self.lock:
            return bool(self.pass_.get("allowed")) and time.time() * 1000 < self.pass_.get("until", 0)

    def snapshot(self):
        with self.lock:
            out = daylock.public(self.day, load_json(RULES_PATH, {}))
            out["helper_connected"] = time.time() - self.feed_at < 15
            out["open_positions"] = self.open_positions
            out["pass_reasons"] = self.pass_.get("reasons", [])
            out["untagged"] = journal.untagged(self.journal) if self.cfg.get("require_tagging", True) else 0
            out["review_due"] = (journal.review_due(self.journal, self.day["day"], self.day["rules"]["day_starts_at"])
                                 if self.cfg.get("require_weekly_review", True) else None)
            out["focus"] = journal.current_focus(self.journal, self.day["day"])
        out["checkin_ok"] = self.checkin_ok()
        out["allowed_now"] = (not out["locked"] and out["checkin_ok"]
                              and not out["untagged"] and not out["review_due"])
        return out


def save_rules(body):
    """Dashboard rule edits. Written to rules.json; used from the next day."""
    current = load_json(RULES_PATH, {}) or {}
    current.update({k: v for k, v in (body or {}).items() if k in daylock.DEFAULT_RULES})
    rules = daylock.clean_rules(current)
    write_json(RULES_PATH, rules)
    return rules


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
        return {os.path.basename(line.strip()).lower() for line in out.splitlines() if line.strip()}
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


def close_apps(names, running, dry_run=False):
    killed = []
    for name in names:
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

class Server(ThreadingHTTPServer):
    """Only one guard may own the port. On Windows, SO_REUSEADDR (Python's
    default for HTTPServer) lets a second guard bind the same port, so two
    guards ran side by side and each opened its own browser tabs."""
    allow_reuse_address = OS != "windows"

    def server_bind(self):
        if OS == "windows" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_handler(guard, cfg):
    allowed_origins = set(cfg.get("allowed_origins") or [])

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(WEB_DIR), **kw)

        def log_message(self, *_):
            pass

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
            return origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"} or origin in allowed_origins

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
                guard.page_seen_at = time.time()  # a dashboard tab is open
                return self._json(200, guard.snapshot())
            if self.path.startswith("/api/journal/shot/"):
                return self._shot(self.path.rsplit("/", 1)[1].split("?")[0])
            if self.path.startswith("/api/journal"):
                return self._json(200, guard.journal_public())
            return super().do_GET()

        def _shot(self, name):
            path = SHOTS_DIR / name
            ctype = {v: k for k, v in SHOT_TYPES.items()}.get(path.suffix)
            if not ctype or "/" in name or "\\" in name or name.startswith(".") or not path.is_file():
                return self._json(404, {"error": "not found"})
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if not self._origin_ok():
                return self._json(403, {"error": "origin not allowed"})
            if self.path.startswith("/api/journal/shot"):
                from urllib.parse import parse_qs, urlparse
                tid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_SHOT_BYTES:
                    return self._json(413, {"error": "Screenshot too big (max 6 MB)."})
                try:
                    guard.save_shot(tid, (self.headers.get("Content-Type") or "").split(";")[0].strip(), self.rfile.read(n))
                except KeyError:
                    return self._json(404, {"error": "trade not found"})
                except ValueError as e:
                    return self._json(400, {"error": str(e)})
                return self._json(200, guard.journal_public())
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 20000)
                body = json.loads(self.rfile.read(n) or b"{}")
            except (ValueError, TypeError):
                return self._json(400, {"error": "bad json"})
            if not isinstance(body, dict):
                return self._json(400, {"error": "bad json"})
            if self.path.startswith("/api/pass"):
                guard.page_seen_at = time.time()  # an open dashboard tab sends this every 10 s
                guard.set_pass(body)
                return self._json(200, guard.snapshot())
            if self.path.startswith("/api/rules"):
                save_rules(body)
                return self._json(200, guard.snapshot())
            try:
                if self.path.startswith("/api/journal/tag"):
                    if guard.journal_tag(body) is None:
                        return self._json(404, {"error": "trade not found"})
                    return self._json(200, guard.journal_public())
                if self.path.startswith("/api/journal/review"):
                    guard.journal_review(body)
                    return self._json(200, guard.journal_public())
                if self.path.startswith("/api/journal/lists"):
                    guard.journal_setups(body)
                    return self._json(200, guard.journal_public())
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            # Deliberately no endpoint that unlocks the day.
            return self._json(404, {"error": "not found"})

    return Handler


# ---------------- main loop ----------------

class Enforcer:
    """One pass of the loop: read MT5, decide, close what must be closed."""

    def __init__(self, guard, cfg, dry_run=False):
        self.guard, self.cfg, self.dry_run = guard, cfg, dry_run
        self.dir = mt5_dir(cfg)
        self.mt5_seen_since = None
        self.last_feed_mtime = 0.0
        self.last_history_mtime = 0.0
        self.last_popup = 0.0
        self.last_state = None
        self.open_dashboard_with_mt5 = False

    def open_dashboard(self, now):
        """Open at most one dashboard tab: skip it if a tab is already open
        (it checks in every 10 s; hidden tabs can slow to once a minute) or if
        we opened one in the last 2 min."""
        if now - self.guard.page_seen_at < 90 or now - self.last_popup < 120:
            return False
        self.last_popup = now
        webbrowser.open(f"http://127.0.0.1:{self.cfg['port']}/#today")
        return True

    def read_feed(self, now):
        path = self.dir / "feed.json"
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return
        if mtime == self.last_feed_mtime or now - mtime > 15:
            return
        feed = load_json(path)
        if not isinstance(feed, dict) or "balance" not in feed or "equity" not in feed:
            return  # half-written, try again next tick
        self.last_feed_mtime = mtime
        try:
            self.guard.apply_feed(feed, now)
        except (TypeError, ValueError, KeyError) as e:
            log(f"bad report from MT5 helper: {e}")

    def read_history(self):
        path = self.dir / "history.json"
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return
        if mtime == self.last_history_mtime:
            return
        history = load_json(path)
        if not isinstance(history, dict) or not isinstance(history.get("deals"), list):
            return  # half-written, try again next tick
        self.last_history_mtime = mtime
        try:
            self.guard.apply_history(history)
        except (TypeError, ValueError, KeyError, AttributeError) as e:
            log(f"bad trade history from MT5 helper: {e}")

    def tick(self, now=None):
        now = now or time.time()
        g, cfg = self.guard, self.cfg
        g.roll(now)
        self.read_feed(now)
        self.read_history()
        write_json(self.dir / "command.json", g.helper_command())

        running = running_processes()
        mt5 = [n for n in cfg["mt5_apps"].get(OS, []) if n.lower() in running]
        others = [n for n in cfg["apps"].get(OS, []) if n not in cfg["mt5_apps"].get(OS, [])]
        if mt5 and self.mt5_seen_since is None:
            self.mt5_seen_since = now
            if self.open_dashboard_with_mt5:  # "starts with MT5" in background mode
                self.open_dashboard(now)
        if not mt5:
            self.mt5_seen_since = None

        snap = g.snapshot()
        helper_fresh = now - g.feed_at < 15
        # MT5 just opened: give the helper a moment to report open trades
        starting = bool(mt5) and not helper_fresh and now - (self.mt5_seen_since or now) < 30
        why = None
        close_mt5 = False
        if snap["locked"]:
            why = f"{snap['headline']} {snap['lock_reason']}"
            flat = helper_fresh and g.open_positions == 0
            waited = now - (g.day.get("locked_at") or now) > cfg["flatten_grace_seconds"]
            close_mt5 = flat or waited or not helper_fresh
        elif mt5 and not helper_fresh and now - max(self.mt5_seen_since or now, g.feed_at) > cfg["helper_grace_seconds"]:
            why = "The MT5 helper isn't running, so your trades can't be watched. Attach TradingDiscipline to a chart."
            close_mt5 = True
        elif snap["untagged"] and not (helper_fresh and g.open_positions > 0) and not starting:
            n = snap["untagged"]
            why = f"Save notes for your last {'trade' if n == 1 else f'{n} trades'} first (Journal page). Then MT5 opens again."
            close_mt5 = True
        elif snap["review_due"] and not (helper_fresh and g.open_positions > 0) and not starting:
            why = "New week. Answer the weekly review first (Review page). Then MT5 opens again."
            close_mt5 = True
        elif not snap["checkin_ok"] and not (helper_fresh and g.open_positions > 0) and not starting:
            # open positions stay manageable; new trading needs a check-in
            why = "Do your check-in first. " + "; ".join(snap.get("pass_reasons") or [])
            close_mt5 = True

        state = (why is None, snap["locked"])
        if state != self.last_state:
            log("OK to trade" if why is None else f"BLOCKED: {why}")
            if cfg.get("block_websites"):
                set_sites_blocked(cfg, why is not None, self.dry_run)
            self.last_state = state

        killed = []
        if why is not None:
            killed += close_apps(others, running, self.dry_run)
            if close_mt5:
                killed += close_apps(mt5, running, self.dry_run)
        if killed and cfg.get("open_dashboard_on_block"):
            self.open_dashboard(now)
        return why, killed


def run(args):
    cfg = load_config()
    guard = Guard(cfg)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    try:
        server = Server((host, cfg["port"]), make_handler(guard, cfg))
    except OSError:
        log("guard is already running")  # e.g. started again by MT5 or the watchdog
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{cfg['port']}/#today"
    enforcer = Enforcer(guard, cfg, args.dry_run)
    enforcer.open_dashboard_with_mt5 = args.background
    log(f"Trading Discipline guard running. Dashboard: {url}")
    log(f"MT5 helper folder: {enforcer.dir}")
    if args.lan:
        log("LAN mode: phones on your Wi-Fi can open http://<this-computer-ip>:%d" % cfg["port"])
    if not (args.no_browser or args.background):
        webbrowser.open(url)
    try:
        while True:
            enforcer.tick()
            if args.once:
                break
            time.sleep(cfg.get("check_every_seconds", 2))
    except KeyboardInterrupt:
        log("stopped")
    finally:
        server.shutdown()


def main():
    p = argparse.ArgumentParser(description="Trading Discipline desktop guard")
    p.add_argument("--dry-run", action="store_true", help="log what would be closed, don't close anything")
    p.add_argument("--once", action="store_true", help="check once and exit (for testing)")
    p.add_argument("--no-browser", action="store_true", help="don't open the dashboard on start")
    p.add_argument("--background", action="store_true",
                   help="run quietly (autostart); open the dashboard when MT5 starts")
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
