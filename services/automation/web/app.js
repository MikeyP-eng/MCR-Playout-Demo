// MCR demo operator GUI (vanilla JS, no build step).
const $ = (s) => document.querySelector(s);
const val = (id) => document.getElementById(id).value;
const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { 'content-type': 'application/json' }, ...opts });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  const ct = r.headers.get('content-type') || '';
  return ct.includes('json') ? r.json() : r.text();
};
const post = (path, body) => api(path, { method: 'POST', body: JSON.stringify(body || {}) });
const fmtT = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour12: false });
const fmtD = (s) => { s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(x).padStart(2, '0'); };
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
let current = 'onair', selectedId = null, media = [], toastTimer;

function toast(msg) { $('#playerInfo').textContent = msg; clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('#playerInfo').textContent = '', 5000); }

document.querySelectorAll('#tabs button').forEach((b) => b.onclick = () => {
  document.querySelectorAll('#tabs button').forEach((x) => x.classList.remove('active'));
  document.querySelectorAll('.tab').forEach((x) => x.classList.remove('active'));
  b.classList.add('active'); $('#' + b.dataset.tab).classList.add('active'); current = b.dataset.tab; refresh();
});

async function ctl(cmd, body) {
  try { const r = await post('/api/control/' + cmd, body); toast(cmd + ': ' + JSON.stringify(r)); refreshOnAir(); }
  catch (e) { toast('Failed: ' + e.message); }
}

// ---------------- player
let hls;
function loadPlayer() {
  const v = $('#player'), src = $('#streamSel').value;
  if (hls) { hls.destroy(); hls = null; }
  if (window.Hls && Hls.isSupported()) {
    hls = new Hls({ liveSyncDurationCount: 3, lowLatencyMode: false });
    hls.loadSource(src); hls.attachMedia(v);
    hls.on(Hls.Events.MANIFEST_PARSED, () => v.play().catch(() => {}));
    hls.on(Hls.Events.ERROR, (e, d) => { if (d.fatal) setTimeout(loadPlayer, 3000); });
  } else { v.src = src; v.play().catch(() => {}); }
}
$('#streamSel').onchange = loadPlayer;

// ---------------- on air
async function refreshOnAir() {
  try {
    const s = await api('/api/control/status');
    const n = s.on_air, now = s.time;
    const modeTag = s.mode === 'live' ? '<span class="pill red">LIVE</span>' : s.mode === 'break' ? '<span class="pill amber">BREAK</span>' : '<span class="pill green">SCHEDULE</span>';
    if (n) {
      const el = now - n.start, pct = n.slot ? Math.min(100, el / n.slot * 100) : 0;
      $('#nowBox').innerHTML = `${modeTag} ${esc(n.title)} <span class="muted small">${esc(n.role || '')}</span>
        <div class="bar"><div style="width:${pct}%"></div></div>
        <div class="small muted">${fmtD(el)} elapsed${n.slot ? ' / ' + fmtD(n.slot) + ' (remaining ' + fmtD(n.slot - el) + ')' : ''}</div>`;
    } else $('#nowBox').innerHTML = modeTag + ' (nothing scheduled)';
    $('#nextBox').innerHTML = s.next ? `Next at ${fmtT(s.next.start)}: ${esc(s.next.title)}` : '';
    if (s.break_slate) $('#bsNow').textContent = 'Now: ' + (s.break_slate.filename ? 'clip ' + (s.break_slate.media_title || s.break_slate.filename) : '"' + (s.break_slate.title || '') + '"');
    $('#gLogo').checked = s.graphics.logo; $('#gClock').checked = s.graphics.clock;
    const reg = Object.entries(s.regions || {}).map(([k, r]) =>
      `<div class="row"><span class="pill ${r.ok ? (r.role === 'leader' ? 'green' : 'blue') : 'red'}">Region ${k}</span>
       ${r.ok ? r.role + ', epoch ' + r.epoch : 'unreachable'}
       ${r.ok && r.role !== 'leader' ? `<button onclick="promote('${k}')">Make leader</button>` : ''}</div>`).join('');
    const src = s.playlist_source === 'cache'
      ? `<div class="alarm">No automation leader reachable: the player is airing from its local cache (covers until ${new Date(s.cached_until * 1000).toLocaleString()})</div>`
      : `<div class="small muted">Player pulls playlists from ${esc(s.playlist_source)}; local cache covers until ${new Date(s.cached_until * 1000).toLocaleString()}</div>`;
    $('#regions').innerHTML = reg + src;
  } catch (e) { $('#nowBox').innerHTML = '<span class="pill red">Engine unreachable</span>'; }
}
async function promote(region) {
  // the request goes through nginx to whichever region answers; ask that region's peer if needed
  const h = await api('/api/health');
  if (h.region === region) await post('/api/replica/promote');
  else toast('Stop the other region or use: curl -X POST http://automation-' + region.toLowerCase() + ':8000/api/replica/promote');
  refreshOnAir();
}

// ---------------- schedule
async function loadDays() {
  const d = await api('/api/days');
  const sel = $('#daySel'), keep = sel.value;
  sel.innerHTML = d.days.filter((x) => x >= d.today).map((x) => `<option ${x === (keep || d.today) ? 'selected' : ''}>${x}</option>`).join('');
  sel.onchange = refreshSchedule;
}
async function loadMedia() {
  media = await api('/api/media');
  $('#insMedia').innerHTML = media.filter((m) => m.status === 'ready')
    .map((m) => `<option value="${m.id}">${esc(m.title)} (${m.kind}, ${fmtD(m.duration)})</option>`).join('');
  const bs = $('#bsMedia'), keep = bs.value;
  bs.innerHTML = '<option value="">Text slate</option>' + media.filter((m) => m.status === 'ready' && ['slate', 'filler'].includes(m.kind))
    .map((m) => `<option value="${m.id}" ${m.id === keep ? 'selected' : ''}>Clip: ${esc(m.title)}</option>`).join('');
}
async function refreshSchedule() {
  if (!$('#daySel').value) await loadDays();
  const day = $('#daySel').value; if (!day) return;
  const d = await api('/api/days/' + day), now = Date.now() / 1000;
  $('#dayInfo').textContent = `${d.items.length} items, ${fmtD(d.total - 0)} scheduled of ${fmtD(d.day_length)}. Items on air or starting within 30 s are locked. Times are local (${Intl.DateTimeFormat().resolvedOptions().timeZone}).`;
  const rows = d.items.map((it) => {
    const end = it.start + it.slot, onair = it.start <= now && now < end, past = end <= now;
    const sig = [it.break_duration ? `<span class="pill amber">SCTE-35 out ${it.break_duration}s</span>` : '',
      it.role === 'live' ? `<span class="pill red">live: ${esc(it.live_path)}</span>` : ''].join('');
    const acts = it.locked ? '' : `<button onclick="mv('${it.id}','up')">&uarr;</button><button onclick="mv('${it.id}','down')">&darr;</button><button onclick="del('${it.id}')">&times;</button>`;
    return `<tr data-id="${it.id}" class="${onair ? 'onair' : ''} ${past ? 'past' : ''} ${it.locked ? 'locked' : ''} ${selectedId === it.id ? 'sel' : ''}">
      <td>${fmtT(it.start)}</td><td>${esc(it.title)}</td><td>${it.role}</td><td>${fmtD(it.slot)}</td><td>${sig}</td><td>${acts}</td></tr>`;
  });
  const tb = $('#grid tbody'); tb.innerHTML = rows.join('');
  tb.querySelectorAll('tr').forEach((tr) => tr.onclick = (e) => { if (e.target.tagName === 'BUTTON') return;
    selectedId = tr.dataset.id; tb.querySelectorAll('tr').forEach((x) => x.classList.remove('sel')); tr.classList.add('sel'); });
  const on = tb.querySelector('tr.onair'); if (on && !refreshSchedule.scrolled) { on.scrollIntoView({ block: 'center' }); refreshSchedule.scrolled = true; }
}
const dayPost = (op, body) => post(`/api/days/${$('#daySel').value}/${op}`, body).then(refreshSchedule).catch((e) => alert(e.message));
const mv = (id, dir) => dayPost('move', { id, dir });
const del = (id) => dayPost('delete', { id });
const insertMedia = () => dayPost('insert', { after_id: selectedId, media_id: val('insMedia') });
const insertLive = () => dayPost('insert', { after_id: selectedId, live: { title: 'Live: studio feed', path: 'live1', seconds: 120 } });
const insertBreak = () => { const ads = media.filter((m) => m.kind === 'ad' && m.status === 'ready').slice(0, 2).map((m) => m.id);
  dayPost('insert', { after_id: selectedId, break: { ad_ids: ads } }); };
const regen = () => confirm('Replace everything after the on-air item with the template?') && dayPost('regenerate');

// ---------------- media
async function refreshMedia() {
  await loadMedia();
  $('#mediaTbl tbody').innerHTML = media.map((m) => `<tr><td>${esc(m.title)}</td><td>${m.kind}</td><td>${fmtD(m.duration)}</td>
    <td>${m.status === 'ready' ? '<span class="pill green">ready</span>' : `<span class="pill amber">${m.status}</span>`}</td>
    <td class="muted small">${esc(m.notes || '')}</td><td class="muted small">${m.id}</td><td><button onclick="delMedia('${m.id}')">&times;</button></td></tr>`).join('');
}
async function delMedia(id) { if (confirm('Delete from library? Scheduled items will show a slate.')) { await api('/api/media/' + id, { method: 'DELETE' }); refreshMedia(); } }
$('#upForm').onsubmit = async (e) => {
  e.preventDefault(); $('#upMsg').textContent = 'Uploading...';
  const r = await fetch('/api/media/upload', { method: 'POST', body: new FormData(e.target) });
  $('#upMsg').textContent = r.ok ? 'Uploaded; ingesting to house format (720p25 H.264/AAC)...' : 'Upload failed: ' + await r.text();
  refreshMedia();
};

// ---------------- as-run
async function refreshAsrun() {
  const rows = await api('/api/asrun');
  $('#asrunTbl tbody').innerHTML = rows.slice(-300).reverse().map((r) => {
    const dev = r.planned_start && (r.event === 'start' || r.event === 'scte35_out') ? (r.ts - r.planned_start) : null;
    const devTxt = dev === null ? '' : (Math.abs(dev) < 0.001 ? '0.000' : dev.toFixed(3));
    return `<tr><td>${fmtT(r.ts)}.${String(Math.round((r.ts % 1) * 1000)).padStart(3, '0')}</td><td>${r.event}</td><td>${esc(r.title)}</td><td>${r.kind || ''}</td>
      <td>${r.planned_start ? fmtT(r.planned_start) : ''}</td><td>${devTxt}</td><td class="small muted">${esc(JSON.stringify(r.detail)).slice(0, 120)}</td></tr>`; }).join('');
}

// ---------------- EPG
async function refreshEpg() {
  const xml = new DOMParser().parseFromString(await api('/epg.xml'), 'application/xml');
  const p = (s) => new Date(s.replace(/(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d) ([+-]\d\d)(\d\d)/, '$1-$2-$3T$4:$5:$6$7:$8'));
  const now = new Date();
  $('#epgTbl tbody').innerHTML = [...xml.querySelectorAll('programme')].filter((x) => p(x.getAttribute('stop')) > now).slice(0, 200)
    .map((x) => `<tr><td>${p(x.getAttribute('start')).toLocaleString([], { hour12: false })}</td><td>${p(x.getAttribute('stop')).toLocaleTimeString([], { hour12: false })}</td>
      <td>${esc(x.querySelector('title').textContent)} ${x.querySelector('live') ? '<span class="pill red">live</span>' : ''}</td></tr>`).join('');
}

// ---------------- status
async function refreshStatus() {
  let s;
  try { s = await api('/monitor/status'); } catch (e) { $('#alarms').innerHTML = '<div class="alarm">Monitor unreachable</div>'; return; }
  const b = $('#alarmBadge'); b.textContent = s.alarms.length; b.classList.toggle('hidden', !s.alarms.length);
  if (current !== 'status') return;
  $('#alarms').innerHTML = s.alarms.length ? s.alarms.map((a) => `<div class="alarm">${esc(a)}</div>`).join('') : '<div class="ok">All checks passing</div>';
  $('#mezz').innerHTML = Object.values(s.mezzanine).map((p) => {
    const ev = p.splices.filter((x) => x.event && x.event['#name'] === 'event');
    const pids = (p.analysis?.pids || []).map((x) => `0x${x.pid.toString(16).padStart(4, '0')} ${esc(x.description)}`).join('<br>');
    return `<h4>${p.path} <span class="pill ${p.receiving ? 'green' : 'red'}">${p.receiving ? 'receiving' : 'down'}</span></h4>
      <div class="kv"><div>Bitrate</div><div>${p.bitrate ? (p.bitrate / 1e6).toFixed(2) + ' Mb/s' : '-'}</div>
      <div>CC errors</div><div>${p.cc_errors}</div>
      <div>SCTE-35 seen</div><div>${ev.length ? ev.map((x) => `event ${x.event['event-id']} ${x.event['event-type']} at ${fmtT(x.ts)}`).join('<br>') : 'none yet'}</div>
      <div>PIDs</div><div class="small">${pids || '-'}</div></div>`; }).join('');
  $('#hls').innerHTML = Object.entries(s.hls).map(([k, h]) => `<div class="row"><span class="pill ${h.ok ? 'green' : 'red'}">${k}</span>
    playlist age ${h.playlist_age_s ?? '-'} s, ${h.segments ?? 0} segments</div>`).join('') +
    `<div class="small muted">Targeted ad creatives: ${Object.entries(s.stitcher.creatives || {}).map(([k, v]) => k + ' ' + v + 's').join(', ')}</div>`;
  $('#breaks').innerHTML = (s.stitcher.breaks || []).slice(-6).reverse().map((x) => `<div class="small">${fmtT(x.start)} event ${x.id}, ${x.duration} s</div>`).join('') || 'none';
  $('#engineJson').textContent = JSON.stringify({ ...s.engine, recent_asrun: undefined }, null, 1);
  $('#regions2').innerHTML = Object.entries(s.regions).map(([k, r]) => `<div class="row"><span class="pill ${r.error ? 'red' : r.role === 'leader' ? 'green' : 'blue'}">${k}</span>
    ${r.error ? 'unreachable' : `${r.role}, epoch ${r.epoch}, data v${r.data_version}`}</div>`).join('');
  const evs = Object.values(s.regions).flatMap((r) => r.events || []).sort((a, b) => b.ts - a.ts).slice(0, 8);
  $('#regionEvents').innerHTML = evs.map((e) => `<div class="small">${fmtT(e.ts)} ${esc(e.msg)}</div>`).join('') || 'none';
}

async function refresh() {
  try {
    if (current === 'onair') await refreshOnAir();
    if (current === 'schedule') { await loadMedia(); await refreshSchedule(); }
    if (current === 'media') await refreshMedia();
    if (current === 'asrun') await refreshAsrun();
    if (current === 'epg') await refreshEpg();
    await refreshStatus();
  } catch (e) { console.warn(e); }
}
setInterval(() => { $('#clock').textContent = new Date().toLocaleTimeString([], { hour12: false }); }, 250);
setInterval(() => { if (current === 'onair' || current === 'status') refresh(); }, 1000);
setInterval(() => { if (current === 'schedule' || current === 'asrun') refresh(); }, 5000);
loadPlayer(); loadDays(); refresh();

// ---------------- break slate
async function setBreakSlate() {
  const body = { media_id: val('bsMedia') || null };
  if (val('bsTitle')) body.title = val('bsTitle');
  if (val('bsSub')) body.subtitle = val('bsSub');
  await ctl('break_slate', body);
}
