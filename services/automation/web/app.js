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
const fmtT = (ts) => new Date(ts * 1000).toLocaleTimeString([], { hour12: false, timeZone: window.chanTz || undefined });
const fmtD = (s) => { s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(x).padStart(2, '0'); };
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
let current = 'onair', selectedId = null, media = [], toastTimer;

function toast(msg) { const t = $('#toast'); t.textContent = msg; t.classList.remove('hidden'); clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add('hidden'), 6000); }

document.querySelectorAll('#tabs button').forEach((b) => b.onclick = () => {
  document.querySelectorAll('#tabs button').forEach((x) => x.classList.remove('active'));
  document.querySelectorAll('.tab').forEach((x) => x.classList.remove('active'));
  b.classList.add('active'); $('#' + b.dataset.tab).classList.add('active'); current = b.dataset.tab; refresh();
});

async function ctl(cmd, body) {
  try { const r = await post('/api/control/' + cmd, body); toast(cmd + ': ' + JSON.stringify(r)); refreshOnAir(); }
  catch (e) { toast('Failed: ' + e.message); }
}

async function takeLive() {
  const path = val('livePath');
  try { const r = await post('/api/control/take_live', { path }); toast('take_live: ' + JSON.stringify(r)); refreshOnAir(); return; }
  catch (e) {
    if (!(e.message.startsWith('409') && e.message.includes('offline'))) { toast('Failed: ' + e.message); return; }
    if (!confirm(`Live source ${path} is offline: there is no signal on it now. Taking it will put black on air.\n\nTake it anyway?`)) return;
  }
  ctl('take_live', { path, force: true });
}

// ---------------- player: WebRTC program preview (WHEP via MediaMTX) or HLS
let hls, pc, rtcWatch;
function stopPlayer() {
  if (hls) { hls.destroy(); hls = null; }
  if (pc) { pc.close(); pc = null; }
  clearTimeout(rtcWatch);
  const v = $('#player'); v.srcObject = null; v.removeAttribute('src');
}
function loadHls(src) {
  const v = $('#player');
  if (window.Hls && Hls.isSupported()) {
    hls = new Hls({ liveSyncDurationCount: 3, lowLatencyMode: false });
    hls.loadSource(src); hls.attachMedia(v);
    hls.on(Hls.Events.MANIFEST_PARSED, () => v.play().catch(() => {}));
    hls.on(Hls.Events.ERROR, (e, d) => { if (d.fatal) setTimeout(loadPlayer, 3000); });
  } else { v.src = src; v.play().catch(() => {}); }
}
async function loadWebRTC() {
  const v = $('#player');
  const conn = new RTCPeerConnection();
  pc = conn;
  conn.addTransceiver('video', { direction: 'recvonly' });
  conn.addTransceiver('audio', { direction: 'recvonly' });
  conn.ontrack = (e) => { if (v.srcObject !== e.streams[0]) { v.srcObject = e.streams[0]; v.play().catch(() => {}); } };
  conn.onconnectionstatechange = () => {
    if (pc === conn && ['failed', 'disconnected'].includes(conn.connectionState)) { toast('WebRTC preview lost; reconnecting'); setTimeout(loadPlayer, 2000); }
  };
  await conn.setLocalDescription(await conn.createOffer());
  await new Promise((ok) => { if (conn.iceGatheringState === 'complete') return ok();
    conn.onicegatheringstatechange = () => conn.iceGatheringState === 'complete' && ok(); setTimeout(ok, 1500); });
  const r = await fetch('/webrtc/program/whep', { method: 'POST', headers: { 'content-type': 'application/sdp' }, body: conn.localDescription.sdp });
  if (r.status !== 201) throw new Error('WHEP ' + r.status);
  await conn.setRemoteDescription({ type: 'answer', sdp: await r.text() });
  // no picture within 8 s (blocked UDP/TCP 8189, WEBRTC_HOST not set for a remote browser): fall back to HLS
  rtcWatch = setTimeout(() => { if (pc === conn && !(v.videoWidth > 0)) {
    toast('WebRTC preview did not connect (see README: WEBRTC_HOST); showing HLS instead');
    stopPlayer(); loadHls('/hls/master.m3u8'); } }, 8000);
}
function loadPlayer() {
  stopPlayer();
  const src = $('#streamSel').value;
  if (src === 'webrtc' && window.RTCPeerConnection) {
    loadWebRTC().catch((e) => { toast('WebRTC preview unavailable (' + e.message + '); showing HLS'); stopPlayer(); loadHls('/hls/master.m3u8'); });
  } else loadHls(src === 'webrtc' ? '/hls/master.m3u8' : src);
}
$('#streamSel').onchange = loadPlayer;

// ---------------- playout page
let lastStatus = null, cuId = null;
const modeTags = { live: '<span class="pill red">LIVE</span>', break: '<span class="pill amber">BREAK</span>',
  hold: '<span class="pill amber">HOLD</span>', rescue: '<span class="pill red">RESCUE</span>', schedule: '<span class="pill green">SCHEDULE</span>' };
async function refreshOnAir() {
  try {
    const s = lastStatus = await api('/api/control/status');
    const n = s.on_air, now = s.time;
    let modeTag = modeTags[s.mode] || modeTags.schedule;
    if (s.rescue && s.rescue.active && s.mode !== 'rescue') modeTag += ' <span class="pill red">RESCUE</span>';
    if (n) {
      const el = now - n.start, pct = n.slot ? Math.min(100, el / n.slot * 100) : 0;
      const rem = n.slot ? n.slot - el : null;
      $('#nowBox').innerHTML = `${modeTag} ${esc(n.title)} <span class="muted small">${esc(n.role || '')}</span>
        <div class="bar"><div style="width:${pct}%"></div></div>
        <div class="small muted">${fmtD(el)} elapsed${n.slot ? ' / ' + fmtD(n.slot) : ''}
        ${rem !== null ? ` &middot; <span class="cd">${rem >= 0 ? '-' + fmtD(rem) : 'over ' + fmtD(-rem)}</span> remaining` : ''}
        ${s.hold ? ` &middot; held since ${fmtT(s.hold.since)}${s.hold.until ? ', next at ' + fmtT(s.hold.until) : ''}` : ''}</div>
        ${s.rescue && s.rescue.active ? `<div class="alarm small">Rescue on air (${esc(s.rescue.reason)}): ${esc(s.rescue.clip || 'stand-by slate')}</div>` : ''}`;
    } else $('#nowBox').innerHTML = modeTag + ' (nothing scheduled)';
    $('#nextBox').innerHTML = s.next ? `Next at ${fmtT(s.next.start)} (in <span class="cd">${fmtD(Math.max(0, s.next.start - now))}</span>): ${esc(s.next.title)}` : '';
    $('#btnHold').textContent = s.mode === 'hold' ? 'Release hold' : 'Hold';
    $('#btnHold').classList.toggle('on', s.mode === 'hold');
    $('#btnRescue').textContent = s.mode === 'rescue' ? 'End rescue' : 'Rescue now';
    $('#btnRescue').classList.toggle('on', s.mode === 'rescue');
    $('#btnTakeNext').textContent = s.mode === 'live' ? 'Take Next (return)' : 'Take Next';
    if (s.break_slate) $('#bsNow').textContent = 'Now: ' + (s.break_slate.filename ? 'clip ' + (s.break_slate.media_title || s.break_slate.filename) : '"' + (s.break_slate.title || '') + '"');
    $('#rescueNow').innerHTML = (s.rescue && s.rescue.clips.length) ? s.rescue.clips.map((c) => `<span class="pill">${esc(c)}</span>`).join('') +
      ' <span class="muted">plays on a playlist hole, a media or decoder fault, a lost live feed, or Rescue now. Change it on the Library page.</span>'
      : '<span class="warn">No rescue content. Flag a clip as rescue on the Library page.</span>';
    const sec = s.secondary || { events: [] };
    $('#secLive').innerHTML = (sec.alarms || []).map((a) => `<div class="alarm">${esc(a.event)}: ${esc(a.what)}</div>`).join('') +
      (sec.events.filter((e) => e.stop > now - 120).slice(0, 8).map((e) => `<div class="row"><span class="pill ${stateTone(e.state)}">${e.state}</span>
        <span class="pill t-${e.type}">${e.type}</span> ${esc(e.name)} <span class="muted">${fmtT(e.start)} to ${fmtT(e.stop)}${e.reason ? ' (' + esc(e.reason) + ')' : ''}</span></div>`).join('') || '<span class="muted">none scheduled in the next hour</span>');
    $('#gLogo').checked = s.graphics.logo; $('#gClock').checked = s.graphics.clock;
    const reg = Object.entries(s.regions || {}).map(([k, r]) =>
      `<div class="row"><span class="pill ${r.ok ? (r.role === 'leader' ? 'green' : 'blue') : 'red'}">Region ${k}</span>
       ${r.ok ? r.role + ', epoch ' + r.epoch : 'unreachable'}${r.isolated ? ' <span class="pill amber">edits paused: peer not reached</span>' : ''}
       ${r.ok && (r.role !== 'leader' || r.isolated) ? `<button onclick="promote('${k}')">Make leader</button>` : ''}</div>`).join('');
    const src = s.playlist_source === 'cache'
      ? `<div class="alarm">No automation leader reachable: the player is airing from its local cache (covers until ${new Date(s.cached_until * 1000).toLocaleString()})</div>`
      : `<div class="small muted">Player pulls playlists from ${esc(s.playlist_source)}; local cache covers until ${new Date(s.cached_until * 1000).toLocaleString()}</div>`;
    $('#regions').innerHTML = reg + src;
    comingUp(s);
    markRod();
  } catch (e) { $('#nowBox').innerHTML = '<span class="pill red">Engine unreachable</span>'; }
}
function comingUp(s) {
  const nx = s.next, now = s.time;
  $('#cuWhen').textContent = nx ? 'in ' + fmtD(Math.max(0, nx.start - now)) : '';
  const id = nx ? nx.id : null;
  if (id === cuId) return;
  cuId = id;
  const v = $('#cuPlayer');
  if (!nx) { $('#cuTitle').textContent = 'Nothing scheduled'; v.removeAttribute('src'); v.load(); $('#cuInfo').textContent = ''; return; }
  $('#cuTitle').innerHTML = `${fmtT(nx.start)} ${esc(nx.title)} <span class="pill">${esc(nx.role)}</span>`;
  if (nx.media_id) {
    v.poster = `/api/media/${nx.media_id}/poster`; v.src = `/api/media/${nx.media_id}/proxy`; v.style.display = '';
    api('/api/media/' + nx.media_id).then((m) => { const vd = (m.meta || {}).video || {};
      $('#cuInfo').innerHTML = `${esc(fmtVideo(vd))} &middot; ${(m.meta.audio_tracks || []).length} audio track(s) &middot; ${m.flags.captions ? 'captions' : 'no captions'} &middot; ${fmtD(m.duration)}`; }).catch(() => {});
  } else {
    v.removeAttribute('src'); v.load(); v.style.display = 'none';
    $('#cuInfo').innerHTML = nx.kind === 'live' ? `Live window from <b>${esc(nx.live_path)}</b>; source status is on the readiness panel.` : '';
  }
}
let rod = { items: [], ready: {} };
async function refreshRod() {
  const t = await api('/api/days');
  const d = await api('/api/days/' + t.today), now = Date.now() / 1000;
  rod.items = d.items.filter((it) => it.start + it.slot > now - 1);
  const rd = await api('/api/readiness?hours=3');
  rod.ready = Object.fromEntries(rd.items.map((i) => [i.id, i]));
  $('#rdSummary').innerHTML = `<span class="pill green">${rd.summary.ok} ready</span><span class="pill amber">${rd.summary.warn} warn</span><span class="pill red">${rd.summary.fail} not ready</span>`;
  $('#rdChannel').innerHTML = rd.channel.map((c) => `<div class="chk c-${c.level}"><span class="dot d-${c.level}"></span> ${esc(c.text)}</div>`).join('');
  const bad = rd.items.filter((i) => i.status !== 'ok');
  $('#rdItems').innerHTML = bad.map((i) => `<div class="chk c-${i.status}"><span class="dot d-${i.status}"></span> ${fmtT(i.start)} ${esc(i.title)}:
    ${i.checks.filter((c) => c.level === i.status).map((c) => esc(c.text)).join('; ')}</div>`).join('') || '<div class="chk c-ok">Everything in the next 3 hours is ready</div>';
  const rows = rod.items.slice(0, 80).map((it) => {
    const r = rod.ready[it.id], st = r ? r.status : '';
    const tip = r ? r.checks.map((c) => c.text).join('; ') : 'beyond the 3 h readiness window';
    return `<tr data-id="${it.id}"><td class="mk"></td><td>${fmtT(it.start)}</td><td class="cd small" data-start="${it.start}"></td><td>${esc(it.title)}</td><td>${it.role}</td><td>${fmtD(it.slot)}</td>
      <td title="${esc(tip)}">${st ? `<span class="dot d-${st}"></span>` : ''}</td></tr>`; });
  $('#rodTbl tbody').innerHTML = rows.join('');
  $('#rodInfo').textContent = `${rod.items.length} items to midnight`;
  markRod();
}
function markRod() {
  const s = lastStatus; if (!s) return;
  const onId = s.on_air && s.on_air.id, nxId = s.next && s.next.id;
  document.querySelectorAll('#rodTbl tbody tr').forEach((tr) => {
    const on = tr.dataset.id === onId, nx = tr.dataset.id === nxId;
    tr.classList.toggle('onair', on); tr.classList.toggle('nextrow', nx);
    tr.querySelector('.mk').innerHTML = on ? '<span class="pill green">NOW</span>' : nx ? '<span class="pill blue">NEXT</span>' : '';
    const c = tr.querySelector('[data-start]'), dt = Number(c.dataset.start) - s.time;
    c.textContent = dt > 0 ? fmtD(dt) : '';
  });
}
async function takeNext() {
  try { const r = await post('/api/control/take_next');
    toast(r.returned_to_schedule ? 'Returned to schedule' : `Next item at ${fmtT(r.at)} (playlist moved ${r.slot_change > 0 ? '+' : ''}${r.slot_change.toFixed(0)} s)`);
    refreshOnAir(); setTimeout(refreshRod, 500); }
  catch (e) { toast('Take Next refused: ' + e.message); }
}
async function toggleHold() {
  const on = !(lastStatus && lastStatus.mode === 'hold');
  try { const r = await post('/api/control/hold', { on }); toast(r.ok === false ? r.error : on ? 'Holding: press Take Next to continue' : 'Hold released'); refreshOnAir(); }
  catch (e) { toast('Failed: ' + e.message); }
}
async function toggleRescue() {
  const on = !(lastStatus && lastStatus.mode === 'rescue');
  if (on && !confirm('Put the rescue content on air now?')) return;
  try { await post('/api/control/rescue', { on }); refreshOnAir(); } catch (e) { toast('Failed: ' + e.message); }
}
const fmtVideo = (vd) => vd && vd.codec ? `${(vd.codec || '').toUpperCase()} ${vd.width}x${vd.height}${String(vd.scan || '').startsWith('interlaced') ? 'i' : 'p'}${vd.fps ? +vd.fps.toFixed(2) : ''}` : '';
async function promote(region) {
  // the request goes through nginx to whichever region answers; ask that region's peer if needed
  const h = await api('/api/health');
  if (h.region === region) await post('/api/replica/promote');
  else toast('Stop the other region or use: curl -X POST http://automation-' + region.toLowerCase() + ':8000/api/replica/promote');
  refreshOnAir();
}

// ---------------- schedule
let  dayData = null, ticked = new Set(), lastTick = null, clip = null, pod = [];
api('/api/health').then((h) => { if (h.tz) window.chanTz = h.tz; }).catch(() => {});
async function loadDays() {
  const d = await api('/api/days');
  const sel = $('#daySel'), keep = sel.value;
  sel.innerHTML = d.days.filter((x) => x >= d.today).map((x) => `<option ${x === (keep || d.today) ? 'selected' : ''}>${x}</option>`).join('');
  sel.onchange = () => { ticked.clear(); selectedId = null; refreshSchedule(); };
}
function fillSelect(sel, opts) {  // keep the operator's pick across refreshes
  const keep = sel.value; sel.innerHTML = opts; if (keep && [...sel.options].some((o) => o.value === keep)) sel.value = keep;
}
async function loadMedia() {
  media = await api('/api/media');
  const ready = media.filter((m) => m.status === 'ready');
  fillSelect($('#insMedia'), ready.map((m) => `<option value="${m.id}">${esc(m.title)} (${m.kind}, ${fmtD(m.duration)})</option>`).join(''));
  fillSelect($('#podAd'), ready.filter((m) => m.kind === 'ad').map((m) => `<option value="${m.id}">${esc(m.title)} (${fmtD(m.duration)})</option>`).join(''));
  const bs = $('#bsMedia'), keep = bs.value;
  bs.innerHTML = '<option value="">Text slate</option>' + ready.filter((m) => ['slate', 'filler'].includes(m.kind))
    .map((m) => `<option value="${m.id}" ${m.id === keep ? 'selected' : ''}>Clip: ${esc(m.title)}</option>`).join('');
  renderPod();
}
const mediaTitle = (id) => (media.find((m) => m.id === id) || {}).title || id;
function renderPod() {
  const len = pod.reduce((a, id) => a + ((media.find((m) => m.id === id) || {}).duration || 0), 0);
  $('#podList').innerHTML = pod.length ? pod.map((id, i) => `<span class="chip">${esc(mediaTitle(id))}<button onclick="podDel(${i})" title="Remove">&times;</button></span>`).join('') + ` <span class="muted">${fmtD(len)}</span>`
    : '<span class="muted">empty pod: add the ads in airing order</span>';
}
function podAdd() { if (val('podAd')) { pod.push(val('podAd')); renderPod(); } }
function podDel(i) { pod.splice(i, 1); renderPod(); }
let dragging = false;
async function refreshSchedule(focusIds) {
  if (dragging) return;
  if (!$('#daySel').value) await loadDays();
  const day = $('#daySel').value; if (!day) return;
  const d = dayData = await api('/api/days/' + day), now = Date.now() / 1000;
  const ids = new Set(d.items.map((i) => i.id)); [...ticked].forEach((i) => ids.has(i) || ticked.delete(i));
  $('#btnUndo').textContent = `Undo${d.undo ? ' (' + d.undo + ')' : ''}`; $('#btnUndo').disabled = !d.undo;
  $('#dayInfo').textContent = `${d.items.length} items, ${fmtD(d.total)} scheduled of ${fmtD(d.day_length)}. Times are channel time (${d.tz}). Items on air or starting within 30 s are locked; ad breaks move as one block.`;
  $('#dayWarn').innerHTML = (d.warnings || []).map((w) => `<div class="chk c-${w.level}"><span class="dot d-${w.level}"></span> ${esc(w.text)}${w.id ? ` <a href="#" onclick="selectRow('${w.id}', true);return false">show</a>` : ''}</div>`).join('')
    || (d.items.length ? '<div class="chk c-ok small">Day ends exactly at midnight; every hard start is met</div>' : '');
  const rows = d.items.map((it) => {
    const end = it.start + it.slot, onair = it.start <= now && now < end, past = end <= now;
    const hs = it.hard_start !== undefined && it.hard_start !== null;
    const hsPill = hs ? `<span class="pill ${Math.abs(it.hard_start_delta) < 0.001 ? 'green' : it.hard_start_delta > 0 ? 'red' : 'amber'}" title="Hard start">&#9201; ${fmtClock(it.hard_start)}${Math.abs(it.hard_start_delta) < 0.001 ? '' : (it.hard_start_delta > 0 ? ' late ' : ' early ') + fmtD(Math.abs(it.hard_start_delta))}</span>` : '';
    const sig = [hsPill, it.break_duration ? `<span class="pill amber">SCTE-35 out ${it.break_duration}s</span>` : '',
      it.role === 'live' ? `<span class="pill red">live: ${esc(it.live_path)}</span>` : '',
      it.epg_title ? `<span class="pill" title="EPG title">EPG: ${esc(it.epg_title === '-' ? '(part of previous)' : it.epg_title)}</span>` : '',
      (it.event_skip || []).length ? `<span class="pill" title="Events skipped on this airing">${it.event_skip.length} event(s) off</span>` : ''].join('');
    const acts = it.locked ? '' : `<button onclick="mv('${it.id}','up')">&uarr;</button><button onclick="mv('${it.id}','down')">&darr;</button><button onclick="del('${it.id}')">&times;</button>`;
    return `<tr data-id="${it.id}" ${it.locked ? '' : 'draggable="true"'} class="${onair ? 'onair' : ''} ${past ? 'past' : ''} ${it.locked ? 'locked' : ''} ${selectedId === it.id ? 'sel' : ''} ${ticked.has(it.id) ? 'ticked' : ''}">
      <td class="tk">${it.locked ? '' : `<input type="checkbox" ${ticked.has(it.id) ? 'checked' : ''}>`}</td><td class="grip">${it.locked ? '' : '&#8942;&#8942;'}</td><td>${fmtT(it.start)}</td><td>${esc(it.title)}</td><td>${it.role}</td><td>${fmtD(it.slot)}</td><td>${sig}</td><td>${acts}</td></tr>`;
  });
  const tb = $('#grid tbody'); tb.innerHTML = rows.join('');
  const order = d.items.map((i) => i.id);
  tb.querySelectorAll('tr').forEach((tr) => {
    const cb = tr.querySelector('input[type=checkbox]');
    if (cb) cb.onclick = (e) => { e.stopPropagation(); tickRow(tr.dataset.id, cb.checked, e.shiftKey, order); };
    tr.onclick = (e) => { if (e.target.tagName === 'BUTTON' || e.target.tagName === 'INPUT') return; selectRow(tr.dataset.id); };
    tr.ondragstart = (e) => { dragging = true; tr.classList.add('dragging'); e.dataTransfer.setData('text/plain', JSON.stringify({ type: 'row', id: tr.dataset.id })); e.dataTransfer.effectAllowed = 'move'; };
    tr.ondragend = () => { dragging = false; tr.classList.remove('dragging'); };
    // drop target: "after this row" (dropping on the on-air row puts it first in the editable part)
    tr.ondragover = (e) => { if (tr.classList.contains('past') && !tr.classList.contains('onair')) return; e.preventDefault();
      tb.querySelectorAll('.dropafter').forEach((x) => x.classList.remove('dropafter')); tr.classList.add('dropafter'); };
    tr.ondragleave = () => tr.classList.remove('dropafter');
    tr.ondrop = (e) => { e.preventDefault(); dragging = false; tr.classList.remove('dropafter'); onDrop(JSON.parse(e.dataTransfer.getData('text/plain') || '{}'), tr.dataset.id); };
  });
  $('#tickAll').checked = false;
  $('#tickAll').onchange = (e) => { ticked.clear(); if (e.target.checked) d.items.filter((i) => !i.locked).forEach((i) => ticked.add(i.id)); refreshSchedule(); };
  updateSelInfo();
  if (focusIds && focusIds.length) { selectedId = focusIds[focusIds.length - 1]; scrollToRow(selectedId); renderItemPanel(true); }
  else {
    const on = tb.querySelector('tr.onair'); if (on && !refreshSchedule.scrolled) { on.scrollIntoView({ block: 'center' }); refreshSchedule.scrolled = true; }
    renderItemPanel(false);
  }
  renderLibPanel();
}
const fmtClock = (s) => { s = Math.round(s); return [Math.floor(s / 3600), Math.floor(s % 3600 / 60), s % 60].map((x) => String(x).padStart(2, '0')).join(':'); };
function scrollToRow(id) {
  const tr = document.querySelector(`#grid tr[data-id="${id}"]`);
  if (tr) { document.querySelectorAll('#grid tr.sel').forEach((x) => x.classList.remove('sel')); tr.classList.add('sel'); tr.scrollIntoView({ block: 'center' }); }
}
function selectRow(id, scroll) { selectedId = id; if (scroll) scrollToRow(id);
  document.querySelectorAll('#grid tbody tr').forEach((x) => x.classList.toggle('sel', x.dataset.id === id)); renderItemPanel(true); }
function tickRow(id, on, shift, order) {
  if (shift && lastTick && order.includes(lastTick)) {
    const [a, b] = [order.indexOf(lastTick), order.indexOf(id)].sort((x, y) => x - y);
    const locked = new Set(dayData.items.filter((i) => i.locked).map((i) => i.id));
    order.slice(a, b + 1).forEach((x) => { if (!locked.has(x)) on ? ticked.add(x) : ticked.delete(x); });
  } else on ? ticked.add(id) : ticked.delete(id);
  lastTick = id;
  document.querySelectorAll('#grid tbody tr').forEach((tr) => { const t = ticked.has(tr.dataset.id); tr.classList.toggle('ticked', t);
    const cb = tr.querySelector('input[type=checkbox]'); if (cb) cb.checked = t; });
  updateSelInfo();
}
function updateSelInfo() {
  const rows = dayData ? dayData.items.filter((i) => ticked.has(i.id)) : [];
  const len = rows.reduce((a, i) => a + i.slot, 0);
  $('#selInfo').textContent = (rows.length ? `${rows.length} ticked (${fmtD(len)})` : 'tick rows (shift-click for a range)') +
    (clip ? ` · clipboard: ${clip.ids.length} row(s) from ${clip.day}` : '');
}
function clearSel() { ticked.clear(); refreshSchedule(); }
async function onDrop(src, afterId) {
  if (src.type === 'row') { if (src.id !== afterId) await dayPost('reorder', { id: src.id, after_id: afterId }); }
  else if (src.type === 'media') await dayPost('insert', { after_id: afterId, media_id: src.id });
  else if (src.type === 'break') await insertBreak(afterId);
  else if (src.type === 'live') await insertLive(afterId);
}
function renderLibPanel() {
  const f = (val('libFilter') || '').toLowerCase(), k = val('libKind');
  $('#libList').innerHTML = media.filter((m) => m.status === 'ready' && (!k || m.kind === k) && (!f || m.title.toLowerCase().includes(f)))
    .map((m) => `<div class="dragitem" draggable="true" data-drag='${JSON.stringify({ type: 'media', id: m.id })}'>
      <img src="/api/media/${m.id}/poster" alt="" onerror="this.style.visibility='hidden'"><div>${esc(m.title)}<br><span class="muted">${m.kind}, ${fmtD(m.duration)}${(m.meta || {}).rescue ? ' &middot; rescue' : ''}</span></div></div>`).join('');
  $('#libBreakNote').textContent = pod.length ? `(${pod.length} ad pod, SCTE-35)` : '(pick ads in the pod first)';
  $('#libLiveNote').textContent = `(${val('liveTitle') || 'Live'}, ${val('livePathIns') || 'live1'}, ${val('liveLen')})`;
  document.querySelectorAll('#schedule .dragitem').forEach((el) => {
    el.ondragstart = (e) => { dragging = true; e.dataTransfer.setData('text/plain', el.dataset.drag); e.dataTransfer.effectAllowed = 'copy'; };
    el.ondragend = () => { dragging = false; };
  });
}
// every playlist change: show the answer, select and scroll to what was added, keep the pickers as they are
const dayPost = (op, body) => post(`/api/days/${$('#daySel').value}/${op}`, body)
  .then(async (r) => { await afterEdit(r); return r; }).catch((e) => { alert(e.message.replace(/^\d+ /, '').replace(/^\{"detail":"(.*)"\}$/, '$1')); });
function afterEdit(r) {
  if (r && r.skipped && r.skipped.length) toast(`${r.skipped.length} row(s) were on air or locked and were left alone`);
  if (r && r.late && r.late.length) alert('Cannot fix by filling (would start late):\n' + r.late.map((x) => `${x.title}: late by ${fmtD(x.late_by)}`).join('\n'));
  return refreshSchedule(r && r.inserted);
}
const mv = (id, dir) => dayPost('move', { id, dir });
const del = (id) => { const it = dayData.items.find((i) => i.id === id);
  if (confirm(`Delete "${it ? it.title : id}"${it && it.break_duration ? ' and its whole ad break' : ''}? (Undo can put it back)`)) dayPost('delete', { id }); };
const insertMedia = () => dayPost('insert', { after_id: selectedId, media_id: val('insMedia') });
const insertLive = (after) => dayPost('insert', { after_id: typeof after === 'string' ? after : selectedId,
  live: { title: val('liveTitle') || 'Live', path: val('livePathIns') || 'live1', seconds: val('liveLen') } });
const insertBreak = (after) => { if (!pod.length) return alert('Add the ads for this break to the pod first (Ad break row)');
  return dayPost('insert', { after_id: typeof after === 'string' ? after : selectedId, break: { ad_ids: pod } }); };
const regen = () => confirm('Replace everything after the on-air item with the template?') && dayPost('regenerate');
const undo = () => dayPost('undo');
const tickedIds = () => dayData.items.filter((i) => ticked.has(i.id)).map((i) => i.id);
function copySel() { const ids = tickedIds(); if (!ids.length) return toast('Tick the rows to copy first');
  clip = { day: $('#daySel').value, ids }; updateSelInfo(); toast(`Copied ${ids.length} row(s). Select a row (on any day) and press Paste.`); }
function pasteSel() { if (!clip) return toast('Copy some rows first');
  return dayPost('paste', { ids: clip.ids, from_day: clip.day, after_id: selectedId, times: Number(val('pasteTimes')) || 1 }); }
function delSel() { const ids = tickedIds(); if (!ids.length) return toast('Tick the rows to delete first');
  if (confirm(`Delete ${ids.length} ticked row(s)? A ticked SCTE-35 cue-out row deletes its whole break. (Undo can put them back)`))
    return dayPost('delete_many', { ids }).then((r) => { ticked.clear(); return r; }); }
function repeatSel() { const ids = tickedIds(); if (!ids.length) return toast('Tick the block to repeat first');
  return dayPost('repeat', { ids, until: val('untilT'), fill: $('#repeatFill').checked }).then((r) => r && toast(`Repeated ${r.repeated} time(s)${r.gap ? `; ${fmtD(r.gap)} left before ${val('untilT')}` : ''}`)); }
const fillTo = () => dayPost('fill', { after_id: selectedId, until: val('untilT') });
const fixHard = () => dayPost('fix_hard_starts').then((r) => r && toast(`${r.fixed.length} row(s) now start on their hard start`));
// ---- one airing: edit panel
async function renderItemPanel(force) {
  const p = $('#itemPanel');
  if (!force && p.contains(document.activeElement)) return;  // do not clobber edits in progress
  const it = dayData && dayData.items.find((i) => i.id === selectedId);
  if (!it) { if (force || p.dataset.id) { p.dataset.id = ''; p.innerHTML = '<span class="muted">Select a row to edit it: title, EPG title, hard start, live length, the ads in a break, and the secondary events on that airing.</span>'; } return; }
  const sig = JSON.stringify([it, dayData.undo]);
  if (!force && p.dataset.sig === sig) return;
  p.dataset.id = it.id; p.dataset.sig = sig;
  const brk = it.break_id ? dayData.items.filter((i) => i.break_id === it.break_id) : [];
  const dis = it.locked ? 'disabled' : '';
  let evs = { events: [] };
  try { evs = await api(`/api/days/${$('#daySel').value}/item_events?id=${it.id}`); } catch (e) { /* not on a flattened day */ }
  const grp = { clip: 'every airing of this clip', live: 'every live window on this input', livetitle: 'every live window with this title', item: 'this airing only' };
  p.innerHTML = `<h3>${esc(it.title)} <span class="pill">${it.role}</span></h3>
    <div class="small muted">${fmtT(it.start)} to ${fmtT(it.start + it.slot)} (${fmtD(it.slot)})${it.locked ? ' · locked (on air or about to start)' : ''}</div>
    <div class="kv" style="margin-top:6px">
      <div class="muted">Title</div><div><input id="ipTitle" value="${esc(it.title)}" size="26" ${dis}></div>
      <div class="muted">EPG title</div><div><input id="ipEpg" value="${esc(it.epg_title || '')}" size="26" placeholder="same as title" ${dis} title="Rows next to each other with the same EPG title are one EPG programme. Use - to make this row part of the programme before it."></div>
      <div class="muted">Hard start</div><div><input id="ipHard" value="${it.hard_start != null ? fmtClock(it.hard_start) : ''}" size="8" placeholder="HH:MM:SS" ${dis}> <span class="small muted">channel time</span></div>
      ${it.kind === 'live' ? `<div class="muted">Live input</div><div><input id="ipPath" value="${esc(it.live_path)}" size="8" ${dis}></div>
      <div class="muted">Length</div><div><input id="ipLen" value="${fmtClock(it.duration)}" size="8" ${dis}></div>` : ''}
    </div>
    <div class="row"><button onclick="saveItem()" ${dis}>Save</button>${ticked.size > 1 ? `<button onclick="epgForTicked()" ${dis} title="Give every ticked row this EPG title">EPG title to ticked</button>` : ''}</div>
    ${brk.length ? `<h4>Ad break pod <span class="small muted">SCTE-35 ${brk[0].break_duration}s</span></h4>
      <div id="ipPod">${brk.filter((b) => b.role !== 'slate').map((b) => `<div class="row small" data-ad="${b.media_id}">${esc(b.title)} <span class="muted">${fmtD(b.duration)}</span>
        ${dis ? '' : `<button onclick="podMove(this,-1)">&uarr;</button><button onclick="podMove(this,1)">&darr;</button><button onclick="this.parentNode.remove()">&times;</button>`}</div>`).join('')}</div>
      ${brk.some((b) => b.role === 'slate') ? '<div class="small muted">plus a slate tail to the 2 s grid</div>' : ''}
      ${dis ? '' : `<div class="row"><select id="ipPodAd">${$('#podAd').innerHTML}</select><button onclick="podEdAdd()">Add</button><button onclick="savePod()">Save pod</button></div>`}` : ''}
    <h4>Secondary events on this airing</h4>
    ${evs.events.length ? evs.events.map((e) => `<div class="row small"><label><input type="checkbox" data-ev="${e.id}" ${e.skipped ? '' : 'checked'} ${dis}> ${esc(e.name || e.type)}</label>
      <span class="pill t-${e.type}">${e.type}</span><span class="muted">${grp[e.group] || grp.clip}${e.start != null ? ', ' + fmtT(e.start) + ' to ' + fmtT(e.stop) : ''}${e.enabled === false ? ', disabled' : ''}</span></div>`).join('')
      + (dis ? '' : '<div class="small muted">Untick to skip an event on this airing only, then Save.</div>') : '<div class="small muted">None</div>'}
    <div class="row"><button onclick="eventsFor('item:${it.id}')">Add event for this airing</button>
      ${it.kind === 'live' ? `<button data-asset="livetitle:${esc(it.title)}" onclick="eventsFor(this.dataset.asset)">Events for every "${esc(it.title)}"</button>` : it.media_id ? `<button data-asset="${esc(it.media_id)}" onclick="eventsFor(this.dataset.asset)">Events for this clip</button>` : ''}</div>`;
}
function podMove(btn, d) { const r = btn.parentNode, s = d < 0 ? r.previousElementSibling : r.nextElementSibling; if (!s) return;
  d < 0 ? r.parentNode.insertBefore(r, s) : r.parentNode.insertBefore(s, r); }
function podEdAdd() { const id = val('ipPodAd'); const m = media.find((x) => x.id === id); if (!m) return;
  $('#ipPod').insertAdjacentHTML('beforeend', `<div class="row small" data-ad="${id}">${esc(m.title)} <span class="muted">${fmtD(m.duration)}</span><button onclick="podMove(this,-1)">&uarr;</button><button onclick="podMove(this,1)">&darr;</button><button onclick="this.parentNode.remove()">&times;</button></div>`); }
function savePod() { const ads = [...document.querySelectorAll('#ipPod [data-ad]')].map((x) => x.dataset.ad);
  if (!ads.length) return alert('A break needs at least one ad; delete the break instead');
  return dayPost('break', { id: selectedId, ad_ids: ads }).then((r) => r && toast('Pod saved; the break was re-laid')); }
function saveItem() {
  const it = dayData.items.find((i) => i.id === selectedId); if (!it) return;
  const body = { id: it.id, title: val('ipTitle'), epg_title: val('ipEpg'), hard_start: val('ipHard') || null,
    event_skip: [...document.querySelectorAll('#itemPanel [data-ev]')].filter((x) => !x.checked).map((x) => x.dataset.ev) };
  if (it.kind === 'live') { body.live_path = val('ipPath'); body.seconds = val('ipLen'); }
  return dayPost('update_item', body).then((r) => r && toast('Saved'));
}
const epgForTicked = () => dayPost('set_many', { ids: tickedIds(), epg_title: val('ipEpg') });
function eventsFor(assetId) {
  pendingEvAsset = assetId;
  document.querySelector('#tabs button[data-tab="events"]').click();
}
function toggleCopy() {
  const p = $('#copyPanel'), from = $('#daySel').value;
  if (!p.classList.contains('hidden')) { p.classList.add('hidden'); return; }
  const base = new Date(from + 'T12:00:00'), today = new Date().toLocaleDateString('en-CA');
  const opts = [];
  for (let k = -1; k <= 14; k++) { const d = new Date(base); d.setDate(d.getDate() + k); const iso = d.toLocaleDateString('en-CA');
    if (iso !== from && iso >= today) opts.push(iso); }
  p.innerHTML = `<div class="small">Copy <b>${from}</b> onto: (replaces those days; for today only the part after the on-air item)</div>
    <div class="row wrap">${opts.map((d) => `<label class="small"><input type="checkbox" value="${d}"> ${new Date(d + 'T12:00:00').toLocaleDateString([], { weekday: 'short', month: 'short', day: 'numeric' })}</label>`).join('')}</div>
    <div class="row"><button onclick="doCopy()">Copy</button><button onclick="toggleCopy()">Cancel</button></div>`;
  p.classList.remove('hidden');
}
async function doCopy() {
  const to = [...document.querySelectorAll('#copyPanel input:checked')].map((x) => x.value);
  if (!to.length) return toast('Pick at least one day');
  if (!confirm(`Replace the playlist on ${to.join(', ')} with ${$('#daySel').value}?`)) return;
  try { const r = await post(`/api/days/${$('#daySel').value}/copy`, { to }); $('#copyPanel').classList.add('hidden');
    alert('Copied to ' + r.copied_to.join(', ')); await loadDays(); }
  catch (e) { alert(e.message); }
}

// ---------------- library
let mdSel = null;
async function refreshMedia() {
  await loadMedia();
  $('#mediaTbl tbody').innerHTML = media.map((m) => { const mt = m.meta || {}, vd = mt.video || {}, at = mt.audio_tracks || [];
    const sf = mt.side_files || [], cc = sf.some((x) => x.kind.startsWith('captions')) || mt.embedded_captions;
    return `<tr data-id="${m.id}" class="${mdSel === m.id ? 'sel' : ''}"><td>${mt.poster ? `<img class="thumb" src="/api/media/${m.id}/poster" alt="">` : ''}</td><td>${esc(m.title)}</td><td>${m.kind}</td><td>${fmtD(m.duration)}</td>
    <td class="small">${esc(fmtVideo(vd))}</td><td class="small">${at.length ? at.length + ' (' + at.map((t) => esc(t.language)).join(', ') + ')' : ''}</td>
    <td>${cc ? '<span class="pill blue">CC</span>' : ''}</td><td>${sf.length || ''}</td>
    <td><input type="checkbox" ${mt.rescue ? 'checked' : ''} ${m.status === 'ready' ? '' : 'disabled'} onclick="event.stopPropagation()" onchange="setRescue('${m.id}', this.checked)" title="Rescue content: airs on a playlist hole or a playout fault"></td>
    <td>${m.status === 'ready' ? '<span class="pill green">ready</span>' : `<span class="pill amber">${m.status}</span>`}</td></tr>`; }).join('');
  $('#mediaTbl tbody').querySelectorAll('tr').forEach((tr) => tr.onclick = () => showMedia(tr.dataset.id));
  if (mdSel) showMedia(mdSel, true);
}
async function setRescue(id, on) { try { await api('/api/media/' + id, { method: 'PUT', body: JSON.stringify({ rescue: on }) }); toast(on ? 'Flagged as rescue content' : 'Rescue flag removed'); refreshMedia(); } catch (e) { alert(e.message); } }
async function showMedia(id, quiet) {
  if (quiet && document.activeElement && $('#mdPanel').contains(document.activeElement)) return;  // do not clobber edits
  mdSel = id;
  document.querySelectorAll('#mediaTbl tbody tr').forEach((x) => x.classList.toggle('sel', x.dataset.id === id));
  let m; try { m = await api('/api/media/' + id); } catch (e) { $('#mdPanel').innerHTML = '<span class="muted">Not found</span>'; return; }
  const sig = JSON.stringify(m);
  if (quiet && sig === showMedia.last) return;
  showMedia.last = sig;
  const mt = m.meta || {}, vd = mt.video || {}, src = mt.source || {}, sv = src.video || {};
  const kv = (o) => `<div class="kv">${o.filter(([, v]) => v !== undefined && v !== null && v !== '').map(([k, v]) => `<div class="muted">${k}</div><div>${esc(v)}</div>`).join('')}</div>`;
  const caps = (mt.side_files || []).filter((f) => f.kind.startsWith('captions'));
  $('#mdPanel').innerHTML = `
    ${mt.poster ? `<img class="poster" src="/api/media/${m.id}/poster?${Date.now() / 60000 | 0}" alt="">` : ''}
    <div class="row wrap"><input id="mdTitle" value="${esc(m.title)}" size="26"><select id="mdKind">${['program', 'ad', 'filler', 'slate'].map((k) => `<option ${k === m.kind ? 'selected' : ''}>${k}</option>`).join('')}</select></div>
    <div class="row"><label><input type="checkbox" id="mdRescue" ${mt.rescue ? 'checked' : ''} ${m.status === 'ready' ? '' : 'disabled'}> Rescue content</label>
      <span class="small muted">airs on a playlist hole, a playout fault, or Rescue now</span></div>
    <div class="row"><label title="Off: automatic fill and the day template leave this clip out (test clips, one-off items)"><input type="checkbox" id="mdAutoFill" ${mt.no_fill ? '' : 'checked'}> Use in automatic fill</label>
      <span class="small muted">fill to time, template days and regenerate</span></div>
    <h4>Video</h4>${kv([['House format', fmtVideo(vd)], ['Codec', [vd.codec, vd.profile].filter(Boolean).join(' ')], ['Scan', vd.scan], ['Aspect', vd.aspect], ['Pixel format', vd.pix_fmt],
      ['Duration', `${fmtD(m.duration)} (${Math.round(m.duration * (vd.fps || 25))} frames)`], ['File size', mt.size ? (mt.size / 1e6).toFixed(1) + ' MB' : ''], ['Source', sv.codec ? `${fmtVideo(sv)} (${esc(src.container || '')})` : '']])}
    <h4>Audio tracks</h4>
    <table><thead><tr><th>#</th><th>Codec</th><th>Ch</th><th>Language</th><th>Label</th></tr></thead><tbody>
      ${(mt.audio_tracks || []).map((t) => `<tr><td>${t.index + 1}</td><td>${esc(t.codec)}</td><td>${t.channels} ${esc(t.layout || '')}</td>
        <td><input data-at="${t.index}" data-f="language" value="${esc(t.language)}" size="3"></td><td><input data-at="${t.index}" data-f="label" value="${esc(t.label)}" size="12"></td></tr>`).join('') || '<tr><td colspan="5" class="muted">none</td></tr>'}
    </tbody></table>
    <div class="row"><button onclick="saveMedia('${m.id}')">Save details</button></div>
    <h4>Closed captions</h4>
    <div class="small">${mt.embedded_captions ? 'Embedded CEA-608/708 in the source. ' : ''}${esc(mt.caption_note || '')}</div>
    ${caps.map((f) => `<div class="small chk ${f.errors && f.errors.length ? 'c-fail' : 'c-ok'}"><b>${esc(f.name)}</b> ${f.kind === 'captions_scc' ? `SCC, ${f.captions} caption lines, ${esc(f.first_tc || '')} to ${esc(f.last_tc || '')}${f.drop_frame ? ' (drop-frame)' : ''}` : esc(f.kind)}
      ${(f.errors || []).map((x) => `<div>${esc(x)}</div>`).join('')}</div>`).join('') || (mt.embedded_captions ? '' : '<div class="small muted">No captions. Attach an SCC sidecar below.</div>')}
    <h4>Side files</h4>
    ${(mt.side_files || []).map((f) => `<div class="row small"><span class="pill">${esc(f.kind)}</span><a href="/api/media/${m.id}/sidefile/${encodeURIComponent(f.name)}">${esc(f.name)}</a>
      <span class="muted">${(f.size / 1024).toFixed(1)} KB</span><button onclick="delSide('${m.id}', ${JSON.stringify(f.name).replace(/"/g, '&quot;')})">&times;</button></div>`).join('') || '<div class="small muted">None</div>'}
    <form id="sideForm" class="row wrap"><input type="file" name="file" required><select name="kind"><option value="">auto</option><option value="captions_scc">SCC captions</option><option value="captions_other">other captions</option><option value="artwork">artwork</option><option value="document">document</option><option value="other">other</option></select><button type="submit">Attach</button></form>
    <h4>QC</h4><div class="small muted">${esc(m.notes || '')}</div>
    <div class="small muted">Id ${m.id}</div>
    <div class="row"><button class="danger" onclick="delMedia('${m.id}')">Delete from library</button></div>`;
  $('#sideForm').onsubmit = async (e) => { e.preventDefault();
    const r = await fetch(`/api/media/${m.id}/sidefile`, { method: 'POST', body: new FormData(e.target) });
    if (!r.ok) alert(await r.text()); refreshMedia(); };
}
async function saveMedia(id) {
  const tracks = {};
  document.querySelectorAll('#mdPanel [data-at]').forEach((el) => { (tracks[el.dataset.at] ||= { index: Number(el.dataset.at) })[el.dataset.f] = el.value; });
  try { await api('/api/media/' + id, { method: 'PUT', body: JSON.stringify({ title: val('mdTitle'), kind: val('mdKind'), rescue: $('#mdRescue').checked, auto_fill: $('#mdAutoFill').checked, audio_tracks: Object.values(tracks) }) });
    toast('Saved'); document.activeElement.blur(); refreshMedia(); } catch (e) { alert(e.message); }
}
async function delSide(id, name) { if (confirm('Remove ' + name + '?')) { await api(`/api/media/${id}/sidefile/${encodeURIComponent(name)}`, { method: 'DELETE' }); refreshMedia(); } }
async function delMedia(id) { if (confirm('Delete from library? Scheduled items will play rescue content.')) { await api('/api/media/' + id, { method: 'DELETE' }); mdSel = null; $('#mdPanel').innerHTML = ''; refreshMedia(); } }
$('#upForm').onsubmit = async (e) => {
  e.preventDefault(); $('#upMsg').textContent = 'Uploading...';
  const r = await fetch('/api/media/upload', { method: 'POST', body: new FormData(e.target) });
  $('#upMsg').textContent = r.ok ? 'Uploaded; ingesting to house format (720p25 H.264/AAC, all audio tracks kept)...' : 'Upload failed: ' + await r.text();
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
  $('#alarms').innerHTML = s.alarms.length ? s.alarms.map((a) => `<div class="alarm">${esc(a)}</div>`).join('') +
    (s.alarms.some((a) => a.includes('continuity errors')) ? '<button onclick="ackAlarms()">Acknowledge continuity errors</button>' : '')
    : '<div class="ok">All checks passing</div>';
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

async function ackAlarms() { try { await post('/monitor/ack'); refreshStatus(); } catch (e) { toast('Failed: ' + e.message); } }

async function refresh() {
  try {
    if (current === 'onair') { await refreshOnAir(); if (!refresh.rodAt || Date.now() - refresh.rodAt > 5000) { refresh.rodAt = Date.now(); refreshRod().catch(console.warn); } }
    if (current === 'schedule') { await loadMedia(); await refreshSchedule(); }
    if (current === 'media') await refreshMedia();
    if (current === 'events') await refreshEvents();
    if (current === 'asrun') await refreshAsrun();
    if (current === 'epg') await refreshEpg();
    await refreshStatus();
  } catch (e) { console.warn(e); }
}
setInterval(() => { $('#clock').textContent = new Date().toLocaleTimeString([], { hour12: false, timeZone: window.chanTz || undefined }) + (window.chanTz ? ' ' + window.chanTz.split('/').pop().replace('_', ' ') : ''); }, 250);
setInterval(() => { if (current === 'onair' || current === 'status') refresh(); }, 1000);
setInterval(() => { if (current === 'schedule' || current === 'asrun' || current === 'media') refresh(); }, 5000);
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
let evView = null, pendingEvAsset = null, evAssets = [];
const TYPE_PARAMS = {
  scte35_break: [['command', ['splice_insert', 'time_signal']], ['segmentation', ['provider_po', 'distributor_po', 'break', 'provider_ad']]],
  logo: [['mode', ['on', 'off']]],
  lower_third: [['title', ''], ['subtitle', ''], ['fade_in', '0.5'], ['fade_out', '0.5'], ['z', '40']],
  countdown: [['label', 'Back in'], ['fade_in', '0.3'], ['fade_out', '0.3'], ['z', '30']],
  fullscreen: [['title', ''], ['subtitle', ''], ['fade_in', '0.5'], ['fade_out', '0.5'], ['z', '60']],
};
async function refreshEvents() {
  const sel = $('#evAsset');
  if (pendingEvAsset) { sel.dataset.want = pendingEvAsset; pendingEvAsset = null; }
  const keep = sel.dataset.want || sel.value; sel.dataset.want = '';
  evAssets = (await api('/api/event_assets')).assets;
  const opt = (a) => `<option value="${esc(a.id)}" ${a.id === keep ? 'selected' : ''}>${esc(a.title)}${a.kind ? ` (${a.kind})` : ''}</option>`;
  const grp = (g, label) => { const xs = evAssets.filter((a) => a.group === g); return xs.length ? `<optgroup label="${label}">${xs.map(opt).join('')}</optgroup>` : ''; };
  let extra = '';
  if (keep && keep.startsWith('item:') && !evAssets.some((a) => a.id === keep)) extra = `<optgroup label="One airing"><option value="${esc(keep)}" selected>This airing only (${esc(keep.slice(5))})</option></optgroup>`;
  sel.innerHTML = extra + grp('clip', 'Clips (every airing)') + grp('live', 'Live inputs (every window)') + grp('livetitle', 'Live programmes (every window with this title)') + grp('orphan', 'Events left on deleted airings (never run)');
  evView = await api('/api/events?asset_id=' + encodeURIComponent(sel.value));
  const v = evView, F = v.fps;
  $('#evHead').textContent = v.asset_id.startsWith('item:') ? `${v.title}: these events run on this one airing only, on top of the clip's or live programme's own events.`
    : v.live ? `Live primary: no media end. On air, "asset end" = end of each scheduled live window; ${v.calc_note}.`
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
  const total = v.calc_frames || v.frames || 3600 * F, pct = (f) => Math.max(0, Math.min(100, f / total * 100));
  const lanes = {}; let lane = 0;
  const bars = v.events.filter((e) => e.calc).map((e) => {
    const res = (v.types[e.type] || {}).resource; if (!(res in lanes)) lanes[res] = lane++;
    const l = pct(e.calc.start_frames), w = Math.max(0.4, pct(e.calc.stop_frames) - l);
    const cue = e.type === 'scte35_break' ? `<div class="cue" style="left:${l}%" title="SCTE-35 out ${e.calc.start}"></div><div class="cue" style="left:${pct(e.calc.stop_frames)}%" title="SCTE-35 in ${e.calc.stop}"></div>` : '';
    return `<div class="ev t-${e.type}" style="left:${l}%;width:${w}%;top:${6 + lanes[res] * 16}px;${e.enabled === false ? 'opacity:.35' : ''}" title="${esc(e.name)} ${e.calc.start} to ${e.calc.stop}">${esc(e.name)}</div>${cue}`;
  }).join('');
  const mks = v.markers.map((m) => `<div class="mk" style="left:${pct(m.frames)}%"><span>${esc(m.name)}</span></div>`).join('');
  $('#evTimeline').innerHTML = `<div class="tl">${mks}${bars}<span class="axis" style="left:3px">00:00:00:00</span><span class="axis" style="right:3px">${v.duration_tc || fmtD((v.calc_frames || 3600 * F) / F) + ' (live preview)'}</span></div>`;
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
function resetEventForm() {  // back to a clean new event: every field, not just the name
  $('#evId').value = ''; $('#evName').value = ''; $('#evFormTitle').textContent = 'New event';
  if ($('#evType').options.length) $('#evType').selectedIndex = 0;
  $('#evSRef').value = 'asset_start'; $('#evERef').value = 'asset_start';
  $('#evSOff').value = '+00:00:10:00'; $('#evEOff').value = '+00:00:20:00'; $('#evPrio').value = '';
  $('#evLate').value = 'execute'; $('#evLead').value = '4s'; $('#evEnabled').checked = true;
  evTypeChanged(); refIds(); previewEvent();
}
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
async function delEvent(id) {
  // name the events timed from this one: they lose their reference and stop running
  const all = (evView || {}).events || [], me = all.find((e) => e.id === id) || {};
  const deps = all.filter((e) => e.id !== id && [e.start_ref, e.stop_ref].some((r) => r && r.event_id === id)).map((e) => e.name || 'unnamed');
  const msg = `Delete the event "${me.name || 'unnamed'}"?` + (deps.length ? '\n\nThese events are timed from it and will become invalid (they will not run until you pick another reference):\n- ' + deps.join('\n- ') : '');
  if (confirm(msg)) { await api('/api/events/' + id, { method: 'DELETE' }); refreshEvents(); }
}
async function putMarkers(list) { await api('/api/markers/' + encodeURIComponent(val('evAsset')), { method: 'PUT', body: JSON.stringify({ markers: list }) }); refreshEvents(); }
async function addMarker() {
  try { await putMarkers(evView.markers.map(({ id, name, tc }) => ({ id, name, tc })).concat([{ name: val('mkName') || 'marker', tc: val('mkTc') }]));
    $('#mkName').value = ''; $('#mkTc').value = ''; $('#mkName').focus(); }
  catch (e) { toast('Failed: ' + e.message); }
}
async function delMarker(i) { await putMarkers(evView.markers.filter((_, k) => k !== i).map(({ id, name, tc }) => ({ id, name, tc }))); }
