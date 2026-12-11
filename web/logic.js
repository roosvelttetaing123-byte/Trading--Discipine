/*
 * Trading Discipline — pure rules engine.
 * No DOM access here, so the same file runs in the browser and in Node tests.
 */
(function (root) {
  'use strict';

  const DAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const MINUTE = 60 * 1000;

  // ---------- defaults ----------

  const DEFAULT_SETTINGS = {
    // Sessions are RECOMMENDED trading windows, not locks: you may trade any
    // hour. They are defined in the market's own time zone, so daylight-saving
    // shifts are handled automatically. Shown to you in your local time.
    sessions: [
      { id: 'london', name: 'London', tz: 'Europe/London', start: '08:00', end: '12:00', days: [1, 2, 3, 4, 5], enabled: true },
      { id: 'newyork', name: 'New York', tz: 'America/New_York', start: '08:30', end: '12:00', days: [1, 2, 3, 4, 5], enabled: true },
      { id: 'asia', name: 'Tokyo', tz: 'Asia/Tokyo', start: '09:00', end: '12:00', days: [1, 2, 3, 4, 5], enabled: false },
    ],
    maxDailyLossPct: 2,      // lock the day when P&L <= -2 %
    dailyTargetPct: 3,       // lock the day when P&L >= +3 %
    givebackArmPct: 1,       // once up this much (closed P&L)...
    givebackShare: 0.5,      // ...lock if you give back this share of it
    maxRiskPerTradePct: 1,   // a single trade may risk at most 1 %
    minRR: 2,                // minimum reward:risk
    maxTradesPerDay: 2,
    maxConsecutiveLosses: 2,
    minConfidence: 6,        // 1–10
    minCalm: 6,              // 1–10
    checkinValidHours: 3,    // a check-in covers one session, roughly
    checkinCooldownMin: 60,  // after a failed check-in, wait this long
  };

  const RED_FLAG_FEELINGS = ['revenge', 'angry', 'fomo', 'euphoric', 'desperate'];

  const FEELINGS = [
    { id: 'calm', label: 'Calm', good: true },
    { id: 'focused', label: 'Focused', good: true },
    { id: 'patient', label: 'Patient', good: true },
    { id: 'anxious', label: 'Anxious' },
    { id: 'tired', label: 'Tired' },
    { id: 'bored', label: 'Bored' },
    { id: 'fomo', label: 'FOMO (afraid to miss a move)' },
    { id: 'revenge', label: 'Want to win back a loss' },
    { id: 'angry', label: 'Angry / frustrated' },
    { id: 'euphoric', label: 'Euphoric / "can\'t lose"' },
    { id: 'desperate', label: 'Need money from today' },
  ];

  // ---------- time helpers ----------

  const fmtCache = new Map();
  function wallClock(date, tz) {
    let f = fmtCache.get(tz);
    if (!f) {
      f = new Intl.DateTimeFormat('en-US', {
        timeZone: tz, weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
      });
      fmtCache.set(tz, f);
    }
    const p = {};
    for (const part of f.formatToParts(date)) p[part.type] = part.value;
    return { dow: DAY_NAMES.indexOf(p.weekday), minutes: (Number(p.hour) % 24) * 60 + Number(p.minute) };
  }

  function toMin(hhmm) {
    const [h, m] = String(hhmm).split(':').map(Number);
    return h * 60 + (m || 0);
  }

  function floorMinute(date) {
    return Math.floor(date.getTime() / MINUTE) * MINUTE;
  }

  /** Is `session` open at `date`? If so, when does it end. */
  function sessionStatus(session, date) {
    const { dow, minutes } = wallClock(date, session.tz);
    const s = toMin(session.start);
    const e = toMin(session.end);
    let minsLeft = null;
    if (s < e) {
      if (session.days.includes(dow) && minutes >= s && minutes < e) minsLeft = e - minutes;
    } else if (s > e) { // overnight session, e.g. 22:00–02:00
      if (minutes >= s && session.days.includes(dow)) minsLeft = 1440 - minutes + e;
      else if (minutes < e && session.days.includes((dow + 6) % 7)) minsLeft = e - minutes;
    }
    if (minsLeft === null) return { open: false };
    return { open: true, endsAt: new Date(floorMinute(date) + minsLeft * MINUTE) };
  }

  /** Next time `session` opens after `from` (within 8 days), or null. */
  function nextOpen(session, from) {
    if (!session.days || session.days.length === 0) return null;
    const start = floorMinute(from) + MINUTE;
    const step = 15 * MINUTE;
    for (let t = start; t < start + 8 * 1440 * MINUTE; t += step) {
      if (sessionStatus(session, new Date(t)).open) {
        // walk back minute by minute to the exact opening
        let exact = t;
        for (let b = t - MINUTE; b >= Math.max(start, t - step); b -= MINUTE) {
          if (sessionStatus(session, new Date(b)).open) exact = b; else break;
        }
        return new Date(exact);
      }
    }
    return null;
  }

  /** Overall market status across enabled sessions. */
  function marketStatus(sessions, now) {
    const enabled = sessions.filter((s) => s.enabled);
    const open = [];
    let until = null;
    for (const s of enabled) {
      const st = sessionStatus(s, now);
      if (st.open) {
        open.push(s.name);
        if (!until || st.endsAt > until) until = st.endsAt;
      }
    }
    if (open.length) return { open: true, sessions: open, until };
    let next = null;
    let nextName = null;
    for (const s of enabled) {
      const n = nextOpen(s, now);
      if (n && (!next || n < next)) { next = n; nextName = s.name; }
    }
    return { open: false, next, nextName };
  }

  function localDateKey(date) {
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, '0');
    const d = String(date.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }

  function nextLocalMidnight(date) {
    const d = new Date(date);
    d.setHours(24, 0, 0, 0);
    return d;
  }

  // ---------- emotional check-in ----------

  /**
   * answers: { sleep: 'good'|'ok'|'poor', confidence: 1-10, calm: 1-10,
   *            feelings: string[], acceptLoss: bool, followPlan: bool }
   */
  function evaluateCheckin(answers, settings) {
    const problems = [];
    const a = answers || {};
    if (a.sleep === 'poor') problems.push('You slept badly. Tired traders break rules.');
    if (!(Number(a.confidence) >= settings.minConfidence)) {
      problems.push(`Confidence ${a.confidence ?? '?'}/10 is below your minimum of ${settings.minConfidence}.`);
    }
    if (!(Number(a.calm) >= settings.minCalm)) {
      problems.push(`Calm ${a.calm ?? '?'}/10 is below your minimum of ${settings.minCalm}.`);
    }
    const flags = (a.feelings || []).filter((f) => RED_FLAG_FEELINGS.includes(f));
    for (const f of flags) {
      const label = FEELINGS.find((x) => x.id === f)?.label || f;
      problems.push(`Red flag feeling: ${label}.`);
    }
    if (a.acceptLoss !== true) problems.push('You must be OK with this trade losing before you take it.');
    if (a.followPlan !== true) problems.push('You must commit to following your plan today.');
    return { passed: problems.length === 0, problems };
  }

  // ---------- pre-trade (price-action) checklist ----------

  function riskReward(t) {
    const entry = Number(t.entry);
    const sl = Number(t.sl);
    const tp = Number(t.tp);
    if (![entry, sl, tp].every(Number.isFinite)) return null;
    const risk = Math.abs(entry - sl);
    if (risk === 0) return null;
    return Math.abs(tp - entry) / risk;
  }

  /**
   * t: { direction: 'long'|'short', entry, sl, tp, riskPct,
   *      htfTrend: 'up'|'down'|'range', withTrend: bool,
   *      keyLevel: string, levelTested: bool,
   *      candle: string, candleClosed: bool,
   *      stopBeyondStructure: bool, noNews: bool, inPlan: bool }
   */
  function evaluateSetup(t, settings) {
    const problems = [];
    const entry = Number(t.entry);
    const sl = Number(t.sl);
    const tp = Number(t.tp);

    if (![entry, sl, tp].every(Number.isFinite)) {
      problems.push('Enter entry, stop loss and take profit prices.');
    } else if (t.direction === 'long' && !(sl < entry && entry < tp)) {
      problems.push('For a long: stop must be below entry and target above it.');
    } else if (t.direction === 'short' && !(sl > entry && entry > tp)) {
      problems.push('For a short: stop must be above entry and target below it.');
    }
    if (t.direction !== 'long' && t.direction !== 'short') problems.push('Pick a direction.');

    // Trend
    if (!t.htfTrend) problems.push('What is the higher-timeframe trend?');
    else if (t.htfTrend === 'up' && t.direction === 'short' && !t.counterTrendAtLevel) {
      problems.push('Shorting against an uptrend. Only allowed at a major level with strong rejection.');
    } else if (t.htfTrend === 'down' && t.direction === 'long' && !t.counterTrendAtLevel) {
      problems.push('Buying against a downtrend. Only allowed at a major level with strong rejection.');
    } else if (t.htfTrend === 'range' && !t.atRangeEdge) {
      problems.push('Price is ranging. Only trade from the edge of the range, not the middle.');
    }

    // Key level
    if (!t.keyLevel || t.keyLevel === 'none') problems.push('No key level. Price action without a level is noise.');
    if (t.levelTested !== true) problems.push('The level should have been respected before (at least 2 touches).');

    // Confirmation candle
    if (!t.candle || t.candle === 'none') problems.push('No confirmation candle yet. Wait for it.');
    if (t.candleClosed !== true) problems.push('Wait for the confirmation candle to close.');

    // Stop placement
    if (t.stopBeyondStructure !== true) problems.push('Put the stop beyond the swing high/low or zone, not at a random number.');

    // R:R
    const rr = riskReward(t);
    if (rr !== null && rr + 1e-9 < settings.minRR) {
      problems.push(`R:R is 1:${rr.toFixed(2)}, below your minimum of 1:${settings.minRR}.`);
    }

    // Risk
    const risk = Number(t.riskPct);
    if (!Number.isFinite(risk) || risk <= 0) problems.push('How much of your account are you risking (%)?');
    else if (risk > settings.maxRiskPerTradePct + 1e-9) {
      problems.push(`Risk ${risk}% is above your max of ${settings.maxRiskPerTradePct}% per trade.`);
    }

    if (t.noNews !== true) problems.push('Check the calendar: no high-impact news in the next 30 minutes.');
    if (t.inPlan !== true) problems.push('This must be a planned setup, not boredom or revenge.');

    return { passed: problems.length === 0, problems, rr };
  }

  // ---------- daily limits & lock state ----------

  function dayStats(day) {
    const trades = (day && day.trades) || [];
    const closed = trades.filter((t) => t.status === 'closed');
    const pnl = closed.reduce((sum, t) => sum + Number(t.pnl || 0), 0);
    const bal = Number(day && day.startBalance);
    const pnlPct = bal > 0 ? (pnl / bal) * 100 : 0;
    let consecLosses = 0;
    for (let i = closed.length - 1; i >= 0; i--) {
      if (Number(closed[i].pnl) < 0) consecLosses++; else break;
    }
    return {
      taken: trades.length,
      open: trades.length - closed.length,
      closed: closed.length,
      wins: closed.filter((t) => Number(t.pnl) > 0).length,
      losses: closed.filter((t) => Number(t.pnl) < 0).length,
      pnl,
      pnlPct,
      consecLosses,
    };
  }

  /**
   * Returns { canTrade, dayLocked, needs: [...], reasons: [...], checkinValidUntil }
   *   dayLocked — a daily limit was hit; nothing to do until tomorrow.
   *   needs     — steps you can still complete (balance, check-in).
   */
  function lockState(day, settings, now, market) {
    const reasons = [];
    const needs = [];
    let dayLocked = false;
    const s = dayStats(day);

    if (!(Number(day && day.startBalance) > 0)) needs.push('balance');

    if (s.pnlPct <= -settings.maxDailyLossPct + 1e-9 && s.closed > 0) {
      dayLocked = true;
      reasons.push(`Max daily loss hit (${s.pnlPct.toFixed(2)}%). Done for today. Protect your capital.`);
    }
    if (s.pnlPct >= settings.dailyTargetPct - 1e-9 && s.closed > 0) {
      dayLocked = true;
      reasons.push(`Daily target reached (+${s.pnlPct.toFixed(2)}%). Well done. Stop and keep it.`);
    }
    if (s.taken >= settings.maxTradesPerDay) {
      dayLocked = true;
      reasons.push(`You have taken ${s.taken}/${settings.maxTradesPerDay} trades today. No more.`);
    }
    if (settings.maxConsecutiveLosses > 0 && s.consecLosses >= settings.maxConsecutiveLosses) {
      dayLocked = true;
      reasons.push(`${s.consecLosses} losses in a row. Step away before tilt takes over.`);
    }

    let checkinValidUntil = null;
    const c = day && day.checkin;
    if (c && c.passed) {
      checkinValidUntil = new Date(c.at + settings.checkinValidHours * 60 * MINUTE);
      if (checkinValidUntil <= now) {
        checkinValidUntil = null;
        needs.push('checkin');
      }
    } else if (c && !c.passed) {
      const retry = new Date(c.at + settings.checkinCooldownMin * MINUTE);
      if (retry > now) {
        reasons.push(`Emotional check-in failed. Cool down until ${retry.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.`);
      }
      needs.push('checkin');
    } else {
      needs.push('checkin');
    }

    // Sessions are advice only. Trading outside them is allowed.
    const advice = market && !market.open
      ? 'Outside your recommended sessions. Liquidity is thinner and setups are weaker. Be extra picky.'
      : null;

    const canTrade = !dayLocked && needs.length === 0 && reasons.length === 0;
    return { canTrade, dayLocked, needs, reasons, advice, checkinValidUntil, stats: s };
  }

  /** Pass sent to the desktop blocker: allowed until when. */
  function computePass(lock, market, now) {
    // A trade you already took must stay manageable, even after the session
    // ends or a limit is hit. Close it in the journal to lock again.
    if (lock.stats.open > 0) {
      return { allowed: true, until: now.getTime() + 15 * MINUTE, mode: 'manage' };
    }
    if (!lock.canTrade) return { allowed: false, until: 0 };
    let until = nextLocalMidnight(now).getTime();
    if (lock.checkinValidUntil) until = Math.min(until, lock.checkinValidUntil.getTime());
    return { allowed: true, until, mode: 'trade' };
  }

  const api = {
    DAY_NAMES, DEFAULT_SETTINGS, FEELINGS, RED_FLAG_FEELINGS,
    wallClock, toMin, sessionStatus, nextOpen, marketStatus,
    localDateKey, nextLocalMidnight,
    evaluateCheckin, riskReward, evaluateSetup,
    dayStats, lockState, computePass,
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.TD = api;
})(typeof self !== 'undefined' ? self : this);
