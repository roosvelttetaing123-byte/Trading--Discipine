# Run: python3 -m unittest discover -s tests
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "blocker"))
import daylock  # noqa: E402
import guard  # noqa: E402

# Monday 14 Dec 2026, 09:00 UTC = 16:00 Phnom Penh = 10:00 Prague
T0 = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc).timestamp()


def fresh(rules=None, now=T0):
    state, _ = daylock.roll(None, rules or {}, now)
    return state


def feed(balance, equity=None, positions=(), deals=(), login="1"):
    return {"login": login, "balance": balance, "equity": balance if equity is None else equity,
            "positions": [str(p) for p in positions], "deals": list(deals)}


def deal(pos, entry, t=T0, profit=0.0):
    return {"pos": str(pos), "entry": entry, "t": t, "profit": profit}


def acct(state, login="1"):
    return state["accounts"][login]


class FtmoDay(unittest.TestCase):
    def test_day_starts_at_midnight_prague(self):
        key, start, nxt = daylock.day_bounds(T0)
        self.assertEqual(key, "2026-12-14")
        # winter: 00:00 Prague = 23:00 UTC = 06:00 Phnom Penh
        self.assertEqual(datetime.fromtimestamp(start, timezone.utc), datetime(2026, 12, 13, 23, tzinfo=timezone.utc))
        self.assertEqual(nxt - start, 86400)

    def test_summer_time(self):
        t = datetime(2026, 7, 1, 12, tzinfo=timezone.utc).timestamp()
        _, start, _ = daylock.day_bounds(t)
        self.assertEqual(datetime.fromtimestamp(start, timezone.utc), datetime(2026, 6, 30, 22, tzinfo=timezone.utc))

    def test_5_am_phnom_penh_is_still_yesterday(self):
        t = datetime(2026, 12, 14, 22, 30, tzinfo=timezone.utc).timestamp()  # 05:30 Tue in Phnom Penh
        self.assertEqual(daylock.day_bounds(t)[0], "2026-12-14")

    def test_done_day_lasts_until_next_day_only(self):
        st = fresh()
        daylock.evaluate(st, feed(10000, deals=[deal(1, "in"), deal(1, "out"), deal(2, "in"), deal(2, "out")]), T0)
        self.assertTrue(acct(st)["done"])
        st2, rolled = daylock.roll(st, {}, st["next_start"] - 1)
        self.assertFalse(rolled)
        st3, rolled = daylock.roll(st, {}, st["next_start"])
        self.assertTrue(rolled)
        self.assertEqual(st3["accounts"], {})

    def test_old_saved_day_is_replaced(self):
        old = {"day": "2026-12-14", "next_start": T0 + 999, "locked": True, "rules": {}}
        st, rolled = daylock.roll(old, {}, T0)
        self.assertTrue(rolled)
        self.assertEqual(st["version"], daylock.VERSION)

    def test_rule_edits_wait_for_tomorrow(self):
        st = fresh()
        st, _ = daylock.roll(st, {"max_trades_per_day": 5}, T0 + 60)
        self.assertEqual(st["rules"]["max_trades_per_day"], 2)
        self.assertEqual(daylock.public(st, {"max_trades_per_day": 5})["tomorrow_rules"]["max_trades_per_day"], 5)

    def test_rules_cannot_be_switched_off(self):
        r = daylock.clean_rules({"max_trades_per_day": 0, "daily_target_pct": 999, "giveback_share": 1})
        self.assertEqual(r["max_trades_per_day"], 1)
        self.assertEqual(r["daily_target_pct"], 20.0)
        self.assertNotIn("giveback_share", r)


class Rules(unittest.TestCase):
    def test_one_trade_is_fine(self):
        st = fresh()
        out = daylock.evaluate(st, feed(10000, positions=[1], deals=[deal(1, "in")]), T0)
        self.assertFalse(acct(st)["done"])
        self.assertEqual(out["block"], [])

    def test_second_trade_ends_the_day_but_is_never_touched(self):
        st = fresh()
        daylock.evaluate(st, feed(10000, positions=[1], deals=[deal(1, "in")]), T0)
        out = daylock.evaluate(st, feed(10000, positions=[1, 2], deals=[deal(1, "in"), deal(2, "in", T0 + 5)]), T0 + 5)
        self.assertTrue(acct(st)["done"])
        self.assertEqual(acct(st)["done_kind"], "trades")
        self.assertEqual(out["block"], [])
        # both stay open, for hours
        out = daylock.evaluate(st, feed(10100, positions=[1, 2], deals=[deal(1, "in"), deal(2, "in", T0 + 5)]), T0 + 3600)
        self.assertEqual(out["block"], [])

    def test_two_trades_at_once_are_both_kept(self):
        st = fresh()
        out = daylock.evaluate(st, feed(10000, positions=[1, 2], deals=[deal(1, "in"), deal(2, "in")]), T0)
        self.assertEqual(out["block"], [])
        self.assertTrue(acct(st)["done"])

    def test_third_trade_is_blocked_right_away(self):
        st = fresh()
        two = [deal(1, "in"), deal(1, "out", profit=50), deal(2, "in"), deal(2, "out", profit=50)]
        daylock.evaluate(st, feed(10100, deals=two), T0)
        out = daylock.evaluate(st, feed(10100, positions=[3], deals=two + [deal(3, "in", T0 + 60)]), T0 + 61)
        self.assertEqual(out["block"], ["3"])
        self.assertEqual(len(acct(st)["trades"]), 2)  # a blocked trade doesn't count
        self.assertEqual(daylock.account_view(st)["blocked"], 1)

    def test_late_trade_is_never_closed(self):
        """If the helper missed it (Algo Trading off), the trade is left alone."""
        st = fresh()
        two = [deal(1, "in"), deal(1, "out"), deal(2, "in"), deal(2, "out")]
        daylock.evaluate(st, feed(10000, deals=two), T0)
        daylock.evaluate(st, feed(10000, positions=[3], deals=two + [deal(3, "in", T0 + 60)]), T0 + 60)
        out = daylock.evaluate(st, feed(10050, positions=[3], deals=two + [deal(3, "in", T0 + 60)]),
                               T0 + 60 + daylock.BLOCK_WINDOW + 1)
        self.assertEqual(out["block"], [])
        out = daylock.evaluate(st, feed(10080, positions=[3], deals=two + [deal(3, "in", T0 + 60)]), T0 + 600)
        self.assertEqual(out["block"], [])

    def test_target_hit_keeps_open_trade(self):
        st = fresh()
        out = daylock.evaluate(st, feed(10000, equity=10300, positions=[1], deals=[deal(1, "in")]), T0)
        self.assertEqual(acct(st)["done_kind"], "target")
        self.assertEqual(out["block"], [])
        out = daylock.evaluate(st, feed(10000, equity=10200, positions=[1], deals=[deal(1, "in")]), T0 + 30)
        self.assertEqual(out["block"], [])
        self.assertTrue(acct(st)["done"])  # done stays done

    def test_daily_loss(self):
        st = fresh()
        daylock.evaluate(st, feed(10000, equity=9800, positions=[1], deals=[deal(1, "in")]), T0)
        self.assertEqual(acct(st)["done_kind"], "maxloss")

    def test_restart_keeps_baseline(self):
        st = fresh()
        daylock.evaluate(st, feed(10250, deals=[deal(1, "in"), deal(1, "out", profit=250)]), T0)
        self.assertEqual(acct(st)["start"], 10000)

    def test_yesterdays_deals_ignored(self):
        st = fresh()
        daylock.evaluate(st, feed(10000, deals=[deal(1, "in", T0 - 86400), deal(2, "in", T0 - 86400)]), T0)
        self.assertEqual(acct(st)["trades"], [])
        self.assertFalse(acct(st)["done"])

    def test_accounts_are_separate(self):
        st = fresh()
        daylock.evaluate(st, feed(100000, deals=[deal(1, "in"), deal(2, "in")], login="trial"), T0)
        daylock.evaluate(st, feed(10000, login="real"), T0)
        self.assertTrue(acct(st, "trial")["done"])
        self.assertFalse(acct(st, "real")["done"])


class FtmoNumbers(unittest.TestCase):
    def test_room_left_like_ftmo(self):
        # their 10k 2-Step: day starts at 9,908.94, equity 9,902.80
        st = fresh()
        daylock.evaluate(st, feed(9908.94, equity=9902.80, positions=[1], deals=[deal(1, "in")]), T0)
        v = daylock.account_view(st)
        self.assertEqual(v["size"], 10000)
        daily, total = v["ftmo"]
        self.assertAlmostEqual(daily["left"], 9902.80 - (9908.94 - 500), places=2)  # ~ $494
        self.assertAlmostEqual(total["left"], 902.80, places=2)  # FTMO shows "Max permitted loss $902.80"
        self.assertTrue(daily["ok"] and total["ok"])

    def test_size_can_be_set(self):
        st = fresh({"account_size": 100000})
        daylock.evaluate(st, feed(10000), T0)
        self.assertEqual(daylock.account_view(st)["size"], 100000)

    def test_objectives(self):
        st = fresh()
        daylock.evaluate(st, feed(10000, equity=10120, positions=[1], deals=[deal(1, "in")]), T0)
        trades, target, loss = daylock.account_view(st)["objectives"]
        self.assertEqual((trades["value"], trades["left"]), ("1 of 2", 1))
        self.assertAlmostEqual(target["left"], 180)
        self.assertAlmostEqual(loss["left"], 320)


class Discipline(unittest.TestCase):
    def test_days_kept_vs_broken(self):
        day = 86400
        trades = [
            {"id": "1:a", "opened": T0 - 3 * day, "pnl": 300},
            {"id": "1:b", "opened": T0 - 3 * day, "pnl": -100},
            {"id": "1:c", "opened": T0 - 2 * day, "pnl": -200},
            {"id": "1:d", "opened": T0 - 2 * day, "pnl": -200},
            {"id": "1:e", "opened": T0 - 2 * day, "pnl": -100},
            {"id": "1:f", "opened": T0 - 1 * day, "pnl": 150},
            {"id": "1:g", "opened": T0, "pnl": 999},        # today: not finished, left out
            {"id": "2:h", "opened": T0 - day, "pnl": 5},      # other account
        ]
        d = daylock.discipline(trades, "1", 2, "2026-12-14")
        self.assertEqual((d["days"], d["kept"], d["broke"], d["streak"]), (3, 2, 1, 1))
        self.assertEqual((d["kept_pnl"], d["broke_pnl"], d["score"]), (350, -500, 67))


class GuardServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.patches = [mock.patch.object(guard, "DAY_PATH", d / "day.json"),
                        mock.patch.object(guard, "JOURNAL_PATH", d / "journal.json"),
                        mock.patch.object(guard, "RULES_PATH", d / "rules.json"),
                        mock.patch.object(guard, "ACCOUNTS_PATH", d / "accounts.json")]
        for p in self.patches:
            p.start()
        self.cfg = guard.load_config()
        self.cfg["mt5_common_files"] = str(d)
        self.g = guard.Guard(self.cfg)
        self.g.day = fresh()  # pin the day, so the tests pass on any date

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_helper_command(self):
        self.g.cfg["block_new_trades"] = True
        self.g.apply_feed(feed(10000, deals=[deal(1, "in"), deal(1, "out"), deal(2, "in"), deal(2, "out")]), T0)
        self.g.apply_feed(feed(10000, positions=[3], deals=[deal(3, "in", T0 + 9)]), T0 + 10)
        cmd = self.g.helper_command("1")
        self.assertTrue(cmd["done"])
        self.assertEqual(cmd["block"], ["3"])
        self.assertEqual(cmd["login"], "1")

    def test_warning_only_by_default(self):
        self.assertFalse(guard.load_config()["block_new_trades"])
        self.g.apply_feed(feed(10000, deals=[deal(1, "in"), deal(2, "in")]), T0)
        self.g.apply_feed(feed(10000, positions=[3], deals=[deal(3, "in", T0 + 9)]), T0 + 10)
        cmd = self.g.helper_command("1")
        self.assertEqual(cmd["block"], ["3"])   # the helper warns about it once
        self.assertFalse(cmd["block_on"])       # and closes nothing

    def test_loop_writes_command_and_never_closes_apps(self):
        loop = guard.Loop(self.g, self.cfg)
        self.assertFalse(hasattr(guard, "kill"))
        self.assertFalse(hasattr(guard, "close_apps"))
        self.g.apply_feed(feed(10000), T0)
        with mock.patch("webbrowser.open") as web:
            loop.tick(T0)
        web.assert_not_called()
        self.assertTrue((loop.dir / "command_1.json").exists())

    def test_two_mt5_windows_at_once(self):
        """Two accounts open at the same time: each has its own files and numbers."""
        import json
        import time as _t
        loop = guard.Loop(self.g, self.cfg)
        loop.dir.mkdir(parents=True, exist_ok=True)
        now = _t.time()
        self.g.day = fresh(now=now)
        two = [deal(1, "in", now), deal(2, "in", now)]
        (loop.dir / "feed_111.json").write_text(json.dumps(feed(10000, equity=9950, deals=two, login="111")))
        (loop.dir / "feed_222.json").write_text(json.dumps(feed(100000, equity=100500, login="222")))
        loop.tick(now)
        cmd1 = json.loads((loop.dir / "command_111.json").read_text())
        cmd2 = json.loads((loop.dir / "command_222.json").read_text())
        self.assertTrue(cmd1["done"])        # 2 trades on account 111
        self.assertFalse(cmd2["done"])       # account 222 is not touched by that
        a = self.g.snapshot("222")
        self.assertEqual((a["account"]["login"], a["account"]["size"], a["account"]["profit"]), ("222", 100000, 500))
        self.assertEqual(self.g.snapshot("111")["account"]["size"], 10000)
        self.assertEqual({x["login"] for x in a["accounts"]}, {"111", "222"})
        self.assertTrue(all(x["connected"] for x in a["accounts"]))

    def test_api(self):
        srv = guard.Server(("127.0.0.1", 0), guard.make_handler(self.g, self.cfg))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            import json
            s = json.loads(urllib.request.urlopen(base + "/api/status").read())
            self.assertIn("rules", s)
            req = urllib.request.Request(base + "/api/rules", data=b'{"max_trades_per_day": 3}', method="POST")
            s = json.loads(urllib.request.urlopen(req).read())
            self.assertEqual(s["tomorrow_rules"]["max_trades_per_day"], 3)
            self.g.apply_feed(feed(100000, login="7"), T0)
            req = urllib.request.Request(base + "/api/account", data=b'{"login": "7", "size": 50000, "daily_pct": 3}', method="POST")
            s = json.loads(urllib.request.urlopen(req).read())
            self.assertEqual((s["account"]["size"], s["account"]["daily_pct"]), (50000, 3.0))
            self.assertEqual(s["account"]["ftmo"][0]["floor"], 100000 - 1500)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(urllib.request.Request(base + "/api/unlock", data=b"{}", method="POST"))
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(urllib.request.Request(base + "/api/pass", data=b"{}", method="POST"))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_second_guard_cannot_take_the_port(self):
        from http.server import BaseHTTPRequestHandler
        first = guard.Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
        try:
            with self.assertRaises(OSError):
                guard.Server(("127.0.0.1", first.server_address[1]), BaseHTTPRequestHandler)
        finally:
            first.server_close()


def hdeal(pos, entry, t, profit=0.0, risk=0.0, side="buy", vol=0.5, price=1.1, sl=1.09):
    d = {"pos": str(pos), "entry": entry, "t": t, "profit": profit, "symbol": "EURUSD",
         "side": side if entry == "in" else ("sell" if side == "buy" else "buy"), "vol": vol, "price": price, "sl": sl}
    if entry == "in":
        d["risk"] = risk
    return d


if __name__ == "__main__":
    unittest.main()
