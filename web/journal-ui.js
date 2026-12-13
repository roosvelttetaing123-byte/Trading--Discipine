/* Trade log, stats and weekly review. Data comes from the desktop guard,
 * which logs every closed MT5 trade on its own. window.TDJ */
(function () {
  'use strict';
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const money = (n) => (n >= 0 ? '+' : '') + Number(n).toFixed(2);
  const fmtR = (r) => (r === null || r === undefined ? '—' : `${r >= 0 ? '+' : ''}${Number(r).toFixed(2)}R`);
  const when = (ts) => new Date(ts * 1000).toLocaleString([], { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });

  let api = '';
  let data = null;      // last /api/journal answer
  let error = '';
  let filter = 'todo';  // todo | all
  let onChange = () => {};

  async function load() {
    try {
      const res = await fetch(`${api}/api/journal`, { cache: 'no-store' });
      data = res.ok ? await res.json() : null;
      error = res.ok ? '' : 'The desktop guard did not answer.';
    } catch (_) {
      data = null;
      error = 'Start the desktop guard: it logs your MT5 trades.';
    }
    onChange();
  }

  async function post(path, body, headers = { 'Content-Type': 'application/json' }) {
    const res = await fetch(`${api}${path}`, { method: 'POST', headers, body });
    const out = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(out.error || 'Could not save.');
    data = out;
    onChange();
    return out;
  }

  // ---------- trade log ----------
  function tradeCard(t) {
    const pnlCls = t.pnl < 0 ? 'neg' : 'pos';
    const head = `
      <div><b>${esc(t.symbol)}</b> ${t.side === 'buy' ? '▲ Buy' : '▼ Sell'} ${esc(t.volume)} lots ·
        <b class="${pnlCls}">${money(t.pnl)}</b> · <b class="${pnlCls}">${fmtR(t.r)}</b></div>
      <div class="small">${when(t.closed)} · ${esc(t.session)}${t.risk > 0 ? ` · risked ${t.risk.toFixed(2)}` : ' · <span class="warn">no stop loss: R unknown</span>'}</div>`;
    const shot = t.shot ? `<a href="${api}/api/journal/shot/${encodeURIComponent(t.shot)}" target="_blank"><img class="shot" src="${api}/api/journal/shot/${encodeURIComponent(t.shot)}" alt="screenshot"></a>` : '';
    const link = t.link ? `<a href="${esc(t.link)}" target="_blank" rel="noopener">chart link</a>` : '';
    if (t.tagged && filter !== 'edit:' + t.id) {
      return `<div class="trade closed">${head}
        <div>Setup: <b>${esc(t.setup)}</b>${t.mistakes.length ? ` · <span class="warn">${t.mistakes.map(esc).join(', ')}</span>` : ' · clean'}</div>
        ${t.notes ? `<div class="small">${esc(t.notes)}</div>` : ''}
        <div class="row small">${link} <button class="link j-edit" data-id="${esc(t.id)}">edit</button></div>${shot}</div>`;
    }
    const setups = data.setups.map((s) => `<option ${s === t.setup ? 'selected' : ''}>${esc(s)}</option>`).join('');
    const mistakes = data.mistakes.map((m) => `<label class="check"><input type="checkbox" name="mistakes" value="${esc(m)}" ${t.mistakes.includes(m) ? 'checked' : ''}> ${esc(m)}</label>`).join('');
    return `<form class="trade open j-tag" data-id="${esc(t.id)}">${head}
      ${t.must_tag ? '<p class="small warn">Tag this trade to unlock your next one.</p>' : ''}
      <label class="field"><span>Setup</span>
        <select name="setup"><option value="">Pick one…</option>${setups}<option value="__new">+ New setup…</option></select></label>
      <label class="field j-newsetup" hidden><span>New setup name</span><input name="newsetup" maxlength="60"></label>
      <fieldset><legend class="small">Mistakes (tick none if you followed your plan)</legend>${mistakes}</fieldset>
      <label class="field"><span>What happened? What would you do again or differently?</span><textarea name="notes" rows="2">${esc(t.notes)}</textarea></label>
      ${t.risk > 0 && !t.risk_manual ? '' : `<label class="field"><span>Money you risked at your stop (to get R)</span><input type="number" step="0.01" min="0" name="risk" value="${t.risk_manual || ''}"></label>`}
      <label class="field"><span>Chart link (TradingView snapshot, optional)</span><input name="link" value="${esc(t.link)}" placeholder="https://…"></label>
      <label class="field"><span>Screenshot (choose a file, or paste with Ctrl+V here)</span><input type="file" name="shot" accept="image/png,image/jpeg,image/webp"></label>
      ${shot}
      <button>Save</button></form>`;
  }

  function statTable(title, rows, note = '') {
    if (!rows.length) return '';
    const body = rows.map((g) => `<tr>
        <td>${esc(g.name)}${g.trust ? '' : ' <span class="small muted">(few)</span>'}</td>
        <td>${g.trades}</td><td>${g.win_rate}%</td>
        <td class="${(g.avg_r ?? 0) < 0 ? 'neg' : 'pos'}"><b>${fmtR(g.avg_r)}</b></td>
        <td class="${g.pnl < 0 ? 'neg' : 'pos'}">${money(g.pnl)}</td></tr>`).join('');
    return `<h3>${title}</h3>${note}<table class="tbl"><tr><th></th><th>Trades</th><th>Win</th><th>Avg R</th><th>Money</th></tr>${body}</table>`;
  }

  function verdict(st) {
    const o = st.overall;
    if (o.trades < st.min_trust) {
      return `<p class="small">You have <b>${o.trades}</b> logged trade${o.trades === 1 ? '' : 's'}. Under ${st.min_trust} trades a group is marked <i>(few)</i>: treat it as a hint, not proof.</p>`;
    }
    const tagged = st.by_setup.filter((g) => g.name !== '(not tagged)' && g.avg_r !== null);
    if (!tagged.length) return '';
    const best = tagged.reduce((a, b) => (b.avg_r > a.avg_r ? b : a));
    const worst = tagged.reduce((a, b) => (b.avg_r < a.avg_r ? b : a));
    const clean = st.by_mistake.find((g) => g.name === 'No mistakes');
    const parts = [`Best setup: <b>${esc(best.name)}</b> at <b>${fmtR(best.avg_r)}</b> per trade.`];
    if (worst.name !== best.name && worst.avg_r < 0) parts.push(`<b>${esc(worst.name)}</b> loses <b>${fmtR(worst.avg_r)}</b> per trade. Consider dropping it.`);
    const dirty = st.by_mistake.filter((g) => !['No mistakes', '(not tagged)'].includes(g.name) && g.avg_r !== null);
    if (clean && clean.avg_r !== null && dirty.length) {
      const costly = dirty.reduce((a, b) => (b.avg_r * b.trades < a.avg_r * a.trades ? b : a));
      parts.push(`Clean trades average <b>${fmtR(clean.avg_r)}</b>; trades with “${esc(costly.name)}” average <b>${fmtR(costly.avg_r)}</b>.`);
    }
    return `<p class="verdict">${parts.join(' ')}</p>`;
  }

  function statsHTML(st) {
    const o = st.overall;
    return `
      <div class="stats">
        <div><b>${o.trades}</b><span>trades</span></div>
        <div><b>${o.win_rate}%</b><span>win rate</span></div>
        <div><b class="${(o.avg_r ?? 0) < 0 ? 'neg' : 'pos'}">${fmtR(o.avg_r)}</b><span>per trade (expectancy)</span></div>
        <div><b>${o.profit_factor ?? '—'}</b><span>profit factor</span></div>
      </div>
      <p class="small">Average R per trade is your edge: above 0 the setup pays over time, below 0 it costs you. Win rate alone means nothing.${st.no_stop ? ` <span class="warn">${st.no_stop} trade(s) had no stop loss, so their R is unknown.</span>` : ''}</p>
      ${verdict(st)}
      ${statTable('By setup', st.by_setup)}
      ${statTable('By mistake', st.by_mistake, '<p class="small">What your mistakes cost you, in R per trade.</p>')}
      ${statTable('By pair', st.by_symbol)}
      ${statTable('By session (trade open time)', st.by_session)}`;
  }

  function logHTML() {
    if (!data) return `<section class="card"><h2>Trade log</h2><p>${esc(error || 'Loading…')}</p></section>`;
    const todo = data.trades.filter((t) => !t.tagged);
    const list = (filter === 'all' || filter.startsWith('edit:') ? data.trades.slice(0, 60) : todo.slice(0, 30));
    return `
      <section class="card">
        <h2>Trade log <span class="small muted">from MT5, automatic</span></h2>
        <div class="row small">
          <button class="link j-filter ${filter === 'todo' ? 'active' : ''}" data-f="todo">To tag (${todo.length})</button>
          <button class="link j-filter ${filter !== 'todo' ? 'active' : ''}" data-f="all">All (${data.total})</button>
        </div>
        ${data.untagged ? `<p class="warn">Trading is blocked until you tag ${data.untagged === 1 ? 'your last trade' : `your last ${data.untagged} trades`}.</p>` : ''}
        ${list.map(tradeCard).join('') || '<p>Nothing to tag. 👍</p>'}
      </section>
      <section class="card"><h2>Your edge</h2>${statsHTML(data.stats)}</section>
      <section class="card"><h2>Setups and mistakes lists</h2>
        <form class="j-lists">
          <label class="field"><span>Setups (one per line)</span><textarea name="setups" rows="4">${esc(data.setups.join('\n'))}</textarea></label>
          <label class="field"><span>Mistakes (one per line)</span><textarea name="mistakes" rows="5">${esc(data.mistakes.join('\n'))}</textarea></label>
          <button>Save lists</button>
        </form>
      </section>`;
  }

  // ---------- weekly review ----------
  function reviewHTML() {
    if (!data) return `<section class="card"><h2>Weekly review</h2><p>${esc(error || 'Loading…')}</p></section>`;
    const rv = data.review;
    const st = rv.stats;
    const o = st.overall;
    const head = rv.due
      ? '<p class="warn"><b>New week. Trading stays blocked until you review last week.</b></p>'
      : '<p class="small">From Saturday you can review the week that is ending. On Monday, trading stays blocked until last week is reviewed.</p>';
    const done = rv.done
      ? `<div class="verdict"><p><b>Saved.</b> Your focus: “${esc(rv.done.focus)}”</p></div>`
      : '';
    const blocked = rv.untagged ? `<p class="warn">Tag the ${rv.untagged} untagged trade(s) of this week first (Journal tab).</p>` : '';
    const v = rv.done || {};
    return `
      <section class="card">
        <h2>Weekly review: ${esc(rv.week)}</h2>
        ${head}
        <div class="stats">
          <div><b>${o.trades}</b><span>trades</span></div>
          <div><b>${o.win_rate}%</b><span>win rate</span></div>
          <div><b class="${(o.avg_r ?? 0) < 0 ? 'neg' : 'pos'}">${fmtR(o.avg_r)}</b><span>per trade</span></div>
          <div><b class="${o.pnl < 0 ? 'neg' : 'pos'}">${money(o.pnl)}</b><span>money</span></div>
        </div>
        ${statTable('Setups this week', st.by_setup)}
        ${statTable('Mistakes this week', st.by_mistake)}
      </section>
      <section class="card">
        ${done}${blocked}
        <form class="j-review">
          <label class="field"><span>What worked this week? Which setup or habit made money?</span><textarea name="worked" rows="2" required>${esc(v.worked)}</textarea></label>
          <label class="field"><span>Your most costly mistake, and what triggered it?</span><textarea name="mistake" rows="2" required>${esc(v.mistake)}</textarea></label>
          <label class="field"><span>One thing you will focus on next week (shown on Today all week)</span><textarea name="focus" rows="2" required>${esc(v.focus)}</textarea></label>
          <button ${rv.untagged ? 'disabled' : ''}>${rv.done ? 'Update review' : 'Save review'}</button>
        </form>
      </section>`;
  }

  // ---------- events ----------
  async function uploadShot(id, file, toast) {
    if (!file) return;
    try {
      await post(`/api/journal/shot?id=${encodeURIComponent(id)}`, file, { 'Content-Type': file.type });
    } catch (e) { toast(e.message); }
  }

  function bind(toast) {
    document.addEventListener('submit', async (e) => {
      const form = e.target;
      if (!form.matches('.j-tag, .j-review, .j-lists')) return;
      e.preventDefault();
      const f = new FormData(form);
      try {
        if (form.matches('.j-tag')) {
          let setup = f.get('setup');
          if (setup === '__new') setup = String(f.get('newsetup') || '').trim();
          const body = { id: form.dataset.id, setup, mistakes: f.getAll('mistakes'), notes: f.get('notes'), link: f.get('link') };
          if (form.elements.risk) body.risk = Number(f.get('risk') || 0);
          const file = form.elements.shot.files[0];
          await post('/api/journal/tag', JSON.stringify(body));
          if (file) await uploadShot(form.dataset.id, file, toast);
          if (filter.startsWith('edit:')) filter = 'all';
          toast('Saved.');
        } else if (form.matches('.j-review')) {
          await post('/api/journal/review', JSON.stringify({ worked: f.get('worked'), mistake: f.get('mistake'), focus: f.get('focus') }));
          toast('Review saved. Have a focused week.');
        } else {
          const lines = (k) => String(f.get(k) || '').split('\n').map((x) => x.trim()).filter(Boolean);
          await post('/api/journal/lists', JSON.stringify({ setups: lines('setups'), mistakes: lines('mistakes') }));
          toast('Lists saved.');
        }
      } catch (err) { toast(err.message); }
    });
    document.addEventListener('change', (e) => {
      if (e.target.matches('.j-tag select[name=setup]')) {
        e.target.closest('form').querySelector('.j-newsetup').hidden = e.target.value !== '__new';
      }
    });
    document.addEventListener('click', (e) => {
      if (e.target.matches('.j-filter')) { filter = e.target.dataset.f; onChange(); }
      if (e.target.matches('.j-edit')) { filter = 'edit:' + e.target.dataset.id; onChange(); }
    });
    document.addEventListener('paste', (e) => {
      const form = e.target.closest && e.target.closest('.j-tag');
      if (!form) return;
      const item = Array.from(e.clipboardData?.items || []).find((i) => i.type.startsWith('image/'));
      if (!item) return;
      e.preventDefault();
      uploadShot(form.dataset.id, item.getAsFile(), toast).then(() => toast('Screenshot added.'));
    });
  }

  window.TDJ = {
    init(opts) { api = opts.api; onChange = opts.onChange; bind(opts.toast); },
    load,
    logHTML,
    reviewHTML,
    get data() { return data; },
  };
})();
