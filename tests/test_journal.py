# Run: python3 -m unittest discover -s tests
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "blocker"))
import daylock  # noqa: E402
import journal  # noqa: E402
from test_guard import hdeal  # noqa: E402

MON = datetime(2026, 12, 7, 15, 0).timestamp()   # Monday 15:00 local, week 50
DAY = 86400


def store_with(*trades, since=0):
    s = journal.empty_store(now=since)
    journal.merge(s, {"login": "1", "deals": [d for t in trades for d in t]})
    return s


def trade(pos, t, pnl, risk=100.0, vol=0.5):
    return [hdeal(pos, "in", t, risk=risk, vol=vol), hdeal(pos, "out", t + 600, profit=pnl, vol=vol)]


class TradeLog(unittest.TestCase):
    def test_closed_trade_and_r(self):
        s = store_with(trade(1, MON, 250))
        v = journal.public(s)["trades"][0]
        self.assertEqual((v["symbol"], v["side"], v["pnl"], v["r"]), ("EURUSD", "buy", 250.0, 2.5))

    def test_open_and_partly_closed_are_skipped(self):
        part = [hdeal(2, "in", MON, vol=1.0), hdeal(2, "out", MON + 60, vol=0.5, profit=20)]
        s = store_with(part, [hdeal(3, "in", MON)])
        self.assertEqual(journal.public(s)["total"], 0)
        journal.merge(s, {"login": "1", "deals": part + [hdeal(2, "out", MON + 120, vol=0.5, profit=30)]})
        self.assertEqual(journal.public(s)["trades"][0]["pnl"], 50.0)

    def test_stop_set_after_market_order_is_used_for_r(self):
        s = journal.empty_store(now=0)
        journal.note_open_risk(s, "1", [{"id": "4", "risk": 0}])
        journal.note_open_risk(s, "1", [{"id": "4", "risk": 80}])
        journal.note_open_risk(s, "1", [{"id": "4", "risk": 0.0}])   # moved to breakeven later
        journal.merge(s, {"login": "1", "deals": trade(4, MON, -80, risk=0)})
        self.assertEqual(journal.public(s)["trades"][0]["r"], -1.0)

    def test_no_stop_means_unknown_r_until_typed(self):
        s = store_with(trade(5, MON, -50, risk=0))
        self.assertIsNone(journal.public(s)["trades"][0]["r"])
        journal.tag(s, {"id": "1:5", "setup": "Trend pullback", "risk": 100})
        self.assertEqual(journal.public(s)["trades"][0]["r"], -0.5)

    def test_tags_survive_new_history(self):
        s = store_with(trade(1, MON, 100))
        journal.tag(s, {"id": "1:1", "setup": "My new setup", "mistakes": ["Closed too early"], "notes": "ok"})
        journal.merge(s, {"login": "1", "deals": trade(1, MON, 100)})
        t = s["trades"]["1:1"]
        self.assertEqual((t["setup"], t["mistakes"], t["tagged"]), ("My new setup", ["Closed too early"], True))
        self.assertIn("My new setup", s["setups"])

    def test_setup_required(self):
        s = store_with(trade(1, MON, 100))
        with self.assertRaises(ValueError):
            journal.tag(s, {"id": "1:1", "setup": " "})

    def test_only_new_trades_must_be_tagged(self):
        s = store_with(trade(1, MON, 100), trade(2, MON + DAY, 100), since=MON + 3600)
        self.assertEqual(journal.untagged(s), 1)   # old history doesn't block you


class Stats(unittest.TestCase):
    def test_expectancy_by_setup_and_mistake(self):
        s = store_with(trade(1, MON, 200), trade(2, MON + 1, -100), trade(3, MON + 2, -100), trade(4, MON + 3, 300))
        journal.tag(s, {"id": "1:1", "setup": "A"})
        journal.tag(s, {"id": "1:2", "setup": "A"})
        journal.tag(s, {"id": "1:3", "setup": "B", "mistakes": ["Revenge trade or chasing price"]})
        journal.tag(s, {"id": "1:4", "setup": "B"})
        st = journal.public(s)["stats"]
        by = {g["name"]: g for g in st["by_setup"]}
        self.assertEqual(by["A"]["avg_r"], 0.5)
        self.assertEqual(by["A"]["win_rate"], 50.0)
        self.assertEqual(by["B"]["profit_factor"], 3.0)
        mis = {g["name"]: g for g in st["by_mistake"]}
        self.assertEqual(mis["Revenge trade or chasing price"]["avg_r"], -1.0)
        self.assertEqual(mis["No mistakes"]["trades"], 3)
        self.assertEqual(st["overall"]["avg_r"], 0.75)
        self.assertFalse(st["overall"]["trust"])

    def test_sessions(self):
        from datetime import timezone
        at = lambda h: datetime(2026, 12, 7, h, 30, tzinfo=timezone.utc).timestamp()
        self.assertEqual(journal.session_of(at(2)), "Asia")
        self.assertEqual(journal.session_of(at(8)), "London")
        self.assertEqual(journal.session_of(at(13)), "London + New York")
        self.assertEqual(journal.session_of(at(17)), "New York")
        self.assertEqual(journal.session_of(at(23)), "Asia")


class WeeklyReview(unittest.TestCase):
    def good(self):
        return {"worked": "Range edge rejections at London open.", "mistake": "Took a revenge trade after a loss.",
                "focus": "Walk away for 30 minutes after any loss."}

    def test_monday_blocked_until_last_week_reviewed(self):
        s = store_with(trade(1, MON, 100))
        journal.tag(s, {"id": "1:1", "setup": "A"})
        self.assertIsNone(journal.review_due(s, "2026-12-09"))          # same week
        self.assertEqual(journal.review_due(s, "2026-12-14"), "2026-W50")  # next Monday
        journal.save_review(s, "2026-12-14", self.good())
        self.assertIsNone(journal.review_due(s, "2026-12-14"))
        self.assertEqual(journal.current_focus(s, "2026-12-16"), "Walk away for 30 minutes after any loss.")

    def test_weekend_review_counts_for_monday(self):
        s = store_with(trade(1, MON, 100))
        journal.tag(s, {"id": "1:1", "setup": "A"})
        journal.save_review(s, "2026-12-12", self.good())   # Saturday
        self.assertIsNone(journal.review_due(s, "2026-12-14"))

    def test_no_trades_no_review(self):
        s = journal.empty_store(now=0)
        self.assertIsNone(journal.review_due(s, "2026-12-14"))

    def test_history_from_before_install_never_blocks(self):
        s = store_with(trade(1, MON, 100), since=MON + 7 * DAY)
        self.assertIsNone(journal.review_due(s, "2026-12-14"))

    def test_review_needs_real_answers_and_tagged_trades(self):
        s = store_with(trade(1, MON, 100))
        with self.assertRaises(ValueError):
            journal.save_review(s, "2026-12-14", self.good())        # trade untagged
        journal.tag(s, {"id": "1:1", "setup": "A"})
        with self.assertRaises(ValueError):
            journal.save_review(s, "2026-12-14", dict(self.good(), focus="ok"))

    def test_late_night_trade_belongs_to_previous_trading_day(self):
        sat_2am = datetime(2026, 12, 12, 2, 0).timestamp()
        self.assertEqual(journal.trade_day(sat_2am), "2026-12-11")


class RiskRule(unittest.TestCase):
    def day(self, **rules):
        st, _ = daylock.roll(None, rules, datetime.fromtimestamp(MON), MON)
        return st

    def run_feed(self, st, info, now):
        return daylock.evaluate(st, {"login": "1", "balance": 10000, "equity": 10000, "positions": [p["id"] for p in info],
                                     "pos_info": info, "deals": [{"pos": p["id"], "entry": "in", "t": MON, "profit": 0} for p in info]}, now)

    def test_grace_then_close_without_stop(self):
        st = self.day()
        info = [{"id": "1", "symbol": "XAUUSD", "sl": 0, "risk": 0}]
        self.assertEqual(self.run_feed(st, info, MON)["close"], [])
        self.assertEqual(self.run_feed(st, info, MON + 19)["close"], [])
        self.assertEqual(self.run_feed(st, info, MON + 20)["close"], ["1"])

    def test_stop_added_in_time_is_fine(self):
        st = self.day()
        self.run_feed(st, [{"id": "1", "sl": 0, "risk": 0}], MON)
        self.assertEqual(self.run_feed(st, [{"id": "1", "sl": 1.1, "risk": 95}], MON + 30)["close"], [])

    def test_too_much_risk(self):
        st = self.day()
        self.run_feed(st, [{"id": "1", "sl": 1.1, "risk": 104}], MON)
        self.assertEqual(self.run_feed(st, [{"id": "1", "sl": 1.1, "risk": 104}], MON + 30)["close"], [])  # 1.04%: spread
        st = self.day()
        self.run_feed(st, [{"id": "2", "sl": 1.1, "risk": 150}], MON)
        out = self.run_feed(st, [{"id": "2", "sl": 1.1, "risk": 150}], MON + 30)
        self.assertEqual(out["close"], ["2"])
        self.assertIn("1.50%", st["risk_closes"][0]["why"])

    def test_stop_in_profit_is_fine(self):
        st = self.day()
        self.run_feed(st, [{"id": "1", "sl": 1.1, "risk": -40}], MON)
        self.assertEqual(self.run_feed(st, [{"id": "1", "sl": 1.1, "risk": -40}], MON + 60)["close"], [])

    def test_risk_rule_bounds(self):
        r = daylock.clean_rules({"max_risk_pct": 50, "stop_grace_seconds": 0})
        self.assertEqual((r["max_risk_pct"], r["stop_grace_seconds"]), (5.0, 5))


if __name__ == "__main__":
    unittest.main()
