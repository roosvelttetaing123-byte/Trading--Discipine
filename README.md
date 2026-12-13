# 🛡️ Trading Discipline

A discipline coach for price-action traders. It stands between you and your
trading platform (built for MT5, including FTMO) and only lets you trade when:

1. **Your head is right.** An emotional check-in (sleep, confidence, calm, feelings like revenge or FOMO) must pass first. Fail it and you cool down for an hour.
2. **The setup is real.** Every trade goes through a price-action checklist: higher-timeframe trend, key level, closed confirmation candle, stop beyond structure, minimum R:R, max risk, news, "is this in my plan?".
3. **The day isn't done.** The desktop guard reads your real balance and equity from MT5 and locks you out until tomorrow (05:00) when:
   - **Target hit:** equity reaches **+3%** today. The MT5 helper closes your trades so the profit is kept, then MT5 is closed.
   - **Giving it back:** once you've closed **+1%** or more, you fall back to half of your best. Example: best +2.4%, lock at +1.2%.
   - **Max daily loss:** equity at **-2%**.
   - **2 trades taken:** *Enough!* Your second trade stays open so you can manage it; once it's closed, you're locked. A 3rd trade is closed the moment it opens.

**There is no unlock and no same-day override.** The lock lives in the guard on your PC, not in the browser, so clearing the browser or restarting the guard doesn't reset it. Rule changes (in Settings or `blocker/rules.json`) only apply from the next day.

Market sessions (London, New York) are **recommendations only**. You can trade at any hour; the app just tells you when you're outside them.

---

## What can actually be blocked (honest version)

| Device | What works | How |
|---|---|---|
| **Windows / Mac PC** | ✅ Real blocking. MT4, MT5, TradingView desktop and cTrader get closed automatically when you're not allowed to trade. Optional: block TradingView / MetaTrader web too. | `blocker/guard.py` (this repo) |
| **Android** | ⚠️ A web app cannot close other apps. Use the app for the checklist and limits, plus Android's own **Digital Wellbeing → Focus mode** on a schedule (outside your sessions) with MT4/MT5/TradingView selected. | Manual setup, 2 minutes |
| **iPhone** | ⚠️ Same limit. Use **Settings → Screen Time → Downtime** scheduled outside your sessions, and don't allow MT4/MT5/TradingView during downtime. Ask someone else to set the Screen Time passcode for real discipline. | Manual setup, 2 minutes |

A true Android blocker would need a native app with Accessibility permission. That can be added later if the desktop version works well for you.

---

## Setup with FTMO MT5 on Windows (recommended)

1. Install **Python 3.8+** from [python.org](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. Download this repo (green **Code** button → **Download ZIP**) and unzip it somewhere permanent, e.g. `Documents\trading-discipline`.
3. **Install the MT5 helper:** in MT5, **File → Open Data Folder**, go to `MQL5\Experts`, and copy `mt5\TradingDiscipline.mq5` there. Back in MT5, right-click **Expert Advisors** in the Navigator → **Refresh**, then drag **TradingDiscipline** onto any one chart. Turn on **Algo Trading** (the toolbar button) so it can close trades when you're locked. It never opens trades.
4. **Make it start with MT5:** double-click `blocker\install-autostart-windows.bat` once. The guard now runs silently in the background, restarts itself within a minute if closed, and opens the dashboard by itself whenever you start MT5.
5. On the dashboard (**http://127.0.0.1:8765**), do your **Check-in**. MT5 stays open while the check-in is valid.

If MT5 runs without the helper reporting for 90 seconds, the guard closes MT5 (it can't protect you if it can't see your trades).

Your day's start balance is worked out from MT5 itself (balance minus today's closed P&L), so starting late or restarting the guard doesn't move the baseline. Deposits and withdrawals aren't counted as profit.

## Setup on your PC (other platforms)

You need **Python 3.8 or newer**. Windows: install from [python.org](https://www.python.org/downloads/) and tick "Add python.exe to PATH". Mac: Python 3 is usually already there (`python3 --version`).

1. Download this repo: green **Code** button → **Download ZIP**, then unzip it somewhere permanent (e.g. `Documents\trading-discipline`).
2. Start the blocker:
   - **Windows:** double-click `blocker\start-windows.bat`
   - **Mac:** double-click `blocker/start-mac.command` (first time: right-click → Open)
3. Your browser opens the dashboard at **http://127.0.0.1:8765**. Keep the console window open (you can minimise it).
4. In **Settings**, check your sessions and limits. Then on **Today**, enter your starting balance and do your **Check-in**.

**Start it automatically with your computer:**
- Windows: press `Win + R`, type `shell:startup`, press Enter, and put a shortcut to `start-windows.bat` in that folder.
- Mac: System Settings → General → Login Items → add `start-mac.command`.

### How the blocker decides

The guard checks every 2 seconds. It closes your trading apps when:

- **the day is locked** (target, give-back, max loss, 2 trades). It first gives the MT5 helper up to 30 seconds to close your positions, then closes MT5, and keeps closing it if you reopen it until 05:00;
- **MT5 runs without the helper** for 90 seconds;
- **your check-in isn't valid** (none yet, failed, or expired). Open MT5 positions stay manageable in that case.

### Which apps get closed

Edit `blocker/config.json` → `apps`. Defaults:

- Windows: `terminal64.exe` (MT5), `terminal.exe` (MT4), `TradingView.exe`, `cTrader.exe`, `NinjaTrader.exe`
- Mac: `MetaTrader 5`, `MetaTrader 4`, `TradingView`, `cTrader`

Not sure of your app's name? Windows: open Task Manager → Details tab while it runs. Mac: Activity Monitor.

### Blocking trading websites too (optional)

Set `"block_websites": true` in `blocker/config.json` and run the blocker **as Administrator** (Windows: right-click `start-windows.bat` → Run as administrator) or with `sudo` on Mac. It adds the sites in `websites` to your hosts file while you're locked. Browsers can cache for a minute or two. To remove the block completely: `python guard.py --unblock-sites` (as admin).

### Test it safely

`python guard.py --dry-run` logs what it *would* close without closing anything.

---

## Using it on your phone

The app works on phones as an installable web app (checklist, check-in, limits, journal). Two ways to open it:

- **Same Wi-Fi as your PC:** start the blocker with `python guard.py --lan`, then open `http://<your-PC-IP>:8765` on the phone. (Your phone keeps its own journal; the PC's blocker follows the PC's dashboard.)
- **Anywhere:** host the `web/` folder with GitHub Pages (Settings → Pages → Deploy from branch → `main`, folder `/web`; needs a public repo on a free GitHub plan) or drag the `web` folder onto [Netlify Drop](https://app.netlify.com/drop). Open the link on your phone → browser menu → **Add to Home Screen**.

Then set up Focus mode / Screen Time as in the table above so the phone apps are blocked outside your sessions.

---

## Trade log, stats and weekly review

Discipline keeps the account alive. The trade log shows you **where your edge is**.

* **Every closed MT5 trade is logged automatically** (the helper sends the last 90 days). You don't type prices or results.
* **Tag each trade:** pick the setup, tick any mistakes, add a note and a screenshot (choose a file, or paste with Ctrl+V) or a TradingView link.
* **Journal first:** after a trade closes, MT5 stays closed until you tag it. Trades from before you installed this don't count, so old history never blocks you.
* **Results in R:** the result divided by the money you risked at your stop. If you set your stop right after a market order, the guard catches it within seconds. A trade that never had a stop has no R; you can type the risk by hand.
* **Your edge:** win rate, average R per trade (expectancy), profit factor and money, split by setup, mistake, pair and session. Fewer than 20 trades in a group is marked *(few)*: a hint, not proof.
* **Weekly review:** from Saturday you can review the week that is ending. On Monday (the first trading day of the week), MT5 stays closed until last week is reviewed: what worked, your most costly mistake, and one focus for the new week, which then shows on Today all week. No trades last week means nothing to review.

## Stop loss and max risk (hard rule)

Every trade needs a stop loss within **20 seconds** of opening (time to set it after a market order), and may risk at most **1 %** of the day's starting balance at the stop (5 % tolerance for spread and rounding). Otherwise the MT5 helper closes it. The max risk follows **Max risk per trade** in Settings (from the next day). A stop moved to break-even or into profit is fine.

## Default rules (change in Settings, applies next day)

| Rule | Default |
|---|---|
| Recommended sessions (advice only) | London 08:00–12:00 London time (15:00–19:00 Phnom Penh in winter), New York 08:30–12:00 NY time (20:30–00:00 Phnom Penh in winter). Tokyo available but off. |
| Daily profit target (hard lock, trades closed) | +3 % |
| Give-back lock | arms at +1 % closed, locks after giving back half of your best |
| Max daily loss (hard lock) | 2 % |
| Max trades per day (hard lock) | 2 |
| New day starts | 05:00 your time |
| Max risk per trade (hard rule, enforced in MT5) | 1 %, stop loss required within 20 s |
| Minimum R:R | 1:2 |
| Stop after losses in a row | 2 |
| Check-in: min confidence / calm | 6 / 10 each |
| Check-in valid for | 3 hours |
| Cool-down after failed check-in | 60 minutes |

Session times are stored in the market's own time zone, so London and New York daylight-saving changes are handled for you. The app always shows them in your local time.

**Red-flag feelings** that fail the check-in: wanting to win back a loss, angry, FOMO, euphoric / "can't lose", needing money from today. Poor sleep also fails it.

---

## Your data

The day's locks, MT5 numbers, trade log, reviews and screenshots are kept by the guard in `blocker/data/` on your PC (back up that folder). The journal and check-ins are stored in your browser (localStorage) on that device. Nothing is sent anywhere except to the blocker on your own computer. Use **Journal → Export** to back it up.

## Honest limits

Once a day is locked there is nothing in the app that unlocks it. Someone determined could still uninstall the autostart task, delete `blocker/data/`, or remove the helper and reinstall MT5. The point is that every one of those takes deliberate minutes, not one click in a weak moment. It works because it adds friction and makes you answer honestly at the moment you're most likely to break your rules. For extra strength, have someone you trust hold your Screen Time / admin password.

## For developers

```
web/        the app (plain HTML/CSS/JS, no build step)
  logic.js  all rules: sessions, check-in, setup checklist, daily limits
  app.js    UI
  journal-ui.js  trade log, stats and weekly review screens
blocker/    guard.py (Python stdlib only), daylock.py (the daily locks and risk rule),
            journal.py (trade log, stats, weekly review),
            rules.json, config.json, start/autostart scripts
mt5/        TradingDiscipline.mq5 (reports to the guard, closes trades on lock)
tests/      logic.test.js (node --test), test_guard.py (python3 -m unittest)
```

Run tests: `npm test` (Node 18+). Run locally: `python3 blocker/guard.py`.
