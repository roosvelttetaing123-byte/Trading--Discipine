/* Trade log and stats. Notes are optional. Data comes from the desktop guard,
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
  let filter = 'all';   // all | edit:<id>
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
      <div class="small">${when(t.closed)} · ${esc(t.session)}${t.risk > 0 ? ` · risked ${t.risk.toFixed(2)}` : ' · <span class="warn">no stop loss</span>'}</div>`;
    const shot = t.shot ? `<a href="${api}/api/journal/shot/${encodeURIComponent(t.shot)}" target="_blank"><img class="shot" src="${api}/api/journal/shot/${encodeURIComponent(t.shot)}" alt="screenshot"></a>` : '';
    const link = t.link ? `<a href="${esc(t.link)}" target="_blank" rel="noopener">chart</a>` : '';
    if (!t.tagged && filter !== 'edit:' + t.id) {
      return `<div class="trade closed">${head}
        <div class="row small">${link} <button class="link j-edit" data-id="${esc(t.id)}">add notes</button></div>${shot}</div>`;
    }
    if (t.tagged && filter !== 'edit:' + t.id) {
      return `<div class="trade closed">${head}
        <div>Trade type: <b>${esc(t.setup)}</b>${t.mistakes.length ? ` · <span class="warn">${t.mistakes.map(esc).join(', ')}</span>` : ' · no mistakes'}</div>
        ${t.notes ? `<div class="small">${esc(t.notes)}</div>` : ''}
        <div class="row small">${link} <button class="link j-edit" data-id="${esc(t.id)}">edit</button></div>${shot}</div>`;
    }
    const setups = data.setups.map((s) => `<option ${s === t.setup ? 'selected' : ''}>${esc(s)}</option>`).join('');
    const mistakes = data.mistakes.map((m) => `<label class="check"><input type="checkbox" name="mistakes" value="${esc(m)}" ${t.mistakes.includes(m) ? 'checked' : ''}> ${esc(m)}</label>`).join('');
    return `<form class="trade open j-tag" data-id="${esc(t.id)}">${head}
      <label class="field"><span><b>Trade type</b></span>
        <select name="setup"><option value="">Choose…</option>${setups}<option value="__new">+ Add a new trade type…</option></select></label>
      <label class="field j-newsetup" hidden><span>Name of the new trade type</span><input name="newsetup" maxlength="60"></label>
      <fieldset><legend class="small"><b>Mistakes</b> (optional). Tick what went wrong. Tick nothing if you followed your plan.</legend>${mistakes}</fieldset>
      <label class="field"><span><b>Notes</b> (optional). What happened? What will you do next time?</span><textarea name="notes" rows="2">${esc(t.notes)}</textarea></label>
      ${t.risk > 0 && !t.risk_manual ? '' : `<label class="field"><span><b>Risk</b> (optional). How much money would you lose if the stop loss was hit?</span><input type="number" step="0.01" min="0" name="risk" value="${t.risk_manual || ''}"></label>`}
      <label class="field"><span><b>Chart link</b> (optional)</span><input name="link" value="${esc(t.link)}" placeholder="https://…"></label>
      <label class="field"><span><b>Chart picture</b> (optional). Choose a file, or press Ctrl+V here.</span><input type="file" name="shot" accept="image/png,image/jpeg,image/webp"></label>
      ${shot}
      <button>Save</button></form>`;
  }

  function statTable(title, rows, note = '') {
    if (!rows.length) return '';
    const body = rows.map((g) => `<tr>
        <td>${esc(g.name)}${g.trust ? '' : ' <span class="small muted">(few trades)</span>'}</td>
        <td>${g.trades}</td><td>${g.win_rate}%</td>
        <td class="${(g.avg_r ?? 0) < 0 ? 'neg' : 'pos'}"><b>${fmtR(g.avg_r)}</b></td>
        <td class="${g.pnl < 0 ? 'neg' : 'pos'}">${money(g.pnl)}</td></tr>`).join('');
    return `<h3>${title}</h3>${note}<table class="tbl"><tr><th></th><th>Trades</th><th>Wins</th><th>Avg R</th><th>Money</th></tr>${body}</table>`;
  }

  function verdict(st) {
    const o = st.overall;
    if (o.trades < st.min_trust) {
      return `<p class="small">You have <b>${o.trades}</b> trade${o.trades === 1 ? '' : 's'} saved. With less than ${st.min_trust} trades, the numbers can be luck. Keep going.</p>`;
    }
    const tagged = st.by_setup.filter((g) => g.name !== '(no notes yet)' && g.avg_r !== null);
    if (!tagged.length) return '';
    const best = tagged.reduce((a, b) => (b.avg_r > a.avg_r ? b : a));
    const worst = tagged.reduce((a, b) => (b.avg_r < a.avg_r ? b : a));
    const clean = st.by_mistake.find((g) => g.name === 'No mistakes');
    const parts = [`Best trade type: <b>${esc(best.name)}</b>, <b>${fmtR(best.avg_r)}</b> per trade.`];
    if (worst.name !== best.name && worst.avg_r < 0) parts.push(`<b>${esc(worst.name)}</b> loses <b>${fmtR(worst.avg_r)}</b> per trade. Maybe stop trading it.`);
    const dirty = st.by_mistake.filter((g) => !['No mistakes', '(no notes yet)'].includes(g.name) && g.avg_r !== null);
    if (clean && clean.avg_r !== null && dirty.length) {
      const costly = dirty.reduce((a, b) => (b.avg_r * b.trades < a.avg_r * a.trades ? b : a));
      parts.push(`Trades with no mistakes: <b>${fmtR(clean.avg_r)}</b> each. Trades with “${esc(costly.name)}”: <b>${fmtR(costly.avg_r)}</b> each.`);
    }
    return `<p class="verdict">${parts.join(' ')}</p>`;
  }

  function statsHTML(st) {
    const o = st.overall;
    return `
      <div class="stats">
        <div><b>${o.trades}</b><span>trades</span></div>
        <div><b>${o.win_rate}%</b><span>wins</span></div>
        <div><b class="${(o.avg_r ?? 0) < 0 ? 'neg' : 'pos'}">${fmtR(o.avg_r)}</b><span>average per trade</span></div>
        <div><b class="${o.pnl < 0 ? 'neg' : 'pos'}">${money(o.pnl)}</b><span>money</span></div>
      </div>
      <p class="small"><b>What is R?</b> 1R = the money you risk on one trade (from entry to stop loss). +2R = you won 2 times your risk. −1R = you lost your full risk. If the average is above 0, this trade type makes money over time. Below 0, it loses money.${st.no_stop ? ` <span class="warn">${st.no_stop} trade(s) had no stop loss, so R can't be counted for them.</span>` : ''}</p>
      ${verdict(st)}
      ${statTable('By trade type', st.by_setup)}
      ${statTable('By mistake', st.by_mistake, '<p class="small">How much each mistake costs you, per trade.</p>')}
      ${statTable('By pair', st.by_symbol)}
      ${statTable('By market session (when you opened the trade)', st.by_session)}`;
  }

  function logHTML() {
    if (!data) return `<section class="card"><h2>My trades</h2><p>${esc(error || 'Loading…')}</p></section>`;
    return `
      <section class="card">
        <h2>My trades <span class="small muted">MT5 adds them by itself. Notes are optional.</span></h2>
        ${data.trades.slice(0, 60).map(tradeCard).join('') || '<p>No closed trades yet.</p>'}
      </section>
      <section class="card"><h2>What makes you money</h2>${statsHTML(data.stats)}</section>
      <section class="card"><h2>Edit your lists</h2>
        <form class="j-lists">
          <label class="field"><span>Trade types (one per line)</span><textarea name="setups" rows="4">${esc(data.setups.join('\n'))}</textarea></label>
          <label class="field"><span>Mistakes (one per line)</span><textarea name="mistakes" rows="5">${esc(data.mistakes.join('\n'))}</textarea></label>
          <button>Save lists</button>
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
      if (!form.matches('.j-tag, .j-lists')) return;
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
        } else {
          const lines = (k) => String(f.get(k) || '').split('\n').map((x) => x.trim()).filter(Boolean);
          await post('/api/journal/lists', JSON.stringify({ setups: lines('setups'), mistakes: lines('mistakes') }));
          toast('Saved.');
        }
      } catch (err) { toast(err.message); }
    });
    document.addEventListener('change', (e) => {
      if (e.target.matches('.j-tag select[name=setup]')) {
        e.target.closest('form').querySelector('.j-newsetup').hidden = e.target.value !== '__new';
      }
    });
    document.addEventListener('click', (e) => {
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
    get data() { return data; },
  };
})();
