/* Trading Discipline — UI. Rules live in logic.js (window.TD). */
(function () {
  'use strict';
  const TD = window.TD;
  const $ = (sel, el = document) => el.querySelector(sel);
  const $$ = (sel, el = document) => Array.from(el.querySelectorAll(sel));
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // ---------- storage ----------
  const KEY_SETTINGS = 'td.settings';
  const KEY_DAYS = 'td.days';

  function loadSettings() {
    try {
      const s = JSON.parse(localStorage.getItem(KEY_SETTINGS));
      if (s) return { ...TD.DEFAULT_SETTINGS, ...s };
    } catch (_) { /* fall through */ }
    return structuredClone(TD.DEFAULT_SETTINGS);
  }
  function saveSettings(s) { localStorage.setItem(KEY_SETTINGS, JSON.stringify(s)); }
  function loadDays() {
    try { return JSON.parse(localStorage.getItem(KEY_DAYS)) || {}; } catch (_) { return {}; }
  }
  function saveDays(d) { localStorage.setItem(KEY_DAYS, JSON.stringify(d)); }

  let settings = loadSettings();
  let days = loadDays();

  function todayKey() { return TD.localDateKey(new Date()); }
  function today() {
    const k = todayKey();
    if (!days[k]) {
      // carry yesterday's balance forward as a suggestion
      const prev = Object.keys(days).sort().pop();
      let bal = null;
      if (prev) {
        const p = days[prev];
        bal = Number(p.startBalance) > 0 ? Number(p.startBalance) + TD.dayStats(p).pnl : null;
      }
      days[k] = { startBalance: null, suggestedBalance: bal, trades: [], checkin: null };
    }
    return days[k];
  }
  function commit() { saveDays(days); }

  /**
   * Limits are frozen for the day once you start trading, so you cannot
   * "just raise the loss limit" after a bad trade. Edits apply tomorrow.
   */
  function rules() {
    const d = today();
    return d.settingsSnapshot ? { ...settings, ...d.settingsSnapshot, sessions: settings.sessions } : settings;
  }
  function freezeRules() {
    const d = today();
    if (!d.settingsSnapshot) {
      const { sessions, ...limits } = settings;
      d.settingsSnapshot = limits;
    }
  }

  // ---------- formatting ----------
  const fmtTime = (d) => d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const fmtDayTime = (d) => d.toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
  function fmtDur(ms) {
    const m = Math.max(0, Math.round(ms / 60000));
    const h = Math.floor(m / 60);
    return h ? `${h}h ${m % 60}m` : `${m}m`;
  }
  const money = (n) => (n >= 0 ? '+' : '') + Number(n).toFixed(2);
  const localTz = Intl.DateTimeFormat().resolvedOptions().timeZone;

  // ---------- status ----------
  function status() {
    const now = new Date();
    const market = TD.marketStatus(settings.sessions, now);
    const lock = TD.lockState(today(), rules(), now, market);
    if (guardStatus) {
      // The guard reads the real balance from MT5, so a typed one isn't needed to trade.
      lock.needs = lock.needs.filter((n) => n !== 'balance');
      lock.canTrade = !lock.dayLocked && lock.needs.length === 0 && lock.reasons.length === 0;
    }
    const pass = TD.computePass(lock, market, now);
    return { now, market, lock, pass };
  }

  // ---------- views ----------
  const views = {};

  views.today = function () {
    const { now, market, lock, pass } = status();
    const r = rules();
    const d = today();
    const s = lock.stats;

    const g = guardStatus;
    if (g && g.locked) return lockedView(g);
    if (g && (g.untagged || g.review_due)) return journalBlockView(g);

    let cls = 'locked';
    let label = 'Locked';
    let title = 'Locked';
    if (pass.mode === 'manage') { cls = 'manage'; label = 'Open trade'; title = 'Manage your open trade only'; }
    else if (lock.canTrade) { cls = 'ok'; label = 'Unlocked'; title = 'Ready to trade'; }
    else if (lock.dayLocked) title = 'Done for today';
    else if (!lock.reasons.length && lock.needs.length) {
      title = lock.needs.includes('checkin') ? 'Do your check-in first' : 'One step left';
    }

    const steps = [];
    if (lock.needs.includes('balance')) steps.push('<li>Type today\'s starting balance below (or start the desktop guard: it reads MT5).</li>');
    if (lock.needs.includes('checkin') && !lock.dayLocked) steps.push('<li>Answer a few short questions about how you feel. Then MT5 opens.</li>');
    if (lock.canTrade) steps.push('<li>Before each trade, go through the <a href="#trade">trade checklist</a>.</li>');
    const action = lock.needs.includes('checkin') && !lock.dayLocked ? '<p><a class="btn" href="#checkin">Start check-in</a></p>' : '';

    const marketLine = market.open
      ? `<b>${esc(market.sessions.join(' + '))}</b> is open now, until <b>${fmtTime(market.until)}</b> (${fmtDur(market.until - now)} left).`
      : market.next
        ? `No main market open now. <b>${esc(market.nextName)}</b> opens <b>${fmtDayTime(market.next)}</b> (in ${fmtDur(market.next - now)}). You can still trade, but be extra careful.`
        : 'No market times set. Add some in Settings.';

    return `
      <section class="card status ${cls}">
        <div class="label">${label}</div>
        <h1>${title}</h1>
        ${lock.reasons.length ? `<ul class="reasons">${lock.reasons.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : ''}
        ${steps.length ? `<ul class="steps">${steps.join('')}</ul>` : ''}
        ${action}
        ${pass.allowed ? `<p class="small">MT5 is open until ${fmtTime(new Date(pass.until))}.</p>` : ''}
      </section>
      ${g ? liveCard(g) : accountCard(d, r, s)}
      <section class="card">
        <h2>Market times</h2>
        <p class="small">${marketLine}</p>
        <details class="more" data-k="sessions"><summary>Show all times (${esc(localTz)})</summary>${sessionTable(now)}</details>
      </section>`;
  };

  // Typed-by-hand day, used only when the desktop guard is not running.
  function accountCard(d, r, s) {
    const lo = -r.maxDailyLossPct;
    const hi = r.dailyTargetPct;
    return `
      <section class="card">
        <h2>Today's account</h2>
        ${Number(d.startBalance) > 0
          ? `<p>Start balance: <b>${Number(d.startBalance).toFixed(2)}</b> <button class="link" id="edit-bal">change</button></p>`
          : `<form id="bal-form" class="row">
               <input type="number" step="0.01" min="0" name="bal" placeholder="Starting balance" required value="${d.suggestedBalance ? d.suggestedBalance.toFixed(2) : ''}">
               <button>Save</button>
             </form>`}
        ${pnlBar(s.pnlPct, lo, hi, `${money(s.pnl)}`)}
        <div class="stats">
          <div><b>${s.taken}/${r.maxTradesPerDay}</b><span>trades</span></div>
          <div><b>${s.wins}</b><span>wins</span></div>
          <div><b>${s.losses}</b><span>losses</span></div>
          <div><b>${s.consecLosses}/${r.maxConsecutiveLosses}</b><span>losses in a row</span></div>
        </div>
      </section>`;
  }

  // Bar from the max loss (left) to the profit target (right).
  function pnlBar(pct, lo, hi, extra = '') {
    const clamp = Math.min(hi, Math.max(lo, pct));
    const pos = ((clamp - lo) / (hi - lo)) * 100;
    const zero = ((0 - lo) / (hi - lo)) * 100;
    return `
      <div class="pnl">
        <div class="pnl-bar">
          <div class="pnl-zero" style="left:${zero}%"></div>
          <div class="pnl-marker ${pct < 0 ? 'neg' : 'pos'}" style="left:${pos}%"></div>
        </div>
        <div class="pnl-labels"><span>${lo}% stop</span><span><b class="${pct < 0 ? 'neg' : 'pos'}">${pct >= 0 ? '+' : ''}${Number(pct).toFixed(2)}%</b>${extra ? ` (${extra})` : ''}</span><span>+${hi}% target</span></div>
      </div>`;
  }

  // ---------- live MT5 day (owned by the desktop guard) ----------
  function liveCard(g) {
    const r = g.rules;
    const next = g.tomorrow_rules;
    const fmtPct = (x) => `${x >= 0 ? '+' : ''}${Number(x).toFixed(2)}%`;
    const giveAt = g.peak_pct >= r.giveback_arm_pct ? fmtPct(g.peak_pct * (1 - r.giveback_share)) : null;
    return `
      <section class="card">
        <h2>Today in MT5 ${g.helper_connected ? '' : '<span class="small warn">MT5 helper not connected</span>'}</h2>
        <div class="stats">
          <div><b class="${g.pnl_pct < 0 ? 'neg' : 'pos'}">${fmtPct(g.pnl_pct)}</b><span>today</span></div>
          <div><b>${g.trades}/${r.max_trades_per_day}</b><span>trades</span></div>
          <div><b>${fmtPct(g.peak_pct)}</b><span>best today</span></div>
        </div>
        ${pnlBar(g.pnl_pct, -r.max_daily_loss_pct, r.daily_target_pct)}
        ${g.focus ? `<div class="verdict goal"><span>🎯</span><div><span class="small">Your goal this week</span><br><b>${esc(g.focus)}</b></div></div>` : ''}
        ${(g.risk_closes || []).length ? `<div class="note">${g.risk_closes.map((x) => esc(x)).join('<br>')}</div>` : ''}
        ${giveAt && !g.locked ? `<p class="small warn">If you fall back to <b>${giveAt}</b> today, the app locks.</p>` : ''}
        ${next ? `<p class="small warn">From tomorrow: target +${next.daily_target_pct}%, max loss -${next.max_daily_loss_pct}%, max ${next.max_trades_per_day} trades.</p>` : ''}
        <details class="more" data-k="rules"><summary>Today's rules</summary>
          <ul class="rules">
            <li><span>Every trade needs a stop loss within <b>${r.stop_grace_seconds ?? 20} seconds</b>, and may risk at most <b>${r.max_risk_pct ?? 1}%</b>. If not, it is closed.</span></li>
            <li><span>Locks at <b>+${r.daily_target_pct}%</b> (trades closed, profit kept) or at <b>-${r.max_daily_loss_pct}%</b>.</span></li>
            <li><span>${giveAt ? `Give-back lock is on: locks if you fall to <b>${giveAt}</b>.` : `Once you are up <b>+${r.giveback_arm_pct}%</b>, it locks if you give back ${Math.round(r.giveback_share * 100)}% of it.`}</span></li>
            <li><span>After <b>${r.max_trades_per_day} trades</b>: Enough! Locked once they are closed. A trade over the limit is closed at once.</span></li>
            <li><span>No unlock before <b>${fmtDayTime(new Date(g.unlocks_at * 1000))}</b>.</span></li>
          </ul>
        </details>
      </section>`;
  }

  function journalBlockView(g) {
    const msg = g.untagged
      ? `<div class="label">Locked</div><h1>Save your trade notes first</h1><p>Your last ${g.untagged === 1 ? 'trade needs' : `${g.untagged} trades need`} notes. Choose the trade type and click Save. It takes 30 seconds. Then MT5 opens again.</p><p class="small">This shows you which trade types really make money.</p><p><a class="btn" href="#journal">Open my trades</a></p>`
      : `<div class="label">Locked</div><h1>New week: look back first</h1><p>Answer 3 short questions about last week. Then MT5 opens again.</p><p><a class="btn" href="#review">Open the weekly review</a></p>`;
    return `<section class="card status locked">${msg}</section>${liveCard(g)}`;
  }

  function lockedView(g) {
    return `
      <section class="card status locked enough">
        <div class="label">Locked for today</div>
        <h1>${esc(g.headline || 'Enough!')}</h1>
        <p>${esc(g.lock_reason)}</p>
        <p>Trading is locked until <b>${fmtDayTime(new Date(g.unlocks_at * 1000))}</b>. There is no way to unlock it.</p>
        <p class="small">Close the charts. Go outside. Tomorrow is a new day, and the account is still here because you stopped.</p>
      </section>
      ${liveCard(g)}`;
  }
  function sessionTable(now) {
    const rows = settings.sessions.filter((s) => s.enabled).map((s) => {
      const st = TD.sessionStatus(s, now);
      const next = st.open ? null : TD.nextOpen(s, now);
      const len = ((TD.toMin(s.end) - TD.toMin(s.start)) + 1440) % 1440;
      const when = st.open
        ? `<span class="pill ok">open</span> until ${fmtTime(st.endsAt)}`
        : next ? `${fmtDayTime(next)} – ${fmtTime(new Date(next.getTime() + len * 60000))}` : '—';
      return `<tr><td>${esc(s.name)}</td><td class="small">${esc(s.start)}–${esc(s.end)} ${esc(s.tz)}</td><td>${when}</td></tr>`;
    });
    return rows.length ? `<table class="tbl">${rows.join('')}</table>` : '<p>No sessions enabled.</p>';
  }

  views.checkin = function () {
    const { lock } = status();
    const r = rules();
    const c = today().checkin;
    const last = c ? `<p class="small">Last check-in ${fmtTime(new Date(c.at))}: ${c.passed ? '✅ passed' : '❌ failed'}${lock.checkinValidUntil ? `, valid until ${fmtTime(lock.checkinValidUntil)}` : ''}.</p>` : '';
    const coolingDown = c && !c.passed && Date.now() < c.at + r.checkinCooldownMin * 60000;
    if (lock.dayLocked) return `<section class="card status locked"><h1>Day is locked</h1><p>${lock.reasons.map(esc).join('<br>')}</p></section>`;
    if (coolingDown) {
      return `<section class="card status locked"><h1>Cooling down</h1>
        <ul class="reasons">${(c.problems || []).map((p) => `<li>${esc(p)}</li>`).join('')}</ul>
        <p>You can check in again at <b>${fmtTime(new Date(c.at + r.checkinCooldownMin * 60000))}</b>. Go for a walk, drink water, away from charts.</p></section>`;
    }
    const scale = (name, label, hint) => `
      <label class="field"><span>${label} <output id="${name}-out">5</output>/10</span>
        <input type="range" min="1" max="10" value="5" name="${name}" oninput="document.getElementById('${name}-out').value=this.value">
        <small>${hint}</small></label>`;
    return `
      <section class="card">
        <h2>How are you right now?</h2>
        <p class="small">Be honest. Nobody sees this but you. Good for ${r.checkinValidHours} hours.</p>
        ${last}
        <form id="checkin-form">
          <fieldset><legend>Sleep last night</legend>
            <label class="chip"><input type="radio" name="sleep" value="good" required> Good</label>
            <label class="chip"><input type="radio" name="sleep" value="ok"> OK</label>
            <label class="chip"><input type="radio" name="sleep" value="poor"> Poor</label>
          </fieldset>
          ${scale('confidence', 'Confidence in your plan', `Need ${r.minConfidence}+. If it feels like 10/10 "can't lose", tap Euphoric below.`)}
          ${scale('calm', 'Calm / emotional control', `Need ${r.minCalm}+.`)}
          <fieldset><legend>What are you feeling? (tap all that apply)</legend>
            ${TD.FEELINGS.map((f) => `<label class="chip ${f.good ? 'good' : 'bad'}"><input type="checkbox" name="feelings" value="${f.id}"> ${esc(f.label)}</label>`).join('')}
          </fieldset>
          <label class="check"><input type="checkbox" name="acceptLoss"> I accept that any trade today can lose, and that's OK.</label>
          <label class="check"><input type="checkbox" name="followPlan"> I will only take setups from my plan and respect my limits.</label>
          <button class="primary">Submit check-in</button>
        </form>
      </section>`;
  };

  views.trade = function () {
    const { lock, pass } = status();
    const r = rules();
    const blocked = !lock.canTrade;
    return `
      ${blocked ? `<section class="card status ${pass.mode === 'manage' ? 'manage' : 'locked'}"><h1>${pass.mode === 'manage' ? 'Manage your open trade first' : 'You cannot take a new trade now'}</h1>
        <ul class="reasons">${[...lock.reasons, ...lock.needs.map((n) => n === 'balance' ? 'Enter today\'s balance.' : 'Do your emotional check-in.')].map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
        <p class="small">You can still fill in the checklist to practise.</p></section>` : ''}
      <section class="card">
        <h2>Pre-trade checklist (price action)</h2>
        <form id="trade-form">
          <div class="grid2">
            <label class="field"><span>Pair / symbol</span><input name="symbol" placeholder="XAUUSD" required></label>
            <label class="field"><span>Timeframe</span>
              <select name="tf"><option>M5</option><option>M15</option><option selected>H1</option><option>H4</option><option>D1</option></select></label>
          </div>
          <fieldset><legend>Direction</legend>
            <label class="chip"><input type="radio" name="direction" value="long" required> Buy / long</label>
            <label class="chip"><input type="radio" name="direction" value="short"> Sell / short</label>
          </fieldset>

          <h3>1. Trend</h3>
          <fieldset><legend>Higher-timeframe trend (e.g. H4/D1)</legend>
            <label class="chip"><input type="radio" name="htfTrend" value="up"> Up (HH/HL)</label>
            <label class="chip"><input type="radio" name="htfTrend" value="down"> Down (LH/LL)</label>
            <label class="chip"><input type="radio" name="htfTrend" value="range"> Range</label>
          </fieldset>
          <label class="check cond" data-show="counter"><input type="checkbox" name="counterTrendAtLevel"> Counter-trend, but at a MAJOR level with strong rejection</label>
          <label class="check cond" data-show="range"><input type="checkbox" name="atRangeEdge"> Entry is at the edge of the range (not the middle)</label>

          <h3>2. Key level</h3>
          <label class="field"><span>Which level?</span>
            <select name="keyLevel">
              <option value="none">— none —</option>
              <option value="sr">Support / resistance</option>
              <option value="sd">Supply / demand zone</option>
              <option value="flip">S/R flip (broken level retest)</option>
              <option value="trendline">Trendline / channel</option>
              <option value="pdhl">Previous day/week high or low</option>
              <option value="round">Round number</option>
            </select></label>
          <label class="check"><input type="checkbox" name="levelTested"> The level was respected before (2+ touches / clear reaction)</label>

          <h3>3. Confirmation candle</h3>
          <label class="field"><span>Signal</span>
            <select name="candle">
              <option value="none">— none yet —</option>
              <option value="pin">Pin bar / rejection wick</option>
              <option value="engulf">Engulfing</option>
              <option value="inside">Inside bar breakout</option>
              <option value="star">Morning / evening star</option>
              <option value="fakey">Fakey / false break</option>
              <option value="bos">Break of structure + retest</option>
            </select></label>
          <label class="check"><input type="checkbox" name="candleClosed"> The signal candle has CLOSED</label>

          <h3>4. Entry, stop & target</h3>
          <div class="grid3">
            <label class="field"><span>Entry</span><input name="entry" type="number" step="any" required></label>
            <label class="field"><span>Stop loss</span><input name="sl" type="number" step="any" required></label>
            <label class="field"><span>Take profit</span><input name="tp" type="number" step="any" required></label>
          </div>
          <label class="check"><input type="checkbox" name="stopBeyondStructure"> Stop is beyond the swing high/low or zone</label>
          <label class="field"><span>Risk on this trade (% of account, max ${r.maxRiskPerTradePct}%)</span>
            <input name="riskPct" type="number" step="0.05" min="0" value="${r.maxRiskPerTradePct}" required></label>

          <h3>5. Final checks</h3>
          <label class="check"><input type="checkbox" name="noNews"> No high-impact news in the next 30 minutes</label>
          <label class="check"><input type="checkbox" name="inPlan"> This is a planned setup, not boredom, FOMO or revenge</label>
          <label class="field"><span>Notes (why this trade?)</span><textarea name="notes" rows="2"></textarea></label>

          <div id="verdict" class="verdict"></div>
          <button class="primary" id="take-btn" ${blocked ? 'disabled' : ''}>Approve &amp; log trade</button>
        </form>
      </section>`;
  };

  function readTradeForm(form) {
    const f = new FormData(form);
    const t = {};
    for (const [k, v] of f.entries()) t[k] = v;
    for (const k of ['counterTrendAtLevel', 'atRangeEdge', 'levelTested', 'candleClosed', 'stopBeyondStructure', 'noNews', 'inPlan']) t[k] = f.has(k);
    return t;
  }

  function updateVerdict(form) {
    const t = readTradeForm(form);
    const v = TD.evaluateSetup(t, rules());
    const counter = (t.htfTrend === 'up' && t.direction === 'short') || (t.htfTrend === 'down' && t.direction === 'long');
    $$('.cond', form).forEach((el) => {
      el.hidden = !((el.dataset.show === 'counter' && counter) || (el.dataset.show === 'range' && t.htfTrend === 'range'));
    });
    const rr = v.rr ? `<p>R:R = <b>1:${v.rr.toFixed(2)}</b></p>` : '';
    $('#verdict').innerHTML = v.passed
      ? `${rr}<p class="okmsg">✅ Setup meets your rules.</p>`
      : `${rr}<p class="todo">Still to do (${v.problems.length})</p><ul class="reasons">${v.problems.map((p) => `<li>${esc(p)}</li>`).join('')}</ul>`;
    const { lock } = status();
    $('#take-btn').disabled = !(v.passed && lock.canTrade);
    return v;
  }

  views.journal = function () {
    const d = today();
    const trades = d.trades.slice().reverse();
    const rows = trades.map((t) => `
      <div class="trade ${t.status}">
        <div><b>${esc(t.symbol)}</b> ${t.direction === 'long' ? '▲ Buy' : '▼ Sell'} · ${esc(t.tf)} · R:R 1:${Number(t.rr).toFixed(2)} · risk ${esc(t.riskPct)}% · ${fmtTime(new Date(t.at))}</div>
        ${t.notes ? `<div class="small">${esc(t.notes)}</div>` : ''}
        ${t.status === 'open'
          ? `<form class="close-form row" data-id="${t.id}">
               <input type="number" step="0.01" name="pnl" placeholder="Result in money, e.g. -50 or 120" required>
               <input name="lesson" placeholder="Lesson (optional)">
               <button>Close trade</button></form>`
          : `<div>Result: <b class="${t.pnl < 0 ? 'neg' : 'pos'}">${money(t.pnl)}</b>${t.lesson ? ` · ${esc(t.lesson)}` : ''}</div>`}
      </div>`).join('');

    const history = Object.keys(days).sort().reverse().filter((k) => k !== todayKey()).slice(0, 30).map((k) => {
      const s = TD.dayStats(days[k]);
      return `<tr><td>${k}</td><td>${s.closed}</td><td>${s.wins}W / ${s.losses}L</td><td class="${s.pnl < 0 ? 'neg' : 'pos'}">${money(s.pnl)} (${s.pnlPct.toFixed(2)}%)</td></tr>`;
    }).join('');

    // Trades typed in the checklist on this device. Hidden when there are none.
    if (!rows && !history) return window.TDJ.logHTML();
    return `
      ${window.TDJ.logHTML()}
      <section class="card"><h2>Checklist trades <span class="small muted">typed by hand on this device</span></h2>
        ${rows || '<p class="small">None today.</p>'}
        ${history ? `<details class="more" data-k="hist"><summary>Past days</summary><table class="tbl"><tr><th>Date</th><th>Trades</th><th>W/L</th><th>P&amp;L</th></tr>${history}</table></details>` : ''}
      </section>`;
  };

  views.review = function () { return window.TDJ.reviewHTML(); };

  views.settings = function () {
    const num = (k, label, step = '0.1') => `<label class="field"><span>${label}</span><input type="number" step="${step}" min="0" name="${k}" value="${settings[k]}"></label>`;
    const tzs = ['Europe/London', 'America/New_York', 'Asia/Tokyo', 'Australia/Sydney', 'Asia/Phnom_Penh', 'Asia/Singapore', 'Europe/Berlin', 'UTC'];
    const sess = settings.sessions.map((s, i) => `
      <div class="sess" data-i="${i}">
        <div class="row">
          <label class="check"><input type="checkbox" name="enabled" ${s.enabled ? 'checked' : ''}></label>
          <input name="name" value="${esc(s.name)}" placeholder="Name">
          <button type="button" class="link del-sess">remove</button>
        </div>
        <div class="row">
          <select name="tz">${[...new Set([s.tz, ...tzs])].map((z) => `<option ${z === s.tz ? 'selected' : ''}>${esc(z)}</option>`).join('')}</select>
          <input type="time" name="start" value="${esc(s.start)}">
          <span>to</span>
          <input type="time" name="end" value="${esc(s.end)}">
        </div>
        <div class="row days">${TD.DAY_NAMES.map((n, di) => `<label class="chip sm"><input type="checkbox" name="day${di}" ${s.days.includes(di) ? 'checked' : ''}> ${n}</label>`).join('')}</div>
      </div>`).join('');
    return `
      <form id="settings-form">
        <section class="card">
          <h2>Market times</h2>
          <p class="small">Advice only: you can trade at any hour. Times are in the market's own time zone (summer time is handled for you). The Today page shows them in your time.</p>
          ${sess}
          <button type="button" class="ghost" id="add-sess">+ Add market time</button>
        </section>
        <section class="card">
          <h2>Daily limits</h2>
          <p class="note">Changes start tomorrow at 05:00. Today's locks can't be made easier.</p>
          <div class="grid2">
            ${num('maxDailyLossPct', 'Max daily loss (%)')}
            ${num('dailyTargetPct', 'Daily profit target (%)')}
            ${num('maxRiskPerTradePct', 'Max risk per trade (%)', '0.05')}
            ${num('minRR', 'Minimum R:R (1:x)')}
            ${num('maxTradesPerDay', 'Max trades per day', '1')}
            ${num('givebackArmPct', 'Give-back lock arms at (+%)')}
            ${num('givebackShare', 'Lock after giving back (share, 0.5 = half)', '0.05')}
            ${num('maxConsecutiveLosses', 'Stop after N losses in a row', '1')}
          </div>
        </section>
        <section class="card">
          <h2>Emotional check-in</h2>
          <div class="grid2">
            ${num('minConfidence', 'Min confidence (1–10)', '1')}
            ${num('minCalm', 'Min calm (1–10)', '1')}
            ${num('checkinValidHours', 'Check-in valid for (hours)', '0.5')}
            ${num('checkinCooldownMin', 'Cool-down after a failed check-in (min)', '5')}
          </div>
        </section>
        <button class="primary">Save settings</button>
      </form>
      <section class="card" style="margin-top:1rem">
        <h2>Backup</h2>
        <p class="small">Save a copy of your check-ins and checklist trades from this device.</p>
        <button type="button" class="ghost" id="export">Download my data</button>
      </section>`;
  };

  function readSettingsForm(form) {
    const next = { ...settings };
    for (const k of ['maxDailyLossPct', 'dailyTargetPct', 'givebackArmPct', 'givebackShare', 'maxRiskPerTradePct', 'minRR', 'maxTradesPerDay', 'maxConsecutiveLosses', 'minConfidence', 'minCalm', 'checkinValidHours', 'checkinCooldownMin']) {
      const v = Number(form.elements[k].value);
      if (Number.isFinite(v)) next[k] = v;
    }
    next.sessions = $$('.sess', form).map((el, i) => ({
      id: settings.sessions[i]?.id || `s${Date.now()}${i}`,
      name: $('[name=name]', el).value || 'Session',
      tz: $('[name=tz]', el).value,
      start: $('[name=start]', el).value || '08:00',
      end: $('[name=end]', el).value || '12:00',
      enabled: $('[name=enabled]', el).checked,
      days: TD.DAY_NAMES.map((_, di) => ($(`[name=day${di}]`, el).checked ? di : -1)).filter((x) => x >= 0),
    }));
    return next;
  }

  // ---------- events ----------
  document.addEventListener('submit', (e) => {
    const form = e.target;
    e.preventDefault();
    const d = today();

    if (form.id === 'bal-form') {
      d.startBalance = Number(form.elements.bal.value);
      commit(); render();
    }

    if (form.id === 'checkin-form') {
      const f = new FormData(form);
      const answers = {
        sleep: f.get('sleep'),
        confidence: Number(f.get('confidence')),
        calm: Number(f.get('calm')),
        feelings: f.getAll('feelings'),
        acceptLoss: f.has('acceptLoss'),
        followPlan: f.has('followPlan'),
      };
      freezeRules();
      const v = TD.evaluateCheckin(answers, rules());
      d.checkin = { ...answers, passed: v.passed, problems: v.problems, at: Date.now() };
      (d.checkinLog ||= []).push(d.checkin);
      commit();
      location.hash = v.passed ? '#today' : '#checkin';
      render();
    }

    if (form.id === 'trade-form') {
      const v = updateVerdict(form);
      if (!v.passed || !status().lock.canTrade) return;
      freezeRules();
      const t = readTradeForm(form);
      d.trades.push({ ...t, id: String(Date.now()), rr: v.rr, status: 'open', at: Date.now() });
      commit();
      location.hash = '#journal';
    }

    if (form.classList.contains('close-form')) {
      const t = d.trades.find((x) => x.id === form.dataset.id);
      if (t) {
        t.pnl = Number(form.elements.pnl.value);
        t.status = 'closed';
        t.closedAt = Date.now();
        const lesson = form.elements.lesson?.value.trim();
        if (lesson) t.lesson = lesson;
        commit(); render();
      }
    }

    if (form.id === 'settings-form') {
      const next = readSettingsForm(form);
      if (next.sessions.some((s) => s.days.length === 0 && s.enabled)) {
        alertBox('Each enabled session needs at least one day.');
        return;
      }
      settings = next;
      saveSettings(settings);
      saveRulesToGuard(settings);
      alertBox('Saved. New limits apply from tomorrow; sessions apply now.');
      sync();
    }
  });

  document.addEventListener('input', (e) => {
    const form = e.target.closest('#trade-form');
    if (form) updateVerdict(form);
  });
  document.addEventListener('change', (e) => {
    const form = e.target.closest('#trade-form');
    if (form) updateVerdict(form);
  });

  document.addEventListener('click', (e) => {
    if (e.target.id === 'edit-bal') {
      const d = today();
      if (d.trades.length) { alertBox('Balance is fixed once you have traded today.'); return; }
      d.suggestedBalance = Number(d.startBalance);
      d.startBalance = null; commit(); render();
    }
    if (e.target.id === 'add-sess') {
      const form = $('#settings-form');
      settings = readSettingsForm(form);
      settings.sessions.push({ id: `s${Date.now()}`, name: 'New session', tz: 'Europe/London', start: '08:00', end: '12:00', days: [1, 2, 3, 4, 5], enabled: true });
      render();
    }
    if (e.target.classList.contains('del-sess')) {
      const form = $('#settings-form');
      const i = Number(e.target.closest('.sess').dataset.i);
      settings = readSettingsForm(form);
      settings.sessions.splice(i, 1);
      render();
    }
    if (e.target.id === 'export') {
      const blob = new Blob([JSON.stringify({ settings, days }, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `trading-discipline-${todayKey()}.json`;
      a.click();
    }
  });

  function alertBox(msg) {
    const el = document.createElement('div');
    el.className = 'toast';
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), 3500);
  }

  // ---------- routing & render ----------
  function currentTab() {
    const t = (location.hash || '#today').slice(1);
    return views[t] ? t : 'today';
  }
  // Put new HTML in the page. Open sections stay open, and the page only
  // fades in when you switch tabs (not on the quiet refresh every 15s).
  let shownTab = null;
  function setView(html, tab) {
    const view = $('#view');
    const open = new Set($$('details[open][data-k]', view).map((el) => el.dataset.k));
    view.innerHTML = html;
    open.forEach((k) => { const el = $(`details[data-k="${k}"]`, view); if (el) el.open = true; });
    if (tab !== shownTab) {
      view.classList.remove('enter');
      void view.offsetWidth; // restart the animation
      view.classList.add('enter');
      if (shownTab !== null) window.scrollTo({ top: 0 });
      shownTab = tab;
    } else {
      view.classList.remove('enter');
    }
  }
  function render() {
    const tab = currentTab();
    $$('#tabs a').forEach((a) => a.classList.toggle('active', a.dataset.tab === tab));
    setView(views[tab](), tab);
    if (tab === 'trade') updateVerdict($('#trade-form'));
    sync();
  }
  window.addEventListener('hashchange', () => {
    render();
    if (['journal', 'review'].includes(currentTab())) window.TDJ.load();
  });
  window.TDJ.init({
    api: location.port === '8765' ? '' : 'http://127.0.0.1:8765',
    toast: (m) => alertBox(m),
    onChange: () => {
      const tab = currentTab();
      if (['journal', 'review'].includes(tab)) setView(views[tab](), tab);
    },
  });

  function tick() {
    const now = new Date();
    $('#clock').textContent = now.toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });
    // Only the Today tab auto-refreshes, so forms keep what you typed.
    if (currentTab() === 'today' && !document.activeElement?.closest('form')) render();
  }

  // ---------- desktop blocker sync ----------
  // When served by blocker/guard.py the API is same-origin. When opened from
  // anywhere else (e.g. GitHub Pages) we try the default local address.
  const API = location.port === '8765' ? '' : 'http://127.0.0.1:8765';
  let blockerOk = null;
  let guardStatus = null;
  async function saveRulesToGuard(st) {
    const body = {
      daily_target_pct: st.dailyTargetPct,
      max_daily_loss_pct: st.maxDailyLossPct,
      max_trades_per_day: st.maxTradesPerDay,
      giveback_arm_pct: st.givebackArmPct,
      giveback_share: st.givebackShare,
      max_risk_pct: st.maxRiskPerTradePct,
    };
    try {
      await fetch(`${API}/api/rules`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch (_) { /* guard not running */ }
  }
  async function sync() {
    const { pass, lock, market } = status();
    const body = {
      allowed: pass.allowed,
      until: pass.until,
      mode: pass.mode || 'locked',
      reasons: [...lock.reasons, ...lock.needs],
      market: market.open ? market.sessions : [],
    };
    const wasLocked = guardStatus && guardStatus.locked;
    const hadGuard = !!guardStatus;
    try {
      const res = await fetch(`${API}/api/pass`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      blockerOk = res.ok;
      guardStatus = res.ok ? await res.json() : null;
    } catch (_) {
      blockerOk = false;
      guardStatus = null;
    }
    const changed = !!guardStatus !== hadGuard || (guardStatus && !!guardStatus.locked !== !!wasLocked);
    if (changed && currentTab() === 'today') render();
    const allowed = guardStatus ? guardStatus.allowed_now : pass.allowed;
    $('#blocker-status').innerHTML = blockerOk
      ? `<span class="dot ${allowed ? 'on' : 'off'}"></span><span>Guard is on · MT5 is <b>${allowed ? 'open' : 'closed'}</b></span>`
      : '<span class="dot"></span><span>Desktop guard is not running. This page alone can\'t close MT5.</span>';
  }

  if ('serviceWorker' in navigator && location.protocol !== 'file:') {
    navigator.serviceWorker.register('sw.js').catch(() => {});
  }

  render();
  if (['journal', 'review'].includes(currentTab())) window.TDJ.load();
  tick();
  sync();
  setInterval(tick, 1000 * 15);
  setInterval(() => { $('#clock').textContent = new Date().toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' }); }, 1000);
  setInterval(sync, 10 * 1000);
})();
