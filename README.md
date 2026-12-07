# 🛡️ Trading Discipline

A discipline coach for price-action traders. It stands between you and your
trading platform and only lets you trade when:

1. **The market session is open.** You choose your sessions (London, New York, Tokyo, or your own). Outside them, your trading apps get closed.
2. **Your head is right.** An emotional check-in (sleep, confidence, calm, feelings like revenge or FOMO) must pass first. Fail it and you cool down for an hour.
3. **The setup is real.** Every trade goes through a price-action checklist: higher-timeframe trend, key level, closed confirmation candle, stop beyond structure, minimum R:R, max risk, news, "is this in my plan?".
4. **The day isn't done.** Hit your max daily loss or your profit target (or too many trades, or too many losses in a row) and you're locked until tomorrow.

Limits are frozen once your day starts. Changing them in Settings only takes effect tomorrow, so you can't "just raise the loss limit" after a bad trade.

---

## What can actually be blocked (honest version)

| Device | What works | How |
|---|---|---|
| **Windows / Mac PC** | ✅ Real blocking. MT4, MT5, TradingView desktop and cTrader get closed automatically when you're not allowed to trade. Optional: block TradingView / MetaTrader web too. | `blocker/guard.py` (this repo) |
| **Android** | ⚠️ A web app cannot close other apps. Use the app for the checklist and limits, plus Android's own **Digital Wellbeing → Focus mode** on a schedule (outside your sessions) with MT4/MT5/TradingView selected. | Manual setup, 2 minutes |
| **iPhone** | ⚠️ Same limit. Use **Settings → Screen Time → Downtime** scheduled outside your sessions, and don't allow MT4/MT5/TradingView during downtime. Ask someone else to set the Screen Time passcode for real discipline. | Manual setup, 2 minutes |

A true Android blocker would need a native app with Accessibility permission. That can be added later if the desktop version works well for you.

---

## Setup on your PC (recommended)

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

The dashboard sends the blocker a "pass" every 10 seconds. The pass says whether you may trade and until when (end of session, check-in expiry, or midnight, whichever comes first). **No pass or an expired pass = blocked.** Every 3 seconds the blocker closes any trading app it finds while you're blocked, and pops the dashboard up so you can see why.

If you have a trade open (logged in the journal and not closed yet), the platform stays usable so you can manage it, even after the session ends. Close the trade in the **Journal** to lock again.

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

## Default rules (change in Settings)

| Rule | Default |
|---|---|
| Sessions | London 08:00–12:00 London time (15:00–19:00 Phnom Penh in winter), New York 08:30–12:00 NY time (20:30–00:00 Phnom Penh in winter). Tokyo available but off. |
| Max daily loss | 2 % |
| Daily profit target | 3 % |
| Max risk per trade | 1 % |
| Minimum R:R | 1:2 |
| Max trades per day | 3 |
| Stop after losses in a row | 2 |
| Check-in: min confidence / calm | 6 / 10 each |
| Check-in valid for | 3 hours |
| Cool-down after failed check-in | 60 minutes |

Session times are stored in the market's own time zone, so London and New York daylight-saving changes are handled for you. The app always shows them in your local time.

**Red-flag feelings** that fail the check-in: wanting to win back a loss, angry, FOMO, euphoric / "can't lose", needing money from today. Poor sleep also fails it.

---

## Your data

Everything is stored in your browser (localStorage) on that device. Nothing is sent anywhere except to the blocker on your own computer. Use **Journal → Export** to back it up.

## Honest limits

This is a discipline tool, not a prison. You can close the blocker or change settings for tomorrow. It works because it adds friction and makes you answer honestly at the moment you're most likely to break your rules. For extra strength, have someone you trust hold your Screen Time / admin password.

## For developers

```
web/        the app (plain HTML/CSS/JS, no build step)
  logic.js  all rules: sessions, check-in, setup checklist, daily limits
  app.js    UI
blocker/    guard.py (Python stdlib only), config.json, start scripts
tests/      node --test tests/*.test.js
```

Run tests: `npm test` (Node 18+). Run locally: `python3 blocker/guard.py`.
