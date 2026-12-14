# Run: python3 -m unittest discover -s tests
import sys
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "blocker"))
import daylock  # noqa: E402
import guard  # noqa: E402

T0 = datetime(2026, 12, 11, 15, 0).timestamp()  # Friday 15:00 local


def fresh(rules=None, now=T0):
    state, _ = daylock.roll(None, rules or {}, datetime.fromtimestamp(now), now)
    return state


def feed(balance, equity=None, positions=(), deals=(), login="1"):
    return {"login": login, "balance": balance, "equity": balance if equity is None else equity,
            "positions": list(positions), "deals": list(deals)}


def won(pct, start=10000):
    """Feed for a day where one closed trade made `pct` percent."""
    p = start * pct / 100
    return feed(start + p, deals=[deal(1, "in"), deal(1, "out", profit=p)])


def deal(pos, entry, t=T0, profit=0.0):
    return {"pos": str(pos), "entry": entry, "t": t, "profit": profit}


class DayRoll(unittest.TestCase):
    def test_day_starts_at_0500(self):
        key, start, nxt = daylock.day_bounds(datetime(2026, 12, 12, 3, 0), "05:00")
        self.assertEqual(key, "2026-12-11")  # 3 AM still belongs to yesterday
        self.assertEqual(start, datetime(2026, 12, 11, 5, 0))
        self.assertEqual(nxt, datetime(2026, 12, 12, 5, 0))

    def test_lock_survives_until_next_day_only(self):
        s = fresh()
        daylock.evaluate(s, won(3), T0)
        self.assertTrue(s["locked"])
        s, rolled = daylock.roll(s, {}, datetime(2026, 12, 12, 4, 59), datetime(2026, 12, 12, 4, 59).timestamp())
        self.assertFalse(rolled)
        self.assertTrue(s["locked"])
        t = datetime(2026, 12, 12, 5, 0)
        s, rolled = daylock.roll(s, {}, t, t.timestamp())
        self.assertTrue(rolled)
        self.assertFalse(s["locked"])

    def test_rule_edits_wait_for_tomorrow(self):
        s = fresh()
        s2, rolled = daylock.roll(s, {"daily_target_pct": 10}, datetime.fromtimestamp(T0 + 60), T0 + 60)
        self.assertFalse(rolled)
        self.assertEqual(s2["rules"]["daily_target_pct"], 3.0)
        daylock.evaluate(s2, won(3), T0 + 60)
        self.assertTrue(s2["locked"])

    def test_rules_cannot_be_switched_off(self):
        r = daylock.clean_rules({"daily_target_pct": 0, "max_trades_per_day": 999, "giveback_share": 1})
        self.assertEqual(r["daily_target_pct"], 0.1)
        self.assertEqual(r["max_trades_per_day"], 10)
        self.assertEqual(r["giveback_share"], 0.9)


class Locks(unittest.TestCase):
    def test_target_on_equity(self):
        s = fresh()
        daylock.evaluate(s, feed(10000, 10250, positions=[7], deals=[deal(7, "in")]), T0)
        self.assertFalse(s["locked"])
        out = daylock.evaluate(s, feed(10000, 10301, positions=[7], deals=[deal(7, "in")]), T0 + 5)
        self.assertTrue(s["locked"])
        self.assertEqual(s["lock_kind"], "target")
        self.assertEqual(out["keep"], [])  # helper closes everything to keep the profit

    def test_lock_is_sticky(self):
        s = fresh()
        daylock.evaluate(s, won(3), T0)
        daylock.evaluate(s, won(-2.5), T0 + 5)
        self.assertTrue(s["locked"])
        self.assertEqual(s["lock_kind"], "target")

    def test_giveback(self):
        s = fresh()
        # closed +1.6%, then the next trade floats back to +0.8% -> half given back
        daylock.evaluate(s, feed(10160, deals=[deal(1, "in"), deal(1, "out", profit=160)]), T0)
        self.assertEqual(round(s["peak_pct"], 2), 1.6)
        d = [deal(1, "in"), deal(1, "out", profit=160), deal(2, "in", T0 + 60)]
        daylock.evaluate(s, feed(10160, 10085, positions=[2], deals=d), T0 + 70)
        self.assertFalse(s["locked"])
        daylock.evaluate(s, feed(10160, 10079, positions=[2], deals=d), T0 + 80)
        self.assertTrue(s["locked"])
        self.assertEqual(s["lock_kind"], "giveback")

    def test_giveback_not_armed_below_1pct(self):
        s = fresh()
        daylock.evaluate(s, feed(10050, deals=[deal(1, "in"), deal(1, "out", profit=50)]), T0)
        daylock.evaluate(s, feed(10050, 10000, positions=[2], deals=[deal(2, "in")]), T0 + 5)
        self.assertFalse(s["locked"])

    def test_max_loss(self):
        s = fresh()
        daylock.evaluate(s, feed(10000, 9799, positions=[1], deals=[deal(1, "in")]), T0)
        self.assertEqual(s["lock_kind"], "maxloss")

    def test_two_trades_then_enough(self):
        s = fresh()
        d = [deal(1, "in"), deal(1, "out", profit=-20)]
        daylock.evaluate(s, feed(9980, deals=d), T0)
        self.assertFalse(s["locked"])
        d += [deal(2, "in", T0 + 60)]
        out = daylock.evaluate(s, feed(9980, positions=[2], deals=d), T0 + 61)
        self.assertFalse(s["locked"])  # trade 2 stays manageable
        self.assertEqual(out["keep"], ["2"])
        d += [deal(2, "out", T0 + 120, profit=40)]
        daylock.evaluate(s, feed(10020, deals=d), T0 + 121)
        self.assertTrue(s["locked"])
        self.assertEqual(daylock.public(s)["headline"], "Enough!")

    def test_third_trade_is_not_kept(self):
        s = fresh()
        d = [deal(1, "in"), deal(2, "in", T0 + 1), deal(3, "in", T0 + 2)]
        out = daylock.evaluate(s, feed(10000, positions=[2, 3], deals=d[:1] + d[1:]), T0 + 3)
        self.assertEqual(out["keep"], ["2"])

    def test_restart_keeps_baseline(self):
        # guard starts late: balance already includes +250 from today
        s = fresh()
        daylock.evaluate(s, feed(10250, deals=[deal(1, "in"), deal(1, "out", profit=250)]), T0)
        self.assertAlmostEqual(s["accounts"]["1"]["start"], 10000)
        self.assertAlmostEqual(s["pnl_pct"], 2.5)

    def test_yesterdays_deals_ignored(self):
        s = fresh()
        daylock.evaluate(s, feed(10000, deals=[deal(1, "in", T0 - 86400), deal(2, "in", T0 - 86400)]), T0)
        self.assertEqual(len(s["trades"]), 0)
        self.assertFalse(s["locked"])


class Enforce(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmpdir = tempfile.TemporaryDirectory()
        d = Path(self.tmpdir.name)
        self.patches = [
            mock.patch.object(guard, "DAY_PATH", d / "day.json"),
            mock.patch.object(guard, "PASS_PATH", d / "pass.json"),
            mock.patch.object(guard, "RULES_PATH", d / "rules.json"),
            mock.patch.object(guard, "JOURNAL_PATH", d / "journal.json"),
            mock.patch.object(guard, "SHOTS_DIR", d / "shots"),
            mock.patch.object(guard, "OS", "windows"),
            mock.patch.object(guard.webbrowser, "open"),
        ]
        for p in self.patches:
            p.start()
        self.cfg = guard.load_config()
        self.cfg["mt5_common_files"] = str(d / "mt5")
        with mock.patch.object(guard.time, "time", return_value=T0 - 3600):
            self.g = guard.Guard(self.cfg)
        self.g.day = None
        self.g.roll(T0)  # the tests' trading day, not the real one
        self.e = guard.Enforcer(self.g, self.cfg, dry_run=True)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmpdir.cleanup()

    def run_tick(self, running, now):
        with mock.patch.object(guard, "running_processes", return_value=set(running)):
            return self.e.tick(now)

    def test_mt5_without_helper_is_closed_after_grace(self):
        self.g.set_pass({"allowed": True, "until": (T0 + 3600) * 1000})
        with mock.patch.object(guard.time, "time", return_value=T0):
            why, killed = self.run_tick({"terminal64.exe"}, T0)
            self.assertEqual(killed, [])
        with mock.patch.object(guard.time, "time", return_value=T0 + 91):
            why, killed = self.run_tick({"terminal64.exe"}, T0 + 91)
        self.assertIn("helper", why)
        self.assertEqual(killed, ["terminal64.exe"])

    def test_locked_day_waits_for_flatten_then_closes_mt5(self):
        self.g.set_pass({"allowed": True, "until": (T0 + 3600) * 1000})
        with mock.patch.object(guard.time, "time", return_value=T0):
            self.g.apply_feed(feed(10000, 10310, positions=[5], deals=[deal(5, "in")]), T0)
            cmd = self.g.helper_command()
            self.assertTrue(cmd["locked"])
            why, killed = self.run_tick({"terminal64.exe"}, T0)
            self.assertIn("Enough!", why)
            self.assertEqual(killed, [])  # give the helper time to close the trade
            self.g.apply_feed(feed(10310, deals=[deal(5, "in"), deal(5, "out", profit=310)]), T0 + 1)
            why, killed = self.run_tick({"terminal64.exe"}, T0 + 2)
        self.assertEqual(killed, ["terminal64.exe"])

    def test_mt5_start_opens_one_tab_even_when_blocked(self):
        self.e.open_dashboard_with_mt5 = True  # background mode
        with mock.patch.object(guard.time, "time", return_value=T0):
            why, killed = self.run_tick({"terminal64.exe"}, T0)  # no check-in, but MT5 just opened
        self.assertEqual(killed, [])  # the helper gets time to report open trades
        with mock.patch.object(guard.time, "time", return_value=T0 + 31):
            why, killed = self.run_tick({"terminal64.exe"}, T0 + 31)
        self.assertEqual(killed, ["terminal64.exe"])
        self.assertEqual(guard.webbrowser.open.call_count, 1)
        with mock.patch.object(guard.time, "time", return_value=T0 + 33):
            self.run_tick(set(), T0 + 33)
            self.run_tick({"terminal64.exe"}, T0 + 35)  # reopened right away
        self.assertEqual(guard.webbrowser.open.call_count, 1)

    def test_no_new_tab_when_dashboard_already_open(self):
        self.e.open_dashboard_with_mt5 = True
        self.g.page_seen_at = T0 - 5
        with mock.patch.object(guard.time, "time", return_value=T0):
            self.run_tick({"terminal64.exe"}, T0)
        guard.webbrowser.open.assert_not_called()

    def test_no_api_unlocks(self):
        with mock.patch.object(guard.time, "time", return_value=T0):
            self.g.apply_feed(won(3), T0)
        guard.save_rules({"daily_target_pct": 20})
        self.g.set_pass({"allowed": True, "until": 9e15})
        self.g.roll(T0 + 10)
        self.assertTrue(self.g.snapshot()["locked"])
        self.assertEqual(self.g.snapshot()["tomorrow_rules"]["daily_target_pct"], 20)


    def test_untagged_trade_blocks_next_trade(self):
        self.g.set_pass({"allowed": True, "until": (T0 + 3600) * 1000})
        hist = {"login": "1", "deals": [
            hdeal(7, "in", T0 + 10, risk=100), hdeal(7, "out", T0 + 600, profit=150)]}
        with mock.patch.object(guard.time, "time", return_value=T0 + 700):
            self.g.apply_feed(feed(10150, deals=[deal(7, "in", T0 + 10), deal(7, "out", T0 + 600, 150)]), T0 + 700)
            self.g.apply_history(hist)
            why, killed = self.run_tick({"terminal64.exe"}, T0 + 700)
        self.assertIn("Save notes", why)
        self.assertEqual(killed, ["terminal64.exe"])
        self.g.journal_tag({"id": "1:7", "setup": "Break and retest"})
        with mock.patch.object(guard.time, "time", return_value=T0 + 710):
            self.g.apply_feed(feed(10150, deals=[deal(7, "in", T0 + 10), deal(7, "out", T0 + 600, 150)]), T0 + 710)
            why, killed = self.run_tick({"terminal64.exe"}, T0 + 710)
        self.assertIsNone(why)
        r = self.g.journal_public()["trades"][0]
        self.assertEqual(r["r"], 1.5)

    def test_rule_breaker_goes_to_helper_close_list(self):
        info = [{"id": "9", "symbol": "EURUSD", "sl": 0, "risk": 0}]
        self.g.apply_feed(dict(feed(10000, positions=[9], deals=[deal(9, "in")]), pos_info=info), T0)
        self.assertEqual(self.g.helper_command()["close"], [])
        self.g.apply_feed(dict(feed(10000, positions=[9], deals=[deal(9, "in")]), pos_info=info), T0 + 21)
        cmd = self.g.helper_command()
        self.assertEqual(cmd["close"], ["9"])
        self.assertNotIn("9", cmd["keep"])
        self.assertIn("no stop loss", self.g.snapshot()["risk_closes"][0])


def hdeal(pos, entry, t, profit=0.0, risk=0.0, side="buy", vol=0.5, price=1.1, sl=1.09):
    d = {"pos": str(pos), "entry": entry, "t": t, "profit": profit, "symbol": "EURUSD",
         "side": side if entry == "in" else ("sell" if side == "buy" else "buy"), "vol": vol, "price": price, "sl": sl}
    if entry == "in":
        d["risk"] = risk
    return d


class SingleGuard(unittest.TestCase):
    def test_second_guard_cannot_take_the_port(self):
        from http.server import BaseHTTPRequestHandler
        first = guard.Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
        try:
            with self.assertRaises(OSError):
                guard.Server(("127.0.0.1", first.server_address[1]), BaseHTTPRequestHandler)
        finally:
            first.server_close()

    def test_open_dashboard_tab_is_noticed(self):
        import tempfile, urllib.request
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(guard, "PASS_PATH", Path(d) / "pass.json"), \
                mock.patch.object(guard, "DAY_PATH", Path(d) / "day.json"), \
                mock.patch.object(guard, "JOURNAL_PATH", Path(d) / "journal.json"):
            cfg = guard.load_config()
            g = guard.Guard(cfg)
            srv = guard.Server(("127.0.0.1", 0), guard.make_handler(g, cfg))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/api/pass",
                                             data=b'{"allowed": false}', method="POST")
                urllib.request.urlopen(req).read()
            finally:
                srv.shutdown()
                srv.server_close()
            self.assertGreater(g.page_seen_at, 0)

if __name__ == "__main__":
    unittest.main()
