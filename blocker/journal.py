"""
Trade journal: every closed MT5 trade, logged automatically.

The MT5 helper writes history.json (the last 90 days of deals) and reports
open positions with their stop loss. From that we rebuild each closed trade:
symbol, side, entry, exit, result in money and, when a stop loss was set,
the result in R (result / money that was at risk at the stop).

You add what MT5 can't know: the setup, any mistakes, notes and a screenshot.
Stats then answer the only question that matters for profitability:
which setups, pairs and sessions actually make money.

Pure functions plus a small store. Standard library only.
"""
import time
from datetime import datetime, timedelta, timezone

DEFAULT_SETUPS = [
    "Range edge rejection",
    "Counter-trend at key level",
    "Break and retest",
    "Trend pullback",
]
DEFAULT_MISTAKES = [
    "Entered before candle close",
    "Moved my stop loss",
    "Closed too early",
    "Revenge trade or chasing price",
    "Not in my plan",
    "Risked too much",
]
NO_SETUP = "(no notes yet)"
CLEAN = "No mistakes"
MIN_TRUST = 20          # fewer trades than this: numbers are mostly noise
MAX_TRADES = 2000

# Sessions by trade open time, in UTC hours [start, end)
SESSIONS = [
    ("Asia", 23, 7),
    ("London", 7, 12),
    ("London + New York", 12, 16),
    ("New York", 16, 21),
    ("Late / rollover", 21, 23),
]


def empty_store(now=None):
    return {
        "since": int(time.time() if now is None else now),   # trades closed after this must be tagged
        "trades": {},
        "risk_seen": {},                    # position key -> first money-at-risk we saw
        "setups": list(DEFAULT_SETUPS),
        "mistakes": list(DEFAULT_MISTAKES),
        "reviews": {},                      # "2026-W50" -> your weekly review
    }


RENAMED = {"Revenge or FOMO trade": "Revenge trade or chasing price"}


def fix_store(store, now=None):
    base = empty_store(now)
    if not isinstance(store, dict):
        return base
    for k, v in base.items():
        if not isinstance(store.get(k), type(v)):
            store[k] = v
    # plainer names for old default mistakes, in the list and on saved trades
    store["mistakes"] = [RENAMED.get(m, m) for m in store["mistakes"]]
    for t in store["trades"].values():
        t["mistakes"] = [RENAMED.get(m, m) for m in t.get("mistakes") or []]
    return store


def session_of(utc_ts):
    h = datetime.fromtimestamp(utc_ts, tz=timezone.utc).hour
    for name, a, b in SESSIONS:
        if (a <= h < b) if a < b else (h >= a or h < b):
            return name
    return "Late / rollover"


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def note_open_risk(store, login, pos_info):
    """Remember the first stop-loss risk we see for each open position.
    Catches stops added right after a market order (the entry deal has none)."""
    for p in pos_info or []:
        key = f"{login}:{p.get('id')}"
        risk = _f(p.get("risk"))
        if risk > 0 and key not in store["risk_seen"]:
            store["risk_seen"][key] = round(risk, 2)


def build_closed(deals, login):
    """Group deals by position. Returns {key: trade} for fully closed positions."""
    by_pos = {}
    for d in deals or []:
        by_pos.setdefault(str(d.get("pos")), []).append(d)
    out = {}
    for pos, ds in by_pos.items():
        ds.sort(key=lambda d: _f(d.get("t")))
        ins = [d for d in ds if d.get("entry") == "in"]
        outs = [d for d in ds if d.get("entry") != "in"]
        if not ins or not outs:
            continue
        vin = sum(_f(d.get("vol")) for d in ins)
        vout = sum(_f(d.get("vol")) for d in outs)
        if vin <= 0 or vout < vin - 1e-6:
            continue  # still open (partly closed)
        first = ins[0]
        exit_px = sum(_f(d.get("price")) * _f(d.get("vol")) for d in outs) / vout if vout else 0.0
        entry_px = sum(_f(d.get("price")) * _f(d.get("vol")) for d in ins) / vin
        key = f"{login}:{pos}"
        out[key] = {
            "id": key,
            "symbol": str(first.get("symbol") or "?"),
            "side": "buy" if first.get("side") == "buy" else "sell",
            "opened": int(_f(first.get("t"))),
            "closed": int(_f(outs[-1].get("t"))),
            "volume": round(vin, 2),
            "entry": entry_px,
            "exit": exit_px,
            "sl": _f(first.get("sl")),
            "pnl": round(sum(_f(d.get("profit")) for d in ds), 2),
            "risk_auto": round(sum(_f(d.get("risk")) for d in ins), 2),
        }
    return out


def merge(store, history, open_pos_info=None):
    """Upsert closed trades from MT5 history.json, keeping what you typed."""
    if not isinstance(history, dict):
        return 0
    login = str(history.get("login") or "?")
    note_open_risk(store, login, open_pos_info)
    added = 0
    for key, t in build_closed(history.get("deals"), login).items():
        old = store["trades"].get(key)
        if old is None:
            added += 1
            t.update(setup="", mistakes=[], notes="", link="", shot="", risk_manual=0.0,
                     tagged=False, logged=int(time.time()))
            store["trades"][key] = t
        else:
            old.update(t)
    # keep the file bounded: drop the oldest
    if len(store["trades"]) > MAX_TRADES:
        for k in sorted(store["trades"], key=lambda k: store["trades"][k]["closed"])[: len(store["trades"]) - MAX_TRADES]:
            del store["trades"][k]
    return added


def risk_of(store, t):
    """Money at risk at the stop: what you typed, else the entry order's stop,
    else the first stop we saw on the open position. 0 = unknown (no stop)."""
    if _f(t.get("risk_manual")) > 0:
        return _f(t["risk_manual"])
    if _f(t.get("risk_auto")) > 0:
        return _f(t["risk_auto"])
    return _f(store["risk_seen"].get(t["id"]))


def view(store, t):
    risk = risk_of(store, t)
    v = dict(t)
    v["risk"] = round(risk, 2)
    v["r"] = round(t["pnl"] / risk, 2) if risk > 0 else None
    v["session"] = session_of(t["opened"])
    v["must_tag"] = (not t.get("tagged")) and t["closed"] >= store["since"]
    return v


def tag(store, body):
    """Save your notes on one trade. Returns the trade view or None."""
    t = store["trades"].get(str(body.get("id")))
    if t is None:
        return None
    setup = str(body.get("setup") or "").strip()[:60]
    if not setup:
        raise ValueError("Choose the trade type.")
    t["setup"] = setup
    if setup not in store["setups"]:
        store["setups"].append(setup)
    t["mistakes"] = [str(m)[:60] for m in (body.get("mistakes") or []) if str(m).strip()][:10]
    t["notes"] = str(body.get("notes") or "")[:2000]
    link = str(body.get("link") or "").strip()[:300]
    t["link"] = link if link.startswith(("https://", "http://")) or not link else ""
    if "risk" in body:
        t["risk_manual"] = max(0.0, _f(body.get("risk")))
    t["tagged"] = True
    return view(store, t)


def group_stats(rows):
    """rows: trade views. Win rate, average R (= expectancy per trade in R),
    money and profit factor."""
    n = len(rows)
    wins = [r for r in rows if r["pnl"] > 0]
    losses = [r for r in rows if r["pnl"] < 0]
    with_r = [r["r"] for r in rows if r["r"] is not None]
    gross_win = sum(r["pnl"] for r in wins)
    gross_loss = -sum(r["pnl"] for r in losses)
    win_r = [r["r"] for r in wins if r["r"] is not None]
    loss_r = [r["r"] for r in losses if r["r"] is not None]
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / n * 100, 1) if n else 0.0,
        "avg_r": round(sum(with_r) / len(with_r), 2) if with_r else None,
        "r_known": len(with_r),
        "avg_win_r": round(sum(win_r) / len(win_r), 2) if win_r else None,
        "avg_loss_r": round(sum(loss_r) / len(loss_r), 2) if loss_r else None,
        "pnl": round(sum(r["pnl"] for r in rows), 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "trust": n >= MIN_TRUST,
    }


def _by(rows, keyfn):
    groups = {}
    for r in rows:
        for k in keyfn(r):
            groups.setdefault(k, []).append(r)
    out = [dict(name=k, **group_stats(v)) for k, v in groups.items()]
    out.sort(key=lambda g: (-g["trades"], g["name"]))
    return out


def stats(views):
    return {
        "overall": group_stats(views),
        "by_setup": _by(views, lambda r: [r["setup"] or NO_SETUP]),
        "by_symbol": _by(views, lambda r: [r["symbol"]]),
        "by_session": _by(views, lambda r: [r["session"]]),
        "by_mistake": _by(views, lambda r: r["mistakes"] or ([CLEAN] if r["tagged"] else [NO_SETUP])),
        "no_stop": sum(1 for r in views if r["risk"] <= 0),
        "min_trust": MIN_TRUST,
    }


def public(store, limit=300):
    views = sorted((view(store, t) for t in store["trades"].values()), key=lambda v: -v["closed"])
    return {
        "trades": views[:limit],
        "total": len(views),
        "untagged": sum(1 for v in views if v["must_tag"]),
        "setups": store["setups"],
        "mistakes": store["mistakes"],
        "stats": stats(views),
    }


def untagged(store):
    return sum(1 for t in store["trades"].values()
               if not t.get("tagged") and t["closed"] >= store["since"])


# ---------------- weekly review ----------------
#
# Weeks follow your trading day (which starts at 05:00, not midnight), so a
# trade closed at 02:00 on Saturday still belongs to Friday's week.
# From Saturday you can review the week that is ending. On the first trading
# day of a new week, trading stays blocked until last week is reviewed
# (only if you traded last week: no trades, nothing to review).

def week_of(day_key):
    """'2026-12-14' -> '2026-W51' (ISO week)."""
    y, w, _ = datetime.strptime(day_key, "%Y-%m-%d").isocalendar()
    return f"{y}-W{w:02d}"


def trade_day(ts, day_starts_at="05:00"):
    h, m = (int(x) for x in day_starts_at.split(":"))
    local = datetime.fromtimestamp(ts) - timedelta(hours=h, minutes=m)
    return local.date().isoformat()


def review_week(today_key):
    """Which week a review written today is for: on Sat/Sun the week that is
    ending, otherwise last week."""
    d = datetime.strptime(today_key, "%Y-%m-%d")
    if d.weekday() >= 5:
        return week_of(today_key)
    return week_of((d - timedelta(days=7)).date().isoformat())


def week_views(store, week, day_starts_at="05:00"):
    return sorted((view(store, t) for t in store["trades"].values()
                   if week_of(trade_day(t["closed"], day_starts_at)) == week),
                  key=lambda v: v["closed"])


def review_due(store, today_key, day_starts_at="05:00"):
    """Monday to Friday: last week's review is missing and you traded last week."""
    if datetime.strptime(today_key, "%Y-%m-%d").weekday() >= 5:
        return None
    week = review_week(today_key)
    if week in store["reviews"]:
        return None
    # only trades logged since you installed the journal count, so old
    # history never blocks you
    if not [v for v in week_views(store, week, day_starts_at) if v["closed"] >= store["since"]]:
        return None
    return week


def review_status(store, today_key, day_starts_at="05:00"):
    week = review_week(today_key)
    views = week_views(store, week, day_starts_at)
    return {
        "week": week,
        "due": review_due(store, today_key, day_starts_at),
        "done": store["reviews"].get(week),
        "stats": {
            "overall": group_stats(views),
            "by_setup": _by(views, lambda r: [r["setup"] or NO_SETUP]),
            "by_mistake": _by(views, lambda r: r["mistakes"] or ([CLEAN] if r["tagged"] else [NO_SETUP])),
        },
        "untagged": sum(1 for v in views if v["must_tag"]),
        "focus": current_focus(store, today_key),
    }


def current_focus(store, today_key):
    """The rule you chose to work on this week (from the latest review)."""
    if not store["reviews"]:
        return ""
    latest = max(store["reviews"])
    return store["reviews"][latest].get("focus", "") if latest >= review_week(today_key) else ""


def save_review(store, today_key, body, day_starts_at="05:00"):
    week = review_week(today_key)
    views = week_views(store, week, day_starts_at)
    if any(v["must_tag"] for v in views):
        raise ValueError("First save notes for every trade this week (Journal page).")
    answers = {k: str(body.get(k) or "").strip()[:1000] for k in ("worked", "mistake", "focus")}
    for k, n in (("worked", 1), ("mistake", 2), ("focus", 3)):
        if len(answers[k]) < 10:
            raise ValueError(f"Question {n}: please write at least one sentence.")
    st = group_stats(views)
    store["reviews"][week] = dict(answers, saved=int(time.time()), trades=st["trades"],
                                  pnl=st["pnl"], avg_r=st["avg_r"])
    return store["reviews"][week]
