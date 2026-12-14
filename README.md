# 🛡️ Trading Discipline

A simple helper for FTMO traders on MT5, built the way FTMO works:
a few clear rules, one number for each, and the room you have left.
It is there to help you stop on time, not to get in your way.

## The rules

| Rule | Default | What happens |
|---|---|---|
| Max trades per day | **2** | After your 2nd trade, the day is done. |
| Daily target | **+3%** | When equity reaches +3%, the day is done. |
| My daily loss | **−2%** | When equity falls to −2%, the day is done. |

When the day is done, **new** trades are blocked until the next FTMO day:
a new trade is closed in its first seconds (like a rejected order) and
pending orders are deleted. **Trades that were already open are never
touched.** You manage them yourself.

The app also shows FTMO's own limits, like FTMO's account page:
**today's permitted loss** (FTMO daily loss) and **max permitted loss**
(FTMO max loss), so you always see how close you are.

What the app **never** does:
- close MT5 or any other app
- close a trade that has been open more than a few seconds
- open browser tabs by itself
- write on your chart
- make you write notes, do a check-in or a weekly review first

The day starts at **00:00 Prague time**, the same as FTMO
(06:00 in Phnom Penh in winter, 05:00 in summer).
Rule changes start the next day, so you can't loosen a rule in a bad moment.

The **Your discipline** card shows on how many past days you kept your max
trades, and what those days earned compared with the days you didn't.

## Setup (Windows, FTMO MT5)

1. Install **Python 3.8+** from [python.org](https://www.python.org/downloads/) and tick "Add python.exe to PATH".
2. Put this folder somewhere permanent, e.g. `D:\trading-discipline`.
3. **MT5 helper:** in MT5, **File → Open Data Folder** → `MQL5\Experts`, copy `mt5\TradingDiscipline.mq5` there. In MetaEditor, open it and press **Compile**. In MT5, drag **TradingDiscipline** onto one chart. Turn on **Algo Trading** so it can block new trades. Without Algo Trading the app still shows everything, it just can't block.
4. **Autostart:** double-click `blocker\install-autostart-windows.bat` once. The guard runs quietly in the background and restarts itself within a minute if closed.
5. Open **http://127.0.0.1:8765** in your browser and bookmark it.
6. In **Settings**, set your FTMO account size and type (2-Step or 1-Step).

To show only, never block: set `"block_new_trades": false` in `blocker/config.json`,
or set **InpBlockNewTrades** to false in the helper's inputs.

## Your data

Everything stays on your PC in `blocker/data/`. Nothing is sent anywhere.
The **My trades** page lists every closed MT5 trade by itself. Notes are optional.

## For developers

```
web/        dashboard (plain HTML/CSS/JS, no build step)
blocker/    guard.py (Python stdlib only), daylock.py (rules, FTMO day, FTMO limits),
            journal.py (trade log and stats), rules.json, config.json, start/autostart scripts
mt5/        TradingDiscipline.mq5 (reports to the guard, blocks new trades when the day is done)
tests/      python3 -m unittest discover -s tests
```
