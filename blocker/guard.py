#!/usr/bin/env python3
"""
Trading Discipline desktop guard, the FTMO way.

* Serves the dashboard at http://127.0.0.1:8765
* Reads your real balance, equity and trades from MT5 through the
  TradingDiscipline helper (mt5/TradingDiscipline.mq5).
* Keeps your daily rules: max trades, daily target, daily loss. Shows FTMO's
  own limits and how much room is left, like FTMO's account page.
* When a rule says the day is done, the helper warns you about any NEW
  trade until the next FTMO day (00:00 Prague). Only if you switch on
  block_new_trades does it close such a trade in its first seconds.
  Trades that were already open are never touched.
* It never closes MT5 or any other app, and never opens browser tabs by itself.

Rules live in blocker/rules.json. Edits take effect at the next day start.
Standard library only. Python 3.8+.
"""
import argparse
import json
import os
import platform
import socket
import sys
import threading
import time
import webbrowser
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
DAY_PATH = DATA_DIR / "day.json"
JOURNAL_PATH = DATA_DIR / "journal.json"
ACCOUNTS_PATH = DATA_DIR / "accounts.json"
SHOTS_DIR = DATA_DIR / "shots"
SHOT_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
MAX_SHOT_BYTES = 6 * 1024 * 1024
OS = platform.system().lower()  # 'windows', 'darwin', 'linux'

DEFAULT_CONFIG = {
    "port": 8765,
    "check_every_seconds": 1,
    # Where MT5 keeps "Common\\Files". Empty = the standard Windows location.
    "mt5_common_files": "",
    # true: a NEW trade after the day is done is closed in its first seconds.
    # false (default): the helper only warns you. Open trades are never touched.
    "block_new_trades": False,
    "allowed_origins": [],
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
    """Day state, owned here (not in the browser)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.day = load_json(DAY_PATH)
        self.feed_at = {}           # login -> when we last got a fresh helper report
        self.block = {}             # login -> brand-new trades after the day ended
        self.journal = journal.fix_store(load_json(JOURNAL_PATH))
        if not JOURNAL_PATH.exists():
            write_json(JOURNAL_PATH, self.journal)
        self.roll()

    # --- day ---
    def roll(self, now=None):
        now = now or time.time()
        with self.lock:
            self.day, rolled = daylock.roll(self.day, load_json(RULES_PATH, {}), now)
            if rolled:
                write_json(DAY_PATH, self.day)
                r = self.day["rules"]
                log(f"new trading day {self.day['day']}: max {r['max_trades_per_day']} trades, "
                    f"target +{r['daily_target_pct']:g}%, daily loss -{r['max_daily_loss_pct']:g}%")

    def apply_feed(self, feed, now):
        with self.lock:
            login = str(feed.get("login") or "?")
            acct = self.day["accounts"].get(login)
            was = bool(acct and acct["done"])
            n_blocked = len(acct["blocked"]) if acct else 0
            out = daylock.evaluate(self.day, feed, now)
            self.block[login] = out["block"]
            if len(self.day["accounts"][login]["blocked"]) > n_blocked:
                log(f"new trade after the day ended: {', '.join(out['block'])}"
                    + ("" if self.cfg.get("block_new_trades") else " (warning only, left open)"))
            self.feed_at[login] = now
            write_json(DAY_PATH, self.day)
            acct = self.day["accounts"][login]
            if acct["done"] and not was:
                log(f"DAY DONE: {daylock.HEADLINE[acct['done_kind']]}. {acct['done_reason']}")

    # --- journal ---
    def apply_history(self, history):
        with self.lock:
            added = journal.merge(self.journal, history)
            write_json(JOURNAL_PATH, self.journal)
        if added:
            log(f"journal: {added} closed trade(s) logged")

    def journal_public(self):
        with self.lock:
            return journal.public(self.journal)

    def journal_tag(self, body):
        with self.lock:
            v = journal.tag(self.journal, body)
            write_json(JOURNAL_PATH, self.journal)
        return v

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

    def logins(self):
        with self.lock:
            return list(self.day["accounts"])

    def helper_command(self, login):
        with self.lock:
            acct = self.day["accounts"].get(login, {})
            return {
                "done": bool(acct.get("done")),
                "block": self.block.get(login, []),
                "block_on": bool(self.cfg.get("block_new_trades", False)),
                "reason": daylock.HEADLINE.get(acct.get("done_kind"), ""),
                "day_start": int(self.day["day_start"]),
                "login": login,
                "written": int(time.time()),
            }

    def snapshot(self, login=None):
        with self.lock:
            info = daylock.clean_account_info(load_json(ACCOUNTS_PATH, {}))
            out = daylock.public(self.day, load_json(RULES_PATH, {}), login, info)
            out["account_info"] = info
            now = time.time()
            for a in out["accounts"]:
                a["connected"] = now - self.feed_at.get(a["login"], 0) < 15
            shown = (out["account"] or {}).get("login")
            out["helper_connected"] = now - self.feed_at.get(shown, 0) < 15
            out["block_on"] = bool(self.cfg.get("block_new_trades", False))
            out["discipline"] = daylock.discipline(
                self.journal["trades"].values(), shown,
                self.day["rules"]["max_trades_per_day"], self.day["day"])
        return out


def save_account_info(body):
    """Size and FTMO type of one account. Applies right away (facts, not rules)."""
    info = daylock.clean_account_info(load_json(ACCOUNTS_PATH, {}))
    new = daylock.clean_account_info({body.get("login"): body})
    info.update(new)
    write_json(ACCOUNTS_PATH, info)


def save_rules(body):
    """Dashboard rule edits. Written to rules.json; used from the next day."""
    current = load_json(RULES_PATH, {}) or {}
    current.update({k: v for k, v in (body or {}).items() if k in daylock.DEFAULT_RULES})
    rules = daylock.clean_rules(current)
    write_json(RULES_PATH, rules)
    return rules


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
                from urllib.parse import parse_qs, urlparse
                login = (parse_qs(urlparse(self.path).query).get("login") or [None])[0]
                return self._json(200, guard.snapshot(login))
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
            if self.path.startswith("/api/account"):
                save_account_info(body)
                return self._json(200, guard.snapshot(str(body.get("login") or "")))
            if self.path.startswith("/api/rules"):
                save_rules(body)
                return self._json(200, guard.snapshot())
            try:
                if self.path.startswith("/api/journal/tag"):
                    if guard.journal_tag(body) is None:
                        return self._json(404, {"error": "trade not found"})
                    return self._json(200, guard.journal_public())
                if self.path.startswith("/api/journal/lists"):
                    guard.journal_setups(body)
                    return self._json(200, guard.journal_public())
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            # Deliberately no endpoint that reopens a finished day.
            return self._json(404, {"error": "not found"})

    return Handler


class Loop:
    """One pass: read every account's MT5 report and history, write each
    account's command. That is all. It never closes an app or opens a tab.
    Each MT5 window (account) writes its own files: feed_<login>.json,
    history_<login>.json, and reads command_<login>.json."""

    def __init__(self, guard, cfg):
        self.guard, self.cfg = guard, cfg
        self.dir = mt5_dir(cfg)
        self.mtimes = {}

    def _fresh_files(self, pattern, max_age=None, now=None):
        for path in sorted(self.dir.glob(pattern)):
            if path.name.endswith("_0.json"):
                continue  # MT5 not logged in yet
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if self.mtimes.get(path.name) == mtime or (max_age and now - mtime > max_age):
                continue
            yield path, mtime

    def read_feeds(self, now):
        for path, mtime in self._fresh_files("feed*.json", 15, now):
            feed = load_json(path)
            if not isinstance(feed, dict) or "balance" not in feed or "equity" not in feed:
                continue  # half-written, try again next tick
            self.mtimes[path.name] = mtime
            try:
                self.guard.apply_feed(feed, now)
            except (TypeError, ValueError, KeyError) as e:
                log(f"bad report from MT5 helper ({path.name}): {e}")

    def read_histories(self):
        for path, mtime in self._fresh_files("history*.json"):
            history = load_json(path)
            if not isinstance(history, dict) or not isinstance(history.get("deals"), list):
                continue  # half-written, try again next tick
            self.mtimes[path.name] = mtime
            try:
                self.guard.apply_history(history)
            except (TypeError, ValueError, KeyError, AttributeError) as e:
                log(f"bad trade history from MT5 helper ({path.name}): {e}")

    def tick(self, now=None):
        now = now or time.time()
        self.guard.roll(now)
        self.read_feeds(now)
        self.read_histories()
        for login in self.guard.logins():
            write_json(self.dir / f"command_{login}.json", self.guard.helper_command(login))


def run(args):
    cfg = load_config()
    guard = Guard(cfg)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    try:
        server = Server((host, cfg["port"]), make_handler(guard, cfg))
    except OSError:
        log("guard is already running")  # e.g. started again by the every-minute task
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{cfg['port']}/"
    loop = Loop(guard, cfg)
    log(f"Trading Discipline guard running. Dashboard: {url}")
    log(f"MT5 helper folder: {loop.dir}")
    if args.lan:
        log("LAN mode: phones on your Wi-Fi can open http://<this-computer-ip>:%d" % cfg["port"])
    if args.open:
        webbrowser.open(url)  # only when you start it yourself and ask for it
    try:
        while True:
            loop.tick()
            if args.once:
                break
            time.sleep(cfg.get("check_every_seconds", 1))
    except KeyboardInterrupt:
        log("stopped")
    finally:
        server.shutdown()


def main():
    p = argparse.ArgumentParser(description="Trading Discipline desktop guard")
    p.add_argument("--once", action="store_true", help="check once and exit (for testing)")
    p.add_argument("--open", action="store_true", help="open the dashboard in your browser once")
    p.add_argument("--lan", action="store_true", help="also serve the dashboard to devices on your Wi-Fi")
    # kept so old shortcuts and the autostart task keep working; they do nothing now
    for old in ("--background", "--no-browser", "--dry-run"):
        p.add_argument(old, action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    if not WEB_DIR.exists():
        sys.exit(f"web folder not found at {WEB_DIR}")
    run(args)


if __name__ == "__main__":
    main()
