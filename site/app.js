'use strict';
/* NBA Matchup Board — static front end. Reads data/*.json produced by build/build_data.py,
   and polls ESPN directly (CORS-enabled) for live scores between data rebuilds. */

const $ = (s, el = document) => el.querySelector(s);
const app = $('#app');
const TZ = 'Australia/Sydney';
const ESPN = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba';
const S = { meta: null, index: null, league: null, games: {}, ver: '' };
let timers = [];
const clearTimers = () => { timers.forEach(clearInterval); timers = []; };

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = v => (v === null || v === undefined || Number.isNaN(+v)) ? null : +v;
const ord = n => { if (n == null) return ''; const s = ['th', 'st', 'nd', 'rd'], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); };

function fmtBy(f, v, d = 1) {
  v = num(v);
  if (v === null) return '–';
  switch (f) {
    case 'pct': return (v * 100).toFixed(d) + '%';
    case 'sf1': return (v > 0 ? '+' : '') + v.toFixed(1);
    case 'f0': return v.toFixed(0);
    case 'f2': return v.toFixed(2);
    default: return v.toFixed(d);
  }
}
const MET = {};
const fm = (k, v) => fmtBy(MET[k]?.fmt, v);
const pct = (v, d = 1) => fmtBy('pct', v, d);
const f1 = v => fmtBy('f1', v);
const sgn = v => fmtBy('sf1', v);
const dec = a => { a = num(a); if (a === null || a === 0) return null; return a > 0 ? 1 + a / 100 : 1 + 100 / -a; };
const decS = a => { const d = dec(a); return d ? '$' + d.toFixed(2) : '–'; };
const rkClass = r => !r ? '' : r <= 5 ? 't-top' : r <= 10 ? 't-good' : r >= 26 ? 't-bottom' : r >= 21 ? 't-poor' : '';
const chip = (cls, text, title) => `<span class="chip ${esc(cls)}"${title ? ` title="${esc(title)}"` : ''}>${esc(text)}</span>`;

const fmtDT = new Intl.DateTimeFormat('en-AU', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
const fmtT = new Intl.DateTimeFormat('en-AU', { timeZone: TZ, hour: 'numeric', minute: '2-digit' });
const fmtD = new Intl.DateTimeFormat('en-AU', { timeZone: TZ, weekday: 'short', day: 'numeric', month: 'short' });
const keyFmt = new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' });
const etKey = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' });
const dayKey = d => keyFmt.format(new Date(d));
function dayLabel(k) {
  const today = dayKey(Date.now());
  const add = n => dayKey(Date.now() + n * 864e5);
  if (k === today) return 'Today';
  if (k === add(1)) return 'Tomorrow';
  if (k === add(-1)) return 'Yesterday';
  return fmtD.format(new Date(k + 'T12:00:00'));
}
const ago = iso => { const m = Math.round((Date.now() - new Date(iso)) / 6e4); return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`; };

async function getJSON(url) {
  const r = await fetch(url, { cache: 'no-store' });
  if (!r.ok) throw new Error(`${r.status} loading ${url}`);
  return r.json();
}
async function loadMeta() {
  S.meta = await getJSON(`data/meta.json?t=${Date.now()}`);
  S.ver = encodeURIComponent(S.meta.updated);
  (S.meta.metrics || []).forEach(m => { MET[m.k] = m; });
  $('#updated').textContent = `Data updated ${ago(S.meta.updated)}`;
  $('#updated').title = new Date(S.meta.updated).toString();
}
const loadIndex = async () => (S.index = await getJSON(`data/index.json?v=${S.ver}`));
const loadLeague = async () => (S.league = S.league?.v === S.ver ? S.league : { ...(await getJSON(`data/league.json?v=${S.ver}`)), v: S.ver });
const loadGame = async id => getJSON(`data/games/${encodeURIComponent(id)}.json?v=${S.ver}`);

function spreadText(homeSpread, home, away) {
  const s = num(homeSpread);
  if (s === null) return '–';
  if (s === 0) return 'PK';
  return s < 0 ? `${home} ${s}` : `${away} -${s}`;
}

/* ------------------------------------------------------------------ sortable table */
function table(el, cols, rows, opts = {}) {
  const st = el._sort || { k: opts.sortKey, asc: !!opts.asc };
  el._sort = st;
  const col = cols.find(c => c.k === st.k);
  const data = rows.slice();
  if (col) {
    const val = col.val || (r => r[col.k]);
    data.sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      const c = typeof x === 'string' ? x.localeCompare(y) : x - y;
      return st.asc ? c : -c;
    });
  }
  el.innerHTML = `<div class="tbl-wrap"><table><thead><tr>${cols.map(c => `<th class="${c.n ? 'n ' : ''}${c.nosort ? '' : 'sort'}${c.k === st.k ? ' sorted' + (st.asc ? ' asc' : '') : ''}" data-k="${esc(c.k)}"${c.title ? ` title="${esc(c.title)}"` : ''}>${esc(c.label)}</th>`).join('')}</tr></thead>
  <tbody>${data.map(r => `<tr${opts.rowAttr ? opts.rowAttr(r) : ''}>${cols.map(c => {
    const cls = [c.n ? 'n' : '', c.cls ? c.cls(r) : ''].join(' ').trim();
    return `<td${cls ? ` class="${cls}"` : ''}${c.tip ? ` title="${esc(c.tip(r))}"` : ''}>${c.html ? c.html(r) : esc(r[c.k] ?? '–')}</td>`;
  }).join('')}</tr>`).join('')}</tbody></table></div>`;
  el.querySelectorAll('th.sort').forEach(th => th.addEventListener('click', () => {
    const k = th.dataset.k;
    if (st.k === k) st.asc = !st.asc; else { st.k = k; st.asc = !!cols.find(c => c.k === k)?.ascFirst; }
    table(el, cols, rows, opts);
  }));
}

function seg(options, cur, onPick) {
  const wrap = document.createElement('div');
  wrap.className = 'seg';
  options.forEach(([v, label]) => {
    const b = document.createElement('button');
    b.textContent = label;
    if (v === cur) b.className = 'on';
    b.onclick = () => { wrap.querySelectorAll('button').forEach(x => x.classList.remove('on')); b.classList.add('on'); onPick(v); };
    wrap.appendChild(b);
  });
  return wrap;
}

const unitsTxt = u => u == null ? '' : u > 0 ? `${+u.toFixed(2)}u` : 'pass';
const resChip = r => r === 'win' ? chip('good', 'Won') : r === 'loss' ? chip('bad', 'Lost') : r === 'push' ? chip('neutral', 'Push') : r === 'void' ? chip('neutral', 'Void') : r === 'open' ? chip('warn', 'Waiting') : '';
const pickTag = x => `${x.units != null ? ` <span class="units">${unitsTxt(x.units)}</span>` : ''}${x.result ? ' ' + resChip(x.result) : ''}`;

function playerEdgeLine(e) {
  const P = (e && e.players) || [];
  if (!P.length) return '';
  return `<div class="pedge"><b>Player edges (strong):</b> ${P.map(x => `<span class="pick">${esc(x.name)} ${esc(x.side)} ${x.line} ${esc(x.label)}</span> <span class="muted small">@ $${x.price.toFixed(2)}</span>${pickTag(x)}`).join(' · ')}</div>`;
}

function edgeBox(e, compact) {
  if (!e) return '';
  const lock = e.locked ? ` <span class="muted small">(locked at tip-off)</span>` : '';
  if (!e.bets || !e.bets.length) return `<div class="edge none"><b>Our edge${lock}:</b> ${esc(e.locked && !(e.players || []).length ? 'No edge at tip-off.' : e.headline)}${playerEdgeLine(e)}</div>`;
  const strong = e.bets.some(b => b.strength === 'Strong');
  const picks = e.bets.map(b => `<span class="pick">${esc(b.pick)}</span> <span class="muted small">(${b.strength.toLowerCase()})</span>${pickTag(b)}`).join(' · ');
  return `<div class="edge ${strong ? 'strong' : 'lean'}"><b>Our edge${lock}:</b> ${picks}${!compact && e.note ? `<div class="small">${esc(e.note)}</div>` : ''}${playerEdgeLine(e)}</div>`;
}

/* ------------------------------------------------------------------ games list */
let curDay = null;
async function viewGames() {
  await loadIndex();
  const games = S.index.games || [];
  const days = {};
  games.forEach(g => { (days[dayKey(g.date)] ||= []).push(g); });
  const keys = Object.keys(days).sort();
  const today = dayKey(Date.now());
  if (!curDay || !days[curDay]) curDay = keys.find(k => k >= today) || keys[keys.length - 1];
  app.innerHTML = `<h1>NBA games</h1><div class="muted">Every game in the window, in Sydney time. Click a game for the full breakdown.</div>
    <div class="daytabs">${keys.map(k => `<button data-k="${k}" class="${k === curDay ? 'on' : ''}">${dayLabel(k)} <span class="muted">(${days[k].length})</span></button>`).join('')}</div>
    <div id="stakebar"></div><div class="games" id="glist"></div>`;
  app.querySelectorAll('.daytabs button').forEach(b => b.onclick = () => { curDay = b.dataset.k; viewGames(); });
  const draw = () => {
    const G = days[curDay] || [];
    const tot = G.reduce((a, g) => a + ((g.stake || {}).units || 0), 0), nb = G.reduce((a, g) => a + ((g.stake || {}).bets || 0), 0);
    const st = G.reduce((a, g) => a + ((g.stake || {}).strong_units || 0), 0);
    const sk = S.meta.staking || {};
    const banner = tot ? `<div class="card small"><b>Suggested stakes for this day:</b> ${+tot.toFixed(2)}u across ${nb} bets (strong edges only: ${+st.toFixed(2)}u). 1u = 1% of your bankroll.
      ${tot > 20 ? ` ${chip('warn', 'High exposure')} That's ${tot.toFixed(0)}% of your bankroll on one day. Results across one night are linked (same games, same model), so consider betting only the Strong edges or scaling every stake down to keep the day under ~20u.` : ''}
      <div class="muted">Max stake per bet: <b>${sk.max_units || 2.5}u</b>${sk.proven ? ' (model has proven itself on the results log: 5u unlocked)' : ` while the model proves itself. 5u unlocks after ${sk.need || 300} graded staked bets with a positive units ROI and wins at or above what the model expected (${sk.n || 0}/${sk.need || 300} so far).`}</div></div>` : '';
    $('#glist').innerHTML = (G.map(gameCard).join('') || '<p class="muted">No games.</p>');
    $('#stakebar').innerHTML = banner;
  };
  draw();
  const liveish = games.filter(g => g.state === 'in' || (g.state === 'pre' && new Date(g.date) - Date.now() < 3 * 36e5));
  if (liveish.length) {
    timers.push(setInterval(async () => {
      const dates = [...new Set(liveish.map(g => etKey.format(new Date(g.date)).replace(/-/g, '')))];
      for (const d of dates) {
        try {
          const sb = await getJSON(`${ESPN}/scoreboard?dates=${d}`);
          (sb.events || []).forEach(e => {
            const g = games.find(x => x.id === e.id);
            if (!g) return;
            const c = e.competitions[0];
            const comp = Object.fromEntries(c.competitors.map(x => [x.homeAway, x]));
            g.hs = +comp.home.score || 0; g.as = +comp.away.score || 0;
            g.state = c.status.type.state; g.detail = c.status.type.shortDetail;
          });
        } catch (e) { /* keep last values */ }
      }
      draw();
    }, 60000));
  }
}

function teamRow(t, score, showScore, won) {
  return `<div class="trow"><img src="${esc(t.logo)}" alt="" loading="lazy">
    <div><span class="tn">${esc(t.short || t.abbr)}</span> <span class="muted small">${esc(t.rec)} · net ${sgn(t.net)}</span>
    <div class="chips">${(t.chips || []).map(c => chip(c[0], c[1])).join('')}${t.lineup ? chip(t.lineup === 'Confirmed' ? 'good' : 'neutral', 'Lineup ' + t.lineup.toLowerCase()) : ''}</div></div>
    <div class="score${won ? '' : showScore ? ' muted' : ''}">${showScore ? score : ''}</div></div>`;
}

function gameCard(g) {
  const started = g.state !== 'pre';
  const when = g.state === 'in' ? `<span class="live">● LIVE ${esc(g.detail || '')}</span>` : g.state === 'post' ? esc(g.detail || 'Final') : fmtT.format(new Date(g.date));
  const o = g.odds || {}, p = g.proj || {};
  const flags = (g.mm || []).map(m => chip(m.includes('defence') ? 'bad' : 'good', m));
  return `<a class="gcard" href="#/game/${g.id}">
    <div class="when"><span>${when}</span><span>${esc(g.note || g.broadcast || '')}</span></div>
    ${teamRow(g.away, g.as, started, g.as > g.hs)}
    ${teamRow(g.home, g.hs, started, g.hs > g.as)}
    <div class="lines">
      <div><span class="muted">Market (${esc('DK')})</span><b>${spreadText(o.spread, g.home.abbr, g.away.abbr)}</b><span class="muted">O/U ${o.total ?? '–'}</span></div>
      <div><span class="muted">Our line</span><b>${spreadText(p.home_spread, g.home.abbr, g.away.abbr)}</b><span class="muted">Total ${p.total ?? '–'}</span></div>
      <div><span class="muted">Our win %</span><b>${p.p_home != null ? (p.p_home >= 0.5 ? `${g.home.abbr} ${(p.p_home * 100).toFixed(0)}%` : `${g.away.abbr} ${((1 - p.p_home) * 100).toFixed(0)}%`) : '–'}</b><span class="muted">ML ${decS(o.hml)} / ${decS(o.aml)}</span></div>
    </div>
    ${edgeBox(g.edge, true)}
    ${flags.length ? `<div class="flagline">${flags.join('')}</div>` : ''}
  </a>`;
}

/* ------------------------------------------------------------------ game page */
const SECTIONS = [['edge', 'Our edge'], ['props', 'Player edges'], ['summary', 'Summary'], ['market', 'Our line vs bookies'], ['build', 'Expected points'], ['news', 'Injuries & lineups'],
  ['spot', 'Schedule spot'], ['compare', 'Team comparison'], ['mismatch', 'Mismatches'], ['form', 'Form vs norm'],
  ['dvp', 'Defence vs position'], ['rosters', 'Rosters'], ['rotation', 'Rotation'], ['meet', 'Meetings'], ['notes', 'Data notes']];

async function viewGame(id) {
  let g;
  try { g = await loadGame(id); } catch (e) {
    app.innerHTML = `<p class="err">That game isn't in the current data window (only recent and upcoming games are kept). <a href="#/">Back to games</a></p>`;
    return;
  }
  S.games[id] = g;
  const A = g.teams[g.away], H = g.teams[g.home];
  app.innerHTML = `<p class="small"><a href="#/">← All games</a></p>
    <section class="card" id="hdr"></section>
    <nav class="subnav">${SECTIONS.map(([k, l]) => `<a href="javascript:void(0)" data-go="${k}">${l}</a>`).join('')}</nav>
    ${SECTIONS.map(([k, l]) => `<section class="card" id="s-${k}"><h2>${l}</h2><div class="body"></div></section>`).join('')}`;
  app.querySelectorAll('[data-go]').forEach(a => a.onclick = () => $('#s-' + a.dataset.go).scrollIntoView({ behavior: 'smooth' }));
  const body = k => $(`#s-${k} .body`);
  renderHeader(g, A, H);
  renderEdge(body('edge'), g, A, H);
  renderProps(body('props'), g, A, H);
  renderSummary(body('summary'), g, A, H);
  renderMarket(body('market'), g, A, H);
  renderBuild(body('build'), g, A, H);
  renderNews(body('news'), g, A, H);
  renderSpot(body('spot'), g, A, H);
  renderCompare(body('compare'), g, A, H);
  renderMismatch(body('mismatch'), g, A, H);
  renderForm(body('form'), g, A, H);
  renderDvp(body('dvp'), g, A, H);
  renderRosters(body('rosters'), g, A, H);
  renderRotation(body('rotation'), g, A, H);
  renderMeetings(body('meet'), g, A, H);
  renderNotes(body('notes'), g);
  if (g.state !== 'post') {
    timers.push(setInterval(async () => {
      try {
        const s = await getJSON(`${ESPN}/summary?event=${id}`);
        const c = s.header.competitions[0];
        const comp = Object.fromEntries(c.competitors.map(x => [x.homeAway, x]));
        g.hs = +comp.home.score || 0; g.as = +comp.away.score || 0;
        g.state = c.status.type.state; g.detail = c.status.type.shortDetail;
        renderHeader(g, A, H);
      } catch (e) { /* ignore */ }
    }, 60000));
  }
}

function renderHeader(g, A, H) {
  const started = g.state !== 'pre';
  const status = g.state === 'in' ? `<span class="live" style="color:var(--crit);font-weight:700">● LIVE ${esc(g.detail || '')}</span>` : g.state === 'post' ? esc(g.detail || 'Final') : fmtDT.format(new Date(g.date));
  const side = (t, right, score) => `<div class="side ${right ? 'right' : ''}">
      ${right ? '' : `<img src="${esc(t.logo)}" alt="">`}
      <div><div class="tname"><span class="dot ${right ? 'home' : 'away'}"></span>${esc(t.name)}</div>
      <div class="muted small">${t.season ? `${t.season.w}-${t.season.l}` : ''} · ${right ? 'Home' : 'Away'}${t.coach ? ' · ' + esc(t.coach) : ''}</div></div>
      ${started ? `<div class="big">${score}</div>` : ''}
      ${right ? `<img src="${esc(t.logo)}" alt="">` : ''}</div>`;
  $('#hdr').innerHTML = `<div class="ghead">${side(A, false, g.as)}
    <div class="mid"><div>${status}</div><div class="muted small">${esc(g.venue || '')}${g.city ? ', ' + esc(g.city) : ''}</div>
    <div class="muted small">${esc(g.broadcast || '')}${g.note ? ' · ' + esc(g.note) : ''}</div></div>
    ${side(H, true, g.hs)}</div>`;
}

function renderEdge(el, g, A, H) {
  const e = g.edge || {}, P = g.projection, M = g.market;
  let h = edgeBox(e, false);
  if (P && M) {
    const m = P.main;
    h += `<div class="tbl-wrap"><table><thead><tr><th></th><th class="n">Bookies (${esc(M.book || '')})</th><th class="n">Our line</th></tr></thead><tbody>
      <tr><td>Line</td><td class="n">${spreadText(M.spread, H.abbr, A.abbr)}</td><td class="n">${spreadText(m.home_spread, H.abbr, A.abbr)}</td></tr>
      <tr><td>Total points</td><td class="n">${M.total ?? '–'}</td><td class="n">${m.total}</td></tr>
      <tr><td>${esc(H.abbr)} win chance</td><td class="n">${M.devig ? pct(M.devig.home, 0) : '–'}</td><td class="n">${pct(m.p_home, 0)}</td></tr></tbody></table></div>`;
  }
  if (e.bets && e.bets.length) {
    h += `<h3>The bets</h3><div class="tbl-wrap"><table><thead><tr><th>Bet</th><th>Type</th><th>Our number</th><th>Gap to bookies</th><th class="n">Our chance it wins</th><th>Strength</th><th class="n">Price</th><th class="n">Stake</th><th>Result</th></tr></thead><tbody>
      ${e.bets.map(b => `<tr><td><b>${esc(b.pick)}</b></td><td>${esc(b.market)}</td><td>${esc(b.ours)}</td><td>${esc(b.gap_txt)}</td><td class="n">${pct(b.prob, 0)}</td><td>${chip(b.strength === 'Strong' ? 'good' : 'warn', b.strength)}</td><td class="n">${b.price ? '$' + b.price.toFixed(2) : '–'}</td><td class="n"><b>${b.units == null ? '–' : unitsTxt(b.units)}</b></td><td>${resChip(b.result)} <span class="small muted">${esc(b.actual || '')}</span></td></tr>`).join('')}</tbody></table></div>`;
  }
  if (e.locked) h = `<p class="small"><b>Locked at tip-off.</b> The bookies' pre-game lines disappear once a game starts, so these are the edges and prices we had just before tip, with results once the game is graded.</p>` + h;
  h += `<p class="note"><b>Stake:</b> suggested bet size in units, where <b>1 unit = 1% of your betting bankroll</b> (e.g. $1,000 bankroll → 1u = $10). Worked out with ¼ Kelly after pulling our probability halfway back toward the bookies', because a simple model overstates its edges. Leans max 0.5u. Strong max ${S.meta.staking?.max_units || 2.5}u${S.meta.staking?.proven ? '' : ', rising to 5u once the model has proven itself on the Results page (300+ graded bets, positive ROI, wins at or above expectation)'}. "Pass" = not worth a bet at this price.</p>`;
  h += `<p class="note"><b>How to read this:</b> "Our line" is this site's own estimate of the score, built from team ratings, pace, home court, rest and injuries. It ignores the bookies. An <b>edge</b> is only shown when our line differs from the bookies' by enough to matter (2+ pts on the line, 4+ pts on the total, or 4%+ on win chance). Lean = just over that; Strong = about double. It's a simple ratings model, not the full simulation, so treat an edge as a lead to check (late injuries, lineups) rather than a sure thing.</p>`;
  el.innerHTML = h;
}

function renderProps(el, g, A, H) {
  const P = g.props || [];
  if (!P.length) { el.innerHTML = '<p class="muted">No player lines from the bookies yet (DraftKings usually posts them the day before).</p>'; return; }
  let filter = 'edges';
  const box = document.createElement('div');
  const sc = s => s === 'Strong' ? chip('good', 'Strong') : s === 'Lean' ? chip('warn', 'Lean') : s === 'Check news' ? chip('info', 'Check news', 'The line is far from his average or has moved a lot against our side: likely news (injury, minutes limit, role change)') : '';
  const cols = [
    { k: 'name', label: 'Player', ascFirst: true, html: x => `<b>${esc(x.name)}</b> <span class="muted small">${esc(x.team)} ${esc(x.pos)}</span>` },
    { k: 'label', label: 'Stat', ascFirst: true },
    { k: 'line', label: 'Line', n: true, html: x => `${x.line}${x.open_line != null && x.open_line !== x.line ? ` <span class="muted small">(open ${x.open_line})</span>` : ''}` },
    { k: 'proj', label: 'Our proj', n: true, html: x => f1(x.proj) },
    { k: 'min', label: 'Our min', n: true, html: x => f1(x.min) },
    { k: 'dvp', label: 'Opp DvP', n: true, html: x => x.min == null ? '–' : `<span style="${heatStyle(x.dvp)};padding:1px 4px;border-radius:4px">×${x.dvp.toFixed(2)}</span>` },
    { k: 'pick', label: 'Bet', nosort: true, html: x => `${esc(x.side)} ${x.line} @ $${x.price.toFixed(2)}` },
    { k: 'p_side', label: 'Our chance', n: true, html: x => pct(x.p_side, 0) },
    { k: 'mkt', label: 'Bookies (no-vig)', n: true, val: x => x.mk_over == null ? null : x.side === 'Over' ? x.mk_over : 1 - x.mk_over, html: x => x.mk_over == null ? '–' : pct(x.side === 'Over' ? x.mk_over : 1 - x.mk_over, 0) },
    { k: 'ev', label: 'Value', n: true, title: 'Expected return per $1 at this price', html: x => `<span class="${x.ev > 0 ? 'up' : 'down'}">${sgn(x.ev * 100)}%</span>` },
    { k: 'hit10', label: 'Hit last 10', n: true, val: x => +x.hit10.split('/')[0] / (+x.hit10.split('/')[1] || 1), html: x => esc(x.hit10) },
    { k: 'strength', label: 'Edge', nosort: true, html: x => sc(x.strength) },
    { k: 'units', label: 'Stake', n: true, html: x => (x.strength === 'Strong' || x.strength === 'Lean') && x.units != null ? `<b>${unitsTxt(x.units)}</b>` : '' },
    { k: 'result', label: 'Result', nosort: true, html: x => resChip(x.result) + (x.actual != null && x.result ? ` <span class="small muted">${esc(x.actual)}</span>` : '') }];
  const draw = () => {
    const rows = P.filter(x => filter === 'all' || (filter === 'edges' ? (x.strength === 'Strong' || x.strength === 'Lean') : x.team === filter));
    box._sort = box._sort || { k: 'ev', asc: false };
    table(box, cols, rows);
    if (!rows.length) box.insertAdjacentHTML('afterbegin', '<p class="muted">No player edges in this game: our projections are close to the bookies.</p>');
  };
  el.innerHTML = '';
  el.appendChild(seg([['edges', 'Edges only'], ['all', 'All lines'], [A.abbr, A.abbr], [H.abbr, H.abbr]], 'edges', v => { filter = v; draw(); }));
  el.appendChild(box);
  el.insertAdjacentHTML('beforeend', `<p class="note"><b>How player edges work:</b> our projection = his per-minute production (season, weighted toward last 5) × tonight's minutes (adjusted for who starts and which teammates are out) × the opponent's defence vs his position × game pace, then nudged 30% toward the bookies' line because they see late news we can't. We compare our chance of the over/under with the bookies' (margin removed). <b>Strong</b> = our chance is 15+ points higher and the bet returns 15%+ on average; <b>Lean</b> = 8+. <b>Check news</b> = the line is far from his normal output, or has moved a lot since opening against our side; that usually means news (injury, minutes limit, role change), so it's not an edge until you know why. Teammates of injured players get extra minutes and a usage boost (up to +15%). Lines: DraftKings via ESPN.</p>`);
  draw();
}

function renderSummary(el, g, A, H) {
  const P = g.projection, M = g.market, out = [];
  if (P) {
    const m = P.main, fav = m.home_spread <= 0 ? H : A, p = m.home_spread <= 0 ? m.p_home : 1 - m.p_home;
    out.push(`<b>Our line:</b> ${esc(fav.abbr)} by ${Math.abs(m.home_spread).toFixed(1)} (${(p * 100).toFixed(0)}% win). Projected ${esc(A.abbr)} ${m.away_pts} – ${esc(H.abbr)} ${m.home_pts}, total ${m.total}, pace ${P.pace}.`);
    if (P.has_q) { const q = P.q_out, qf = q.home_spread <= 0 ? H : A; out.push(`<b>If the questionable players sit:</b> ${esc(qf.abbr)} by ${Math.abs(q.home_spread).toFixed(1)}, total ${q.total}.`); }
  }
  if (M) {
    out.push(`<b>Market (${esc(M.book || '')}):</b> ${spreadText(M.spread, H.abbr, A.abbr)}, O/U ${M.total ?? '–'}${M.devig ? `, no-vig ${esc(H.abbr)} ${(M.devig.home * 100).toFixed(0)}%` : ''}. ` +
      `<b>Our edge:</b> ${esc(g.edge?.headline || '–')}`);
  }
  const spot = (t) => {
    const s = t.spot || {}, bits = [];
    if (s.rest_days != null) bits.push(`${s.rest_days} day${s.rest_days === 1 ? '' : 's'} rest`);
    if (s.b2b_second) bits.push('<b>2nd night of a back-to-back</b>');
    if (s.b2b_first) bits.push('1st night of a back-to-back');
    if (s.site === 'A' && s.trip_len > 1) bits.push(`road game ${s.trip_game} of ${s.trip_len}`);
    if (s.altitude) bits.push('playing at altitude');
    return `${esc(t.abbr)}: ${bits.join(', ') || '–'}`;
  };
  out.push(`<b>Schedule:</b> ${spot(A)} · ${spot(H)}`);
  const inj = t => {
    const outs = t.injuries.filter(i => i.cls === 'out' && i.ppg >= 8).map(i => `${esc(i.name)} (${i.ppg.toFixed(1)} ppg)`);
    const qs = t.injuries.filter(i => i.cls === 'q' && i.ppg >= 5).map(i => `${esc(i.name)} (${esc(i.status)})`);
    return `${esc(t.abbr)} — out: ${outs.join(', ') || 'no key players'}${qs.length ? '; questionable: ' + qs.join(', ') : ''}`;
  };
  out.push(`<b>Injuries:</b> ${inj(A)}. ${inj(H)}.`);
  const lu = t => t.lineup ? `${esc(t.abbr)} ${esc(t.lineup.status.toLowerCase())}` : `${esc(t.abbr)} not posted yet`;
  out.push(`<b>Starting lineups:</b> ${lu(A)} · ${lu(H)}`);
  [[A, H], [H, A]].forEach(([o, d]) => {
    const mm = (g.mismatches[o.id] || []).filter(x => Math.abs(x.score) >= 1).slice(0, 3);
    if (mm.length) out.push(`<b>${esc(o.abbr)} offence vs ${esc(d.abbr)} defence:</b> ${mm.map(x => `${esc(x.label)} (${x.score > 0 ? 'favours ' + esc(o.abbr) : 'favours ' + esc(d.abbr) + ' D'})`).join('; ')}`);
  });
  [A, H].forEach(t => {
    const v = (t.form?.verdicts || [])[0];
    if (v) out.push(`<b>${esc(t.abbr)} form:</b> ${esc(v[1])}`);
    if (t.luck && Math.abs(t.luck.luck) >= 2) out.push(`<b>${esc(t.abbr)} luck:</b> record is ${Math.abs(t.luck.luck)} wins ${t.luck.luck > 0 ? 'better' : 'worse'} than their point differential suggests (Pythag ${t.luck.exp_w}-${t.luck.exp_l}): trust the ratings more than the record.`);
  });
  el.innerHTML = `<ul class="summary">${out.map(x => `<li>${x}</li>`).join('')}</ul>
   <p class="note">Our line is the skill's B3 expected-points build (ratings × pace + home court, schedule and injury adjustments). It is a quick reference, not the full possession simulation.</p>`;
}

function renderMarket(el, g, A, H) {
  const M = g.market, P = g.projection;
  if (!P) { el.innerHTML = '<p class="muted">Not enough games played yet.</p>'; return; }
  const m = P.main, o = (M && M.open) || {};
  const row = (label, open, cur, base, diff, note) => `<tr><td class="lbl">${label}</td><td class="n">${open}</td><td class="n"><b>${cur}</b></td><td class="n">${base}</td><td class="n">${diff}</td><td class="muted small">${note || ''}</td></tr>`;
  let h = `<div class="tbl-wrap"><table><thead><tr><th></th><th class="n">Bookies open</th><th class="n">Bookies now</th><th class="n">Our line</th><th class="n">Diff</th><th></th></tr></thead><tbody>`;
  h += row(`Spread (${esc(H.abbr)})`, sgn(o.spread), M ? sgn(M.spread) : '–', sgn(m.home_spread), M?.spread_diff != null ? sgn(M.spread_diff) : '–', M?.p_home_cover != null ? `Our P(${esc(H.abbr)} covers) ${pct(M.p_home_cover, 0)}` : '');
  h += row('Total', f1(o.total), M ? f1(M.total) : '–', f1(m.total), M?.total_diff != null ? sgn(M.total_diff) : '–', M?.p_over != null ? `Our P(over) ${pct(M.p_over, 0)}` : '');
  h += row(`${esc(H.abbr)} win`, decS(o.hml), M ? decS(M.hml) : '–', `${pct(m.p_home, 0)} · ${m.fair_home ? '$' + m.fair_home.toFixed(2) : '–'}`, M?.p_diff != null ? sgn(M.p_diff * 100) + ' pts' : '–', M?.devig ? `No-vig ${pct(M.devig.home, 1)} (margin ${pct(M.devig.overround, 1)})` : '');
  h += row(`${esc(A.abbr)} win`, decS(o.aml), M ? decS(M.aml) : '–', `${pct(1 - m.p_home, 0)} · ${m.fair_away ? '$' + m.fair_away.toFixed(2) : '–'}`, '', M?.devig ? `No-vig ${pct(M.devig.away, 1)}` : '');
  h += '</tbody></table></div>';
  h += M?.flags?.length ? `<p>${M.flags.map(f => chip('warn', f)).join(' ')}</p>` : '<p class="muted">No disagreement above the skill thresholds (2 pts spread, 4 pts total, 4% win prob).</p>';
  if (P.has_q) {
    const q = P.q_out;
    h += `<h3>Questionable-player split</h3><div class="tbl-wrap"><table><thead><tr><th>Scenario</th><th class="n">${esc(A.abbr)}</th><th class="n">${esc(H.abbr)}</th><th class="n">Spread (${esc(H.abbr)})</th><th class="n">Total</th><th class="n">${esc(H.abbr)} win</th></tr></thead><tbody>
      <tr><td>Questionable players play</td><td class="n">${m.away_pts}</td><td class="n">${m.home_pts}</td><td class="n">${sgn(m.home_spread)}</td><td class="n">${m.total}</td><td class="n">${pct(m.p_home, 0)}</td></tr>
      <tr><td>Questionable players sit</td><td class="n">${q.away_pts}</td><td class="n">${q.home_pts}</td><td class="n">${sgn(q.home_spread)}</td><td class="n">${q.total}</td><td class="n">${pct(q.p_home, 0)}</td></tr></tbody></table></div>`;
  }
  h += `<p class="note">Market prices: ${esc(M?.book || 'n/a')} via ESPN, shown as decimal odds. Baseline margin SD ${13.5} pts (skill B4 compression).</p>`;
  el.innerHTML = h;
}

function renderBuild(el, g, A, H) {
  const P = g.projection;
  if (!P) { el.innerHTML = '<p class="muted">Not enough games played yet.</p>'; return; }
  const a = g.away, h = g.home;
  const tr = (l, va, vh, cls = '') => `<tr class="${cls}"><td class="lbl">${l}</td><td class="n">${va}</td><td class="n">${vh}</td></tr>`;
  let rows = tr('Pace (regressed)', f1(P.pace_inputs[a]), f1(P.pace_inputs[h])) + tr(`Game pace (league ${P.pace_inputs.lg})`, f1(P.pace), f1(P.pace));
  rows += tr('Off rating (regressed)', f1(P.ratings[a].ortg), f1(P.ratings[h].ortg)) + tr('Def rating (regressed)', f1(P.ratings[a].drtg), f1(P.ratings[h].drtg));
  rows += tr('<b>Base points</b>', `<b>${f1(P.base[a])}</b>`, `<b>${f1(P.base[h])}</b>`);
  const items = [];
  [a, h].forEach(t => P.adj[t].forEach(x => items.push({ t, ...x })));
  items.forEach(x => { rows += `<tr><td class="lbl">${esc(x.label)} <span class="muted small">${esc(x.why)}</span></td><td class="n">${x.t === a ? sgn(x.pts) : ''}</td><td class="n">${x.t === h ? sgn(x.pts) : ''}</td></tr>`; });
  if (P.lineup) {
    rows += `<tr><td class="lbl">Tonight's lineup vs usual rotation <span class="muted small">effect on this team's own score (its offence + the other team's defence)</span></td><td class="n">${sgn(P.lineup[a]?.pts)}</td><td class="n">${sgn(P.lineup[h]?.pts)}</td></tr>`;
    [a, h].forEach(t => (P.lineup[t]?.players || []).forEach(x => {
      const what = x.ds <= -0.2 && x.ds * 48 <= -8 ? 'out / fewer minutes' : x.ds < 0 ? 'fewer minutes' : 'more minutes / back';
      rows += `<tr class="sub"><td class="lbl">&nbsp;&nbsp;${esc(x.name)} <span class="small">(effect on the margin)</span>: ${what} (${x.ds > 0 ? '+' : ''}${(x.ds * 48).toFixed(0)} min vs usual; impact ${sgn(x.impact)} per 48)</td><td class="n">${t === a ? sgn(x.pts) : ''}</td><td class="n">${t === h ? sgn(x.pts) : ''}</td></tr>`;
    }));
  }
  const qi = [];
  [a, h].forEach(t => (P.q_adj[t] || []).forEach(x => qi.push({ t, ...x })));
  qi.forEach(x => { rows += `<tr class="sub"><td class="lbl">If out: ${esc(x.label)} <span class="small">${esc(x.why)}</span></td><td class="n">${x.t === a ? sgn(x.pts) : ''}</td><td class="n">${x.t === h ? sgn(x.pts) : ''}</td></tr>`; });
  if (P.cal && P.raw_main && (P.raw_main.total !== P.main.total || P.raw_main.home_spread !== P.main.home_spread)) {
    rows += tr(`Before learned corrections <span class="muted small">(<a href="#/results">see Results</a>)</span>`, f1(P.raw_main.away_pts), f1(P.raw_main.home_pts));
    rows += tr(`Learned: total ${sgn(P.cal.total_bias)}, margin ${sgn(P.cal.margin_bias)}, trust ${(P.cal.spread_trust * 100).toFixed(0)}% / ${(P.cal.total_trust * 100).toFixed(0)}%`, '', '', 'sub');
  }
  rows += tr('<b>Projected points</b>', `<b>${P.main.away_pts}</b>`, `<b>${P.main.home_pts}</b>`);
  el.innerHTML = `<div class="tbl-wrap"><table><thead><tr><th></th><th class="n"><span class="dot away"></span>${esc(A.abbr)}</th><th class="n"><span class="dot home"></span>${esc(H.abbr)}</th></tr></thead><tbody>${rows}</tbody></table></div>
  <p class="note">Base = game pace × (team ORtg × opponent DRtg ÷ league ORtg) ÷ 100, ratings regressed 45% (≤20 games) / 22.5% toward league average. <b>Lineup:</b> every player has an impact rating (points per 48 minutes vs an average player, from his on/off plus-minus blended with a box-score model fitted on this season). The team's points move by each player's impact × the change in his minutes vs his usual share: a missing star costs his full share, a returning one adds it. Backtested on this season, half weight predicted best. Schedule adjustments capped at ±7, lineup at ±8 per team.</p>`;
}

function statusChip(st) {
  const s = (st || '').toLowerCase();
  const cls = s === 'out' || s === 'suspension' ? 'bad' : s.includes('doubt') ? 'bad' : s ? 'warn' : 'neutral';
  return chip(cls, st || '');
}

function renderNews(el, g, A, H) {
  const card = (t, side) => {
    const L = t.lineup;
    const lu = L ? `<h3>Starting lineup ${chip(L.status === 'Confirmed' ? 'good' : L.status === 'Partly confirmed' ? 'warn' : 'neutral', L.status)}</h3>
      <table><tbody>${L.starters.map(s => `<tr><td>${esc(s.pos)}</td><td>${esc(s.name)}</td><td>${chip(s.status === 'Confirmed' ? 'good' : 'neutral', s.status)}</td><td class="n">${s.ppg != null ? f1(s.ppg) + ' ppg' : ''}</td></tr>`).join('')}</tbody></table>
      <p class="note">NBA.com lineup feed, ${L.ts ? 'updated ' + esc(L.ts.replace('T', ' ')) + ' ET' : ''}</p>`
      : `<h3>Starting lineup</h3><p class="muted">Not posted yet (NBA.com usually lists expected starters on game day and confirms ~30 min before tip).</p>`;
    const inj = t.injuries.length ? `<table><thead><tr><th>Player</th><th>Status</th><th>Injury</th><th class="n">PPG</th><th class="n">MPG</th><th class="n" title="Baseline points adjustment if out">Adj</th></tr></thead><tbody>
      ${t.injuries.map(i => `<tr class="injrow"><td title="${esc(i.long || i.short || '')}">${esc(i.name)} <span class="muted">${esc(i.pos || '')}</span></td><td>${statusChip(i.status)}</td><td>${esc(i.type || '')}${i.ret ? `<div class="muted small">est. return ${esc(i.ret)}</div>` : ''}</td><td class="n">${f1(i.ppg)}</td><td class="n">${f1(i.mpg)}</td><td class="n">${i.impact ? sgn(i.impact) : ''}</td></tr>
      ${i.short ? `<tr class="sub"><td colspan="6">${esc(i.short)}</td></tr>` : ''}`).join('')}</tbody></table>` : '<p class="muted">No players on the injury report.</p>';
    return `<div class="card"><h2><span class="dot ${side}"></span>${esc(t.name)}</h2>${lu}<h3>Injury report</h3>${inj}</div>`;
  };
  el.innerHTML = `<div class="grid2">${card(A, 'away')}${card(H, 'home')}</div><p class="note">Injury report from ESPN (re-checked every data refresh; NBA news breaks late — re-check within an hour of tip).</p>`;
}

function renderSpot(el, g, A, H) {
  const s = t => t.spot || {};
  const siteName = x => ({ H: 'Home', A: 'Away', N: 'Neutral' }[x] || '–');
  const pg = p => p ? `${fmtD.format(new Date(p.date))} ${p.site === 'H' ? 'vs' : '@'} ${esc(p.opp)}` : '–';
  const rows = [
    ['Site', t => siteName(s(t).site)],
    ['Rest days', t => s(t).rest_days ?? '–'],
    ['Back-to-back', t => s(t).b2b_second ? chip('bad', '2nd night') : s(t).b2b_first ? chip('info', '1st night') : 'No'],
    ['Trip / homestand', t => s(t).trip_len ? `${s(t).site === 'A' ? 'Road' : 'Home'} game ${s(t).trip_game} of ${s(t).trip_len}` : '–'],
    ['Games in last 7 days', t => s(t).last7 ?? '–'],
    ['Altitude (DEN/UTA)', t => s(t).altitude ? chip('warn', 'Yes') : 'No'],
    ['Previous game', t => pg(s(t).prev)],
    ['Next game', t => pg(s(t).next)],
  ];
  el.innerHTML = `<div class="tbl-wrap"><table><thead><tr><th></th><th><span class="dot away"></span>${esc(A.abbr)}</th><th><span class="dot home"></span>${esc(H.abbr)}</th></tr></thead><tbody>
    ${rows.map(([l, f]) => `<tr><td class="lbl">${l}</td><td>${f(A)}</td><td>${f(H)}</td></tr>`).join('')}</tbody></table></div>`;
}

const GROUPS = [
  ['Overview', ['w_pct', 'net', 'ortg', 'drtg', 'pace', 'ppg', 'opp_ppg', 'mov']],
  ['Shooting', ['efg', 'fg_pct', 'tp_pct', 'tpa', 'tpa_rate', 'ft_rate', 'ft_pct']],
  ['Defence (what they allow)', ['opp_efg', 'opp_fg_pct', 'opp_tp_pct', 'opp_tpa', 'opp_tpa_rate', 'opp_ft_rate']],
  ['Possession battle', ['tov_pct', 'tov', 'opp_tov_pct', 'stl', 'blk', 'ast', 'oreb_pct', 'dreb_pct']],
  ['Scoring sources', ['paint', 'opp_paint', 'fb', 'opp_fb', 'sec', 'opp_sec', 'pot', 'opp_pot', 'bench', 'opp_bench']],
  ['Shot zones (offence)', ['ra_rate', 'ra_pct', 'paint_rate', 'paint_pct', 'mid_rate', 'mid_pct', 'c3_rate', 'c3_pct', 'ab3_rate', 'ab3_pct']],
  ['Shot zones (defence allowed)', ['opp_ra_rate', 'opp_ra_pct', 'opp_paint_rate', 'opp_paint_pct', 'opp_mid_rate', 'opp_mid_pct', 'opp_c3_rate', 'opp_c3_pct', 'opp_ab3_rate', 'opp_ab3_pct']],
];

function recRows(A, H) {
  const wl = x => x ? `${x[0]}-${x[1]}${x[2] ? '-' + x[2] : ''}` : '–';
  const r = [
    ['Record', t => t.season ? `${t.season.w}-${t.season.l}` : '–'],
    ['Home record', t => wl(t.recs?.home)], ['Road record', t => wl(t.recs?.road)],
    ['ATS (W-L-P)', t => `${wl(t.recs?.ats)} <span class="muted small">avg cover ${sgn(t.recs?.ats_margin)}</span>`],
    ['Over/under (O-U-P)', t => wl(t.recs?.ou)],
    ['Close games (≤5 pts)', t => wl(t.recs?.close)], ['Clutch games', t => wl(t.recs?.clutch)],
    ['SRS (schedule-adjusted margin)', t => sgn(t.srs)], ['Strength of schedule', t => sgn(t.sos)],
    ['Pythagorean record', t => t.luck ? `${t.luck.exp_w}-${t.luck.exp_l} <span class="muted small">luck ${sgn(t.luck.luck)} W</span>` : '–'],
  ];
  return r.map(([l, f]) => `<tr><td class="lbl">${l}</td><td class="n">${f(A)}</td><td></td><td class="n">${f(H)}</td><td></td></tr>`).join('');
}

function renderCompare(el, g, A, H) {
  const lg = S.meta.lg || {};
  const pick = (t, split) => split === 'season' ? t.season : split === 'l5' ? t.form?.l5 : split === 'l10' ? t.l10 : (t === H ? t.home_split : t.road_split);
  const draw = split => {
    const a = pick(A, split) || {}, h = pick(H, split) || {};
    let rows = '';
    GROUPS.forEach(([gname, keys]) => {
      rows += `<tr class="grp"><td colspan="5">${gname}</td></tr>`;
      keys.forEach(k => {
        const m = MET[k] || { label: k }, va = a[k], vh = h[k], L = lg[k];
        let better = null, dz = 0;
        if (va != null && vh != null && L) {
          dz = (vh - va) / (L.sd || 1);
          if (m.better === 'low') dz = -dz;
          if (m.better && Math.abs(dz) > 0.05) better = dz > 0 ? 'h' : 'a';
        }
        const w = Math.min(1, Math.abs(dz) / 3) * 50;
        const bar = `<div class="cmpbar" title="Gap: ${Math.abs(dz).toFixed(2)} league SDs${m.better ? '' : ' (neither direction is better)'}">${dz < 0 ? `<div class="half a" style="width:${w}%"></div>` : `<div class="half h" style="width:${w}%"></div>`}</div>`;
        const rk = t => split === 'season' && t.ranks?.[k] ? `<span class="rk">${ord(t.ranks[k])}</span>` : '';
        const cls = t => split === 'season' && m.better ? rkClass(t.ranks?.[k]) : '';
        rows += `<tr><td class="lbl">${esc(m.label)}</td><td class="n ${cls(A)} ${better === 'a' ? 'better' : ''}">${fm(k, va)}${rk(A)}</td><td>${bar}</td><td class="n ${cls(H)} ${better === 'h' ? 'better' : ''}">${fm(k, vh)}${rk(H)}</td><td class="n muted">${L ? fm(k, L.avg) : ''}</td></tr>`;
      });
    });
    rows += `<tr class="grp"><td colspan="5">Records & context (season)</td></tr>` + recRows(A, H);
    tb.innerHTML = `<div class="tbl-wrap"><table><thead><tr><th>Metric</th><th class="n"><span class="dot away"></span>${esc(A.abbr)}</th><th style="text-align:center">Edge</th><th class="n"><span class="dot home"></span>${esc(H.abbr)}</th><th class="n">League avg</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  };
  el.innerHTML = '';
  el.appendChild(seg([['season', 'Season'], ['l5', 'Last 5'], ['l10', 'Last 10'], ['venue', `Venue split (${A.abbr} road / ${H.abbr} home)`]], 'season', draw));
  const tb = document.createElement('div');
  el.appendChild(tb);
  el.insertAdjacentHTML('beforeend', `<p class="note">Ranks (season only) are 1st = best in the league; cell tints mark top/bottom 5 and 10. The edge bar points to the better team, length = gap in league standard deviations (full = 3 SD). Possessions estimated as FGA − OREB + TOV + 0.44 × FTA.</p>`);
  draw('season');
}

function mmTag(x) {
  return { big: chip('good', 'Big O edge'), edge: chip('good', 'O edge'), def: chip('bad', 'D edge'), def_big: chip('bad', 'Big D edge'), neutral: chip('neutral', 'Even') }[x.tag];
}

function renderMismatch(el, g, A, H) {
  const P = g.projection;
  const card = (o, d) => {
    const list = g.mismatches[o.id] || [];
    return `<div class="card"><h2>${esc(o.abbr)} offence <span class="muted">vs</span> ${esc(d.abbr)} defence</h2>
      <div class="tbl-wrap"><table><thead><tr><th>Matchup</th><th class="n">${esc(o.abbr)} O</th><th class="n">${esc(d.abbr)} D allows</th><th style="text-align:center">D edge ← → O edge</th></tr></thead><tbody>
      ${list.map(x => {
        const w = Math.min(1, Math.abs(x.score) / 3) * 50;
        return `<tr><td class="lbl">${esc(x.label)}${x.tag !== 'neutral' ? '<br>' + mmTag(x) : ''}</td>
        <td class="n" title="League avg ${fm(x.ok, x.lg_off)}">${fm(x.ok, x.off_val)}<span class="rk">${ord(x.off_rank)}</span></td>
        <td class="n" title="League avg ${fm(x.dk, x.lg_def)}">${fm(x.dk, x.def_val)}<span class="rk">${ord(x.def_rank)}</span></td>
        <td><div class="divbar" title="Score ${x.score}"><span class="${x.score >= 0 ? 'p' : 'n'}" style="width:${w}%"></span></div></td></tr>`;
      }).join('')}</tbody></table></div></div>`;
  };
  const pace = P ? `<p><b>Pace clash:</b> ${esc(A.abbr)} ${f1(A.season?.pace)} (${ord(A.ranks?.pace)} fastest) vs ${esc(H.abbr)} ${f1(H.season?.pace)} (${ord(H.ranks?.pace)} fastest) → projected game pace <b>${P.pace}</b> (league ${P.pace_inputs.lg}).</p>` : '';
  el.innerHTML = `${pace}<div class="grid2">${card(A, H)}${card(H, A)}</div>
   <p class="note">Score = offence z-score + defence-allowed z-score (season, league SD units). ≥1 = edge, ≥2 = big edge; negative = the defence wins that matchup. Ranks: 1st = best offence / best defence. Rim = restricted area (≤4.5 ft), from ESPN shot coordinates.</p>`;
}

function renderForm(el, g, A, H) {
  const keys = ['ppg', 'opp_ppg', 'net', 'ortg', 'drtg', 'pace', 'fg_pct', 'tp_pct', 'tpa', 'ft_rate', 'tov', 'efg', 'opp_efg'];
  const card = (t, side) => {
    const F = t.form;
    if (!F) return `<div class="card"><h2>${esc(t.name)}</h2><p class="muted">No games yet.</p></div>`;
    const rows = keys.map(k => {
      const s = t.season?.[k], l = F.l5?.[k], d = (l != null && s != null) ? l - s : null;
      const m = MET[k] || {};
      const good = d == null || !m.better ? '' : (m.better === 'high' ? d > 0 : d < 0) ? 'up' : 'down';
      const df = d == null ? '–' : m.fmt === 'pct' ? sgn(d * 100) + ' pts' : sgn(d);
      return `<tr><td class="lbl">${esc(m.label || k)}</td><td class="n">${fm(k, s)}</td><td class="n">${fm(k, l)}</td><td class="n ${good}">${df}</td></tr>`;
    }).join('');
    const opps = F.opps.map(o => `<tr><td>${fmtD.format(new Date(o.date))}</td><td>${o.site === 'H' ? 'vs' : '@'} ${esc(o.abbr)}</td><td>${esc(o.res)}</td><td class="n">${esc(o.rec)}</td><td class="n">${sgn(o.net)} <span class="rk">${ord(o.net_rank)}</span></td><td class="n">${ord(o.drtg_rank)}</td></tr>`).join('');
    const pl = t.players.filter(p => p.flags?.length && (p.season?.min || 0) >= 12).slice(0, 10);
    return `<div class="card"><h2><span class="dot ${side}"></span>${esc(t.name)}</h2>
      <div>${F.verdicts.map(v => chip(v[0], v[1])).join('')}</div>
      <table><thead><tr><th></th><th class="n">Season</th><th class="n">Last 5</th><th class="n">Δ</th></tr></thead><tbody>${rows}</tbody></table>
      <h3>Last 5 opponents <span class="muted small">avg opp net ${sgn(F.opp_net)} (season schedule ${sgn(F.season_opp_net)})</span></h3>
      <div class="tbl-wrap"><table><thead><tr><th>Date</th><th>Opp</th><th>Result</th><th class="n">Opp rec</th><th class="n">Opp net (rank)</th><th class="n">Opp D rank</th></tr></thead><tbody>${opps}</tbody></table></div>
      <h3>Player form flags</h3>${pl.length ? `<ul>${pl.map(p => `<li><b>${esc(p.name)}</b>: ${p.flags.map(f => chip(f[0], f[1])).join('')}</li>`).join('')}</ul>` : '<p class="muted">Nothing unusual among rotation players.</p>'}
    </div>`;
  };
  el.innerHTML = `<div class="grid2">${card(A, 'away')}${card(H, 'home')}</div>
   <p class="note">Skill 1b: hot streaks against weak teams are mostly schedule; cold streaks against good defences usually bounce back. Expected 3P% shrinks this season's shooting toward the player's career (career itself shrunk +100 att at 36%; season +150 att prior).</p>`;
}

function heatStyle(f) {
  if (f == null) return '';
  const x = Math.max(-1, Math.min(1, (f - 1) / 0.25));
  const pctv = Math.round(Math.abs(x) * 34);
  return `background:color-mix(in srgb, var(${x > 0 ? '--neg' : '--pos'}) ${pctv}%, transparent)`;
}

function renderDvp(el, g, A, H) {
  const stats = [['pts', 'PTS'], ['reb', 'REB'], ['ast', 'AST'], ['tpm', '3PM'], ['pra', 'PRA']];
  const grid = d => {
    const D = g.dvp[d.id];
    if (!D) return '<p class="muted">No data.</p>';
    return `<table><thead><tr><th>Pos</th>${stats.map(s => `<th class="n">${s[1]}</th>`).join('')}<th class="n">FG%</th></tr></thead><tbody>
      ${['PG', 'SG', 'SF', 'PF', 'C'].map(p => `<tr><td>${p}</td>${stats.map(([k]) => { const c = D[p]?.[k] || {}; return `<td class="heat" style="${heatStyle(c.f)}" title="${p} ${k.toUpperCase()} allowed ${c.v} / g · league ${c.lg} · factor ×${c.f} · rank ${ord(c.rank)} most allowed">${f1(c.v)}<div class="muted small">×${(c.f ?? 1).toFixed(2)}</div></td>`; }).join('')}
      <td class="n">${pct(D[p]?.fg_pct?.v)}<div class="muted small">lg ${pct(D[p]?.fg_pct?.lg)}</div></td></tr>`).join('')}</tbody></table>`;
  };
  const pm = (o, d) => {
    const L = g.pmatch[o.id] || [];
    return `<table><thead><tr><th>${esc(o.abbr)} player</th><th>Pos</th><th class="n">MIN</th>${stats.map(s => `<th class="n">${s[1]}</th>`).join('')}</tr></thead><tbody>
      ${L.map(p => `<tr><td>${esc(p.name)}</td><td>${esc(p.pos)}</td><td class="n">${f1(p.min)}</td>${stats.map(([k]) => `<td class="heat" style="${heatStyle(p.f[k])}" title="Season ${f1(p[k])} × ${esc(d.abbr)} factor ${p.f[k]} = ${f1(p[k] * p.f[k])}">${f1(p[k])}<div class="muted small">×${p.f[k].toFixed(2)}</div></td>`).join('')}</tr>`).join('')}</tbody></table>`;
  };
  el.innerHTML = `<div class="legend"><span><i style="background:color-mix(in srgb, var(--neg) 34%, transparent)"></i>Allows more than league (soft — good for the offence)</span><span><i style="background:color-mix(in srgb, var(--pos) 34%, transparent)"></i>Allows less (tough)</span></div>
    <div class="grid2"><div class="card"><h2>${esc(H.abbr)} defence: allowed per game by position</h2><div class="tbl-wrap">${grid(H)}</div></div>
    <div class="card"><h2>${esc(A.abbr)} defence: allowed per game by position</h2><div class="tbl-wrap">${grid(A)}</div></div>
    <div class="card"><h2>${esc(A.abbr)} players vs ${esc(H.abbr)} DvP</h2><div class="tbl-wrap">${pm(A, H)}</div></div>
    <div class="card"><h2>${esc(H.abbr)} players vs ${esc(A.abbr)} DvP</h2><div class="tbl-wrap">${pm(H, A)}</div></div></div>
    <p class="note">Factor = allowed ÷ league average, regressed 40% (≤20 games) or 25% toward 1.00, capped 0.75–1.30 (skill B4). Positions from Basketball-Reference (fallback: ESPN G/F/C split evenly). Zone and situation DvP (paint, rim, corner 3, fast break, 2nd chance, bench) is in Team comparison → Defence/Shot zones.</p>`;
}

function rosterCols(view, t) {
  const S_ = p => p.season || {}, L5 = p => p.l5 || {};
  const player = { k: 'name', label: 'Player', ascFirst: true, val: p => p.name, html: p => `<div class="player">${p.headshot ? `<img src="${esc(p.headshot)}" alt="" loading="lazy">` : ''}<span>${esc(p.name)}</span></div>` };
  const status = { k: 'status', label: 'Status', nosort: true, html: p => {
    const st = (t.lineup?.starters || []).find(s => s.id === p.id);
    return `${p.inj ? statusChip(p.inj.status) : ''}${st ? chip(st.status === 'Confirmed' ? 'good' : 'neutral', 'Starter') : ''}`;
  } };
  const pos = { k: 'pos', label: 'Pos', ascFirst: true, val: p => p.pos };
  const n = (k, label, get, f = 'f1', title) => ({ k, label, n: true, title, val: p => num(get(p)), html: p => fmtBy(f, get(p)) });
  const delta = (k, label, get, f = 'f1') => ({ k, label, n: true, val: p => { const a = get(L5(p)), b = get(S_(p)); return a != null && b != null ? a - b : null; },
    html: p => { const a = get(L5(p)), b = get(S_(p)); if (a == null || b == null) return '–'; const d = a - b; const s = f === 'pct' ? sgn(d * 100) : sgn(d); return `<span class="${d > 0 ? 'up' : d < 0 ? 'down' : ''}">${s}</span>`; } });
  if (view === 'pg') return [player, pos, status, n('gp', 'GP', p => S_(p).gp, 'f0'), n('gs', 'GS', p => S_(p).gs, 'f0'), n('min', 'MIN', p => S_(p).min), n('pts', 'PTS', p => S_(p).pts),
    n('reb', 'REB', p => S_(p).reb), n('oreb', 'ORB', p => S_(p).oreb), n('dreb', 'DRB', p => S_(p).dreb), n('ast', 'AST', p => S_(p).ast), n('stl', 'STL', p => S_(p).stl),
    n('blk', 'BLK', p => S_(p).blk), n('tov', 'TOV', p => S_(p).tov), n('pf', 'PF', p => S_(p).pf), n('fga', 'FGA', p => S_(p).fga), n('fg_pct', 'FG%', p => S_(p).fg_pct, 'pct'),
    n('tpa', '3PA', p => S_(p).tpa), n('tp_pct', '3P%', p => S_(p).tp_pct, 'pct'), n('fta', 'FTA', p => S_(p).fta), n('ft_pct', 'FT%', p => S_(p).ft_pct, 'pct'),
    n('usg', 'USG%', p => S_(p).usg, 'f1', 'Usage rate'), n('pm', '+/-', p => S_(p).pm, 'sf1')];
  if (view === 'shoot') return [player, pos, status, n('fga', 'FGA', p => S_(p).fga), n('fg_pct', 'FG%', p => S_(p).fg_pct, 'pct'), n('two_pct', '2P%', p => S_(p).two_pct, 'pct'),
    n('exp_two', 'Exp 2P%', p => p.exp_two, 'pct', 'Season 2P% shrunk toward career (skill 1b)'), n('tpa', '3PA', p => S_(p).tpa), n('tp_pct', '3P%', p => S_(p).tp_pct, 'pct'),
    n('exp_tp', 'Exp 3P%', p => p.exp_tp, 'pct', 'Season 3P% shrunk toward career (skill 1b)'), n('car_tp', 'Career 3P%', p => p.career?.tp_pct, 'pct', 'Before this season'),
    n('prev_tp', 'Last season 3P%', p => p.prev?.tp_pct, 'pct'), n('fta', 'FTA', p => S_(p).fta), n('ft_pct', 'FT%', p => S_(p).ft_pct, 'pct'), n('ts', 'TS%', p => S_(p).ts, 'pct'),
    n('ra', 'Rim share', p => p.zones?.ra?.share, 'pct'), n('ra_pct', 'Rim FG%', p => p.zones?.ra?.pct, 'pct'), n('mid', 'Mid share', p => p.zones?.mid?.share, 'pct'),
    n('three_share', '3PA share', p => (p.zones?.c3?.share || 0) + (p.zones?.ab3?.share || 0) || null, 'pct')];
  return [player, pos, status, n('min', 'MIN', p => S_(p).min), n('l5min', 'L5 MIN', p => L5(p).min), delta('dmin', 'Δ', x => x.min),
    n('pts', 'PTS', p => S_(p).pts), n('l5pts', 'L5 PTS', p => L5(p).pts), delta('dpts', 'Δ', x => x.pts),
    n('usg', 'USG%', p => S_(p).usg), n('l5usg', 'L5 USG%', p => L5(p).usg), delta('dusg', 'Δ', x => x.usg),
    n('fg', 'FG%', p => S_(p).fg_pct, 'pct'), n('l5fg', 'L5 FG%', p => L5(p).fg_pct, 'pct'),
    n('tp', '3P%', p => S_(p).tp_pct, 'pct'), n('l5tp', 'L5 3P%', p => L5(p).tp_pct, 'pct'), n('exp_tp', 'Exp 3P%', p => p.exp_tp, 'pct'),
    { k: 'flags', label: 'Flags', nosort: true, html: p => (p.flags || []).map(f => chip(f[0], f[0] === 'hot' ? 'Hot' : f[0] === 'cold' ? 'Cold' : 'Role', f[1])).join('') },
    { k: 'log', label: 'Last 5 (pts)', nosort: true, html: p => (p.last_games || []).map(x => x.pts).join(' · ') }];
}

function renderRosters(el, g, A, H) {
  let team = A, view = 'pg';
  const box = document.createElement('div');
  const draw = () => {
    const rows = team.players.filter(p => p.season || p.inj);
    box._sort = box._sort || { k: 'min', asc: false };
    table(box, rosterCols(view, team), rows, { sortKey: 'min' });
  };
  el.innerHTML = '';
  const bar = document.createElement('div');
  bar.appendChild(seg([['a', A.abbr], ['h', H.abbr]], 'a', v => { team = v === 'a' ? A : H; draw(); }));
  bar.appendChild(document.createTextNode(' '));
  bar.appendChild(seg([['pg', 'Per game'], ['shoot', 'Shooting & regression'], ['form', 'Last 5 vs season']], 'pg', v => { view = v; box._sort = null; draw(); }));
  el.appendChild(bar);
  el.appendChild(box);
  el.insertAdjacentHTML('beforeend', '<p class="note">Season stats include games for previous teams. Click a column to sort. Hover Flags for detail.</p>');
  draw();
}

function renderRotation(el, g, A, H) {
  const card = (t, side) => {
    const R = t.rotation;
    if (!R) return `<div class="card"><p class="muted">No games yet.</p></div>`;
    const max = Math.max(...R.players.map(p => p.min), 1);
    return `<div class="card"><h2><span class="dot ${side}"></span>${esc(t.abbr)}: minutes, last 5 games</h2>
      <p class="small">${R.n15} players at 15+ min · top 8 take ${pct(R.top8_share, 0)} of minutes ${R.top8_share >= 0.9 ? chip('info', 'tight rotation') : R.top8_share < 0.82 ? chip('info', 'deep rotation') : ''}</p>
      <table><tbody>${R.players.map(p => `<tr><td>${esc(p.name)}</td><td style="width:55%"><div style="height:8px;border-radius:0 4px 4px 0;background:var(--${side});width:${(p.min / max * 100).toFixed(0)}%"></div></td><td class="n">${f1(p.min)}</td></tr>`).join('')}</tbody></table></div>`;
  };
  el.innerHTML = `<div class="grid2">${card(A, 'away')}${card(H, 'home')}</div>`;
}

function renderMeetings(el, g) {
  el.innerHTML = g.meetings.length ? `<table><tbody>${g.meetings.map(m => `<tr><td>${fmtD.format(new Date(m.date))}</td><td>${esc(m.away)} ${m.as} @ ${esc(m.home)} ${m.hs}</td></tr>`).join('')}</tbody></table>` : '<p class="muted">First meeting this season.</p>';
}

function renderNotes(el, g) {
  el.innerHTML = `<ul class="small">
   <li>Covered from the simulation skill (NBA module): team baseline (pace, ORtg, DRtg, net, PPG, splits, ATS/O-U, OREB/TOV rates, clutch, schedule strength), full per-game rosters, injury report, expected/confirmed starters, schedule spot (rest, back-to-backs, road trips, altitude), mismatches, DvP by position, zone and situation defence, form vs norm with regression to career shooting, rotation tightness, previous meetings, and the B3 expected-points build.</li>
   <li><b>Not available:</b> Synergy play-type data (P&R, isolation, post-ups…) and NBA.com individual matchup / rim-protector tracking. NBA's stats API blocks automated access, so these can't be pulled reliably.</li>
   <li>Clutch games = within 5 points at any time in the last 5 minutes of the 4th quarter or OT (from play-by-play). ATS and O/U use DraftKings closing lines via ESPN.</li>
   <li>Shot zones come from ESPN shot coordinates: restricted area ≤4.5 ft, paint = rest of the lane, corner 3 ≤9 ft above the rim line.</li>
   <li>Game data updated ${esc(ago(g.updated))}. Live scores refresh every minute while the game is on.</li></ul>`;
}

/* ------------------------------------------------------------------ league & DvP pages */
const LGROUPS = [['Overview', ['w_pct', 'net', 'ortg', 'drtg', 'pace', 'ppg', 'opp_ppg']], ['Shooting', ['efg', 'tp_pct', 'tpa', 'tpa_rate', 'ft_rate', 'ft_pct']],
  ['Defence', ['opp_efg', 'opp_tp_pct', 'opp_tpa_rate', 'opp_ft_rate', 'opp_paint', 'opp_fb']], ['Possession', ['tov_pct', 'opp_tov_pct', 'oreb_pct', 'dreb_pct', 'stl', 'blk']],
  ['Sources', ['paint', 'fb', 'sec', 'pot', 'bench', 'opp_sec', 'opp_bench']], ['Zones O', ['ra_rate', 'ra_pct', 'mid_rate', 'mid_pct', 'c3_rate', 'c3_pct', 'ab3_pct']],
  ['Zones D', ['opp_ra_rate', 'opp_ra_pct', 'opp_mid_pct', 'opp_c3_rate', 'opp_c3_pct', 'opp_ab3_pct']]];

async function viewLeague() {
  await loadLeague();
  const T = S.league.teams;
  app.innerHTML = `<h1>Team ratings</h1><div class="muted">${esc(S.meta.season_label)} season · ${S.meta.box_scores} games · tints = top/bottom 5 and 10 · ranks 1st = best</div><div id="lctl" style="margin-top:12px"></div><div class="card" id="ltbl"></div>`;
  const box = $('#ltbl');
  const teamCol = { k: 'abbr', label: 'Team', ascFirst: true, val: t => t.abbr, html: t => `<div class="player"><img src="${esc(t.logo)}" alt="" style="width:20px;height:20px">${esc(t.short)}</div>` };
  const draw = grp => {
    let cols;
    if (grp === 'Records') {
      const wl = x => x ? `${x[0]}-${x[1]}${x[2] ? '-' + x[2] : ''}` : '–';
      cols = [teamCol, { k: 'rec', label: 'W-L', n: true, val: t => t.m.w_pct, html: t => `${t.m.w}-${t.m.l}` },
        { k: 'srs', label: 'SRS', n: true, html: t => sgn(t.srs) }, { k: 'sos', label: 'SOS', n: true, html: t => sgn(t.sos) },
        { k: 'pyth', label: 'Pythag W-L', n: true, val: t => t.luck.exp_w, html: t => `${t.luck.exp_w}-${t.luck.exp_l}` }, { k: 'luck', label: 'Luck (W)', n: true, val: t => t.luck.luck, html: t => sgn(t.luck.luck) },
        { k: 'home', label: 'Home', n: true, nosort: true, html: t => wl(t.recs.home) }, { k: 'road', label: 'Road', n: true, nosort: true, html: t => wl(t.recs.road) },
        { k: 'ats', label: 'ATS', n: true, val: t => t.recs.ats[0] - t.recs.ats[1], html: t => wl(t.recs.ats) }, { k: 'ats_m', label: 'Avg cover', n: true, val: t => t.recs.ats_margin, html: t => sgn(t.recs.ats_margin) },
        { k: 'ou', label: 'O/U', n: true, val: t => t.recs.ou[0] - t.recs.ou[1], html: t => wl(t.recs.ou) }, { k: 'close', label: 'Close (≤5)', n: true, val: t => t.recs.close[0] - t.recs.close[1], html: t => wl(t.recs.close) },
        { k: 'clutch', label: 'Clutch', n: true, val: t => t.recs.clutch[0] - t.recs.clutch[1], html: t => wl(t.recs.clutch) },
        { k: 'l5net', label: 'L5 net', n: true, val: t => t.l5?.net, html: t => sgn(t.l5?.net) }];
    } else {
      const keys = LGROUPS.find(x => x[0] === grp)[1];
      cols = [teamCol, { k: 'gp', label: 'GP', n: true, val: t => t.m.gp, html: t => t.m.gp }, ...keys.map(k => ({ k, label: MET[k]?.label || k, n: true, val: t => t.m[k],
        cls: t => MET[k]?.better ? rkClass(t.rk[k]) : '', html: t => `${fm(k, t.m[k])}<span class="rk">${ord(t.rk[k])}</span>` }))];
    }
    box._sort = { k: grp === 'Records' ? 'rec' : (grp === 'Overview' ? 'net' : cols[2].k), asc: false };
    table(box, cols, T);
  };
  $('#lctl').appendChild(seg([...LGROUPS.map(x => [x[0], x[0]]), ['Records', 'Records & ATS']], 'Overview', draw));
  draw('Overview');
}

async function viewDvp() {
  await loadLeague();
  const T = S.league.teams;
  let pos = 'PG';
  app.innerHTML = `<h1>Defence vs position</h1><div class="muted">Per game allowed to each position, factor vs league (regressed), rank 1st = allows the most (best matchup for the offence).</div><div id="dctl" style="margin-top:12px"></div><div class="card" id="dtbl"></div>`;
  const box = $('#dtbl');
  const stats = [['pts', 'PTS'], ['reb', 'REB'], ['ast', 'AST'], ['tpm', '3PM'], ['pra', 'PRA'], ['tov', 'TOV forced']];
  const draw = () => {
    const D = S.league.dvp;
    const cols = [{ k: 'abbr', label: 'Team', ascFirst: true, val: t => t.abbr, html: t => `<div class="player"><img src="${esc(t.logo)}" alt="" style="width:20px;height:20px">${esc(t.short)}</div>` },
      ...stats.map(([k, l]) => ({ k, label: l, n: true, val: t => D[t.id]?.[pos]?.[k]?.v, tip: t => `League avg ${f1(D[t.id]?.[pos]?.[k]?.lg)}`,
        html: t => { const c = D[t.id]?.[pos]?.[k] || {}; return `<span style="${heatStyle(k === 'tov' && c.f != null ? 2 - c.f : c.f)};padding:2px 5px;border-radius:4px">${f1(c.v)}</span> <span class="rk">×${(c.f ?? 1).toFixed(2)}${c.rank ? ' · ' + ord(c.rank) : ''}</span>`; } })),
      { k: 'fg', label: 'FG%', n: true, val: t => D[t.id]?.[pos]?.fg_pct?.v, html: t => pct(D[t.id]?.[pos]?.fg_pct?.v) }];
    box._sort = box._sort || { k: 'pts', asc: false };
    table(box, cols, T);
  };
  $('#dctl').appendChild(seg(['PG', 'SG', 'SF', 'PF', 'C'].map(p => [p, p]), 'PG', p => { pos = p; draw(); }));
  draw();
}

function viewAbout() {
  app.innerHTML = `<h1>About</h1><div class="card">
  <p>This board lays out, for every NBA game, the data points the game-simulator skill uses for its NBA module, so you can spot mismatches and form at a glance:</p>
  <ul><li><b>Summary</b> — auto-written headline: baseline result, market comparison, schedule, injuries, lineups, top mismatches, form.</li>
  <li><b>Market vs baseline</b> — DraftKings open/current lines vs the skill's B3 expected-points build, with the skill's disagreement thresholds.</li>
  <li><b>Injuries & lineups</b> — ESPN injury report and NBA.com expected/confirmed starters.</li>
  <li><b>Schedule spot</b> — rest days, back-to-backs (either leg), road-trip length, altitude.</li>
  <li><b>Team comparison</b> — pace, ratings, four factors, scoring sources, shot zones, ATS/O-U, clutch, SRS, Pythag luck; season / last 5 / last 10 / venue splits.</li>
  <li><b>Mismatches</b> — each offence vs the other defence, scored in league standard deviations.</li>
  <li><b>Form vs norm</b> — last 5 vs season, opponent quality, regression flags for teams and players.</li>
  <li><b>Defence vs position</b> — PG/SG/SF/PF/C points, rebounds, assists, 3s, PRA allowed, with skill-style factors.</li>
  <li><b>Rosters</b> — every player's per-game line, shooting vs career expectation, last 5 vs season.</li></ul>
  <p>Data rebuilds automatically every 15 minutes; live scores update every minute in the browser. ${S.meta?.warnings?.length ? `<span class="muted small">(${S.meta.warnings.length} source warnings on the last build)</span>` : ''}</p></div>`;
}

/* ------------------------------------------------------------------ results log */
async function viewResults() {
  const data = await getJSON(`data/results.json?v=${S.ver}`).catch(() => ({ picks: [] }));
  const all = data.picks || [];
  let strength = 'all';
  app.innerHTML = `<h1>Results</h1>
    <div class="muted">Every edge the site flags (Strong and Lean, team bets and player props) is locked in at tip-off with the last pre-game price, then graded from the final box score. "Profit" assumes $1 on every bet; "Units P/L" is what you'd have made staking the suggested units (1u = 1% of bankroll). Units were added on 2 Dec, so earlier picks only count in the $1 columns.</div>
    <div class="card" id="rrev"></div>
    <div id="rctl" style="margin-top:12px"></div><div class="card" id="rsum"></div>
    <div class="card"><h2>Every pick</h2><div id="rlist"></div></div>`;
  const groups = [
    ['Team bets', x => x.kind === 'team'], ['  Line', x => x.key === 'spread'], ['  Total', x => x.key === 'total'], ['  Head to head', x => x.key === 'ml'],
    ['Player props', x => x.kind === 'player'], ['  Points', x => x.key === 'pts'], ['  Rebounds', x => x.key === 'reb'], ['  Assists', x => x.key === 'ast'],
    ['  Threes', x => x.key === 'tpm'], ['  Pts+reb+ast', x => x.key === 'pra'], ['Everything', () => true]];
  const draw = () => {
    const P = all.filter(x => strength === 'all' || x.strength === strength);
    const rows = groups.map(([name, f]) => {
      const L = P.filter(f), G = L.filter(x => ['win', 'loss', 'push'].includes(x.status));
      const w = G.filter(x => x.status === 'win').length, l = G.filter(x => x.status === 'loss').length, pu = G.filter(x => x.status === 'push').length;
      const profit = G.reduce((a, x) => a + (x.profit || 0), 0);
      const GU = G.filter(x => x.units > 0);
      const profitU = GU.reduce((a, x) => a + (x.profit_u || 0), 0), stakedU = GU.reduce((a, x) => a + x.units, 0);
      const expW = G.reduce((a, x) => a + (x.our_p || 0), 0);
      const avgP = G.length ? G.reduce((a, x) => a + x.price, 0) / G.length : null;
      return { name, profitU, stakedU, n: G.length, w, l, pu, open: L.filter(x => x.status === 'open').length, profit, roi: G.length ? profit / G.length : null,
        winp: (w + l) ? w / (w + l) : null, expW, avgP, top: !name.startsWith('  ') };
    });
    $('#rsum').innerHTML = all.length ? `<div class="tbl-wrap"><table><thead><tr><th>Bet type</th><th class="n">Graded</th><th class="n">W-L-P</th><th class="n">Win %</th><th class="n" title="Wins our model expected">Expected wins</th><th class="n">Avg price</th><th class="n">Profit ($1 bets)</th><th class="n">ROI</th><th class="n" title="Profit if you staked the suggested units">Units P/L</th><th class="n">Units ROI</th><th class="n">Waiting</th></tr></thead><tbody>
      ${rows.map(r => `<tr class="${r.top ? '' : 'sub'}"><td class="lbl">${r.top ? '<b>' + esc(r.name) + '</b>' : '&nbsp;&nbsp;' + esc(r.name.trim())}</td><td class="n">${r.n}</td><td class="n">${r.w}-${r.l}-${r.pu}</td><td class="n">${r.winp == null ? '–' : pct(r.winp, 0)}</td><td class="n">${r.n ? r.expW.toFixed(1) : '–'}</td><td class="n">${r.avgP ? '$' + r.avgP.toFixed(2) : '–'}</td>
        <td class="n ${r.profit > 0 ? 'up' : r.profit < 0 ? 'down' : ''}">${r.n ? (r.profit >= 0 ? '+' : '−') + '$' + Math.abs(r.profit).toFixed(2) : '–'}</td><td class="n ${r.roi > 0 ? 'up' : r.roi < 0 ? 'down' : ''}">${r.roi == null ? '–' : sgn(r.roi * 100) + '%'}</td>
        <td class="n ${r.profitU > 0 ? 'up' : r.profitU < 0 ? 'down' : ''}">${r.stakedU ? sgn(r.profitU) + 'u' : '–'}</td><td class="n">${r.stakedU ? sgn(r.profitU / r.stakedU * 100) + '%' : '–'}</td><td class="n">${r.open}</td></tr>`).join('')}
      </tbody></table></div><p class="note">Win % excludes pushes and voids (player didn't play = stake back). "Expected wins" is what our own probabilities predicted: if actual wins keep falling short of it, the model is overconfident. Give it a few hundred bets before reading much into it.</p>`
      : '<p class="muted">No picks logged yet. Edges are locked in when each game tips off, so the first entries appear after today\'s games start, and results once they finish.</p>';
    const box = $('#rlist');
    const res = x => x.status === 'win' ? chip('good', 'Won') : x.status === 'loss' ? chip('bad', 'Lost') : x.status === 'push' ? chip('neutral', 'Push') : x.status === 'void' ? chip('neutral', 'Void') : chip('warn', 'Waiting');
    box._sort = box._sort || { k: 'date', asc: false };
    table(box, [
      { k: 'date', label: 'Date', val: x => x.date, html: x => fmtD.format(new Date(x.date)) },
      { k: 'game', label: 'Game', ascFirst: true, val: x => x.away + x.home, html: x => `<a href="#/game/${x.gid}">${esc(x.away)} @ ${esc(x.home)}</a>` },
      { k: 'pick', label: 'Pick', ascFirst: true, html: x => `<b>${esc(x.pick)}</b>` },
      { k: 'market', label: 'Type', ascFirst: true },
      { k: 'strength', label: 'Edge', ascFirst: true, html: x => chip(x.strength === 'Strong' ? 'good' : 'warn', x.strength) },
      { k: 'price', label: 'Price', n: true, html: x => '$' + x.price.toFixed(2) },
      { k: 'units', label: 'Stake', n: true, html: x => x.units == null ? '–' : unitsTxt(x.units) },
      { k: 'our_p', label: 'Our chance', n: true, html: x => pct(x.our_p, 0) },
      { k: 'actual', label: 'Actual', ascFirst: true, html: x => esc(x.actual || '') },
      { k: 'status', label: 'Result', ascFirst: true, html: res },
      { k: 'profit', label: 'Profit', n: true, html: x => x.profit == null ? '' : `<span class="${x.profit > 0 ? 'up' : x.profit < 0 ? 'down' : ''}">${sgn(x.profit)}</span>` }], P);
  };
  $('#rctl').appendChild(seg([['all', 'All edges'], ['Strong', 'Strong only'], ['Lean', 'Lean only']], 'all', v => { strength = v; $('#rlist')._sort = null; draw(); }));
  draw();
  const rv = await getJSON(`data/review.json?v=${S.ver}`).catch(() => null);
  $('#rrev').innerHTML = renderReview(rv);
}

const STATN = { pts: 'Points', reb: 'Rebounds', ast: 'Assists', tpm: 'Threes', pra: 'Pts+reb+ast' };
function renderReview(rv) {
  const C = rv?.calibration, R = rv?.review;
  const fmtB = v => v == null ? '–' : (v >= 1 ? '+' : '−') + Math.abs((v - 1) * 100).toFixed(1) + '%';
  const trust = v => v == null ? '–' : `${(v * 100).toFixed(0)}%`;
  let h = `<h2>What the model is learning</h2>`;
  if (C) {
    h += `<p class="small">Learned from <b>${C.n_props}</b> graded player lines and <b>${C.n_games}</b> graded games. Each correction is shrunk toward "no change" until there's enough data (it takes ~300 player lines / ~60 games for a lesson to count half), so one lucky or unlucky night can't swing the model.</p>
    <div class="tbl-wrap"><table><thead><tr><th>Correction</th><th class="n">Now</th><th>What it means</th></tr></thead><tbody>
    ${Object.entries(C.prop_bias || {}).map(([k, v]) => `<tr><td>${STATN[k]} projection bias</td><td class="n">${fmtB(v)}</td><td class="muted small">Our ${STATN[k].toLowerCase()} projections are scaled by this</td></tr>`).join('')}
    <tr><td>Trust in our player probabilities</td><td class="n">${trust(C.prop_trust)}</td><td class="muted small">100% = use ours as is; lower = lean toward the bookies' price</td></tr>
    <tr><td>Game total bias</td><td class="n">${sgn(C.total_bias)} pts</td><td class="muted small">Added to every projected total</td></tr>
    <tr><td>Home margin bias</td><td class="n">${sgn(C.margin_bias)} pts</td><td class="muted small">Added to every projected home margin</td></tr>
    <tr><td>Trust in our line</td><td class="n">${trust(C.spread_trust)}</td><td class="muted small">How far our line is allowed to differ from the bookies'</td></tr>
    <tr><td>Trust in our total</td><td class="n">${trust(C.total_trust)}</td><td class="muted small">Same for totals</td></tr></tbody></table></div>`;
  }
  if (!R) return h + `<p class="muted">No graded games yet. The first review appears the morning after the first logged games finish.</p>`;
  h += `<h2 style="margin-top:16px">Review of ${esc(R.day)} (US date)</h2>`;
  const b = (v, what) => v == null ? '' : `<li>Our ${what} was closer to the result than the bookies' in <b>${pct(v, 0)}</b> of cases ${v > 0.5 ? chip('good', 'beat the bookies') : v < 0.5 ? chip('bad', 'bookies were better') : chip('neutral', 'level')}</li>`;
  h += `<ul>${b(R.prop_beat_line, 'player projection')}${b(R.total_beat_line, 'game total')}${b(R.margin_beat_line, 'margin')}
    ${R.props ? `<li>${R.props} player lines graded (${R.dnp} players didn't play). Minutes were off by <b>${R.min_mae}</b> on average; <b>${pct(R.minutes_share, 0)}</b> of the misses were mainly a minutes problem.</li>` : ''}</ul>`;
  if (R.prop_bias && Object.keys(R.prop_bias).length) {
    h += `<h3>Projection vs result, by stat</h3><table><thead><tr><th>Stat</th><th class="n">Lines</th><th class="n">Our avg</th><th class="n">Bookies' avg line</th><th class="n">Actual avg</th></tr></thead><tbody>
      ${Object.entries(R.prop_bias).map(([k, x]) => `<tr><td>${STATN[k]}</td><td class="n">${x.n}</td><td class="n">${f1(x.proj)}</td><td class="n">${f1(x.line)}</td><td class="n"><b>${f1(x.act)}</b></td></tr>`).join('')}</tbody></table>`;
  }
  if (R.misses?.length) {
    h += `<h3>Biggest player misses and why</h3><div class="tbl-wrap"><table><thead><tr><th>Player</th><th>Stat</th><th class="n">Line</th><th class="n">Our proj</th><th class="n">Actual</th><th>Main reason</th></tr></thead><tbody>
      ${R.misses.map(m => `<tr><td>${esc(m.name)} <span class="muted small">${esc(m.team)}</span></td><td>${STATN[m.stat]}</td><td class="n">${m.line}</td><td class="n">${f1(m.proj)}</td><td class="n"><b>${m.act}</b></td><td>${m.kind === 'minutes' ? chip('warn', 'Minutes') : chip('neutral', 'Variance')} <span class="small">${esc(m.why)}</span></td></tr>`).join('')}</tbody></table></div>`;
  }
  if (R.team_games?.length) {
    h += `<h3>Games</h3><div class="tbl-wrap"><table><thead><tr><th>Game</th><th class="n">Final</th><th class="n">Our total</th><th class="n">Bookies</th><th class="n">Actual</th><th class="n">Our margin</th><th class="n">Bookies</th><th class="n">Actual</th><th>Total miss mainly from</th></tr></thead><tbody>
      ${R.team_games.map(x => `<tr><td><a href="#/game/${x.gid}">${esc(x.away)} @ ${esc(x.home)}</a></td><td class="n">${esc(x.act)}</td><td class="n">${f1(x.our_total)}</td><td class="n">${x.mkt_total ?? '–'}</td><td class="n"><b>${x.act_total}</b></td><td class="n">${sgn(x.our_margin)}</td><td class="n">${x.mkt_margin == null ? '–' : sgn(x.mkt_margin)}</td><td class="n"><b>${sgn(x.act_margin)}</b></td><td class="small">${esc(x.why)}</td></tr>`).join('')}</tbody></table></div>
      <p class="note">Margins are from the home team's side.</p>`;
  }
  return h;
}

/* ------------------------------------------------------------------ router */
async function route() {
  clearTimers();
  const parts = (location.hash.slice(1) || '/').split('/').filter(Boolean);
  const nav = parts[0] === 'league' ? 'league' : parts[0] === 'dvp' ? 'dvp' : parts[0] === 'about' ? 'about' : parts[0] === 'results' ? 'results' : 'games';
  document.querySelectorAll('[data-nav]').forEach(a => a.classList.toggle('on', a.dataset.nav === nav));
  try {
    if (!S.meta) await loadMeta();
    if (parts[0] === 'game') await viewGame(parts[1]);
    else if (parts[0] === 'league') await viewLeague();
    else if (parts[0] === 'dvp') await viewDvp();
    else if (parts[0] === 'about') viewAbout();
    else if (parts[0] === 'results') await viewResults();
    else await viewGames();
  } catch (e) {
    console.error(e);
    app.innerHTML = `<p class="err">Couldn't load data: ${esc(e.message)}</p>`;
  }
}

(function init() {
  const saved = localStorage.getItem('theme');
  if (saved) document.documentElement.dataset.theme = saved;
  $('#theme').onclick = () => {
    const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
    document.documentElement.dataset.theme = dark ? 'light' : 'dark';
    localStorage.setItem('theme', document.documentElement.dataset.theme);
  };
  window.addEventListener('hashchange', () => { route(); window.scrollTo(0, 0); });
  route();
  // pick up new data builds without a reload
  setInterval(async () => {
    const old = S.meta?.updated;
    try { await loadMeta(); } catch (e) { return; }
    if (S.meta.updated !== old && !location.hash.startsWith('#/game')) route();
  }, 5 * 60000);
})();
