// Run: node --test tests/
const test = require('node:test');
const assert = require('node:assert');
const TD = require('../web/logic.js');

const S = TD.DEFAULT_SETTINGS;
const london = S.sessions[0];
const ny = S.sessions[1];

test('London session open in winter (GMT): 08:00 London = 15:00 Phnom Penh', () => {
  const inside = new Date('2026-12-07T09:30:00Z'); // Monday 09:30 London
  const st = TD.sessionStatus(london, inside);
  assert.equal(st.open, true);
  assert.equal(st.endsAt.toISOString(), '2026-12-07T12:00:00.000Z');
  assert.equal(TD.sessionStatus(london, new Date('2026-12-07T07:59:00Z')).open, false);
  assert.equal(TD.sessionStatus(london, new Date('2026-12-07T12:00:00Z')).open, false);
});

test('London session follows summer time (BST)', () => {
  // 1 July 2026 is a Wednesday. 08:00 BST = 07:00 UTC
  assert.equal(TD.sessionStatus(london, new Date('2026-07-01T07:05:00Z')).open, true);
  assert.equal(TD.sessionStatus(london, new Date('2026-07-01T11:30:00Z')).open, false);
});

test('Closed on weekends', () => {
  assert.equal(TD.sessionStatus(london, new Date('2026-12-05T09:30:00Z')).open, false); // Saturday
});

test('nextOpen finds the exact minute, skipping the weekend', () => {
  const sat = new Date('2026-12-05T10:00:00Z');
  assert.equal(TD.nextOpen(london, sat).toISOString(), '2026-12-07T08:00:00.000Z');
  // New York 08:30 EST = 13:30 UTC
  assert.equal(TD.nextOpen(ny, new Date('2026-12-07T13:00:00Z')).toISOString(), '2026-12-07T13:30:00.000Z');
});

test('overnight sessions', () => {
  const night = { name: 'N', tz: 'UTC', start: '22:00', end: '02:00', days: [1], enabled: true };
  assert.equal(TD.sessionStatus(night, new Date('2026-12-07T23:00:00Z')).open, true); // Mon night
  assert.equal(TD.sessionStatus(night, new Date('2026-12-08T01:00:00Z')).open, true); // Tue early, started Mon
  assert.equal(TD.sessionStatus(night, new Date('2026-12-09T01:00:00Z')).open, false); // Wed early, Tue not enabled
});

test('marketStatus picks open sessions or the next one', () => {
  const m = TD.marketStatus(S.sessions, new Date('2026-12-07T09:00:00Z'));
  assert.deepEqual(m.sessions, ['London']);
  const c = TD.marketStatus(S.sessions, new Date('2026-12-07T12:30:00Z'));
  assert.equal(c.open, false);
  assert.equal(c.nextName, 'New York');
});

test('emotional check-in', () => {
  const good = { sleep: 'good', confidence: 7, calm: 8, feelings: ['calm', 'focused'], acceptLoss: true, followPlan: true };
  assert.equal(TD.evaluateCheckin(good, S).passed, true);
  assert.equal(TD.evaluateCheckin({ ...good, feelings: ['revenge'] }, S).passed, false);
  assert.equal(TD.evaluateCheckin({ ...good, confidence: 4 }, S).passed, false);
  assert.equal(TD.evaluateCheckin({ ...good, sleep: 'poor' }, S).passed, false);
  assert.equal(TD.evaluateCheckin({ ...good, acceptLoss: false }, S).passed, false);
});

const goodSetup = {
  direction: 'long', entry: 100, sl: 99, tp: 102.5, riskPct: 1,
  htfTrend: 'up', keyLevel: 'sr', levelTested: true, candle: 'pin', candleClosed: true,
  stopBeyondStructure: true, noNews: true, inPlan: true,
};

test('price-action setup passes when every rule is met', () => {
  const v = TD.evaluateSetup(goodSetup, S);
  assert.deepEqual(v.problems, []);
  assert.equal(v.rr, 2.5);
});

test('setup fails on low R:R, no candle, too much risk, counter-trend, mid-range', () => {
  assert.equal(TD.evaluateSetup({ ...goodSetup, tp: 101 }, S).passed, false);
  assert.equal(TD.evaluateSetup({ ...goodSetup, candle: 'none' }, S).passed, false);
  assert.equal(TD.evaluateSetup({ ...goodSetup, riskPct: 2 }, S).passed, false);
  assert.equal(TD.evaluateSetup({ ...goodSetup, htfTrend: 'down' }, S).passed, false);
  assert.equal(TD.evaluateSetup({ ...goodSetup, htfTrend: 'down', counterTrendAtLevel: true }, S).passed, true);
  assert.equal(TD.evaluateSetup({ ...goodSetup, htfTrend: 'range' }, S).passed, false);
  assert.equal(TD.evaluateSetup({ ...goodSetup, sl: 101 }, S).passed, false); // stop on wrong side
});

function day(trades, extra = {}) {
  return { startBalance: 1000, trades, checkin: { passed: true, at: Date.parse('2026-12-07T08:30:00Z') }, ...extra };
}
const openMarket = TD.marketStatus(S.sessions, new Date('2026-12-07T09:00:00Z'));
const now = new Date('2026-12-07T09:00:00Z');

test('daily lock: max loss, target, trade count, losing streak', () => {
  assert.equal(TD.lockState(day([]), S, now, openMarket).canTrade, true);
  const loss = TD.lockState(day([{ status: 'closed', pnl: -20 }]), S, now, openMarket);
  assert.equal(loss.dayLocked, true); // -2 %
  const target = TD.lockState(day([{ status: 'closed', pnl: 30 }]), S, now, openMarket);
  assert.equal(target.dayLocked, true); // +3 %
  const streak = TD.lockState(day([{ status: 'closed', pnl: -5 }, { status: 'closed', pnl: -5 }]), S, now, openMarket);
  assert.equal(streak.dayLocked, true);
  const count = TD.lockState(day([1, 2].map(() => ({ status: 'closed', pnl: 1 }))), S, now, openMarket);
  assert.equal(count.dayLocked, true);
});

test('needs a check-in and a balance; failed check-in cools down', () => {
  assert.deepEqual(TD.lockState(day([], { checkin: null }), S, now, openMarket).needs, ['checkin']);
  assert.deepEqual(TD.lockState(day([], { startBalance: null }), S, now, openMarket).needs, ['balance']);
  const failed = TD.lockState(day([], { checkin: { passed: false, at: now.getTime() - 10 * 60000 } }), S, now, openMarket);
  assert.equal(failed.canTrade, false);
  assert.match(failed.reasons[0], /Cool down/);
  const expired = TD.lockState(day([], { checkin: { passed: true, at: now.getTime() - 4 * 3600000 } }), S, now, openMarket);
  assert.deepEqual(expired.needs, ['checkin']);
});

test('pass: outside sessions is allowed with advice; open trade keeps platform usable', () => {
  const closed = TD.marketStatus(S.sessions, new Date('2026-12-07T12:30:00Z'));
  const t = new Date('2026-12-07T10:30:00Z');
  const off = TD.lockState(day([]), S, t, closed);
  assert.equal(TD.computePass(off, closed, t).allowed, true);
  assert.match(off.advice, /recommended sessions/);
  const withOpen = TD.lockState(day([{ status: 'open' }]), S, t, closed);
  assert.equal(TD.computePass(withOpen, closed, t).mode, 'manage');
  const ok = TD.computePass(TD.lockState(day([]), S, now, openMarket), openMarket, now);
  assert.equal(ok.allowed, true);
  assert.equal(ok.until, Date.parse('2026-12-07T11:30:00Z')); // check-in at 08:30 + 3h
});
