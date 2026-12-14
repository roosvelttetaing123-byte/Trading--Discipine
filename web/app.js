/* Trading Discipline dashboard. All rules live in the desktop guard
 * (blocker/daylock.py). This page only shows them, like FTMO's account page. */
(function () {
  'use strict';
  const $ = (sel, el = document) => el.querySelector(sel);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const API = location.protocol.startsWith('http') && location.port === '8765' ? '' : 'http://127.0.0.1:8765';

  let st = null;        // last /api/status answer
  let error = '';
  let chosen = localStorage.getItem('td.account') || '';  // account shown on Today

  // ---------- formatting ----------
  const usd = (n, sign = false) => {
    const v = Number(n) || 0;
    const s = Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return (v < 0 ? '−$' : (sign && v > 0 ? '+$' : '$')) + s;
  };
  const time = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const tick = (ok) => (ok ? '<span class="ok">✓</span>' : '<span class="no">✕</span>');
  const bar = (pct, cls = '') => `<div class="bar"><i class="${cls}" style="width:${Math.max(0, Math.min(100, pct)).toFixed(0)}%"></i></div>`;

  function toast(msg) {
    const t = document.createElement('div');
    t.className = 'toast';
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 2500);
  }

  // ---------- Today ----------
  function today() {
    if (!st) {
      return `<section class="status stop"><h1>Guard not running</h1>
        <p>${esc(error || 'Loading…')}</p>
        <p class="small">Start it with <b>blocker/start-windows.bat</b>. With autostart installed, it starts by itself within a minute.</p></section>`;
    }
    const a = st.account;
    const r = st.rules;
    if (!a) {
      return `<section class="status go"><h1>Waiting for MT5</h1>
        <p>Open MT5 and put <b>TradingDiscipline</b> on one chart. Your numbers show here after that.</p>
        <p class="small">Several accounts? Put it on one chart in each MT5 window. Each account gets its own numbers and its own ${r.max_trades_per_day} trades.</p>
        <p class="small">Your rules today: max ${r.max_trades_per_day} trades, target +${r.daily_target_pct}%, daily loss −${r.max_daily_loss_pct}%.</p></section>`;
    }
    const nextDay = time(st.next_start);
    const status = a.done
      ? `<section class="status stop">
          <h1>${esc(a.headline)}</h1>
          <p>${esc(a.done_reason)} ${a.profit > 0 ? 'Good day. Now keep the profit.' : 'Stopping here is discipline. Tomorrow is a new day.'}</p>
          <p>${st.block_on ? 'New trades are blocked' : 'No more trades today'} until <b>${nextDay}</b>.${a.open ? ` Your ${a.open === 1 ? 'open trade is' : `${a.open} open trades are`} not touched. You manage ${a.open === 1 ? 'it' : 'them'}.` : ''}</p>
          ${a.blocked ? `<p class="small">${a.blocked} trade${a.blocked === 1 ? '' : 's'} after your limit today${st.block_on ? ' (closed right away)' : ''}.</p>` : ''}
        </section>`
      : `<section class="status go">
          <h1>You can trade</h1>
          <p><b>${a.objectives[0].left}</b> trade${a.objectives[0].left === 1 ? '' : 's'} left today. Stop at <b>${usd(a.objectives[1].left + a.profit, true)}</b> profit or <b>${usd(-(a.objectives[2].left - a.profit))}</b> loss.</p>
          <p class="small">New day starts at ${nextDay}.</p>
        </section>`;

    const [fd, fm] = a.ftmo;
    const tiles = `<div class="tiles">
        <div class="tile"><span>Today's profit</span><b class="${a.profit < 0 ? 'neg' : a.profit > 0 ? 'pos' : ''}">${usd(a.profit, true)}</b><small>${a.profit_pct >= 0 ? '+' : ''}${a.profit_pct}%</small></div>
        <div class="tile"><span>Today's permitted loss (FTMO)</span><b class="${fd.ok ? '' : 'neg'}">${usd(Math.max(0, fd.left))}</b><small>equity must stay above ${usd(fd.floor)}</small></div>
        <div class="tile"><span>Max permitted loss (FTMO)</span><b class="${fm.ok ? '' : 'neg'}">${usd(Math.max(0, fm.left))}</b><small>equity must stay above ${usd(fm.floor)}</small></div>
      </div>`;

    const [ot, og, ol] = a.objectives;
    const targetMoney = og.left + a.profit;
    const lossMoney = ol.left - a.profit;
    const rows = [
      [ot.label, ot.value, ot.ok, bar((a.trades / r.max_trades_per_day) * 100, ot.ok ? '' : 'red')],
      [og.label, usd(a.profit, true) + (og.reached ? ' · reached 🎉' : ''), og.ok, bar((a.profit / targetMoney) * 100, 'green')],
      [ol.label, usd(a.profit, true), ol.ok, bar((-a.profit / lossMoney) * 100, ol.ok ? 'amber' : 'red')],
      [fd.label, `${usd(Math.max(0, fd.left))} left`, fd.ok, ''],
      [fm.label, `${usd(Math.max(0, fm.left))} left`, fm.ok, ''],
    ].map(([label, value, ok, b]) => `<tr><td>${esc(label)}${b}</td><td class="num">${value}</td><td class="r">${tick(ok)}</td></tr>`).join('');

    const switcher = st.accounts.length > 1 ? `<div class="accts">${st.accounts.map((x) => `
        <button class="acct-btn ${x.login === a.login ? 'on' : ''}" data-login="${esc(x.login)}">
          <span class="dot ${x.connected ? 'on' : ''}"></span> ${esc(x.login)}
          <small class="${x.profit < 0 ? 'neg' : x.profit > 0 ? 'pos' : ''}">${usd(x.profit, true)}</small>
          ${x.done ? '<small class="muted">· done</small>' : `<small class="muted">· ${x.trades}/${r.max_trades_per_day}</small>`}
        </button>`).join('')}</div>` : '';
    return `
      ${switcher}
      <section class="card acct">
        <div><div class="name">Account ${esc(a.login)}</div>
          <div class="small">FTMO ${usd(a.size).replace('.00', '')}${a.size_guessed ? ' (guessed, set it in Settings)' : ''} · ${Number(a.daily_pct) === 3 ? '1-Step' : '2-Step'} · day started at ${time(st.day_start)}</div></div>
        <span class="pill ${a.done ? 'stop' : 'go'}">${a.done ? 'Done for today' : 'Can trade'}</span>
      </section>
      ${status}
      ${tiles}
      <section class="card"><h2>Today's rules</h2>
        <table class="obj"><tr><th>Rule</th><th>Now</th><th class="r"></th></tr>${rows}</table>
        <p class="small">✓ means the rule is kept. Reaching your max trades or your target is good: it means you stop on time.</p>
      </section>
      ${disciplineCard(st.discipline, r.max_trades_per_day)}
      <section class="card"><div class="mini">
        <div><span>Balance</span><b>${usd(a.balance)}</b></div>
        <div><span>Equity</span><b>${usd(a.equity)}</b></div>
        <div><span>Day start balance</span><b>${usd(a.start)}</b></div>
        <div><span>Open trades</span><b>${a.open}</b></div>
      </div></section>`;
  }

  function disciplineCard(d, max) {
    if (!d || !d.days) return '';
    const score = d.score;
    const cls = score >= 80 ? 'green' : score >= 50 ? 'amber' : 'red';
    const money = d.broke
      ? `<p>Days with ${max} trades or fewer: <b class="${d.kept_pnl < 0 ? 'neg' : 'pos'}">${usd(d.kept_pnl, true)}</b>. Days with more: <b class="${d.broke_pnl < 0 ? 'neg' : 'pos'}">${usd(d.broke_pnl, true)}</b>.</p>`
      : `<p>You kept the rule on every day. Days total: <b class="${d.kept_pnl < 0 ? 'neg' : 'pos'}">${usd(d.kept_pnl, true)}</b>.</p>`;
    return `<section class="card"><h2>Your discipline <span class="small muted">last ${d.days} trading days</span></h2>
        <p>You kept max ${max} trades on <b>${d.kept} of ${d.days}</b> days (${score}%).${d.streak > 1 ? ` <b>${d.streak} days in a row</b> now. Keep it going.` : ''}</p>
        ${bar(score, cls)}
        ${money}
      </section>`;
  }

  // ---------- Settings ----------
  function accountRow(x) {
    const info = (st.account_info || {})[x.login] || {};
    const oneStep = Number(info.daily_pct) === 3;
    return `<form class="acct-form row" data-login="${esc(x.login)}">
        <b style="min-width:8rem">${esc(x.login)}</b>
        <label class="row small">Size $ <input type="number" name="size" min="0" step="1000" value="${info.size || ''}" placeholder="guess" style="width:8rem"></label>
        <select name="type">
          <option value="2" ${oneStep ? '' : 'selected'}>2-Step (daily 5%, max 10%)</option>
          <option value="1" ${oneStep ? 'selected' : ''}>1-Step (daily 3%, max 10%)</option>
        </select>
        <button>Save</button>
      </form>`;
  }

  function settings() {
    if (!st) return today();
    const r = st.tomorrow_rules || st.rules;
    return `
      <section class="card"><h2>My rules <span class="small muted">for each account</span></h2>
        <p class="small">Changes start tomorrow at ${time(st.next_start)}. Today's rules stay the same.</p>
        <form id="rules">
          <div class="grid2">
            <label class="field"><span>Max trades per day (each account)</span><input type="number" name="max_trades_per_day" min="1" max="10" step="1" value="${r.max_trades_per_day}"></label>
            <label class="field"><span>Daily target (%)</span><input type="number" name="daily_target_pct" min="0.1" max="20" step="0.1" value="${r.daily_target_pct}"></label>
            <label class="field"><span>My daily loss limit (%)</span><input type="number" name="max_daily_loss_pct" min="0.1" max="10" step="0.1" value="${r.max_daily_loss_pct}"></label>
          </div>
          <button>Save for tomorrow</button>
        </form>
        ${st.tomorrow_rules ? '<p class="small warn">You have saved changes. They start tomorrow.</p>' : ''}
      </section>
      <section class="card"><h2>My FTMO accounts</h2>
        <p class="small">Each account shows here after its MT5 window reports once today. Leave size empty and the app guesses it (10k, 25k, 50k, 100k, 200k). Saved right away.</p>
        ${st.accounts.length ? st.accounts.map(accountRow).join('') : '<p>No account yet. Open MT5 with the helper on a chart.</p>'}
      </section>
      <section class="card"><h2>How it works</h2>
        <p>Each account has its own numbers and its own ${r.max_trades_per_day} trades a day.</p>
        <p>When you reach your max trades, your target or your daily loss on an account, that account's day is done.</p>
        ${st.block_on
          ? '<p>After that, a <b>new</b> trade on that account is closed in its first seconds, and pending orders are deleted.</p>'
          : '<p>After that, if you open a <b>new</b> trade on that account, MT5 shows one warning. Nothing is closed. (Strict mode, which closes a new trade in its first seconds, is off. Turn it on in <b>blocker/config.json</b> only if you want it.)</p>'}
        <p>Trades that were already open are <b>never</b> touched. The app never closes MT5 and never opens browser tabs. The day starts at 00:00 FTMO time (Prague), the same as FTMO.</p>
      </section>`;
  }

  // ---------- render ----------
  function tab() { return (location.hash || '#today').slice(1).split('?')[0]; }

  function render() {
    const t = ['today', 'trades', 'settings'].includes(tab()) ? tab() : 'today';
    document.querySelectorAll('#tabs a').forEach((a) => a.classList.toggle('active', a.dataset.tab === t));
    const view = $('#view');
    if (t === 'trades') view.innerHTML = window.TDJ.logHTML();
    else if (t === 'settings') view.innerHTML = settings();
    else view.innerHTML = today();
    updateConn();
  }

  async function poll() {
    const had = !!st;
    try {
      const res = await fetch(`${API}/api/status?login=${encodeURIComponent(chosen)}`, { cache: 'no-store' });
      st = res.ok ? await res.json() : null;
      error = res.ok ? '' : 'The guard did not answer.';
      // keep showing the same account, even when two MT5 windows report in turn
      if (st && st.account && st.account.login !== chosen) {
        if (!chosen || !st.accounts.some((x) => x.login === chosen)) {
          chosen = st.account.login;
          localStorage.setItem('td.account', chosen);
        }
      }
    } catch (_) {
      st = null;
      error = 'The guard is not running on this computer.';
    }
    // only redraw pages without forms you may be typing in
    if (tab() === 'today' || (tab() === 'settings' && had !== !!st)) render();
    else updateConn();
  }

  function updateConn() {
    const helper = st && st.helper_connected;
    $('#conn').innerHTML = st
      ? `<span class="dot ${helper ? 'on' : 'off'}"></span> ${helper ? 'MT5 connected' : 'MT5 helper not connected'}`
      : '<span class="dot off"></span> Guard not running';
  }

  document.addEventListener('submit', async (e) => {
    if (!e.target.matches('.acct-form')) return;
    e.preventDefault();
    const f = new FormData(e.target);
    const oneStep = f.get('type') === '1';
    const body = { login: e.target.dataset.login, size: Number(f.get('size') || 0), daily_pct: oneStep ? 3 : 5, max_pct: 10 };
    try {
      const res = await fetch(`${API}/api/account`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!res.ok) throw new Error();
      toast('Saved.');
      await poll();
      render();
    } catch (_) { toast('Could not save. Is the guard running?'); }
  });

  document.addEventListener('submit', async (e) => {
    if (e.target.id !== 'rules') return;
    e.preventDefault();
    const f = new FormData(e.target);
    const body = {
      max_trades_per_day: Number(f.get('max_trades_per_day')),
      daily_target_pct: Number(f.get('daily_target_pct')),
      max_daily_loss_pct: Number(f.get('max_daily_loss_pct')),
    };
    try {
      const res = await fetch(`${API}/api/rules`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!res.ok) throw new Error();
      st = await res.json();
      render();
      toast('Saved. Starts tomorrow.');
    } catch (_) { toast('Could not save. Is the guard running?'); }
  });

  document.addEventListener('click', (e) => {
    const b = e.target.closest('.acct-btn');
    if (!b) return;
    chosen = b.dataset.login;
    localStorage.setItem('td.account', chosen);
    poll();
  });

  window.addEventListener('hashchange', () => { if (tab() === 'trades') window.TDJ.load(); render(); });
  window.TDJ.init({ api: API, onChange: () => { if (tab() === 'trades') render(); }, toast });
  window.TDJ.load();
  render();
  poll();
  setInterval(poll, 2000);

  if ('serviceWorker' in navigator && location.protocol.startsWith('http')) {
    navigator.serviceWorker.register('sw.js').catch(() => {});
  }
})();
