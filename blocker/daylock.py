"""
Daily rules, the FTMO way. Pure logic, no I/O, so it is easy to test.

Like FTMO, the app has a few rules, each with one clear number, and shows how
much room is left. It never closes MT5 and never touches a trade that is
already open. It only acts when a rule says the day is done:

  * trades   you opened max_trades_per_day trades today
  * target   equity reached +daily_target_pct today
  * maxloss  equity fell to -max_daily_loss_pct today

Once the day is done, new trades are blocked until the next day: the MT5
helper closes a trade opened after that moment within its first seconds
(like a rejected order) and deletes pending orders. Trades that were already
open stay open. You manage them yourself.

The day is FTMO's day: it starts at 00:00 Prague time (06:00 in Phnom Penh
in winter, 05:00 in summer).

It also shows FTMO's own two limits for the account, so you always see the
room left before FTMO would fail the account:
  * FTMO daily loss: balance at day start - ftmo_daily_loss_pct of account size
  * FTMO max loss:   account size - ftmo_max_loss_pct of account size

Rules are frozen into the day when it starts. Edits wait for the next day.
"""
import copy
from datetime import datetime, timedelta, timezone

VERSION = 2

DEFAULT_RULES = {
    "max_trades_per_day": 2,
    "daily_target_pct": 3.0,
    "max_daily_loss_pct": 2.0,
    "account_size": 0,           # 0 = guess from the balance (10k, 25k, 50k, 100k, 200k)
    "ftmo_daily_loss_pct": 5.0,  # 2-Step: 5%. 1-Step: 3%.
    "ftmo_max_loss_pct": 10.0,
}

LIMITS = {  # sane bounds so a typo can't switch a rule off
    "max_trades_per_day": (1, 10),
    "daily_target_pct": (0.1, 20.0),
    "max_daily_loss_pct": (0.1, 10.0),
    "account_size": (0, 10_000_000),
    "ftmo_daily_loss_pct": (1.0, 10.0),
    "ftmo_max_loss_pct": (1.0, 20.0),
}
INT_RULES = ("max_trades_per_day", "account_size")
FTMO_SIZES = (10_000, 25_000, 50_000, 100_000, 200_000)
BLOCK_WINDOW = 15  # seconds: only a trade this new can be blocked (closed)

HEADLINE = {
    "trades": "Done for today",
    "target": "Target hit. Done for today",
    "maxloss": "Daily loss limit. Done for today",
}


def clean_rules(raw):
    rules = copy.deepcopy(DEFAULT_RULES)
    for k, v in (raw or {}).items():
        if k not in DEFAULT_RULES:
            continue  # old rules (give-back, risk, day start...) are ignored
        try:
            num = float(v)
        except (TypeError, ValueError):
            continue
        lo, hi = LIMITS[k]
        num = min(max(num, lo), hi)
        rules[k] = int(num) if k in INT_RULES else num
    return rules


# ---------------- FTMO day: 00:00 Prague (CET / CEST) ----------------

def _last_sunday_utc(year, month):
    d = datetime(year, month + 1, 1, 1, 0, tzinfo=timezone.utc) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() + 1) % 7)  # 01:00 UTC on the last Sunday


def prague_offset(utc_dt):
    """Hours Prague is ahead of UTC: 2 in summer (CEST), 1 in winter (CET).
    EU rule: summer time from the last Sunday of March to the last Sunday of
    October, switching at 01:00 UTC. No tz database needed (Windows has none)."""
    y = utc_dt.year
    return 2 if _last_sunday_utc(y, 3) <= utc_dt < _last_sunday_utc(y, 10) else 1


def day_bounds(now_ts):
    """(day_key, start_ts, next_start_ts) of the FTMO day containing now_ts."""
    utc = datetime.fromtimestamp(now_ts, timezone.utc)
    local = utc + timedelta(hours=prague_offset(utc))
    day = local.date()

    def midnight(d):
        guess = datetime(d.year, d.month, d.day, tzinfo=timezone.utc) - timedelta(hours=1)
        return (datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
                - timedelta(hours=prague_offset(guess))).timestamp()

    return day.isoformat(), midnight(day), midnight(day + timedelta(days=1))


def guess_size(balance):
    return min(FTMO_SIZES, key=lambda s: abs(s - balance))


# ---------------- day state ----------------

def new_day(day_key, rules, start_ts, next_ts):
    return {
        "version": VERSION,
        "day": day_key,
        "rules": copy.deepcopy(rules),
        "day_start": start_ts,
        "next_start": next_ts,
        "accounts": {},
        "login": None,   # last account the helper reported
    }


def new_account(start_balance):
    return {
        "start": start_balance,
        "balance": start_balance,
        "equity": start_balance,
        "trades": [],        # position ids opened today, in order
        "open": [],          # position ids open now
        "done": False,
        "done_kind": None,
        "done_reason": "",
        "done_at": None,
        "kept": [],          # open when the day ended: never touched
        "seen": {},          # position id -> when we first saw it
        "blocked": [],       # [{id, at}] new trades blocked after the day ended
    }


def roll(state, rules_on_disk, now_ts):
    """Start a new day if the old one is over (or was saved by an older
    version). Rule edits only take effect here."""
    if state is not None and state.get("version") == VERSION and now_ts < state["next_start"]:
        return state, False
    rules = clean_rules(rules_on_disk)
    key, start, nxt = day_bounds(now_ts)
    return new_day(key, rules, start, nxt), True


def _done(acct, kind, reason, now_ts):
    if acct["done"]:
        return
    acct.update(done=True, done_kind=kind, done_reason=reason, done_at=now_ts, kept=list(acct["open"]))


def evaluate(state, feed, now_ts):
    """
    Update `state` with one MT5 report and decide.

    feed = {"login": "123", "balance": float, "equity": float,
            "positions": [position_id, ...],              # open now
            "deals": [{"pos": id, "entry": "in"|"out", "t": utc_epoch,
                       "profit": profit + commission + swap + fee}, ...]}  # last ~36h
    Returns {"block": [ids of brand-new trades to close]} for the helper.
    """
    r = state["rules"]
    login = str(feed.get("login") or "?")
    balance = float(feed["balance"])
    equity = float(feed["equity"])
    deals = sorted((d for d in feed.get("deals") or [] if float(d.get("t", 0)) >= state["day_start"]),
                   key=lambda d: float(d.get("t", 0)))
    realized_today = sum(float(d.get("profit", 0)) for d in deals)

    acct = state["accounts"].get(login)
    if acct is None:
        # Balance at day start, rebuilt from today's deals, so starting the
        # guard late (or restarting it) doesn't move the baseline.
        acct = new_account(balance - realized_today)
        state["accounts"][login] = acct
    state["login"] = login
    start = acct["start"] if acct["start"] > 0 else balance
    acct.update(balance=balance, equity=equity)

    open_now = [str(p) for p in feed.get("positions") or []]
    for pid in open_now:
        acct["seen"].setdefault(pid, now_ts)
    acct["open"] = open_now

    # Brand-new trades after the day ended: block them. Decided before this
    # report can end the day, so the trade that ends it is never blocked.
    block = []
    if acct["done"]:
        for pid in open_now:
            if pid in acct["kept"]:
                continue
            if now_ts - acct["seen"][pid] <= BLOCK_WINDOW:
                block.append(pid)
                if not any(b["id"] == pid for b in acct["blocked"]):
                    acct["blocked"].append({"id": pid, "at": now_ts})
            else:
                acct["kept"].append(pid)  # too late to block: leave it alone

    for d in deals:
        pid = str(d.get("pos"))
        if d.get("entry") == "in" and pid not in acct["trades"] and pid not in block:
            acct["trades"].append(pid)
    for pid in open_now:  # an entry deal we haven't seen yet (history loading)
        if pid not in acct["trades"] and pid not in block:
            acct["trades"].append(pid)

    pnl_pct = (equity - start) / start * 100 if start > 0 else 0.0
    n = len(acct["trades"])  # each account has its own max trades
    if n >= r["max_trades_per_day"]:
        _done(acct, "trades", f"You took {n} of {r['max_trades_per_day']} trades on this account.", now_ts)
    elif pnl_pct >= r["daily_target_pct"] - 1e-9:
        _done(acct, "target", f"+{pnl_pct:.2f}% today. Your target is +{r['daily_target_pct']:g}%.", now_ts)
    elif pnl_pct <= -r["max_daily_loss_pct"] + 1e-9:
        _done(acct, "maxloss", f"{pnl_pct:.2f}% today. Your limit is -{r['max_daily_loss_pct']:g}%.", now_ts)
    return {"block": block}


def clean_account_info(raw):
    """Per-account FTMO facts you set in Settings: {login: {size, daily_pct, max_pct}}.
    They are facts about the account, not your rules, so they apply right away."""
    out = {}
    for login, v in (raw or {}).items():
        if not isinstance(v, dict):
            continue
        try:
            size = int(float(v.get("size") or 0))
            daily = float(v.get("daily_pct") or DEFAULT_RULES["ftmo_daily_loss_pct"])
            mx = float(v.get("max_pct") or DEFAULT_RULES["ftmo_max_loss_pct"])
        except (TypeError, ValueError):
            continue
        out[str(login)[:20]] = {"size": min(max(size, 0), 10_000_000),
                                "daily_pct": min(max(daily, 1.0), 10.0), "max_pct": min(max(mx, 1.0), 20.0)}
    return out


def account_view(state, login=None, info=None):
    """Numbers for the dashboard, like FTMO's account page."""
    r = state["rules"]
    login = login or state.get("login")
    acct = state["accounts"].get(login) if login else None
    if acct is None:
        return None
    start = acct["start"] if acct["start"] > 0 else acct["balance"]
    eq = acct["equity"]
    mine = (info or {}).get(login, {})
    size = mine.get("size") or r["account_size"] or guess_size(start)
    daily_pct = mine.get("daily_pct", r["ftmo_daily_loss_pct"])
    max_pct = mine.get("max_pct", r["ftmo_max_loss_pct"])
    profit = eq - start
    target_money = start * r["daily_target_pct"] / 100
    my_floor = start - start * r["max_daily_loss_pct"] / 100
    ftmo_daily_floor = start - size * daily_pct / 100
    ftmo_max_floor = size - size * max_pct / 100
    n = len(acct["trades"])
    rnd = lambda v: round(v, 2)  # noqa: E731
    return {
        "login": login,
        "size": size,
        "size_guessed": not (mine.get("size") or r["account_size"]),
        "daily_pct": daily_pct,
        "max_pct": max_pct,
        "start": rnd(start),
        "balance": rnd(acct["balance"]),
        "equity": rnd(eq),
        "profit": rnd(profit),
        "profit_pct": rnd(profit / start * 100) if start else 0,
        "trades": n,
        "open": len(acct["open"]),
        "done": acct["done"],
        "done_kind": acct["done_kind"],
        "headline": HEADLINE.get(acct["done_kind"], ""),
        "done_reason": acct["done_reason"],
        "done_at": acct["done_at"],
        "blocked": len(acct["blocked"]),
        "objectives": [
            {"key": "trades", "label": f"Max {r['max_trades_per_day']} trades on this account",
             "value": f"{n} of {r['max_trades_per_day']}", "ok": not acct["blocked"],  # kept unless you tried one more
             "left": max(0, r["max_trades_per_day"] - n)},
            {"key": "target", "label": f"Daily target +{r['daily_target_pct']:g}% (+{target_money:,.0f})",
             "value": rnd(profit), "ok": True, "reached": profit >= target_money - 1e-9,
             "left": rnd(target_money - profit)},
            {"key": "maxloss", "label": f"My daily loss -{r['max_daily_loss_pct']:g}% (-{start - my_floor:,.0f})",
             "value": rnd(profit), "ok": eq > my_floor + 1e-9, "left": rnd(eq - my_floor)},
        ],
        "ftmo": [
            {"key": "ftmo_daily", "label": f"FTMO daily loss -{size * daily_pct / 100:,.0f}",
             "floor": rnd(ftmo_daily_floor), "left": rnd(eq - ftmo_daily_floor), "ok": eq > ftmo_daily_floor},
            {"key": "ftmo_max", "label": f"FTMO max loss -{size * max_pct / 100:,.0f}",
             "floor": rnd(ftmo_max_floor), "left": rnd(eq - ftmo_max_floor), "ok": eq > ftmo_max_floor},
        ],
    }


def public(state, rules_on_disk=None, login=None, info=None):
    """What the dashboard shows: one account in full, plus a short line for
    every account seen today so you can switch."""
    out = {
        "day": state["day"],
        "day_start": state["day_start"],
        "next_start": state["next_start"],
        "rules": state["rules"],
        "account": account_view(state, login if login in state["accounts"] else None, info),
        "accounts": [{"login": lg, "done": a["done"], "profit": round(a["equity"] - a["start"], 2),
                      "trades": len(a["trades"])} for lg, a in state["accounts"].items()],
    }
    if rules_on_disk is not None:
        nxt = clean_rules(rules_on_disk)
        if nxt != state["rules"]:
            out["tomorrow_rules"] = nxt
    return out


def discipline(trades, login, max_trades, today_key, days=30):
    """Like FTMO's Discipline Score, from your own closed trades: on how many
    past days did you keep the max-trades rule, and what did those days earn
    compared with the days you didn't. Today is left out (not finished)."""
    by_day = {}
    for t in trades:
        if login and not str(t.get("id", "")).startswith(f"{login}:"):
            continue
        key = day_bounds(float(t["opened"]))[0]
        if key >= today_key:
            continue
        d = by_day.setdefault(key, {"n": 0, "pnl": 0.0})
        d["n"] += 1
        d["pnl"] += float(t.get("pnl") or 0)
    keys = sorted(by_day)[-days:]
    kept = [by_day[k] for k in keys if by_day[k]["n"] <= max_trades]
    broke = [by_day[k] for k in keys if by_day[k]["n"] > max_trades]
    streak = 0
    for k in reversed(keys):
        if by_day[k]["n"] > max_trades:
            break
        streak += 1
    return {
        "days": len(keys),
        "kept": len(kept),
        "kept_pnl": round(sum(d["pnl"] for d in kept), 2),
        "broke": len(broke),
        "broke_pnl": round(sum(d["pnl"] for d in broke), 2),
        "streak": streak,
        "score": round(len(kept) / len(keys) * 100) if keys else None,
    }
