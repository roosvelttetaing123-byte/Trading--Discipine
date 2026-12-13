"""
Daily lock engine for the desktop guard. Pure logic, no I/O, so it is easy to test.

The guard feeds it what MT5 reports (balance, equity, open positions, today's
deals) and it decides whether the day is over. Once the day is locked it stays
locked until the next day roll (05:00 local by default). There is no unlock.

Locks:
  * target    equity reached +daily_target_pct          -> "Target hit. Enough!"
  * giveback  after being up giveback_arm_pct (closed P&L), equity fell back
              to (1 - giveback_share) of that peak
  * maxloss   equity down max_daily_loss_pct
  * trades    max_trades_per_day trades taken and all of them closed
Trade max_trades_per_day + 1 is closed by the MT5 helper the moment it opens.

Every trade also needs a stop loss and may risk at most max_risk_pct of the
day's starting balance. You get stop_grace_seconds after opening to set the
stop (for market orders); after that the helper closes the trade.

Rules are frozen into the day when it starts. Edits wait for the next day.
"""
import copy
from datetime import timedelta

DEFAULT_RULES = {
    "daily_target_pct": 3.0,
    "max_daily_loss_pct": 2.0,
    "giveback_arm_pct": 1.0,
    "giveback_share": 0.5,
    "max_trades_per_day": 2,
    "max_risk_pct": 1.0,
    "stop_grace_seconds": 20,
    "day_starts_at": "05:00",
}

LIMITS = {  # sane bounds so a typo can't switch a rule off
    "daily_target_pct": (0.1, 20.0),
    "max_daily_loss_pct": (0.1, 10.0),
    "giveback_arm_pct": (0.1, 20.0),
    "giveback_share": (0.1, 0.9),
    "max_trades_per_day": (1, 10),
    "max_risk_pct": (0.1, 5.0),
    "stop_grace_seconds": (5, 120),
}
INT_RULES = ("max_trades_per_day", "stop_grace_seconds")
RISK_TOLERANCE = 1.05  # spread and rounding: 1% may show as 1.04%

HEADLINE = {
    "target": "Target hit. Enough!",
    "giveback": "You're giving it back. Enough!",
    "maxloss": "Max daily loss. Enough!",
    "trades": "Enough!",
}


def clean_rules(raw):
    rules = copy.deepcopy(DEFAULT_RULES)
    for k, v in (raw or {}).items():
        if k not in DEFAULT_RULES:
            continue
        if k == "day_starts_at":
            try:
                h, m = str(v).split(":")
                if 0 <= int(h) < 24 and 0 <= int(m) < 60:
                    rules[k] = f"{int(h):02d}:{int(m):02d}"
            except ValueError:
                pass
            continue
        try:
            num = float(v)
        except (TypeError, ValueError):
            continue
        lo, hi = LIMITS[k]
        num = min(max(num, lo), hi)
        rules[k] = int(num) if k in INT_RULES else num
    return rules


def day_bounds(now_local, day_starts_at):
    """(day_key, start, next_start) for the trading day containing now_local (naive local time)."""
    h, m = (int(x) for x in day_starts_at.split(":"))
    start = now_local.replace(hour=h, minute=m, second=0, microsecond=0)
    if now_local < start:
        start -= timedelta(days=1)
    return start.date().isoformat(), start, start + timedelta(days=1)


def new_day(day_key, rules, day_start_ts, next_start_ts):
    return {
        "day": day_key,
        "rules": copy.deepcopy(rules),
        "day_start": day_start_ts,
        "next_start": next_start_ts,
        "accounts": {},
        "locked": False,
        "lock_kind": None,
        "lock_reason": "",
        "locked_at": None,
        "trades": [],
        "pnl_pct": 0.0,
        "peak_pct": 0.0,
        "pos_seen": {},
        "risk_closes": [],
    }


def roll(state, rules_on_disk, now_local, now_ts):
    """Start a new day if the old one is over. Rule edits (rules_on_disk) only
    take effect here, so nothing you change today loosens today's locks."""
    if state is not None and now_ts < state["next_start"]:
        return state, False
    rules = clean_rules(rules_on_disk)
    key, start, nxt = day_bounds(now_local, rules["day_starts_at"])
    return new_day(key, rules, start.timestamp(), nxt.timestamp()), True


def _lock(state, kind, reason, now_ts):
    if state["locked"]:
        return
    state.update(locked=True, lock_kind=kind, lock_reason=reason, locked_at=now_ts)


def evaluate(state, feed, now_ts):
    """
    Update `state` with one MT5 report and decide locks.

    feed = {"login": "123", "balance": float, "equity": float,
            "positions": [position_id, ...],              # open now
            "deals": [{"pos": id, "entry": "in"|"out", "t": utc_epoch,
                       "profit": profit + commission + swap + fee}, ...]}  # last ~36h
    Returns {"keep": [position ids that may stay open]} for the helper.
    """
    r = state["rules"]
    login = str(feed.get("login") or "?")
    balance = float(feed["balance"])
    equity = float(feed["equity"])
    deals = [d for d in feed.get("deals") or [] if float(d.get("t", 0)) >= state["day_start"]]
    realized_today = sum(float(d.get("profit", 0)) for d in deals)  # incl. commissions on entries

    acct = state["accounts"].get(login)
    if acct is None:
        # Reconstruct the balance at day start, so starting the guard late
        # (or restarting it) doesn't reset the baseline.
        acct = {"start": balance - realized_today}
        state["accounts"][login] = acct
    start = acct["start"] if acct["start"] > 0 else balance
    pnl_pct = (equity - start) / start * 100 if start > 0 else 0.0
    closed_pct = (balance - start) / start * 100 if start > 0 else 0.0
    acct.update(balance=balance, equity=equity, pnl_pct=pnl_pct)

    # trades: distinct positions opened today, in order, across all accounts
    for d in sorted(deals, key=lambda x: float(x.get("t", 0))):
        key = f"{login}:{d.get('pos')}"
        if d.get("entry") == "in" and key not in state["trades"]:
            state["trades"].append(key)
    allowed = state["trades"][: r["max_trades_per_day"]]
    open_now = [f"{login}:{p}" for p in feed.get("positions") or []]
    # a position we never saw an entry deal for (e.g. history not loaded yet)
    for k in open_now:
        if k not in state["trades"]:
            state["trades"].append(k)

    state["pnl_pct"] = pnl_pct
    state["peak_pct"] = max(state["peak_pct"], closed_pct)
    peak = state["peak_pct"]
    n = len(state["trades"])

    if pnl_pct >= r["daily_target_pct"] - 1e-9:
        _lock(state, "target", f"+{pnl_pct:.2f}% today. Your target is {r['daily_target_pct']:g}%. Trades closed, profit kept. Done until tomorrow.", now_ts)
    elif pnl_pct <= -r["max_daily_loss_pct"] + 1e-9:
        _lock(state, "maxloss", f"{pnl_pct:.2f}% today. Your max daily loss is {r['max_daily_loss_pct']:g}%. Done until tomorrow.", now_ts)
    elif peak >= r["giveback_arm_pct"] - 1e-9 and pnl_pct <= peak * (1 - r["giveback_share"]) + 1e-9:
        _lock(state, "giveback", f"You were up +{peak:.2f}% and gave back to +{pnl_pct:.2f}%. Keep what's left. Done until tomorrow.", now_ts)
    elif n >= r["max_trades_per_day"] and not [k for k in open_now if k in allowed]:
        _lock(state, "trades", f"{n} trades today. Your max is {r['max_trades_per_day']}. Done until tomorrow.", now_ts)

    keep = [] if state["locked"] else [k.split(":", 1)[1] for k in open_now if k in allowed]
    close = risk_check(state, login, start, feed.get("pos_info"), now_ts)
    return {"keep": [k for k in keep if k not in close], "close": close}


def risk_check(state, login, start_balance, pos_info, now_ts):
    """Positions to close: no stop loss, or more than max_risk_pct at risk,
    once the grace period after opening is over."""
    r = state["rules"]
    max_risk_pct = r.get("max_risk_pct", DEFAULT_RULES["max_risk_pct"])
    grace = r.get("stop_grace_seconds", DEFAULT_RULES["stop_grace_seconds"])
    seen = state.setdefault("pos_seen", {})
    log = state.setdefault("risk_closes", [])
    max_money = start_balance * max_risk_pct / 100 * RISK_TOLERANCE
    close = []
    for p in pos_info or []:
        pid = str(p.get("id"))
        key = f"{login}:{pid}"
        first = seen.setdefault(key, now_ts)
        if now_ts - first < grace:
            continue
        sl = float(p.get("sl") or 0)
        risk = float(p.get("risk") or 0)
        why = None
        if sl <= 0:
            why = f"{p.get('symbol', '')} closed: no stop loss after {grace}s."
        elif start_balance > 0 and risk > max_money:
            why = (f"{p.get('symbol', '')} closed: risking {risk / start_balance * 100:.2f}% "
                   f"at the stop. Your max is {max_risk_pct:g}% per trade.")
        if why:
            close.append(pid)
            if not any(e["id"] == key for e in log):
                log.append({"id": key, "at": now_ts, "why": why})
    return close


def public(state, rules_on_disk=None):
    """What the dashboard and the lock screen show."""
    out = {
        "day": state["day"],
        "locked": state["locked"],
        "lock_kind": state["lock_kind"],
        "headline": HEADLINE.get(state["lock_kind"], ""),
        "lock_reason": state["lock_reason"],
        "unlocks_at": state["next_start"],
        "pnl_pct": round(state["pnl_pct"], 2),
        "peak_pct": round(state["peak_pct"], 2),
        "trades": len(state["trades"]),
        "rules": state["rules"],
        "risk_closes": [e["why"] for e in state.get("risk_closes", [])][-5:],
    }
    if rules_on_disk is not None:
        nxt = clean_rules(rules_on_disk)
        if nxt != state["rules"]:
            out["tomorrow_rules"] = nxt
    return out
