{
const $ = s => document.querySelector(s);
const V = $('#view');
const esc = s => String(s ?? '').replace(/\b([A-Za-z0-9._%+-]{1,2})[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b/g, '$1•••@$2').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const n0 = x => x == null || !isFinite(x) ? '—' : Math.round(x).toLocaleString();
const n1 = x => x == null || !isFinite(x) ? '—' : x === 0 ? '0' : (x >= 10 ? Math.round(x).toLocaleString() : (+x).toFixed(1));
const pc = x => x == null || !isFinite(x) ? '—' : (x * 100 >= 10 ? Math.round(x * 100) : (x * 100).toFixed(1)) + '%';
const ago = t => { const d = new Date(t * 1000); return d.toLocaleString([], {month:'short', day:'numeric', hour:'numeric', minute:'2-digit'}); };
const dshort = t => new Date(t * 1000).toLocaleDateString([], {month:'short', day:'numeric'});
const wk = iso => new Date(iso + 'T00:00:00').toLocaleDateString([], {month:'short', day:'numeric'});
const mask = e => { if (!e || !e.includes('@')) return ''; const [l, d] = e.split('@'); return l.slice(0, 2) + '•••@' + d; };
const plural = (n, w) => `${n0(n)} ${w}${n === 1 ? '' : 's'}`;

/* history toggle: simulated weeks are included unless switched off */
let HIST = localStorage.getItem('yield-hist') !== '0';
async function api(p, opt) {
  if (!opt && p.startsWith('/api/') && !HIST) p += (p.includes('?') ? '&' : '?') + 'history=0';
  const r = await fetch(p, Object.assign({credentials: 'same-origin', headers: {'content-type': 'application/json'}}, opt || {}));
  if (r.status === 401) { location.href = '/login'; throw new Error('login'); }
  if (!r.ok) { let m = ''; try { m = (await r.json()).error || ''; } catch (e) {} throw new Error(p + ' ' + r.status + (m ? ' ' + m : '')); }
  return r.json();
}
const cache = {};
const clearCache = () => { for (const k in cache) delete cache[k]; };
async function get(p, fresh) { if (!fresh && cache[p]) return cache[p]; return cache[p] = await api(p); }

/* verdicts (v3) */
const VERD = {
  'Paid off': ['p-good', 'Paid off'],
  'On track': ['p-info', 'On track'],
  'Maturing': ['p-mat', 'Maturing'],
  "Didn't pay off": ['p-grey', 'Missed'],
  'Wasted': ['p-bad', 'No results'],
  'No job': ['p-grey', 'No job'],
  'Exploring': ['p-grey', 'Exploring'],
};
const dleft = c => { const d = c?.maturity?.days_left; return d == null || !isFinite(d) ? '' : d <= 0 ? ' · closes today' : ` · ${Math.ceil(d)} day${Math.ceil(d) === 1 ? '' : 's'} left`; };
const pill = (v, c) => { const [k, t] = VERD[v] || ['p-grey', v || '—']; const extra = (v === 'Maturing' || v === 'On track') ? dleft(c) : ''; return `<span class="pill ${k}">${esc(t)}${esc(extra)}</span>`; };
const vclass = v => v === 'Paid off' ? 'good' : v === 'Wasted' ? 'bad' : (v === 'Maturing' || v === 'On track') ? 'mat' : '';
const info = (t, step) => `<span class="i" tabindex="0" data-tip="${esc(t)}${step != null ? ' (click for the tour)' : ''}"${step != null ? ` data-tour="${step}"` : ''}>i</span>`;
const ABBR = {'United States': 'US', 'United Kingdom': 'UK', 'the US': 'US', 'the UK': 'UK', 'the UAE': 'UAE'};
function short(title) {
  let t = String(title || '').trim();
  const cap = x => x.replace(/^./, c => c.toUpperCase());
  const ctry = c => { c = c.trim().replace(/^the\s+/i, ''); if (/^rest of( the)? world$/i.test(c)) return 'Rest of world'; return ABBR[c] || c; };
  const ind = x => cap(x.replace(/\s+(companies|firms|shops|vendors|businesses|providers)$/i, '').trim());
  let m;
  if ((m = t.match(/hiring for (.+?) roles?$/i))) return 'Companies hiring for ' + m[1] + ' roles';
  if (/that buy .*training data/i.test(t)) return 'Robotics data buyers';
  t = t.replace(/^(find|get|map|list|identify|research)\s+/i, '').replace(/\s+for a customer question$/i, '');
  t = t.replace(/^(the\s+)?owners( and senior decision-makers)?\s+of\s+/i, '').replace(/^who owns .*? at\s+/i, '');
  if ((m = t.match(/^(.+?) hiring in (?:the )?(.+)$/i))) return ind(m[1]) + ' job posts · ' + ctry(m[2]);
  if ((m = t.match(/^(.+?) in (?:the )?(.+)$/i))) return ind(m[1]) + ' · ' + m[2].split(/\s+and\s+/).map(ctry).join(', ');
  return cap(t);
}
const TRUST = {verified: ['t-ver', 'Verified', 'Proven by an outside system such as your inbox or CRM'], judged: ['t-jud', 'Checked', 'Payoff checked the evidence against the search results it recorded'], self: ['t-self', 'Self-reported', 'The agent said so. Shown, but never counted in results']};
const trust = t => { const [c, l, d] = TRUST[t] || ['t-self', t || '—', '']; return `<span class="trust ${c}" title="${esc(d)}">${esc(l)}</span>`; };
const STEP = {'company/search': 'Company search', 'person/search': 'People search', 'person/contact/enrich': 'Email lookup', 'job/search': 'Job-post search'};
const EVT = {email_found: 'Email found', exported: 'Saved to a list', email_drafted: 'Email drafted', email_sent: 'Email sent', bounced: 'Email bounced', replied: 'Got a reply', meeting_booked: 'Meeting booked', deal_won: 'Deal won', cited: 'Cited in an answer', answer_accepted: 'Answer accepted', discarded: 'Discarded', note: 'Note', custom: 'Something else'};
const REALTAG = '<span class="tag real" title="Results from real searches">Real searches</span>';
const jobTag = j => j.simulated ? SIMTAG : REALTAG;
const trow = (t, tag, cls = '') => `<div class="trow ${cls}"><span class="ell" title="${esc(t)}">${esc(t)}</span>${tag || ''}</div>`;
const tgt = s => { const r = s?.reached || 0, t = s?.target; return n0(r) + (t ? (r >= t ? '<small class="ok">✓ goal met</small>' : '<small> of ' + n0(t) + '</small>') : ''); };
const cpsAll = j => j.success?.reached > 0 ? (j.credits_per_success_all ?? j.credits / j.success.reached) : null;
const cpsSub = j => j.credits_per_success && cpsAll(j) && Math.abs(j.credits_per_success - cpsAll(j)) > .5 ? `<span class="sub1">${n0(j.credits_per_success)} on matured searches</span>` : '';
const jobShort = t => { t = String(t || '—'); return t.length > 28 ? t.slice(0, 26).replace(/\s+\S*$/, '') + '…' : t; };
const SIMTAG = '<span class="tag" title="Made-up history to show how results mature over time">simulated</span>';

function seg(title) {
  const m = String(title || '').match(/ of (.+?) in (?:the )?([A-Z][A-Za-z .]+)$/);
  if (!m) return {ind: 'Agent tasks', ctry: 'Other'};
  const ind = m[1].replace(/ (companies|firms|shops|agencies|providers|organisations|organizations|groups|chains)$/i, '');
  return {ind: ind.charAt(0).toUpperCase() + ind.slice(1), ctry: m[2].trim()};
}
function enrich(chains) {
  return chains.map(c => {
    const s = seg(c.title), e = c.found?.emails || 0;
    return Object.assign({}, c, {ind: s.ind, ctry: s.ctry, emails: e, cpe: e ? c.credits / e : Infinity});
  });
}
function bars(rows, fmt, cls) {
  const max = Math.max(...rows.map(r => isFinite(r.val) ? r.val : 0), 1);
  return `<div class="bars">${rows.map(r => `<div class="b"><div class="l" title="${esc(r.label)}">${esc(r.label)}<div class="t2">${esc(r.note || '')}</div></div><div class="track"><div class="fill ${r.cls || cls || ''}" style="width:${isFinite(r.val) ? Math.max(3, r.val / max * 100) : 100}%"></div></div><div class="v">${fmt(r.val)}</div></div>`).join('')}</div>`;
}
const crumbs = h => $('#crumbs').innerHTML = h;
const tip = $('#tip');
function tipOn(svg, pick) {
  svg.onmousemove = e => { const el = e.target.closest?.('[data-i]'); const h = el && pick(el.dataset.i); if (!h) { tip.style.opacity = 0; return; }
    tip.innerHTML = h; tip.style.left = Math.max(8, Math.min(e.clientX + 14, innerWidth - 300)) + 'px'; tip.style.top = e.clientY + 14 + 'px'; tip.style.opacity = 1; };
  svg.onmouseleave = () => tip.style.opacity = 0;
}
const loading = msg => V.innerHTML = `<div class="loading"><i></i>${esc(msg || 'Loading…')}</div>`;

/* ---------- simulated-history banner ---------- */
async function banner() {
  const el = $('#banner');
  try {
    const t = await get('/api/trend');
    const share = t.simulated_share || 0;
    if (!HIST) el.innerHTML = `<div class="banner off">Real searches only <button id="hb">Show simulated</button></div>`;
    else if (share > 0) el.innerHTML = `<div class="banner">Includes simulated history <button id="hb">Hide</button></div>`;
    else el.innerHTML = '';
    const b = $('#hb'); if (b) b.onclick = () => { HIST = !HIST; localStorage.setItem('yield-hist', HIST ? '1' : '0'); clearCache(); route(); };
  } catch (e) { el.innerHTML = ''; }
}

/* ---------- selected job (credits per success is only meaningful within one job) ---------- */
let SELJOB = localStorage.getItem('yield-job') || '';
function pickJob(js) {
  const live = js.filter(j => j.credits > 0).sort((a, b) => b.credits - a.credits);
  if (!live.length) return null;
  return live.find(j => j.goal_id === SELJOB) || live.find(j => /cnc|quoting|shop/i.test(j.title + ' ' + (j.task || ''))) || live[0];
}
const jobSwitch = (js, cur) => `<select class="jsel" id="jsel" aria-label="Job">${js.filter(j => j.credits > 0 || j.goal_id === cur.goal_id).sort((a, b) => b.credits - a.credits).map(j => `<option value="${esc(j.goal_id)}" ${j.goal_id === cur.goal_id ? 'selected' : ''}>${esc(j.title)}</option>`).join('')}</select>`;
const bindSwitch = fn => { const el = $('#jsel'); if (el) el.onchange = e => { SELJOB = e.target.value; localStorage.setItem('yield-job', SELJOB); fn(); }; };
const successName = j => (j.checkpoints || []).find(c => c.is_success)?.name || 'Success';
/* weekly series for one job, built from its cohorts; recent weeks are projected from older, matured weeks */
function jobTrend(cohorts, learnedWeek) {
  const cs = cohorts.slice().sort((a, b) => a.week_start.localeCompare(b.week_start));
  const mats = cs.filter(c => c.final_pct != null);
  const at = (c, d) => { let v = 0; for (const p of c.curve || []) if (p.day <= d) v = p.pct_reached_success; return v; };
  const maxDays = Math.max(...mats.map(c => c.days_observed || 0), 1);
  const weeks = cs.map(c => {
    const mature = c.final_pct != null;
    let proj = null;
    if (!mature && mats.length) { const d = c.days_observed || 0, rs = mats.map(m => at(m, d) > 0 ? m.final_pct / at(m, d) : null).filter(x => x != null);
      if (rs.length && c.successes > 0) proj = c.successes * rs.reduce((a, b) => a + b, 0) / rs.length;
      else if (!c.successes) proj = (mats.reduce((a, m) => a + m.final_pct, 0) / mats.length / 100) * c.searches * 0.5; }
    if ((c.days_observed || 0) < 0.35 * maxDays) proj = null;
    return {week_start: c.week_start, credits: c.credits, searches: c.searches, successes: c.successes, credits_per_success: mature && c.successes ? c.credits / c.successes : null,
      mature, pct_mature: mature ? 1 : Math.min(1, (c.days_observed || 0) / maxDays), projected_successes: proj};
  });
  return {weeks, learning_applied_week: learnedWeek};
}

const PAT = {companies: 'Company search', people: 'People', contacts: 'email', 'hiring signals': 'Job-post search'};
const segName = x => { x = String(x || '').replace(/^the\s+/i, '').replace(/\s*\(demo\)$/i, ''); if (x.includes('>')) { const p = x.split('>').map(t => t.trim()); return p.map((t, i) => i ? (PAT[t] || t).toLowerCase() : PAT[t] || t).join(' → '); } return x.charAt(0).toUpperCase() + x.slice(1); };
const lc = (x, d) => (d === 'industry' || d === 'search pattern') && !/^[A-Z]{2}/.test(x) ? x.replace(/^./, c => c.toLowerCase()) : x;
const recHtml = r => { const t = String(r.recommendation || '').replace(/['\u2018\u2019]/g, ''); const d = r.dimension;
  const m = t.match(/^Put more budget on (.+?): ([\d.]+)× more (.+?) per credit than (.+?)\.$/);
  if (m) return `<b>More budget to ${esc(lc(segName(m[1]), d))}</b> <span class="muted small">${esc(m[2])}× more ${esc(m[3])} per credit than ${esc(lc(segName(m[4]), d))}</span>`;
  return esc(t); };
/* ---------- overview ---------- */

const niceStep = v => { const e = Math.pow(10, Math.floor(Math.log10(v || 1))), f = v / e; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * e; };
function niceAxes(m1, m2) { let best = null;
  for (const N of [3, 4, 5]) { const s1 = niceStep(m1 / N), s2 = niceStep(m2 / N), waste = (s1 * N / m1) + (s2 * N / m2); if (!best || waste < best.waste) best = {N, s1, s2, waste}; }
  return best; }
function valueChart(svg, t) {
  const weeks = t.weeks || [];
  const proj = w => (!w.mature && w.projected_successes > 0) ? w.credits / w.projected_successes : null;
  const cps = w => w.mature ? (w.credits_per_success ?? (w.successes ? w.credits / w.successes : null)) : proj(w);
  const draw = () => {
    const W = svg.clientWidth || 700, H = +svg.getAttribute('height') || 320, narrow = W < 560, L = narrow ? 54 : 58, R = narrow ? 54 : 62, T = 34, B = 56;
    const n = weeks.length, slot = (W - L - R) / n, bw = Math.max(6, slot * .64);
    const ax = niceAxes(Math.max(...weeks.map(w => w.credits || 0), 1), Math.max(...weeks.map(w => cps(w) || 0), 1));
    const ymax = ax.s1 * ax.N, lm = ax.s2 * ax.N;
    const Y1 = v => H - B - v / ymax * (H - B - T), Y2 = v => H - B - v / lm * (H - B - T);
    const X = i => L + slot * i + slot / 2;
    let g = `<defs><pattern id="hat" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="7" height="7" fill="#fff1e8"/><line x1="0" y1="0" x2="0" y2="7" stroke="#f26522" stroke-width="2.4" stroke-opacity=".55"/></pattern></defs>`;
    for (let i = 0; i <= ax.N; i++) { const y = ax.s1 * i, y2 = ax.s2 * i;
      g += `<line x1="${L}" x2="${W - R}" y1="${Y1(y)}" y2="${Y1(y)}" stroke="#f3f2f1"/><text x="${L - 8}" y="${Y1(y) + 4}" font-size="11" text-anchor="end" fill="#a8a29e">${n0(y)}</text><text x="${W - R + 8}" y="${Y1(y) + 4}" font-size="11" fill="#1c1917" fill-opacity=".7">${n0(y2)}</text>`; }
    g += `<text transform="translate(11 ${(H - B + T) / 2}) rotate(-90)" font-size="11" text-anchor="middle" fill="#78716c">Credits per week</text><text transform="translate(${W - 8} ${(H - B + T) / 2}) rotate(90)" font-size="11" text-anchor="middle" fill="#1c1917" fill-opacity=".7">Credits per success</text>`;
    const step = Math.ceil(n / Math.max(2, Math.floor((W - L - R) / 62)));
    weeks.forEach((w, i) => {
      const x = X(i) - bw / 2, y = Y1(w.credits || 0), h = H - B - y;
      g += w.mature ? `<rect x="${x}" y="${y}" width="${bw}" height="${h}" rx="3" fill="#f26522" fill-opacity=".85"/>` : `<rect x="${x}" y="${y}" width="${bw}" height="${h}" rx="3" fill="url(#hat)" stroke="#f26522" stroke-opacity=".6" stroke-dasharray="3 3"/>`;
      if (i % step === 0 || i === n - 1) g += `<text x="${X(i)}" y="${H - B + 16}" font-size="11" text-anchor="middle" fill="#78716c">${esc(wk(w.week_start))}</text>`;
    });
    g += ``;
    // maturing bracket
    const first = weeks.findIndex(w => !w.mature);
    if (first >= 0) { const x1 = L + slot * first + 2, x2 = W - R - 2, lab = 'still maturing';
      g += `<path d="M${x1} ${T - 12}v6h${x2 - x1}v-6" fill="none" stroke="#c2410c" stroke-opacity=".6"/><text x="${(x1 + x2) / 2}" y="${T - 16}" font-size="11" font-weight="600" text-anchor="middle" fill="#c2410c">${lab}</text>`; }
    // learnings marker
    const li = weeks.findIndex(w => w.week_start === t.learning_applied_week);
    if (li >= 0) { const x = L + slot * li; g += `<g><title>From this week on, new searches put more budget on the segments that had paid off best.</title><line x1="${x}" x2="${x}" y1="${T + 8}" y2="${H - B}" stroke="#1c1917" stroke-dasharray="5 4"/><line x1="${x}" x2="${x}" y1="${T + 8}" y2="${H - B}" stroke="transparent" stroke-width="12"/><text x="${x + 5}" y="${T + 20}" font-size="11" font-weight="600" fill="#1c1917">${'Learnings applied ▸'}</text></g>`; }
    // line
    let solid = '', dash = '', last = null;
    weeks.forEach((w, i) => { const v = cps(w); if (v == null) return; const p = [X(i), Y2(v)];
      if (w.mature) { solid += (solid ? 'L' : 'M') + p.join(' '); last = p; } else { dash += (dash ? 'L' : 'M') + (dash ? '' : (last ? last.join(' ') + 'L' : '')) + p.join(' '); } });
    if (solid) g += `<path d="${solid}" fill="none" stroke="#1c1917" stroke-width="2.2" stroke-linejoin="round"/>`;
    if (dash) g += `<path d="${dash}" fill="none" stroke="#1c1917" stroke-width="2" stroke-dasharray="5 4"/>`;
    weeks.forEach((w, i) => { const v = cps(w); if (v == null) return; g += w.mature ? `<circle cx="${X(i)}" cy="${Y2(v)}" r="4" fill="#1c1917" stroke="#fff" stroke-width="1.5"/>` : `<circle cx="${X(i)}" cy="${Y2(v)}" r="4.5" fill="#fff" stroke="#1c1917" stroke-width="2"/>`; });
    weeks.forEach((w, i) => g += `<rect data-i="${i}" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - B - T}" fill="transparent"/>`);
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.innerHTML = g;
  };
  draw(); new ResizeObserver(draw).observe(svg);
  tipOn(svg, i => { const w = weeks[i]; if (!w) return '';
    const v = cps(w), pm = Math.round((w.pct_mature ?? (w.mature ? 1 : 0)) * 100);
    return `<b>Week of ${esc(wk(w.week_start))}</b><br>${n0(w.credits)} credits · ${plural(w.searches, 'search')}<br>${plural(w.successes, 'success')} so far` +
      (w.mature ? (v != null ? `<br>${n1(v)} credits per success` : '') : `<br>${v != null ? `Projected: about ${n1(v)} credits per success once results are in` : 'Too early to project'}<br><i>Still maturing: ${pm}% of waiting windows have closed</i>`); });
}

/* checkpoint funnels, one block per job */

/* ---------- searches ---------- */
const dots = (cps, names) => `<span class="dots">${(cps || []).map(c => { const st = c.reached ? 'r' : c.missed ? 'm' : 'w'; const lab = c.reached ? 'reached' + (c.day_reached != null ? ' on day ' + Math.round(c.day_reached) : '') : c.missed ? 'missed' : 'waiting';
  return `<i class="d ${st}" title="${esc(c.name + ': ' + lab)}"></i>`; }).join('')}</span>`;
let JOBMAP = {};
async function jobMap() { const js = await get('/api/jobs'); JOBMAP = {}; js.forEach(j => JOBMAP[j.goal_id] = j); return js; }
function table(rows, nojob) {
  return `<div class="scroll"><table class="tight"><thead><tr><th>Search</th>${nojob ? '' : '<th class="hide-m">Job</th>'}<th>Status</th><th class="hide-m">Progress</th><th class="n">Credits</th></tr></thead><tbody>
  ${rows.map(c => `<tr class="row" data-h="chain-${esc(c.root_query_id)}"><td class="trunc" title="${esc(c.title)}"><span class="t1">${esc(short(c.title))}</span></td>
  ${nojob ? '' : `<td class="hide-m nw" title="${esc(JOBMAP[c.job_id]?.title || '')}">${esc(jobShort(JOBMAP[c.job_id]?.title))}</td>`}<td>${pill(c.verdict, c)}</td><td class="hide-m">${dots(c.checkpoints)}</td>
  <td class="n">${n1(c.credits)}</td></tr>`).join('')}
  </tbody></table></div>`;
}
function bindRows() { V.querySelectorAll('tr.row').forEach(r => r.onclick = () => location.hash = r.dataset.h); }

let sState = {q: '', v: 'all', sort: 'started_at', dir: -1, n: 25};
async function searches() {
  crumbs('Searches');
  loading();
  const [raw] = await Promise.all([get('/api/chains?limit=1000', true), jobMap()]);
  const ch = enrich(raw);
  const render = () => {
    let rows = ch.filter(c => (sState.v === 'all' || c.verdict === sState.v) && (!sState.q || (c.title + ' ' + (c.agents || []).join(' ') + ' ' + c.ctry + ' ' + (JOBMAP[c.job_id]?.title || '')).toLowerCase().includes(sState.q.toLowerCase())));
    rows.sort((a, b) => { const k = sState.sort; const x = a[k], y = b[k]; return (typeof x === 'string' ? x.localeCompare(y) : ((isFinite(x) ? x : 1e9) - (isFinite(y) ? y : 1e9))) * sState.dir; });
    $('#tb').innerHTML = rows.length ? table(rows.slice(0, sState.n)) + (rows.length > sState.n ? `<div style="padding:14px 20px"><button class="btn" id="more">Show ${Math.min(25, rows.length - sState.n)} more of ${rows.length - sState.n}</button></div>` : '') : '<div class="empty"><b>No searches match</b>Try a different filter.</div>';
    $('#cnt').textContent = `${rows.length} searches`;
    bindRows(); const m = $('#more'); if (m) m.onclick = () => { sState.n += 25; render(); };
  };
  const vs = ['all', 'Paid off', 'On track', 'Maturing', "Didn't pay off", 'Wasted'];
  V.innerHTML = `<h1>Searches</h1>
  <div class="toolbar"><input id="q" placeholder="Filter" value="${esc(sState.q)}" aria-label="Filter searches"><div class="seg" id="vs">${vs.map(v => `<button data-v="${esc(v)}" class="${sState.v === v ? 'on' : ''}">${v === 'all' ? 'All' : esc(VERD[v][1])}</button>`).join('')}</div>
  <select class="btn" id="so" aria-label="Sort"><option value="started_at">Newest</option><option value="emails">Most emails</option><option value="credits">Most credits</option><option value="cpe">Cheapest per email</option></select><span class="muted small" id="cnt"></span></div>
  <div class="card pad0" id="tb"></div>
  <div class="legend key"><span><i class="d r"></i>Reached</span><span><i class="d w"></i>Waiting</span><span><i class="d m"></i>Missed</span></div>`;
  $('#so').value = sState.sort;
  $('#q').oninput = e => { sState.q = e.target.value; sState.n = 25; render(); };
  $('#vs').onclick = e => { const v = e.target.dataset.v; if (!v) return; sState.v = v; searches(); };
  $('#so').onchange = e => { sState.sort = e.target.value; sState.dir = e.target.value === 'cpe' ? 1 : -1; render(); };
  render();
}

/* ---------- search detail ---------- */
async function chain(id) {
  loading();
  const [c0] = await Promise.all([api('/api/chain/' + encodeURIComponent(id)), jobMap()]);
  const c = c0, e = enrich([c])[0];
  crumbs(`<a href="#searches">Searches</a> / ${esc(short(c.title))}`);
  const ev = c.events || [];
  const counts = {}; ev.forEach(x => counts[x.type] = (counts[x.type] || 0) + 1);
  const people = []; const seen = new Set(); const emails = {};
  ev.forEach(x => { if (x.lead_id && x.detail?.email) emails[x.lead_id] = x.detail.email; });
  const all = (c.steps || []).flatMap(s => s.entities || []).filter(en => en.kind !== 'company');
  const byKey = en => (en.profile_url || (en.name + '|' + en.company)).toLowerCase();
  all.forEach(en => { if (en.email) { emails[en.lead_id] = en.email; emails[byKey(en)] = en.email; } });
  all.forEach(en => { const k = byKey(en); if (!en.name || seen.has(k)) return; seen.add(k); people.push(Object.assign({}, en, {email: en.email || emails[en.lead_id] || emails[k] || ''})); });
  people.sort((a, b) => !!b.email - !!a.email);
  const job = JOBMAP[c.job_id];
  const jcp = {}; (job?.checkpoints || []).forEach(x => jcp[x.checkpoint_id] = x);
  const started = c.started_at || 0, m = c.maturity || {};
  const vc = vclass(c.verdict);
  const tl = (c.checkpoints || []).map(k => {
    const win = jcp[k.checkpoint_id]?.window_days ?? k.window_days, closes = win != null ? started + win * 86400 : null;
    const st = k.reached ? 'r' : k.missed ? 'm' : 'w';
    const left = closes ? Math.max(0, Math.ceil((closes - Date.now() / 1000) / 86400)) : null;
    const body = k.reached ? `Day ${k.day_reached != null ? Math.round(k.day_reached) : '?'}${k.hits > 1 ? ' · ×' + k.hits : ''}` : k.missed ? 'Missed' : (left != null ? `Waiting · ${left}d left` : 'Waiting');
    return `<li class="tl ${st}"><i></i><div class="tn" title="${esc(jcp[k.checkpoint_id]?.proof || k.proof || '')}">${esc(k.name)}${jcp[k.checkpoint_id]?.is_success ? ' <span class="star">★</span>' : ''}</div><div class="td">${trust(k.trust)}</div><div class="tw">${body}</div></li>`; }).join('');
  V.innerHTML = `${trow(short(c.title), c.simulated ? SIMTAG : '', 'h1r')}
  <div class="metaline">${pill(c.verdict, c)}${job ? `<a class="lnk" href="#job-${esc(job.goal_id)}">${esc(job.title)}</a>` : '<span class="muted">No job</span>'}<span class="muted">${esc(dshort(started))}</span>${c.intent_source === 'inferred' ? '<span class="tag">Payoff\'s guess</span>' : ''}</div>
  <div class="grid k4" style="margin-bottom:16px">
    <div class="card kpi"><div class="lab">Credits</div><div class="num">${n1(c.credits)}</div></div>
    <div class="card kpi"><div class="lab">Companies</div><div class="num">${n0(c.found?.companies)}</div></div>
    <div class="card kpi"><div class="lab">People</div><div class="num">${n0(c.found?.people)}</div></div>
    <div class="card kpi"><div class="lab">Named emails</div><div class="num">${n0(c.found?.emails)}</div></div>
  </div>
  <div class="card"><div class="chead"><h2>Checkpoints ${info('Steps that show a search is paying off. Each has a waiting time before it counts as missed.')}</h2></div>
    ${tl ? `<ol class="timeline">${tl}</ol>` : '<p class="muted">No job, so no checkpoints. <a class="lnk" href="#unassigned">Assign one</a></p>'}</div>
  <div class="card pad0" style="margin-top:16px"><div class="chead" style="padding:16px 20px 0"><h2>People</h2><span class="muted small">${people.length}</span></div>
  ${people.length ? `<div class="scroll"><table class="tight"><thead><tr><th>Name</th><th>Title</th><th class="hide-m">Company</th><th>Email</th></tr></thead><tbody>${people.slice(0, 25).map(p => `<tr><td class="t1 trunc" title="${esc(p.name)}">${esc(p.name)}</td><td class="trunc" title="${esc(p.title)}">${esc(p.title)}</td><td class="hide-m trunc">${esc(p.company)}</td><td>${p.email ? esc(mask(p.email)) : '<span class="muted">—</span>'}</td></tr>`).join('')}</tbody></table></div>${people.length > 25 ? `<p class="muted small" style="padding:0 20px 14px">25 of ${people.length}</p>` : ''}` : '<div class="empty">Companies only</div>'}</div>`;
}

/* ---------- jobs ---------- */
const chainChips = cps => `<div class="cdots">${(cps || []).map((c, i) => `<span class="cd ${c.is_success ? 'succ' : ''}" title="${esc(c.name + (c.is_success ? ' (success)' : '') + ' · waits ' + (c.window_days ?? 0) + 'd')}"></span>`).join('')}</div>`;
const DRAFTED = {agent: 'Drafted by your agent', template: 'From a template', 'human-edited': 'Agent draft, edited'};
const draftedBadge = d => d && DRAFTED[d] ? `<span class="tag drafted">${esc(DRAFTED[d])}</span>` : '';

/* ---------- new job ---------- */
const PROOF = [['verified', 'Verified'], ['judged', 'Checked'], ['self', 'Self-reported']];
let draft = null;
const cpRow = (c, i) => `<div class="cprow" data-i="${i}"><span class="num">${i + 1}</span>
  <label class="f name"><span>Checkpoint</span><input data-k="name" value="${esc(c.name)}" placeholder="e.g. Reply received"></label>
  <label class="f proof"><span>How it gets proven</span><input data-k="proof" value="${esc(c.proof || '')}" placeholder="e.g. A reply shows up in the inbox"></label>
  <label class="f trustf"><span>Trust</span><select data-k="trust">${PROOF.map(([k, l]) => `<option value="${k}" ${c.trust === k ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></label>
  <label class="f days"><span>Wait (days)</span><input data-k="window_days" type="number" min="0" value="${esc(c.window_days ?? 0)}"></label>
  <label class="f succ"><span>Success</span><input type="radio" name="succ" data-k="is_success" ${c.is_success ? 'checked' : ''} aria-label="This checkpoint means success"></label>
  <button class="btn sm x" data-del="${i}" title="Remove this checkpoint" aria-label="Remove checkpoint">✕</button></div>`;
function bindDraft(focus) {
  draft = null;
  V.querySelectorAll('.ex').forEach(b => b.onclick = () => { $('#jt').value = b.textContent; $('#jt').focus(); });
  if (focus) $('#jt').focus();
  $('#jd').onclick = async () => {
    const task = $('#jt').value.trim(); if (!task) { $('#jt').focus(); return; }
    $('#jd').disabled = true; $('#jdraft').innerHTML = `<div class="card loading"><i></i>Drafting checkpoints… up to a minute</div>`;
    try { const d = await api('/api/jobs/draft', {method: 'POST', body: JSON.stringify({task})}); draft = {task, title: d.title || task.slice(0, 60), template: d.template, drafted_by: d.drafted_by || 'agent', checkpoints: (d.checkpoints || []).map(c => Object.assign({}, c))}; paintDraft(); $('#jdraft').scrollIntoView({behavior: 'smooth', block: 'start'}); }
    catch (e) { $('#jdraft').innerHTML = `<div class="card empty" style="margin-top:16px"><b>Couldn't draft checkpoints</b>Try again</div>`; }
    $('#jd').disabled = false; };
}
function newJob() { return jobs(true); }
function paintDraft() {
  const d = draft; if (!d.checkpoints.some(c => c.is_success) && d.checkpoints.length) d.checkpoints[d.checkpoints.length - 1].is_success = true;
  $('#jdraft').innerHTML = `<div class="card" style="margin-top:16px"><div class="chead"><h2>Checkpoints ${info('Steps that show a search is paying off. Verified: an outside system proves it. Checked: Payoff checks the evidence. Self-reported: never counted. Exactly one is the success. Locked jobs cannot be edited.')}</h2><span class="tag drafted">Drafted by your agent</span></div>
  <label class="f"><span>Job name</span><input id="jn" value="${esc(d.title)}"></label>
  <div class="cplist">${d.checkpoints.map(cpRow).join('')}</div>
  <div class="row-actions"><button class="btn" id="ja">Add a checkpoint</button><span style="flex:1"></span><button class="btn pri" id="jl">Lock this job</button></div><p id="jerr" class="err"></p></div>`;
  const sync = () => { d.title = $('#jn').value; V.querySelectorAll('.cprow').forEach(r => { const c = d.checkpoints[+r.dataset.i]; r.querySelectorAll('[data-k]').forEach(el => { const k = el.dataset.k; if (k === 'is_success') c.is_success = el.checked; else c[k] = k === 'window_days' ? +el.value || 0 : el.value; }); }); };
  $('#jdraft').onchange = e => { sync(); };
  $('#jdraft').onclick = e => { const del = e.target.dataset?.del; if (del != null) { sync(); d.checkpoints.splice(+del, 1); paintDraft(); } };
  $('#ja').onclick = () => { sync(); d.checkpoints.push({name: '', proof: '', trust: 'verified', event_type: 'custom', window_days: 7, is_success: false}); paintDraft(); };
  $('#jl').onclick = async () => { sync(); const err = $('#jerr');
    if (!d.title.trim() || !d.checkpoints.length || d.checkpoints.some(c => !String(c.name).trim())) { err.textContent = 'Give the job a name and every checkpoint a name.'; return; }
    if (d.checkpoints.filter(c => c.is_success).length !== 1) { err.textContent = 'Mark exactly one checkpoint as the success.'; return; }
    $('#jl').disabled = true;
    try { const r = await api('/api/jobs', {method: 'POST', body: JSON.stringify({title: d.title, task: d.task, template: d.template, drafted_by: d.checkpoints.length && d.drafted_by === 'agent' ? 'human-edited' : d.drafted_by, checkpoints: d.checkpoints.map((c, i) => Object.assign({}, c, {ord: i + 1}))})}); clearCache(); location.hash = 'job-' + (r.goal_id || r.job_id || (r.job || {}).goal_id); }
    catch (e) { err.textContent = 'Could not lock the job: ' + e.message; $('#jl').disabled = false; } };
}

/* ---------- job detail ---------- */

function cohortChart(svg, cohorts, legend) {
  const cs = cohorts.filter(c => (c.curve || []).length).sort((a, b) => a.week_start.localeCompare(b.week_start));
  const last = cs[cs.length - 1];
  legend.innerHTML = `<span><i class="sw bar" style="opacity:.25"></i>Middle half of weeks</span><span><i class="sw line" style="background:#f26522"></i>Typical week</span><span><i class="sw line"></i>Latest week</span>`;
  const at = (c, d) => { const cv = c.curve; if (d > cv[cv.length - 1].day) return null; let v = 0; for (const p of cv) { if (p.day <= d) v = p.pct_reached_success || 0; else break; } return v; };
  const q = (a, f) => { const x = a.slice().sort((m, n) => m - n), i = (x.length - 1) * f, lo = Math.floor(i); return x[lo] + (x[Math.ceil(i)] - x[lo]) * (i - lo); };
  const days = [...new Set(cs.flatMap(c => c.curve.map(p => p.day)))].sort((a, b) => a - b);
  const band = days.map(d => { const v = cs.map(c => at(c, d)).filter(x => x != null); return v.length >= 2 ? {d, lo: q(v, .25), md: q(v, .5), hi: q(v, .75)} : null; }).filter(Boolean);
  const draw = () => {
    const W = svg.clientWidth || 600, H = 320, narrow = W < 480, L = narrow ? 44 : 52, R = 16, T = 14, B = 48;
    const xm = Math.max(...days, 1), ymax0 = Math.max(...cs.flatMap(c => c.curve.map(p => p.pct_reached_success || 0)), 1), step = niceStep(ymax0 / 3), ym = step * Math.ceil(ymax0 / step);
    const X = d => L + d / xm * (W - L - R), Y = v => H - B - v / ym * (H - B - T);
    let g = '';
    for (let v = 0; v <= ym + 1e-9; v += step) g += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#f3f2f1"/><text x="${L - 8}" y="${Y(v) + 4}" font-size="11" text-anchor="end" fill="#a8a29e">${+v.toFixed(1)}%</text>`;
    const xs = narrow ? 3 : 6; for (let i = 0; i <= xs; i++) { const d = Math.round(xm * i / xs); g += `<text x="${X(d)}" y="${H - B + 16}" font-size="11" text-anchor="middle" fill="#a8a29e">${d}</text>`; }
    g += `<text x="${(L + W - R) / 2}" y="${H - 10}" font-size="11" text-anchor="middle" fill="#78716c">Days since search</text><text transform="translate(10 ${(H - B + T) / 2}) rotate(-90)" font-size="11" text-anchor="middle" fill="#78716c">Reached success</text>`;
    if (band.length > 1) {
      const up = band.map(p => `${X(p.d)} ${Y(p.hi)}`).join('L'), dn = band.slice().reverse().map(p => `${X(p.d)} ${Y(p.lo)}`).join('L');
      g += `<path d="M${up}L${dn}Z" fill="#f26522" fill-opacity=".14"/><path d="M${band.map(p => `${X(p.d)} ${Y(p.md)}`).join('L')}" fill="none" stroke="#f26522" stroke-width="2.4" stroke-linejoin="round"/>`; }
    const pts = last.curve.map(p => [X(p.day), Y(p.pct_reached_success || 0)]), end = pts[pts.length - 1];
    g += `<path d="M${pts.map(p => p.join(' ')).join('L')}" fill="none" stroke="#1c1917" stroke-width="2" stroke-dasharray="${last.final_pct == null ? '4 3' : '0'}"/><circle cx="${end[0]}" cy="${end[1]}" r="4" fill="#1c1917"/>`;
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.innerHTML = g;
  };
  draw(); new ResizeObserver(draw).observe(svg);
}

/* ---------- learned ---------- */
async function learned() {
  crumbs('Learned');
  loading();
  const jobs = await get('/api/jobs', true), j = pickJob(jobs);
  if (!j) { V.innerHTML = '<h1>Learned</h1><div class="card empty"><b>No jobs yet</b></div>'; return; }
  const L = await get('/api/learned?job=' + encodeURIComponent(j.goal_id), true);
  const segs = (L.segments || []).filter(s => !s.job_id || s.job_id === j.goal_id);
  const groups = {}; segs.forEach(s => (groups[s.dimension] ||= []).push(s));
  const DN = {country: 'Country', industry: 'Industry', agent: 'Agent', 'search pattern': 'Search approach'};
  const maxHi = Math.max(...segs.map(s => s.ci_high || s.success_rate || 0), .01) * 1.05;
  const recs = segs.filter(s => s.status === 'confident' && s.recommendation && /^Put more/.test(s.recommendation)).slice(0, 4);
  const allConf = segs.every(s => s.status === 'confident');
  const row = s => { const c = s.status === 'confident'; const lo = (s.ci_low || 0) / maxHi * 100, hi = (s.ci_high || 0) / maxHi * 100, v = (s.success_rate || 0) / maxHi * 100;
    return `<tr title="${esc(`${n0(s.searches_matured)} matured searches, ${n0(s.successes)} successes. Likely range ${pc(s.ci_low)} to ${pc(s.ci_high)}`)}"><td class="trunc t1">${esc(segName(s.label || s.value))}</td>
    <td class="hide-m" style="min-width:140px"><div class="ev"><span class="rng" style="left:${lo}%;width:${Math.max(1, hi - lo)}%"></span><span class="pt ${c ? 'c' : ''}" style="left:${v}%"></span></div></td><td class="n">${pc(s.success_rate)}</td>
    <td class="n hide-m">${s.credits_per_success != null && s.successes ? n1(s.credits_per_success) : '—'}</td>
    ${allConf ? '' : `<td>${c ? '' : '<span class="pill p-grey">Learning</span>'}</td>`}</tr>`; };
  V.innerHTML = `<div class="chead pagehead"><h1>Learned ${info(L.how_it_learns || 'Only searches that finished their waiting window are compared. A pattern becomes a finding once enough have matured and succeeded.', 5)}</h1><span class="pill p-grey" title="Searches deliberately tried differently so Payoff can compare fairly">${Math.round((L.exploration_share ?? .05) * 100)}% of budget tests new searches</span>${jobSwitch(jobs, j)}</div>
  ${recs.length ? `<div class="card recs">${recs.map(r => `<div class="learn1">${recHtml(r)}</div>`).join('')}</div>` : ''}
  ${Object.keys(groups).length ? `<details class="fold"><summary>Show all patterns (${segs.length})</summary>` + Object.entries(groups).map(([d, xs]) => `<div class="card pad0" style="margin-top:16px"><div class="chead" style="padding:16px 20px 0"><h2>${esc(DN[d] || d)}</h2></div><div class="scroll"><table class="tight"><thead><tr><th>${esc(DN[d] || d)}</th><th class="hide-m">Likely range <span class="rh">0 – ${pc(maxHi)}</span></th><th class="n">Success rate</th><th class="n hide-m">Credits each</th>${allConf ? '' : '<th>Status</th>'}</tr></thead><tbody>${xs.slice().sort((a, b) => (b.status === 'confident') - (a.status === 'confident') || (b.searches_matured - a.searches_matured)).map(row).join('')}</tbody></table></div></div>`).join('') + '</details>'
    : '<div class="card empty"><b>No patterns yet</b></div>'}`;
  bindSwitch(learned);
}

/* ---------- needs a job ---------- */
async function unassigned() {
  crumbs('Needs a job');
  loading();
  const [u, gs, tpl] = await Promise.all([api('/api/unassigned'), get('/api/jobs', true), get('/api/templates').catch(() => [])]);
  const qs = u.queries || u || [];
  $('#ucount').textContent = qs.length || '';
  const tl = Array.isArray(tpl) ? tpl : (tpl.templates || []);
  V.innerHTML = `<h1>Needs a job</h1>
  ${qs.length ? qs.map(q => `<div class="card unq" style="margin-bottom:12px" data-id="${esc(q.query_id)}"><div><div class="t1 ell" title="${esc(q.intent || q.step || '')}">${esc(q.intent || q.step || 'Working out why…')}<span class="tag" title="Payoff read the search and guessed what it was for">guess${q.intent_confidence ? ' · ' + Math.round(q.intent_confidence * 100) + '%' : ''}</span></div>
    <div class="muted small ell">${esc(q.agent_name || q.agent_id)} · ${n0(q.result_count)} results · ${esc(q.suggested_goal_title || (gs.find(g => g.goal_id === q.suggested_goal_id) || {}).title || 'new job')}</div>
    <form class="inline nf" style="display:none"><input name="t" value="${esc(q.suggested_goal_title || q.intent || '')}" style="flex:2" aria-label="Job name"><select name="m" aria-label="Kind of job">${tl.map(t => `<option value="${esc(t.template || t.id || t.name)}">${esc(t.title || t.label || t.name || t.template)}</option>`).join('') || '<option value="outbound-sales">Outbound sales</option>'}</select><button class="btn pri">Create job</button></form></div>
    <div class="acts">${q.suggested_goal_id ? `<button class="btn pri" data-a="goal" data-g="${esc(q.suggested_goal_id)}">Assign</button>` : ''}<button class="btn" data-a="new">New job</button><button class="btn" data-a="exp">Exploration</button></div></div>`).join('')
  : '<div class="card empty"><b>All searches have a job</b></div>'}`;
  V.querySelectorAll('.unq').forEach(card => {
    const id = card.dataset.id, post = b => api(`/api/query/${encodeURIComponent(id)}/assign`, {method: 'POST', body: JSON.stringify(b)}).then(() => { clearCache(); unassigned(); });
    card.onclick = e => { const a = e.target.dataset?.a; if (!a) return;
      if (a === 'goal') post({goal_id: e.target.dataset.g}); if (a === 'exp') post({exploration: true});
      if (a === 'new') card.querySelector('.nf').style.display = 'flex'; };
    card.querySelector('.nf').onsubmit = e => { e.preventDefault(); const f = e.target; post({new_goal: {title: f.t.value, task: f.t.value, template: f.m.value}}); };
  });
}

/* ---------- agents ---------- */

/* ---------- ask ---------- */
const thread = [];
function ask() {
  crumbs('Ask Payoff');
  const S = ['Which searches paid off?', 'Where are we wasting credits?', 'Which country deserves more budget?'];
  V.innerHTML = `<h1>Ask Payoff</h1>
  <form class="ask" id="af"><input id="aq" placeholder="e.g. Was the US robotics search worth it?" autocomplete="off"><button class="btn pri">Ask</button></form>
  <div class="sugg">${S.map(s => `<button type="button">${esc(s)}</button>`).join('')}</div><div id="th"></div>`;
  const paint = () => $('#th').innerHTML = thread.slice().reverse().map(m => `<div class="msg q">${esc(m.q)}</div><div class="msg">${m.a == null ? '<span class="muted">Thinking…</span>' : fmtAns(m.a)}</div>`).join('');
  const go = async q => { if (!q.trim()) return; const m = {q, a: null}; thread.push(m); paint(); $('#aq').value = '';
    try { const r = await api('/api/ask', {method: 'POST', body: JSON.stringify({question: q})}); m.a = r.answer || 'No answer.'; } catch (e) { m.a = 'Payoff could not answer just now. Try again.'; } paint(); };
  $('#af').onsubmit = e => { e.preventDefault(); go($('#aq').value); };
  V.querySelector('.sugg').onclick = e => { if (e.target.tagName === 'BUTTON') go(e.target.textContent); };
  paint();
}
function fmtAns(t) {
  return esc(t).split(/\n{2,}/).map(p => '<p>' + p.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\n/g, '<br>').replace(/\b(q_[0-9a-f]{10})\b/g, '<a href="#q-$1" style="color:#c2410c;font-weight:600">$1</a>') + '</p>').join('');
}
async function qlink(id) { try { const d = await api('/api/query/' + id); const q = d.query || d; location.replace('#chain-' + (q.root_query_id || id)); } catch (e) { location.replace('#searches'); } }

/* ---------- connect ---------- */
function connect() {
  crumbs('Connect an agent');
  const host = /^https?:\/\/(127\.0\.0\.1|localhost)/.test(location.origin) ? 'https://payoff.example.com' : location.origin;
  const snips = [
    ['1. MCP: one key per agent (runs on this machine today)', `{
  "mcpServers": {
    "payoff": {
      "command": "python3",
      "args": ["/home/azureuser/assistant/workspace/yield/mcp/payoff_mcp.py"],
      "env": { "PAYOFF_URL": "http://127.0.0.1:8840", "PAYOFF_KEY": "yk_… (one per agent)" }
    }
  }
}`],
    ['1b. MCP via npx (coming soon, not published yet)', `{
  "mcpServers": {
    "payoff": {
      "command": "npx",
      "args": ["-y", "@payoff/mcp"],
      "env": { "PAYOFF_URL": "${host}", "PAYOFF_KEY": "yk_… (one per agent)" }
    }
  }
}`],
    ['2. REST: same Crustdata API, one extra header', `curl ${host}/gw/crustdata/company/search \\
  -H "x-payoff-key: yk_…" \\
  -H "x-payoff-run: run_cnc_outbound_0412" \\
  -H "x-payoff-step: Find CNC shops in the UK" \\
  -d '{"filters": {...}, "limit": 25}'`],
    ['3. Declare a job and checkpoints (MCP)', `payoff_start_job(task="Book meetings with CNC shop owners in the UK")
# Payoff drafts the checkpoints (email found, email sent, reply, meeting),
# locks them, and returns a job_id. Searches made under it are credited.

payoff_checkpoint(job_id, checkpoint="Reply received",
                 email="owner@acme-cnc.co.uk",
                 evidence="Thanks, can we talk Tuesday?")`],
    ['4. Report a checkpoint (REST)', `curl ${host}/v1/checkpoint -H "x-payoff-key: yk_…" \\
  -d '{"job_id": "g_…", "checkpoint": "Meeting booked",
       "email": "owner@acme-cnc.co.uk",
       "evidence": "Calendar invite accepted for Tue 14:00"}'`],
    ['5. Send outcomes from email or CRM', `curl ${host}/v1/events -H "x-payoff-key: yk_…" \\
  -d '{"type": "replied", "email": "owner@acme-cnc.co.uk"}'
# Payoff matches the reply to the search that found this person,
# even if your CRM never knew the search ID.`]];
  V.innerHTML = `<h1>Connect</h1>
  ${snips.map(([h, c], i) => `<div class="card" style="margin-bottom:16px"><div class="codehead"><h2>${esc(h)}</h2><button class="btn sm" data-c="${i}">Copy</button></div><pre>${esc(c)}</pre></div>`).join('')}
  <div class="card" style="margin-bottom:16px"><h2>Trust levels</h2><p class="muted small" style="margin:4px 0 8px">Only the first two ever count toward results.</p>
  <div class="trustlist"><div>${trust('verified')}<span>An outside system proved it: your inbox, your CRM.</span></div>
  <div>${trust('judged')}<span>Payoff matched the agent's evidence to recorded results.</span></div>
  <div>${trust('self')}<span>The agent said so. Shown, never counted.</span></div></div></div>
  <div class="card"><h2>How it fits together</h2><figure style="margin:14px 0 0">${ARCH}</figure></div>`;
  V.querySelectorAll('[data-c]').forEach(b => b.onclick = () => navigator.clipboard.writeText(snips[b.dataset.c][1]).then(() => { b.textContent = 'Copied'; setTimeout(() => b.textContent = 'Copy', 1500); }, () => {}));
}
const box = (x, y, w, h, t, s, hl) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="10" fill="${hl ? '#fff1e8' : '#fff'}" stroke="${hl ? '#f26522' : '#d6d3d1'}" stroke-width="${hl ? 2 : 1}"/><text x="${x + w / 2}" y="${y + h / 2 - (s ? 4 : -4)}" text-anchor="middle" font-size="13" font-weight="600" fill="#1c1917">${t}</text>${s ? `<text x="${x + w / 2}" y="${y + h / 2 + 14}" text-anchor="middle" font-size="11" fill="#78716c">${s}</text>` : ''}`;
const arr = (x1, y1, x2, y2, l, dy = -6) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#a8a29e" stroke-width="1.5" marker-end="url(#ah)"/>${l ? `<text x="${(x1 + x2) / 2}" y="${(y1 + y2) / 2 + dy}" text-anchor="middle" font-size="11" fill="#78716c">${l}</text>` : ''}`;
const ARCH = `<div class="scroll"><svg class="arch" viewBox="0 0 900 300" role="img" aria-label="Agents call Crustdata through the Payoff gateway; outcomes flow back into the Payoff ledger"><defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" fill="#a8a29e"/></marker></defs>
${box(10, 20, 150, 46, 'Sales agent', 'own key')}${box(10, 86, 150, 46, 'Research agent', 'own key')}${box(10, 152, 150, 46, 'Follow-up agent', 'own key')}
${box(330, 70, 190, 80, 'Payoff gateway', 'identity · goal · cost', true)}${box(700, 70, 180, 80, 'Crustdata API', 'company · people · email')}
${box(330, 220, 190, 60, 'Payoff ledger', 'searches → leads → outcomes', true)}${box(700, 210, 180, 80, 'Email tool · inbox · CRM', 'replies, meetings, deals')}
${arr(160, 43, 328, 100, 'search + key')}${arr(160, 109, 328, 110, '')}${arr(160, 175, 328, 122, '')}
${arr(520, 110, 698, 110, 'same request')}${arr(425, 150, 425, 218, 'records', 0)}${arr(698, 250, 522, 250, 'outcomes, matched by email', -8)}
</svg></div>`;


/* ---------- router ---------- */
/* ---------- v4: funnel first ---------- */
const agName = x => String(x || '').replace(/\s*\(demo\)$/i, '');
const createdBy = j => { const a = (j.agents || [])[0]; return a ? 'Created by ' + agName(a.name) : (j.drafted_by === 'human-edited' ? 'Created manually' : ''); };
const byLine = j => { const a = (j.agents || []).map(x => agName(x.name)); if (!a.length) return ''; return a.length === 1 ? `${a[0]} is running this job.` : `${a.slice(0, 2).join(' and ')}${a.length > 2 ? ' and ' + (a.length - 2) + ' more' : ''} are running this job.`; };
const plur = (n, nm) => n === 1 ? nm : nm.replace(/^(.+?) (booked|found|sent|received|signed|reached|accepted|added)$/, '$1s $2');
function answerText(j, sname) {
  const r = j.success?.reached || 0, nm = sname.toLowerCase();
  if (!r) return `No ${nm} yet from ${n0(j.credits)} credits. ${n0(j.maturing_credits)} credits are still waiting for results.`;
  return `${n0(r)} ${plur(r, nm)} from ${n0(j.credits)} credits — ${n0(cpsAll(j))} each.`;
}
const TI = {verified: ['✓', 'Verified', 'Proven by an outside system such as your inbox or CRM'], judged: ['⚖', 'Checked', 'Payoff compared the evidence with recorded search results'], self: ['•', 'Self-reported', 'The agent said so. Shown, never counted']};
function stages(j, chains) {
  const steps = chains.flatMap(c => c.steps || []), withRes = steps.filter(s => s.found > 0), sum = a => a.reduce((x, c) => x + (c.credits || 0), 0), S = [];
  S.push({name: 'Searches run', n: steps.length, credits: sum(steps), list: chains, g: 0, hint: 'Every search your agents made for this job.'});
  S.push({name: 'Results returned', n: withRes.length, credits: sum(withRes), list: chains.filter(c => (c.results || 0) > 0), g: 0, hint: 'Searches that found at least one company or person.'});
  (j.checkpoints || []).forEach((cp, i) => { const rc = chains.filter(c => c.checkpoints?.[i]?.reached);
    S.push({name: cp.name, n: cp.credited ?? cp.reached, credits: sum(rc), list: rc, g: 1, trust: cp.trust, success: cp.is_success, hint: cp.proof ? 'Proof: ' + cp.proof : ''}); });
  const m0 = Math.max(S[0].n, 1), m1 = Math.max(...S.filter(x => x.g).map(x => x.n), 1);
  S.forEach(x => x.p = Math.max(.05, x.n / (x.g ? m1 : m0)));
  return S;
}
function funnelHead(S) {
  const g1 = S.filter(x => x.g), n = S[0].n, first = g1[0];
  return `<p class="fhead">${n0(n)} search${n === 1 ? '' : 'es'} · ${n0(S[0].credits)} credits${first ? ` · ${n0(first.n)} reached “${esc(first.name)}”` : ''}</p>`;
}
function funnelHtml(S) {
  const rows = S.map((s, i) => [s, i]).filter(([s]) => s.g), mx = Math.max(...rows.map(([s]) => s.n), 1), N = rows.length;
  return funnelHead(S) + `<div class="funnel3">${rows.map(([s, i], k) => { const prev = k ? rows[k - 1][0] : null, pcs = prev && prev.n ? Math.round(s.n / prev.n * 100) + '% of previous' : '', t = s.trust ? TI[s.trust] : null,
    w = s.n ? Math.max(3, s.n / mx * 100) : 0, col = s.success ? 'linear-gradient(90deg,#4ade80,#16a34a)' : `linear-gradient(90deg,hsl(${32 - 6 * k / Math.max(N - 1, 1)} 95% ${68 - 22 * k / Math.max(N - 1, 1)}%),hsl(${24 - 4 * k / Math.max(N - 1, 1)} 90% ${55 - 16 * k / Math.max(N - 1, 1)}%))`;
    return `<button class="fr3${s.success ? ' succ' : ''}" data-i="${i}" title="${esc(s.hint || '')}"><span class="fl3">${t ? `<i class="ti t-${s.trust}" title="${esc(t[1] + ': ' + t[2])}">${t[0]}</i>` : ''}<span>${esc(s.name)}${s.success ? ' ★' : ''}</span></span><span class="fb3"><i style="width:${w}%;background:${col}"></i></span><span class="fn3"><b>${n0(s.n)}</b><small>${pcs ? pcs + ' · ' : ''}${n0(s.credits)} credits</small></span></button>`; }).join('')}</div>`;
}
function bindFunnel(S) { V.querySelectorAll('.st, .fr3').forEach(b => b.onclick = () => openDrawer(S[b.dataset.i])); }
function openDrawer(s) {
  const list = (s.list || []).slice().sort((a, b) => (b.started_at || 0) - (a.started_at || 0)).slice(0, 40);
  $('#dr').innerHTML = `<div class="drh"><div><h2>${esc(s.name)}</h2><p class="muted small">${esc(s.hint || '')}</p></div><button class="btn sm" id="drx" aria-label="Close">Close</button></div>
  <p class="muted small">${n0(s.list.length)} search${s.list.length === 1 ? '' : 'es'} here${s.list.length > 40 ? ', newest 40 shown' : ''}</p>
  ${list.map(c => `<a class="drrow" href="#chain-${esc(c.root_query_id)}"><span class="ell">${esc(short(c.title))}</span>${pill(c.verdict, c)}<span class="n">${n1(c.credits)}</span></a>`).join('') || '<div class="empty">Nothing here yet</div>'}`;
  $('#dr').classList.add('open'); $('#drov').classList.add('open'); $('#drx').onclick = closeDrawer;
}
function closeDrawer() { $('#dr').classList.remove('open'); $('#drov').classList.remove('open'); }
document.body.insertAdjacentHTML('beforeend', '<div id="drov" class="drov"></div><aside id="dr" class="drawer" aria-label="Searches at this stage"></aside>');
$('#drov').onclick = closeDrawer; addEventListener('keydown', e => { if (e.key === 'Escape') closeDrawer(); });
addEventListener('hashchange', closeDrawer);

async function overview() {
  crumbs('Overview');
  loading();
  const jobs = await get('/api/jobs', true), j0 = pickJob(jobs);
  if (!j0) { V.innerHTML = '<h1>What your agents are doing</h1><div class="card empty"><b>No jobs yet</b>Agents create jobs when they connect. <a class="lnk" href="#connect">Connect one</a></div>'; return; }
  const [jd, trend0] = await Promise.all([api('/api/job/' + encodeURIComponent(j0.goal_id)), get('/api/trend', true)]);
  const j = Object.assign({}, j0, jd.job || {}), sname = successName(j), S = stages(j, jd.chains || []);
  const weeks = jobTrend(jd.cohorts || [], trend0.learning_applied_week).weeks;
  V.innerHTML = `<div class="chead pagehead"><h1>Is it paying off?</h1>${jobSwitch(jobs, j)}</div>
  <p class="byline">${esc(byLine(j))}</p>
  <p class="answer">${esc(answerText(j, sname))}</p>
  <div class="card funnelc"><div class="chead"><h2>From searches to results ${info('Each block is a stage. Click one to see its searches. Credits are what those searches cost.', 3)}</h2></div>${funnelHtml(S)}</div>
  <div class="card hero-chart small-chart"><div class="chead"><h2>Value over time ${info('Results take days or weeks to arrive. Hatched weeks are still maturing, so they look worse than they will end up.', 4)}</h2>
    <div class="legend"><span><i class="sw bar"></i>Credits</span><span><i class="sw bar hatch"></i>Maturing</span><span><i class="sw line"></i>Credits per success</span></div></div>
    ${weeks.length ? '<svg id="vt" width="100%" height="240" role="img" aria-label="Weekly credits as bars and credits per success as a line"></svg>' : '<div class="empty"><b>No weekly data yet</b></div>'}</div>
  <p class="muted small" style="margin-top:14px"><a class="lnk" href="#learned">What did Payoff learn from this?</a></p>`;
  bindFunnel(S); bindSwitch(overview);
  if (weeks.length) valueChart($('#vt'), {weeks, learning_applied_week: trend0.learning_applied_week});
}

async function job(id) {
  loading();
  const [j0, js] = await Promise.all([api('/api/job/' + encodeURIComponent(id)), get('/api/jobs', true)]);
  const j = Object.assign({}, js.find(x => x.goal_id === id) || {}, j0.job || j0);
  crumbs(`<a href="#jobs">Jobs</a> / ${esc(j.title)}`);
  JOBMAP = {}; js.forEach(x => JOBMAP[x.goal_id] = x);
  const chs = j0.chains || [], ch = enrich(chs).sort((a, b) => (b.started_at || 0) - (a.started_at || 0)), cohorts = j0.cohorts || [], S = stages(j, chs);
  V.innerHTML = `${trow(j.title, jobTag(j), 'h1r')}
  <p class="byline">${esc([createdBy(j), j.last_activity ? 'last search ' + ago(j.last_activity) : ''].filter(Boolean).join(' · '))}</p>
  ${(j.task && j.task.trim() !== j.title.trim()) ? `<p class="muted small" style="margin:-4px 0 12px">${esc(j.task)}</p>` : ''}
  <p class="answer">${esc(answerText(j, successName(j)))}</p>
  <div class="card funnelc"><div class="chead"><h2>From searches to results ${info('Each block is a stage. Click one to see its searches.', 3)}</h2></div>${funnelHtml(S)}</div>
  ${cohorts.length < 2 ? '' : `<div class="card hero-chart small-chart"><div class="chead"><h2>Results over time ${info('The share of searches that reached success, by days since they ran. The band shows the middle half of weeks.', 4)}</h2><div class="legend" id="cl"></div></div><svg id="co" width="100%" height="260" role="img" aria-label="Share of searches reaching success by days since the search"></svg></div>`}
  <details class="fold"><summary>Show searches (${ch.length})</summary><div class="card pad0">${ch.length ? table(ch.slice(0, 25), true) : '<div class="empty">No searches yet</div>'}</div>${ch.length > 25 ? '<p class="muted small"><a class="lnk" href="#searches">All searches</a></p>' : ''}</details>`;
  bindFunnel(S); bindRows();
  if (cohorts.length > 1) cohortChart($('#co'), cohorts, $('#cl'));
}

async function jobs(focus) {
  crumbs('Jobs');
  loading();
  const js = await get('/api/jobs', true);
  const ex = ['Book 10 meetings with US CNC shops', 'Find 5 hospitals that will buy annotated surgery video', 'Answer customer questions with cited sources'];
  V.innerHTML = `<h1>Jobs</h1><p class="byline">Jobs are created by your agents. Each one shows how far its searches got.</p>
  <div class="grid half">${js.map(j => { const s = j.success || {}, cps = j.checkpoints || [], mx = Math.max(...cps.map(c => c.credited || 0), 1);
    const line = s.reached ? `${n0(s.reached)} ${plur(s.reached, successName(j).toLowerCase())} · ${n0(j.credits)} credits · ${n0(cpsAll(j))} each` : `No ${successName(j).toLowerCase()} yet · ${n0(j.credits)} credits`;
    return `<a class="card goalc" href="#job-${esc(j.goal_id)}">${trow(j.title, jobTag(j), 'h3r')}<p class="muted small" style="margin:2px 0 12px">${esc(createdBy(j) || '')}</p>
    <div class="mf" title="Searches reaching each checkpoint">${cps.map(c => `<span class="mfc ${c.is_success ? 'succ' : ''}" title="${esc(c.name + ': ' + n0(c.credited || 0))}"><i style="height:${Math.max(4, (c.credited || 0) / mx * 100)}%"></i></span>`).join('')}</div>
    <p class="mfl">${esc(line)}</p></a>`; }).join('') || '<div class="card empty"><b>No jobs yet</b>Agents create jobs when they connect.</div>'}</div>
  <details class="fold manual" ${focus ? 'open' : ''}><summary>Create a job manually</summary>
  <div class="card hero"><textarea id="jt" rows="2" placeholder="What should your agent get done?" aria-label="What should your agent get done?"></textarea>
  <div class="herorow"><div class="exs">${ex.map(x => `<button type="button" class="ex">${esc(x)}</button>`).join('')}</div><button class="btn pri" id="jd">Draft checkpoints</button></div></div><div id="jdraft"></div></details>`;
  bindDraft(focus);
}

async function agents() {
  crumbs('Agents');
  loading();
  const [o, chs, js] = await Promise.all([get('/api/overview', true), get('/api/chains?limit=2000', true), get('/api/jobs', true)]);
  const jm = {}; js.forEach(j => jm[j.goal_id] = j);
  const by = {};
  chs.forEach(c => { if (!c.job_id || !jm[c.job_id]) return; const a = (by[c.agent_id] ||= {}); (a[c.job_id] ||= []).push(c); });
  const cards = o.agents.filter(a => by[a.agent_id]).map(a => { const jobsOf = by[a.agent_id], last = Math.max(...Object.values(jobsOf).flat().map(c => c.started_at || 0));
    return `<div class="card agc"><div class="chead"><div><h2>${esc(agName(a.display_name))}</h2><p class="muted small">${esc(a.purpose && !/^Demo agent/.test(a.purpose) ? a.purpose : '')}</p></div><span class="muted small nw">last active ${esc(ago(last))}</span></div>
    ${Object.entries(jobsOf).map(([gid, cs]) => { const j = jm[gid], n = (j.checkpoints || []).length, cnt = Array.from({length: n}, (_, i) => cs.filter(c => c.checkpoints?.[i]?.reached).length), mx = Math.max(...cnt, 1);
      return `<a class="agj" href="#job-${esc(gid)}"><span class="ell">${esc(j.title)}</span><span class="mf sm">${cnt.map((v, i) => `<span class="mfc ${j.checkpoints[i].is_success ? 'succ' : ''}" title="${esc(j.checkpoints[i].name + ': ' + v + ' searches')}"><i style="height:${Math.max(4, v / mx * 100)}%"></i></span>`).join('')}</span><span class="muted small nw">${n0(cs.length)} ${cs.length === 1 ? 'search' : 'searches'} · ${n0(cs.reduce((x, c) => x + c.credits, 0))} credits</span></a>`; }).join('')}</div>`; });
  V.innerHTML = `<h1>Agents</h1><p class="byline">Each agent, the jobs it works on and how far its searches got.</p>${cards.join('') || '<div class="card empty"><b>No agents yet</b><a class="lnk" href="#connect">Connect one</a></div>'}`;
}

/* ---------- guided tour ---------- */
const TOUR = [
  {view: 'overview', sel: '.brand', t: 'What Payoff is', d: 'Your agents call Payoff instead of Crustdata directly. They create jobs, report checkpoints and ask which searches pay off. You just watch here.'},
  {view: 'jobs', sel: '.goalc', t: 'A job', d: 'A job is what an agent is trying to get done, like booking calls with shop owners. Agents create it from a plain task.'},
  {view: 'overview', sel: '.funnel2 .st:nth-child(3)', t: 'Checkpoints', d: 'Checkpoints are proof steps, like email found or reply received. Icons show who proved each: ✓ an outside system, ⚖ Payoff, • the agent.'},
  {view: 'overview', sel: '.funnel2', t: 'The funnel', d: 'It shows how searches turn into results, with the credits spent at each stage. Click a stage to see its searches.'},
  {view: 'overview', sel: '.hero-chart', t: 'Maturing', d: 'Results take days or weeks to arrive. Hatched bars are still maturing, and Payoff never calls a search wasted before its window closes.'},
  {view: 'learned', sel: '.recs, .card.empty', t: 'Learned', d: 'Learned shows what to spend more or less on, once enough searches have finished their waiting window.'},
  {view: 'agents', sel: '.agc, .card.empty', t: 'Advice', d: 'Agents ask Payoff for advice before searching, and get back which kinds of searches have paid off best so far.'},
  {view: 'live', sel: '.livehero, .card', t: 'Connect an agent', d: 'Plug an agent in through MCP on Connect, or run one here and watch its jobs and funnel fill live.'},
];
let tourI = -1, tourEl;
const tourEnd = () => { tourI = -1; tourEl?.remove(); tourEl = null; localStorage.setItem('payoff-tour', '1'); $('#side').classList.remove('open'); };
async function tourGo(i) {
  if (i < 0) i = 0; if (i >= TOUR.length) return tourEnd();
  tourI = i; const st = TOUR[i], narrow = innerWidth <= 760;
  if (location.hash.slice(1).split('-')[0] !== st.view) location.hash = '#' + st.view;
  let el = null;
  for (let k = 0; k < 50 && !el; k++) { await new Promise(r => setTimeout(r, 100)); if (tourI !== i) return; el = document.querySelector(st.sel); if (el && !el.getBoundingClientRect().width) el = null; }
  if (!tourEl) { tourEl = document.createElement('div'); tourEl.id = 'tour'; tourEl.innerHTML = '<div class="tblock"></div><div class="spot"></div><div class="tcard" role="dialog" aria-live="polite"></div>'; document.body.appendChild(tourEl); }
  $('#side').classList.toggle('open', !!(narrow && el && el.closest('.side')));
  if (el && !el.closest('.side')) el.scrollIntoView({block: narrow ? 'start' : 'center'});
  await new Promise(r => setTimeout(r, 250));
  const r = el ? el.getBoundingClientRect() : null, sp = tourEl.querySelector('.spot'), c = tourEl.querySelector('.tcard');
  if (r) { Object.assign(sp.style, {display: 'block', left: r.left - 6 + 'px', top: r.top - 6 + 'px', width: r.width + 12 + 'px', height: r.height + 12 + 'px'}); } else sp.style.display = 'none';
  c.innerHTML = `<div class="tstep">${i + 1} of ${TOUR.length}</div><h3>${esc(st.t)}</h3><p>${esc(st.d)}</p><div class="tbtn"><button class="btn sm" id="tskip">Skip</button><span style="flex:1"></span>${i ? '<button class="btn sm" id="tback">Back</button>' : ''}<button class="btn sm pri" id="tnext">${i === TOUR.length - 1 ? 'Done' : 'Next'}</button></div>`;
  c.style.cssText = '';
  if (!narrow) { const w = 330; c.style.width = w + 'px'; let left = r ? Math.min(Math.max(12, r.left), innerWidth - w - 12) : (innerWidth - w) / 2, top = r ? (r.bottom + 190 < innerHeight ? r.bottom + 16 : Math.max(12, r.top - 200)) : 120;
    if (r && r.left < 240 && r.width < 240) { left = r.right + 16; top = Math.max(12, r.top - 10); } c.style.left = left + 'px'; c.style.top = top + 'px'; }
  $('#tskip').onclick = tourEnd; $('#tnext').onclick = () => tourGo(i + 1); const b = $('#tback'); if (b) b.onclick = () => tourGo(i - 1);
}
function startTour(i = 0) { tourGo(i); }
addEventListener('resize', () => { if (tourI >= 0) tourGo(tourI); });
addEventListener('keydown', e => { if (tourI >= 0 && e.key === 'Escape') tourEnd(); });
document.addEventListener('click', e => { const t = e.target.closest('[data-tour]'); if (t) startTour(+t.dataset.tour); });
$('#tourbtn').onclick = () => { startTour(0); };
if (!localStorage.getItem('payoff-tour')) setTimeout(() => startTour(0), 1200);

/* ---------- run an agent (live) ---------- */
const LIVE_EX = ['Find owners of UK CNC machining shops and their work emails', 'Find US robotics companies that buy real-world training data'];
async function live() {
  crumbs('Run an agent');
  V.innerHTML = `<h1>Run an agent</h1><p class="byline">Give a real agent a task. It opens a job through Payoff, asks for advice, searches and reports checkpoints while you watch.</p>
  <div class="card hero livehero"><textarea id="lt" rows="2" placeholder="What should the agent get done?" aria-label="Task"></textarea>
  <div class="herorow"><div class="exs">${LIVE_EX.map(x => `<button type="button" class="ex">${esc(x)}</button>`).join('')}</div><button class="btn pri" id="lr">Run agent</button></div></div>
  <div id="lv" class="livegrid" style="display:none"><div class="card"><div class="chead"><h2>What the agent does</h2><span class="muted small" id="lst"></span></div><div id="lf" class="feed"></div></div>
  <div class="card funnelc"><div class="chead"><h2>Funnel filling live</h2></div><div id="lfun"><p class="muted">Waiting for the agent to open a job…</p></div></div></div>`;
  V.querySelectorAll('.ex').forEach(b => b.onclick = () => { $('#lt').value = b.textContent; });
  $('#lr').onclick = async () => {
    const task = $('#lt').value.trim(); if (!task) { $('#lt').focus(); return; }
    $('#lr').disabled = true; $('#lv').style.display = ''; $('#lf').innerHTML = ''; $('#lst').textContent = 'starting…'; $('#lfun').innerHTML = '<p class="muted">Waiting for the agent to open a job…</p>';
    let run; try { run = await api('/api/live', {method: 'POST', body: JSON.stringify({task})}); } catch (e) { $('#lf').innerHTML = `<div class="fe err">Could not start the agent. ${esc(e.message)}</div>`; $('#lr').disabled = false; return; }
    const id = run.run_id; let off = 0, jobId = null, done = false, finalText = '', finalErr = false;
    const feed = $('#lf'), pend = {};
    const IC = {payoff_search_companies: '⌕', payoff_search_people: '⌕', payoff_find_emails: '⌕', payoff_advise: '✦', payoff_checkpoint: '✓', payoff_start_job: '+', payoff_job_status: '◔', payoff_my_performance: '◔', payoff_report_outcome: '✓'};
    const bottom = () => feed.lastElementChild && feed.lastElementChild.scrollIntoView({block: 'nearest'});
    const addRow = (cls, ic, head, sub) => { feed.insertAdjacentHTML('beforeend', `<div class="fe ${cls}"><i class="ic">${ic}</i><div><b>${head}</b><span class="fsub">${sub || ''}</span></div></div>`); bottom(); return feed.lastElementChild; };
    const fill = (tool, txt, cls) => { const r = (pend[tool] || []).shift() || addRow('', IC[tool] || '•', esc(TOOLW[tool] || tool), ''); r.querySelector(".fsub").innerHTML = txt; if (cls) r.classList.add(cls); bottom(); };
    const add = (cls, txt) => { feed.insertAdjacentHTML('beforeend', `<div class="fe ${cls}"><div>${txt}</div></div>`); bottom(); };
    const TOOLW = {payoff_start_job: 'Asked Payoff to open a job', payoff_search_companies: 'Searching for companies', payoff_search_people: 'Looking up people at those companies', payoff_find_emails: 'Looking up work emails', payoff_checkpoint: 'Reporting a checkpoint', payoff_job_status: 'Asked Payoff how the job is going', payoff_advise: 'Asking Payoff for advice', payoff_my_performance: 'Checking its own results', payoff_report_outcome: 'Reporting an outcome'};
    const tick = async () => {
      if (!document.getElementById('lf')) return;
      try { const r = await api(`/api/live/${encodeURIComponent(id)}?offset=${off}`); const evs = r.events || r.lines || []; off = r.offset ?? r.next_offset ?? (off + evs.length);
        for (const e of evs) { const d = e.data || {};
          if (e.kind === 'message' && e.text !== 'Agent starting') add('msg', esc(e.text));
          else if (e.kind === 'tool_call') { const r = addRow('', IC[d.tool] || '•', esc(TOOLW[d.tool] || e.text), '…'); (pend[d.tool] ||= []).push(r); }
          else if (e.kind === 'job') { jobId = d.job_id; fill('payoff_start_job', `Payoff drafted ${(d.checkpoints || []).length} checkpoints: ${esc((d.checkpoints || []).map(c => c.name).join(', '))}`, 'ok'); }
          else if (e.kind === 'checkpoint') fill('payoff_checkpoint', d.error ? 'Refused' : `Reached: ${esc(d.checkpoint)}`, d.error ? 'bad' : 'ok');
          else if (e.kind === 'tool_result') fill(d.tool, d.count != null ? `Found ${n0(d.count)} results · ${n1(d.credits_est)} credits` : esc(String(e.text).replace(/^Asked Payoff for advice → told: /, 'Told: ')), d.error ? 'bad' : '');
          else if (e.kind === 'done' || e.kind === 'error') { done = true; finalText = e.text; if (e.kind === 'error') finalErr = true; } }
        if (r.finished || r.done) done = true;
      } catch (e) { /* keep polling */ }
      if (jobId) { try { const [jd, js] = await Promise.all([api('/api/job/' + encodeURIComponent(jobId)), api('/api/jobs')]); const j = Object.assign({}, js.find(x => x.goal_id === jobId) || {}, jd.job || {}), S = stages(j, jd.chains || []);
        if (document.getElementById('lfun')) { $('#lfun').innerHTML = `<p class="answer" style="margin:0 0 12px">${esc(answerText(j, successName(j)))}</p>` + funnelHtml(S) + (done ? `<div class="endcard"><h3>${finalErr ? 'The agent stopped' : 'Agent finished'}</h3><p>${esc(finalText).replace(/\*\*/g, '').replace(/ - (?=[A-Z])/g, '<br>• ').replace(/\n/g, '<br>')}</p><a class="btn pri" href="#job-${esc(jobId)}">Open job</a></div>` : ''); bindFunnel(S); } } catch (e) {} }
      $('#lst') && ($('#lst').textContent = done ? 'finished' : 'running…');
      if (done) { $('#lr').disabled = false; clearCache(); return; }
      setTimeout(tick, 3000);
    };
    tick();
  };
}

const R = {overview, searches, jobs, newjob: newJob, learned, unassigned, agents, ask, connect, live};
const NAVOF = {chain: 'searches', q: 'searches', search: 'searches', job: 'jobs', newjob: 'jobs', goals: 'jobs', goal: 'jobs'};
async function route() {
  const h = location.hash.slice(1) || 'overview';
  $('#side').classList.remove('open');
  tip.style.opacity = 0;
  let v = h.split('-')[0];
  document.querySelectorAll('#nav a').forEach(a => a.classList.toggle('on', a.dataset.v === (NAVOF[v] || v)));
  scrollTo(0, 0);
  banner();
  try {
    if (h.startsWith('chain-')) return await chain(h.slice(6));
    if (h.startsWith('job-')) return await job(h.slice(4));
    if (h.startsWith('goal-')) return await job(h.slice(5));
    if (h === 'goals') { location.replace('#jobs'); return; }
    if (h.startsWith('q-')) return await qlink(h.slice(2));
    if (h.startsWith('search-')) return await qlink(h.slice(7));
    await (R[v] || overview)();
    if ((location.hash.slice(1) || 'overview') !== h) return route();  // navigated while loading: draw the current page last
  } catch (e) { if (e.message !== 'login') V.innerHTML = `<div class="card empty"><b>Something went wrong loading this page.</b>${esc(e.message)}</div>`; }
}
addEventListener('hashchange', route);
$('#menu').onclick = () => $('#side').classList.toggle('open');
api('/api/mode').then(m => { if (m.mode === 'live') { document.querySelector('.live').style.display = 'flex'; $('#modepill').textContent = 'Live'; $('#modepill').title = 'Connected to the Crustdata API.'; } else $('#modepill').title = `Recorded Crustdata results (${n0(m.recorded_companies)} companies, ${n0(m.recorded_people)} people). No live API calls.`; }).catch(() => {});
api('/api/unassigned').then(u => $('#ucount').textContent = (u.queries || u).length || '').catch(() => {});
try { const es = new EventSource('/api/events/stream'); let t; es.onmessage = () => { clearTimeout(t); t = setTimeout(() => { clearCache(); api('/api/unassigned').then(u => $('#ucount').textContent = (u.queries || u).length || ''); }, 1500); }; } catch (e) {}
route();
}
