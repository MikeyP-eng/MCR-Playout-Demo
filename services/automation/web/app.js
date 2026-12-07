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
    const sec = s.secondary || { events: [] };
    $('#secLive').innerHTML = (sec.alarms || []).map((a) => `<div class="alarm">${esc(a.event)}: ${esc(a.what)}</div>`).join('') +
      (sec.events.filter((e) => e.stop > now - 120).slice(0, 8).map((e) => `<div class="row"><span class="pill ${stateTone(e.state)}">${e.state}</span>
        <span class="pill t-${e.type}">${e.type}</span> ${esc(e.name)} <span class="muted">${fmtT(e.start)} to ${fmtT(e.stop)}${e.reason ? ' (' + esc(e.reason) + ')' : ''}</span></div>`).join('') || '<span class="muted">none scheduled in the next hour</span>');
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
    if (current === 'events') await refreshEvents();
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

// ---------------- secondary events (PRD: reference point + signed offset, independent start/stop)
const stateTone = (st) => ({ running: 'green', triggered: 'blue', ready: 'blue', completed: '', failed: 'red', missed: 'red', cancelled: 'amber', draft: 'amber' }[st] || '');
let evView = null;
const TYPE_PARAMS = {
  scte35_break: [['command', ['splice_insert', 'time_signal']], ['segmentation', ['provider_po', 'distributor_po', 'break', 'provider_ad']]],
  logo: [['mode', ['on', 'off']]],
  lower_third: [['title', ''], ['subtitle', ''], ['fade_in', '0.5'], ['fade_out', '0.5'], ['z', '40']],
  countdown: [['label', 'Back in'], ['fade_in', '0.3'], ['fade_out', '0.3'], ['z', '30']],
  fullscreen: [['title', ''], ['subtitle', ''], ['fade_in', '0.5'], ['fade_out', '0.5'], ['z', '60']],
};
async function refreshEvents() {
  const sel = $('#evAsset'), keep = sel.value;
  if (!media.length) media = await api('/api/media');
  const assets = media.filter((m) => m.status === 'ready').map((m) => [m.id, `${m.title} (${m.kind}, ${fmtD(m.duration)})`]).concat([['live:live1', 'Live window (live1)']]);
  sel.innerHTML = assets.map(([id, t]) => `<option value="${id}" ${id === keep ? 'selected' : ''}>${esc(t)}</option>`).join('');
  evView = await api('/api/events?asset_id=' + encodeURIComponent(sel.value));
  const v = evView, F = v.fps;
  $('#evHead').textContent = v.live ? 'Live primary: no media end. On air, "asset end" = end of the scheduled live window (proposal); this preview assumes 1 h.'
    : `Duration ${v.duration_tc} (${v.frames} frames at ${F} fps). Times below are on the asset's own timeline; the schedule maps them to every airing of this asset.`;
  if (!$('#evType').options.length) {
    $('#evType').innerHTML = Object.keys(v.types).map((t) => `<option>${t}</option>`).join('');
    $('#evLate').innerHTML = v.late_policies.map((t) => `<option>${t}</option>`).join('');
    document.querySelectorAll('.evref').forEach((s) => s.innerHTML = v.ref_types.map((t) => `<option>${t}</option>`).join(''));
    $('#evERef').value = 'asset_start';
    document.querySelectorAll('.evref, #evSRefId, #evERefId, #evSOff, #evEOff, #evName, #evPrio, #evLate, #evLead, #evEnabled, #evType')
      .forEach((el) => el.addEventListener('input', previewEvent));
    document.querySelectorAll('.evref').forEach((el) => el.addEventListener('change', refIds));
    evTypeChanged();
  }
  refIds();
  // timeline (FR-029)
  const total = v.frames || 3600 * F, pct = (f) => Math.max(0, Math.min(100, f / total * 100));
  const lanes = {}; let lane = 0;
  const bars = v.events.filter((e) => e.calc).map((e) => {
    const res = (v.types[e.type] || {}).resource; if (!(res in lanes)) lanes[res] = lane++;
    const l = pct(e.calc.start_frames), w = Math.max(0.4, pct(e.calc.stop_frames) - l);
    const cue = e.type === 'scte35_break' ? `<div class="cue" style="left:${l}%" title="SCTE-35 out ${e.calc.start}"></div><div class="cue" style="left:${pct(e.calc.stop_frames)}%" title="SCTE-35 in ${e.calc.stop}"></div>` : '';
    return `<div class="ev t-${e.type}" style="left:${l}%;width:${w}%;top:${6 + lanes[res] * 16}px;${e.enabled === false ? 'opacity:.35' : ''}" title="${esc(e.name)} ${e.calc.start} to ${e.calc.stop}">${esc(e.name)}</div>${cue}`;
  }).join('');
  const mks = v.markers.map((m) => `<div class="mk" style="left:${pct(m.frames)}%"><span>${esc(m.name)}</span></div>`).join('');
  $('#evTimeline').innerHTML = `<div class="tl">${mks}${bars}<span class="axis" style="left:3px">00:00:00:00</span><span class="axis" style="right:3px">${v.duration_tc || '1 h (live preview)'}</span></div>`;
  const refTxt = (r, off) => r ? `${r.type}${r.marker_id ? ':' + (v.markers.find((m) => m.id === r.marker_id) || {}).name : ''}${r.event_id ? ':' + ((v.events.find((e) => e.id === r.event_id) || {}).name || r.event_id) : ''} ${esc(off ?? '')}` : '';
  $('#evTbl tbody').innerHTML = v.events.map((e) => `<tr><td><span class="pill ${stateTone(e.state)}">${e.state}</span></td><td>${esc(e.name)}</td>
    <td><span class="pill t-${e.type}">${e.type}</span></td><td>${refTxt(e.start_ref, e.start_offset)}</td><td>${refTxt(e.stop_ref, e.stop_offset)}</td>
    <td>${e.calc ? e.calc.start : ''}</td><td>${e.calc ? e.calc.stop : ''}</td><td>${e.calc ? e.calc.duration : ''}</td><td>${e.priority ?? 'auto'}</td><td>${e.late_policy}</td>
    <td>${e.errors.map((x) => `<div class="err">${esc(x)}</div>`).join('')}${e.warnings.map((x) => `<div class="warn">${esc(x)}</div>`).join('')}</td>
    <td><button onclick='editEvent(${JSON.stringify(e.id)})'>Edit</button><button onclick='toggleEvent(${JSON.stringify(e.id)}, ${e.enabled === false})'>${e.enabled === false ? 'Enable' : 'Disable'}</button><button class="danger" onclick='delEvent(${JSON.stringify(e.id)})'>Delete</button></td></tr>`).join('');
  $('#mkList').innerHTML = v.markers.map((m, i) => `<div class="row"><span class="pill amber">${esc(m.tc)}</span> ${esc(m.name)} <button onclick="delMarker(${i})">Remove</button></div>`).join('') || '<span class="muted small">No markers yet</span>';
  const au = await api('/api/audit');
  const ids = new Set(v.events.map((e) => e.id).concat([v.asset_id]));
  $('#evAudit').innerHTML = au.filter((a) => ids.has(a.target) || (a.data && ((a.data.after || a.data.before || {}).asset_id === v.asset_id))).slice(0, 30)
    .map((a) => `<div>${new Date(a.ts * 1000).toLocaleString()} <b>${esc(a.action)}</b> ${esc(((a.data && (a.data.after || a.data.before)) || {}).name || a.target)}</div>`).join('') || '<span class="muted">No changes yet</span>';
  previewEvent();
}
function refIds() {
  if (!evView) return;
  for (const [r, id] of [['#evSRef', '#evSRefId'], ['#evERef', '#evERefId']]) {
    const t = $(r).value, keep = $(id).value;
    const opts = t === 'marker' ? evView.markers.map((m) => [m.id, m.name + ' ' + m.tc])
      : t.startsWith('event_') ? evView.events.filter((e) => e.id !== val('evId')).map((e) => [e.id, e.name]) : [];
    $(id).innerHTML = opts.map(([v2, n]) => `<option value="${v2}" ${v2 === keep ? 'selected' : ''}>${esc(n)}</option>`).join('');
    $(id).style.display = opts.length ? '' : 'none';
  }
}
function evTypeChanged() {
  const t = val('evType');
  $('#evParams').innerHTML = (TYPE_PARAMS[t] || []).map(([k, d]) => Array.isArray(d)
    ? `<label class="small">${k} <select data-p="${k}">${d.map((o) => `<option>${o}</option>`).join('')}</select></label>`
    : `<label class="small">${k} <input data-p="${k}" value="${esc(d)}" size="${k === 'title' || k === 'subtitle' ? 18 : 5}"></label>`).join('');
  $('#evParams').querySelectorAll('[data-p]').forEach((el) => el.addEventListener('input', previewEvent));
  $('#evLeadWrap').style.display = t === 'scte35_break' ? '' : 'none';
  previewEvent();
}
function formEvent() {
  const ref = (t, id) => { const r = { type: val(t) }; if (r.type === 'marker') r.marker_id = val(id); if (r.type.startsWith('event_')) r.event_id = val(id); return r; };
  const params = {}; $('#evParams').querySelectorAll('[data-p]').forEach((el) => { if (el.value !== '') params[el.dataset.p] = el.value; });
  const ev = { id: val('evId') || null, asset_id: val('evAsset'), name: val('evName') || val('evType'), type: val('evType'),
    start_ref: ref('evSRef', 'evSRefId'), start_offset: val('evSOff'), stop_ref: ref('evERef', 'evERefId'), stop_offset: val('evEOff'),
    late_policy: val('evLate'), enabled: $('#evEnabled').checked, params };
  if (val('evPrio')) ev.priority = Number(val('evPrio'));
  if (ev.type === 'scte35_break' && val('evLead')) ev.lead_time = val('evLead');
  return ev;
}
let pvTimer;
function previewEvent() {
  clearTimeout(pvTimer);
  pvTimer = setTimeout(async () => {
    try {
      const r = await post('/api/events/calc', formEvent());
      $('#evPreview').innerHTML = (r.calc ? `Calculated: <b>${r.calc.start}</b> to <b>${r.calc.stop}</b>, duration <b>${r.calc.duration}</b>` : '') +
        r.errors.map((x) => `<div class="err">${esc(x)}</div>`).join('') + r.warnings.map((x) => `<div class="warn">${esc(x)}</div>`).join('');
    } catch (e) { $('#evPreview').innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  }, 150);
}
async function saveEvent() {
  try { await post('/api/events', formEvent()); toast('Event saved'); resetEventForm(); await refreshEvents(); }
  catch (e) { toast('Failed: ' + e.message); }
}
function resetEventForm() { $('#evId').value = ''; $('#evName').value = ''; $('#evFormTitle').textContent = 'New event'; refIds(); previewEvent(); }
function editEvent(id) {
  const e = evView.events.find((x) => x.id === id); if (!e) return;
  $('#evId').value = e.id; $('#evName').value = e.name || ''; $('#evType').value = e.type; evTypeChanged();
  $('#evSRef').value = e.start_ref?.type || 'asset_start'; $('#evERef').value = e.stop_ref?.type || 'asset_start'; refIds();
  if (e.start_ref?.marker_id || e.start_ref?.event_id) $('#evSRefId').value = e.start_ref.marker_id || e.start_ref.event_id;
  if (e.stop_ref?.marker_id || e.stop_ref?.event_id) $('#evERefId').value = e.stop_ref.marker_id || e.stop_ref.event_id;
  $('#evSOff').value = e.start_offset ?? ''; $('#evEOff').value = e.stop_offset ?? ''; $('#evPrio').value = e.priority ?? '';
  $('#evLate').value = e.late_policy || 'execute'; $('#evEnabled').checked = e.enabled !== false; $('#evLead').value = e.lead_time ?? '';
  $('#evParams').querySelectorAll('[data-p]').forEach((el) => { if (e.params && e.params[el.dataset.p] !== undefined) el.value = e.params[el.dataset.p]; });
  $('#evFormTitle').textContent = 'Edit: ' + (e.name || e.id); previewEvent();
}
async function toggleEvent(id, en) { await post(`/api/events/${id}/enable`, { enabled: en }); refreshEvents(); }
async function delEvent(id) { if (confirm('Delete this event?')) { await api('/api/events/' + id, { method: 'DELETE' }); refreshEvents(); } }
async function putMarkers(list) { await api('/api/markers/' + encodeURIComponent(val('evAsset')), { method: 'PUT', body: JSON.stringify({ markers: list }) }); refreshEvents(); }
async function addMarker() {
  try { await putMarkers(evView.markers.map(({ id, name, tc }) => ({ id, name, tc })).concat([{ name: val('mkName') || 'marker', tc: val('mkTc') }])); }
  catch (e) { toast('Failed: ' + e.message); }
}
async function delMarker(i) { await putMarkers(evView.markers.filter((_, k) => k !== i).map(({ id, name, tc }) => ({ id, name, tc }))); }
