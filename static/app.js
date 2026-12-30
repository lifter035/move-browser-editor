'use strict';
const $ = id => document.getElementById(id);
const COLORS = ['#f0a03c', '#5fb8e6', '#c58af0', '#7fcf7a'];
const NAMES = ['C', 'C♯', 'D', 'D♯', 'E', 'F', 'F♯', 'G', 'G♯', 'A', 'A♯', 'B'];
// The Move's scales, as semitones above the root.
const SCALES = {
  'Major': [0, 2, 4, 5, 7, 9, 11], 'Minor': [0, 2, 3, 5, 7, 8, 10], 'Dorian': [0, 2, 3, 5, 7, 9, 10],
  'Mixolydian': [0, 2, 4, 5, 7, 9, 10], 'Lydian': [0, 2, 4, 6, 7, 9, 11], 'Phrygian': [0, 1, 3, 5, 7, 8, 10],
  'Locrian': [0, 1, 3, 5, 6, 8, 10], 'Whole Tone': [0, 2, 4, 6, 8, 10], 'Half-whole Dim.': [0, 1, 3, 4, 6, 7, 9, 10],
  'Whole-half Dim.': [0, 2, 3, 5, 6, 8, 9, 11], 'Minor Blues': [0, 3, 5, 6, 7, 10], 'Minor Pentatonic': [0, 3, 5, 7, 10],
  'Major Pentatonic': [0, 2, 4, 7, 9], 'Harmonic Minor': [0, 2, 3, 5, 7, 8, 11], 'Harmonic Major': [0, 2, 4, 5, 7, 8, 11],
  'Dorian #4': [0, 2, 3, 6, 7, 9, 10], 'Phrygian Dominant': [0, 1, 4, 5, 7, 8, 10], 'Melodic Minor': [0, 2, 3, 5, 7, 9, 11],
  'Lydian Augmented': [0, 2, 4, 6, 8, 9, 11], 'Lydian Dominant': [0, 2, 4, 6, 7, 9, 10], 'Super Locrian': [0, 1, 3, 4, 6, 8, 10],
  '8-Tone Spanish': [0, 1, 3, 4, 5, 6, 8, 10], 'Bhairav': [0, 1, 4, 5, 7, 8, 11], 'Hungarian Minor': [0, 2, 3, 6, 7, 8, 11],
  'Hirajoshi': [0, 2, 3, 7, 8], 'In-Sen': [0, 1, 5, 7, 10], 'Iwato': [0, 1, 5, 6, 10],
  'Kumoi': [0, 2, 3, 7, 9], 'Pelog Selisir': [0, 1, 3, 7, 8], 'Pelog Tembung': [0, 1, 5, 7, 8],
  'Messiaen 3': [0, 2, 3, 4, 6, 7, 8, 10, 11], 'Messiaen 4': [0, 1, 2, 5, 6, 7, 8, 11], 'Messiaen 5': [0, 1, 5, 6, 7, 11],
  'Messiaen 6': [0, 2, 4, 5, 6, 8, 10, 11], 'Messiaen 7': [0, 1, 2, 3, 5, 6, 7, 8, 9, 11],
};
const RULER = 20, VEL = 84, EPS = 1e-6, FONT = '11px system-ui';
let KEY = 128; // width of the names on the left, see buildRows
let sets = [], set = null, clips = [], orig = [], cur = null, sel = new Set(), undo = [], redo = [];
let rows = [], rowOf = new Map(), rh = 15, drum = false, drag = null, busy = false, lastV = 100;

// ---- server
async function api(path, body) {
  let r;
  try {
    r = await fetch(path, body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...body, client: CLIENT }) });
  } catch { throw new Error('The editor server is not running. Start it again with python3 server.py.'); }
  const j = await r.json();
  if (!r.ok) throw new Error(j.error);
  return j;
}
let refusal = false; // what the banner refuses at the moment, so that it goes away once that works: true for a note outside the scale
function banner(text, err) { refusal = false; $('banner').textContent = $('banner').title = text || ''; $('banner').className = !text ? 'empty' : err ? 'err' : ''; } // keeps its height, so the grid never moves under the pointer
async function run(fn) {
  if (busy) return;
  busy = true; status();
  try { await fn(); } catch (e) { banner(e.message, true); } finally { busy = false; status(); }
}
const refused = k => { const t = (BLOCKED[k] || (/ /.test(k) ? () => k.replace(/\.$/, '') : BLOCKED.failed))(); return t[0].toUpperCase() + t.slice(1) + '.'; };
async function refreshSets() {
  sets = (await api('/api/sets')).sort((a, b) => (a.index ?? 999) - (b.index ?? 999));
  if (set) { const s = sets.find(x => x.id === set.id); if (s && s.open !== set.open) { set.open = s.open; if (!s.open && stepping) leaveSteps(); if (s.open) connect(); notice(); if (cur) selectClip(cur, true); } }
  drawSets(); status();
}
function notice() {
  if (set.open) banner(tp.link !== false ? 'This set is open on the Move. What you change here happens there right away, and the other way round.'
    : 'Without the Editor Link module in this set, only adding and removing drum hits is live. Load it in a Master FX slot for the rest.');
  else if (set.cloud === 'synced') banner('This set is synced with Ableton Cloud. How the cloud treats outside edits is untested.');
  else banner('');
}
function show(data) {
  set = data; clips = data.tracks.map(t => t.slots.map((c, i) => c && { ...c, source: i }));
  orig = clips.map(t => t.map(c => JSON.stringify(c)));
  undo = []; redo = []; sel.clear();
  if (!cur || !clips[cur[0]]?.[cur[1]]?.notes) cur = anyClip();
  title();
  const b = $('backups'); b.replaceChildren(new Option(set.backups.length ? 'Restore backup…' : 'No backups yet', ''));
  for (const n of set.backups) b.add(new Option(n.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d).*/, '$1-$2-$3 $4:$5:$6'), n));
  b.disabled = !set.backups.length;
  $('top').hidden = false; $('empty').hidden = true;
  touched.clear(); awaiting.clear(); liveClip = lastClip; stepping = placing = false; copied = null;
  attached = set.open; if (set.open) { auto = true; connect(); }
  behind = null; solos = new Map(); $('tracks').hidden = false; drawMix(); listBehind();
  notice(); drawSets(); selectClip(cur);
}
// The clip to show when there is no better idea: one the Move is on, if there is one.
function anyClip() {
  const all = []; clips.forEach((t, i) => t.forEach((c, j) => { if (c?.notes) all.push([i, j]); }));
  const on = set.open && live() ? all.filter(([i, j]) => tp.now[i] === j) : [];
  return on.find(([i]) => i === tp.track) || on[0] || all[0] || null;
}
const isDirty = (t, s) => JSON.stringify(clips[t][s]) !== orig[t][s] && !(clips[t][s] === null && orig[t][s] === 'null');
function dirtyList() { const o = []; clips.forEach((t, i) => t.forEach((c, j) => { if (isDirty(i, j)) o.push([i, j]); })); return o; }
const leave = () => !dirtyList().length || confirm('Discard your unsaved changes to this set?');
function save() {
  run(async () => {
    const d = dirtyList();
    if (!d.length) return;
    banner('Backing up and saving…');
    const edits = d.map(([track, slot]) => { const c = clips[track][slot]; return { track, slot, source: c.source, notes: c.notes, loopStart: c.loopStart, loopEnd: c.loopEnd }; });
    show(await api(`/api/sets/${set.id}/save`, { sha: set.sha, edits }));
    banner('Saved. Open the set on your Move to hear it.');
  });
}

// ---- chrome
// The colours of the Set Overview's pads, close to how they look on the Move.
const PADS = ['#ff3b30', '#ff5f2e', '#ff8a1e', '#dcb98a', '#ffe98a', '#d1a13b', '#ffd91a', '#f4f01e', '#b9ee2b', '#7fae5a', '#3be84a', '#23cf8a', '#5aa99a',
  '#25d3c4', '#2cc5e0', '#2f9bf5', '#3c63f0', '#6a55f2', '#8f62ee', '#a94bf5', '#e03fe0', '#b45bc9', '#ff4fb8', '#f0718f', '#ff7ac0', '#f0a0e6'];
const padColor = s => PADS[+s.color] || '#9b9fa5';
function drawSets() {
  if ($('sets').querySelector('input')) return; // a name is being typed
  const find = $('find').value.trim().toLowerCase(), found = sets.filter(s => s.name.toLowerCase().includes(find));
  $('sets').replaceChildren(...found.map(s => {
    const row = document.createElement('div'), b = document.createElement('button'), n = document.createElement('span'), dot = document.createElement('i');
    dot.style.setProperty('--c', padColor(s)); n.textContent = s.name; b.append(dot, n); b.setAttribute('aria-current', String(set?.id === s.id)); row.className = set?.id === s.id ? 'on' : '';
    if (s.open) { const m = document.createElement('small'); m.textContent = 'open'; b.append(m); }
    b.title = `${s.name}. ` + (s.open ? 'Open on the Move' : 'Open this set on the Move'); b.onclick = () => openSet(s);
    const small = (sign, what, does, off) => { const x = document.createElement('button'); x.className = 'pen'; x.textContent = sign; x.title = off || what; x.disabled = !!off; x.setAttribute('aria-label', `${what} ${s.name}`); x.onclick = does; return x; };
    const cloud = s.cloud && s.cloud !== 'notSynced';
    row.append(b, small('✎', 'Rename', () => rename(s, row)), small('⧉', 'Duplicate', () => duplicateSet(s)),
      small('×', 'Delete', () => deleteSet(s), s.open ? 'The open set can’t be deleted. Open another one first' : cloud ? 'Synced with Ableton Cloud: delete it on the Move or in Move Manager' : '')); return row;
  }));
  if (!found.length && sets.length) { const none = document.createElement('p'); none.textContent = 'No set has that in its name.'; $('sets').append(none); }
  // The pads as they are on the Move: the first one is at the bottom left.
  const at = new Map(sets.map(s => [+s.index, s])), order = Array.from({ length: 32 }, (_, i) => (3 - Math.floor(i / 8)) * 8 + i % 8);
  $('map').classList.toggle('found', !!find);
  $('map').replaceChildren(...order.map(i => {
    const b = document.createElement('button'), s = at.get(i); if (!s || s.index == null) { b.disabled = true; b.setAttribute('aria-label', `Pad ${i + 1}, empty`); return b; }
    b.style.setProperty('--c', padColor(s)); b.title = `${s.name}, pad ${i + 1}`; b.setAttribute('aria-label', b.title); b.classList.toggle('open', !!s.open); b.classList.toggle('hit', !!find && found.includes(s));
    b.onclick = () => openSet(s); return b;
  }));
}
// Both are done in the Move's Set Overview, with Copy or Delete and the set's pad.
function setAct(what, s, busyText, doneText) {
  if (busy) return;
  run(async () => {
    banner(busyText); connect();
    for (let i = 0; i < 80 && !live(true); i++) await new Promise(r => setTimeout(r, 100));
    const why = live(true) ? await act(what, [0, 0], { set: s.id }) : 'off';
    dropMoveUndo(); await refreshSets();
    banner(why ? refused(why) : doneText, !!why);
  });
}
const duplicateSet = s => setAct('copyset', s, `Duplicating “${s.name}” on the Move…`, `“${s.name}” duplicated. The copy is on the next free pad.`);
function deleteSet(s) {
  if (!busy && confirm(`Delete “${s.name}” from the Move? This can’t be undone there. A backup is made on this computer first, in the editor’s backups folder.`))
    setAct('dropset', s, `Backing up and deleting “${s.name}”…`, `“${s.name}” deleted. The backup is in backups/${s.id}.`);
}
function rename(s, row) {
  const f = document.createElement('input'); f.value = s.name; f.maxLength = 60; f.setAttribute('aria-label', 'New name');
  row.replaceChildren(f); f.focus(); f.select();
  let over = false;
  const end = keep => {
    if (over) return; over = true; f.remove(); drawSets();
    if (keep && f.value.trim() && f.value.trim() !== s.name) run(async () => {
      const { name } = await api(`/api/sets/${s.id}/rename`, { name: f.value });
      if (set?.id === s.id) { set.name = name; title(); }
      s.name = name; drawSets(); banner(`Renamed to “${name}”.`);
    });
  };
  f.onkeydown = e => { if (e.key === 'Enter') end(true); else if (e.key === 'Escape') end(false); };
  f.onblur = () => end(true);
}
// Sets open on the Move, as if their pad was pressed there. If that can't be done, the saved set is still shown.
function openSet(s) {
  if (busy || (set?.id === s.id && set.open) || !leave()) return;
  run(async () => {
    if (stepping) leaveSteps();
    banner(`Opening “${s.name}” on the Move…`);
    connect();
    for (let i = 0; i < 80 && !live(true); i++) await new Promise(r => setTimeout(r, 100));
    const why = live(true) ? await act('open', [0, 0], { set: s.id }) : 'off';
    await load(s.id);
    if (why) return banner(`Couldn’t open it on the Move: ${(BLOCKED[why] || BLOCKED.failed)()}. This is the saved version.`, true);
    await arrive(true);
  });
}
async function load(id) { await refreshSets(); const d = await api('/api/sets/' + id); cur = null; show(d); }
// A set has just been opened: show the clip the Move is on, or go to one that plays.
async function arrive(press) {
  const was = cur;
  for (let i = 0; i < 25 && !live(); i++) await new Promise(r => setTimeout(r, 100));
  if (!live() || cur !== was) return;
  const m = anyClip();
  if (!m) return;
  selectClip(m, true);
  if (press && tp.now[m[0]] === m[1]) act('go', m);
}
// Another set was opened on the Move itself: go along.
let elsewhere = 0, attached = false; // attached: the set shown was open on the Move when it was loaded
function followSet() {
  const id = tp.saved?.split(':')[0];
  if (!id || !attached || id === set.id || busy || drag || dirtyList().length || !sets.some(s => s.id === id)) { elsewhere = 0; return; }
  elsewhere ||= performance.now();
  if (performance.now() - elsewhere > 1200) run(async () => { elsewhere = 0; if (stepping) leaveSteps(); await load(id); await arrive(); });
}
function status() {
  $('save').hidden = !!set?.open; $('save').disabled = busy || !set || !dirtyList().length;
  $('play').hidden = $('halt').hidden = !set?.open; $('play').disabled = $('halt').disabled = !live(); mixer();
  $('reload').disabled = busy; $('undo').disabled = !undo.length; $('redo').disabled = !redo.length;
  const c = clip(), len = c ? (c.loopEnd - c.loopStart) / bar() : 0, no = !c || c.blank || locked() || (stepping && !tp.link);
  $('ls').disabled = $('ll').disabled = no; $('ls').step = stepping ? 1 : .25; $('grid').disabled = stepping && !tp.link;
  $('less').disabled = no || len <= 1 + EPS; $('more').disabled = no || len >= 16 - EPS || (stepping && c.loopEnd >= 16 * bar() - EPS);
  $('dbl').disabled = no || (stepping && 2 * c.loopEnd - c.loopStart > 16 * bar() + EPS); $('dup').disabled = no || nextEmpty() < 0;
  $('less').title = 'Remove the last bar. Notes in it are kept, and come back if you add the bar again';
  $('lock').hidden = !c || drum; $('lock').disabled = !!set && !SCALES[set.scale]; $('lock').setAttribute('aria-pressed', !!set && folded());
  $('lock').title = !set ? '' : !SCALES[set.scale] ? `The editor doesn’t know the scale ${set.scale}` : lock ? `Only the notes of ${NAMES[set.rootNote]} ${set.scale} can be added. Click to show all notes`
    : `Click to show only the notes of ${NAMES[set.rootNote]} ${set.scale}`;
  $('dbl').title = 'Repeat the clip after itself, twice as long'; $('dup').title = 'Copy this clip to the next empty slot';
}
function drawClips() {
  const out = []; if (copied && !clips[copied[0]][copied[1]]) { copied = null; placing = false; }
  $('clips').classList.toggle('placing', placing);
  for (let j = 0; j < 8; j++) {
    const b = document.createElement('button'); b.className = 'col'; b.textContent = `▶ ${j + 1}`; b.setAttribute('aria-label', `Launch column ${j + 1}`); b.disabled = !live() || placing;
    b.title = 'Launch this column on all four tracks, at the next bar. Tracks without a clip in it stop; with Shift-click they go on with what they play'; b.onclick = e => goColumn(j, e.shiftKey); out.push(b);
  }
  set.tracks.forEach((t, i) => {
    clips[i].forEach((c, j) => {
      const box = document.createElement('div'), b = document.createElement('button'), can = set.open && i < 4; box.append(b); box.className = 'slot'; box.style.setProperty('--c', COLORS[i % 4]);
      b.setAttribute('aria-label', `Track ${i + 1}, clip ${j + 1}${c ? '' : ', empty'}`);
      if (cur && cur[0] === i && cur[1] === j) box.classList.add('on');
      if (isDirty(i, j)) b.classList.add('dirty');
      if (placing && copied.join() === i + ',' + j) box.classList.add('copied');
      if (c && can && !placing) {
        const x = document.createElement('button'); x.className = 'x'; x.textContent = '×'; x.title = 'Delete this clip'; x.setAttribute('aria-label', `Delete track ${i + 1}, clip ${j + 1}`);
        const y = document.createElement('button'); y.className = 'x copy'; y.textContent = '⧉'; y.title = `Copy this clip: then click the slot to put it in. ${CMD}C and ${CMD}V work too`; y.setAttribute('aria-label', `Copy track ${i + 1}, clip ${j + 1}`);
        x.onclick = () => deleteClip([i, j]); y.onclick = () => pickUp([i, j], true); box.append(y, x); b.title = 'Launch this clip and edit it. Shift-click only shows it';
      }
      if (c?.notes) { b.append(mini(c, COLORS[i % 4])); b.onclick = e => { if (can && !e.shiftKey) go([i, j]); else selectClip([i, j]); }; }
      else if (c) { b.textContent = 'audio'; b.disabled = !can; b.onclick = () => go([i, j]); }
      else if (can) {
        const audio = t.kind === 'audio'; b.className = 'stop'; b.dataset.audio = audio ? 1 : ''; b.setAttribute('aria-label', `Track ${i + 1}, empty slot ${j + 1}`);
        b.title = audio ? `Stop track ${i + 1}` : `Stop track ${i + 1} and make a new clip here. Shift-click only stops it`; b.onclick = e => (audio || e.shiftKey ? stopTrack : pickEmpty)([i, j]);
      }
      else if (t.kind === 'midi' && !set.open) { b.textContent = '+'; b.title = 'New clip'; b.onclick = () => create(i, j, { name: '', loopStart: 0, loopEnd: bar(), audio: false, envelopes: 0, notes: [], source: null }); }
      else b.disabled = true;
      if (placing) {
        const same = copied.join() === i + ',' + j, no = !same && misfit([i, j]);
        b.disabled = !!no; b.title = same ? 'Click to cancel' : no || (c ? 'Replace this clip with the copy' : 'Paste here'); b.onclick = () => same ? putDown() : paste([i, j]);
      }
      out.push(box);
    });
  });
  $('clips').replaceChildren(...out); marks();
}
// What plays, what is about to, and what is about to stop. Called often, so it only touches what changed.
function marks() {
  if (!set) return;
  const boxes = $('clips').querySelectorAll('.slot'), on = live(); let n = 0;
  clips.forEach((t, i) => t.forEach((c, j) => {
    const box = boxes[n++], now = on && tp.now[i] === j, next = on ? tp.next[i] : null;
    for (const [name, is] of [['now', now], ['playing', now && tp.playing], ['next', next === j], ['ending', now && next != null]]) if (box.classList.contains(name) !== !!is) box.classList.toggle(name, !!is);
    if (!c && set.open) {
      const b = box.firstChild, idle = on && tp.now[i] == null && (next ?? -1) < 0, none = placing ? !!misfit([i, j]) : !on || i > 3 || idle && !!b.dataset.audio;
      if (b.disabled !== none) b.disabled = none; if (b.classList.contains('idle') !== idle) b.classList.toggle('idle', idle);
    }
  }));
}
const trackName = i => { const t = set.tracks[i]; return t.name || `${i + 1} ${t.kind === 'audio' ? 'Audio' : t.pads ? 'Drums' : 'Melodic'}`; };
// ---- the mixer. A volume slider goes by the clicks of the Move's wheel, 4 per value here, from the bottom up.
const FADER = [6, 4.78, 3.55, 2.33, 1.11, 0, -1.22, -2.45, -3.67, -4.89, -6.11, -7.34, -8.56, -9.78, -11.01, -12.23, -13.45, -14.68, -15.9, -17.12, -18.38, -19.96, -21.91, -24.24, -26.93, -30.01, -33.45,
  -37.27, -41.46, -46.02, -50.96, -56.27, -62.23, -70];
const toDb = x => { const k = Math.min(32, Math.floor((132 - x) / 4)), f = (132 - x) / 4 - k; return FADER[k] + (FADER[k + 1] - FADER[k]) * f; };
const fromDb = db => { const k = Math.max(0, Math.min(32, FADER.findIndex((d, i) => i && db >= d) - 1)); return 132 - 4 * (k + (FADER[k] - Math.max(db, -70)) / (FADER[k] - FADER[k + 1])); };
const dbText = db => db <= -69.9 ? '−∞ dB' : `${db.toFixed(1).replace('-', '−')} dB`;
const mixOf = i => live() && tp.mix?.[i] || set.tracks[i].mix || [false, false, 0];
let wanted = new Map(); // track -> the volume being dragged to
function drawMix() {
  wanted.clear();
  $('mix').replaceChildren(document.createElement('div'), ...set.tracks.map((t, i) => {
    const row = document.createElement('div'), n = document.createElement('span'), m = document.createElement('button'), s = document.createElement('button'), v = document.createElement('input');
    n.textContent = n.title = trackName(i); row.append(n); if (i > 3) return row;
    m.className = 'm'; m.textContent = 'M'; m.title = 'Mute'; m.setAttribute('aria-label', `Mute ${trackName(i)}`); m.onclick = () => tweak('mute', !mixOf(i)[0], [i, 0]);
    s.className = 's'; s.textContent = 'S'; s.title = 'Solo'; s.setAttribute('aria-label', `Solo ${trackName(i)}`); s.onclick = () => tweak('solo', !mixOf(i)[1], [i, 0]);
    v.type = 'range'; v.min = 0; v.max = 132; v.setAttribute('aria-label', `Volume of ${trackName(i)}`);
    v.oninput = () => { n.textContent = dbText(toDb(+v.value)); volumeTo(i, toDb(+v.value)); }; v.onchange = () => { n.textContent = trackName(i); v.blur(); };
    v.ondblclick = () => { v.value = fromDb(0); volumeTo(i, 0); };
    row.append(m, s, v); return row;
  }));
  mixer();
}
async function volumeTo(i, db) {
  const running = wanted.has(i); wanted.set(i, db); if (running) return; // the last one asked for is sent once the one before has arrived
  for (let sent; sent !== wanted.get(i);) { sent = wanted.get(i); const why = await tweak('volume', sent, [i, 0]); if (why) break; }
  wanted.delete(i); mixer();
}
// Called often: only touches what changed.
function mixer() {
  if (!set) return;
  const on = live(), set_ = (x, k, v) => { if (x[k] !== v) x[k] = v; };
  [...$('mix').children].slice(1, 5).forEach((row, i) => {
    const [n, m, s, v] = row.children; if (!v) return;
    const [muted, solo, db] = mixOf(i); set_(m, 'ariaPressed', String(muted)); set_(s, 'ariaPressed', String(solo)); set_(m, 'disabled', !on); set_(s, 'disabled', !on); set_(v, 'disabled', !on);
    if (row.classList.contains('muted') !== muted) row.classList.toggle('muted', muted);
    if (!wanted.has(i)) { const x = String(Math.round(fromDb(db))); if (v.value !== x) v.value = x; set_(v, 'title', `Volume ${dbText(db)}. Double-click for 0 dB`); }
  });
  for (const b of $('clips').querySelectorAll('.col')) set_(b, 'disabled', !on || placing);
  const field = (id, v) => { const f = $(id); set_(f, 'disabled', !on); if (!tweaking && document.activeElement !== f && f.value !== String(v)) f.value = v; }; // not while it is being typed in
  field('tempo', +set.tempo.toFixed(2)); field('groove', Math.round(set.groove ?? 0)); field('root', set.rootNote); field('scale', set.scale);
}
// Change something the Move can also undo. Comes back with what was in the way, or ''.
async function tweak(what, value, at = [0, 0]) {
  if (!live()) return 'off';
  dropMoveUndo();
  const why = await act(what, at, { value }); if (why) banner(refused(why), true); else if (refusal === what) banner('');
  if (why) refusal = what; mixer(); return why;
}
const dropMoveUndo = () => { undo = undo.filter(s => !s.gone); redo = redo.filter(s => !s.gone); status(); }; // the Move's Undo would take back something else now
// Tempo, groove, key and scale as they are on the Move now. After a set was opened they can be the new one's for a moment.
let songSeen = '', songAt = 0;
function followSong() {
  const m = tp.song, now = m && set.open && tp.saved?.startsWith(set.id + ':') ? JSON.stringify(m) : '';
  if (now !== songSeen) { const first = !songSeen; songSeen = now; if (first || !tweaking) songAt = performance.now(); }
  if (!now || !tweaking && performance.now() - songAt < 1000 || busy || starting || drag) return;
  if (Math.abs(m.tempo - set.tempo) > .004 || Math.abs(m.groove - (set.groove ?? 0)) > .4) { set.tempo = m.tempo; set.groove = m.groove; mixer(); }
  if (m.root === set.rootNote && m.scale === set.scale) return;
  set.rootNote = m.root; set.scale = m.scale; if (cur && clip()) { buildRows(); changed(); } mixer();
}
let tweaking = false; // the set's settings are being changed from here, so what the Move says is about this set
async function setSong(what, value) { tweaking = true; const why = await tweak(what, value); setTimeout(() => { tweaking = false; mixer(); }, 300); return why; }
// A whole column: all four slots are pressed at once, so everything changes at the same bar.
async function goColumn(j, keep) {
  if (busy || drag || !live()) return;
  if (keep && !clips.slice(0, 4).some(t => t[j])) return banner(`There are no clips in column ${j + 1}.`, true);
  const why = await act('column', [0, j], { value: keep }); if (why) return banner(refused(why), true);
  const at = [cur ? cur[0] : 0, j]; if (at[0] < 4 && clips[at[0]][j]?.notes) go(at);
}
// ---- launching: the Move does all of this itself, so clips start and stop at the next bar, as they do there
async function go(at) {
  if (busy || drag) return;
  if (clips[at[0]][at[1]]?.notes) selectClip(at, true);
  if (!live()) return;
  const why = await act('go', at); if (why) banner(refused(why), true);
}
// An empty slot: that stops the track, and the Move shows the slot's steps, ready for a new clip.
async function pickEmpty(at) {
  if (busy || drag || !live()) return;
  if (blank?.at !== at.join()) newBlank(at);
  selectClip(at, true);
  const why = await act('empty', at); if (why) banner(refused(why), true);
}
async function stopTrack(at) { if (busy || drag) return; const why = await act('stop', at); if (why) banner(refused(why), true); }
async function deleteClip(at) {
  if (busy || drag || !live()) return;
  const [t, s] = at, data = JSON.stringify(clips[t][s]), id = set.id, on = tp.now[t] === s, why = await act('delete', at);
  if (set.id !== id) return;
  if (why) return banner(refused(why), true);
  gone([at]); undo.push({ at, data, gone: true, on }); status();
  banner(`Clip ${s + 1} on track ${t + 1} deleted. Undo brings it back.`);
  if (cur && live() && tp.now[cur[0]] === cur[1]) go(cur); // on to the clip that is shown now, which is one that plays
}
// Copy and paste, as with the Move's Copy button: the clip, then the slot to put it in. That replaces what is there and launches nothing.
let copied = null, placing = false; // [track, slot]; placing: the next slot to be clicked gets it
const CMD = /Mac/.test(navigator.platform) ? '⌘' : 'Ctrl+', called = ([t, s]) => `Clip ${s + 1} on track ${t + 1}`, isAudio = at => set.tracks[at[0]].kind === 'audio';
function misfit(to, from = copied) {
  if (to[0] > 3) return 'Clips can’t be pasted here';
  return isAudio(to) === isAudio(from) ? '' : isAudio(from) ? 'An audio clip only fits on an audio track' : 'On an audio track the Move turns notes into sound (it calls that bouncing). That can only be done on the Move itself';
}
function pickUp(at, place) {
  if (busy || drag) return;
  if (!live() || at[0] > 3) return banner('Clips can only be copied in the set that is open on the Move, while it is connected.', true);
  if (!clips[at[0]][at[1]]) return banner('This slot is empty, so there is nothing to copy.', true);
  shelf = null; copied = at; placing = place; drawClips();
  banner(`${called(at)} copied. ` + (place ? 'Click the slot to put it in, or press Esc.' : `Go to another slot and press ${CMD}V.`));
}
function putDown() { placing = false; copied = null; banner(''); drawClips(); }
async function paste(to, from = copied, again) {
  if (busy || drag || !live()) return;
  if (!from) return banner(`Copy a clip first, with ⧉ or ${CMD}C.`, true);
  if (to.join() === from.join()) return banner(`This is the clip you copied. Go to another slot and press ${CMD}V.`, true);
  placing = false; drawClips();
  const no = misfit(to, from), id = set.id; if (no) return banner(no + '.', true);
  for (let i = 0; i < 400 && (pressing() || touched.size && quiet() < 300); i++) await new Promise(r => setTimeout(r, 50)); // edits on their way belong to it
  if (set.id !== id) return;
  return run(async () => {
    const had = clips[to[0]][to[1]], data = JSON.stringify(had), why = await act('paste', to, { from });
    if (set.id !== id) return;
    if (why) return banner(refused(why), true);
    arrived(to, clips[from[0]][from[1]]); if (!again) redo = [];
    undo.push({ at: to, data, gone: true, from });
    banner(`${called(from)} pasted to ${called(to).toLowerCase()}.` + (had ? ' Undo brings back what was there.' : ''));
  });
}
async function unpaste(s) {
  const id = set.id;
  return run(async () => {
    const why = await act('unpaste', s.at);
    if (set.id !== id) return;
    if (why) return banner(why === 'changed' ? 'Something else was changed on the Move since, so the paste can’t be undone from here. Undo on the Move goes back step by step.' : refused(why), true);
    arrived(s.at, JSON.parse(s.data)); redo.push(s); banner('');
  });
}
// The Move has put this clip in this slot, or none. What it saves about 10 s later is compared with that.
function arrived(at, c) {
  const [t, s] = at, k = at.join(), file = awaiting.get(k)?.file ?? orig[t][s], notes = c?.notes?.map((n, lid) => ({ lid, n: n.n, t: n.t, d: n.d, v: n.v, x: n.x }));
  for (const m of [touched, awaiting, missing]) m.delete(k);
  if (c && blank?.at === k) blank = null;
  clips[t][s] = c && { ...c, ...(notes && { notes }), source: s }; orig[t][s] = JSON.stringify(clips[t][s]);
  if (c) awaiting.set(k, { file, live: notes && copy(notes), since: performance.now() });
  refreshed([at]);
}
async function undelete(s) {
  const [t, i] = s.at, id = set.id, why = await act('undelete', s.at);
  if (set.id !== id) return;
  if (why) return banner(why === 'changed' ? 'Something else was changed on the Move since, so the clip can’t be brought back from here. Undo on the Move goes back step by step.' : refused(why), true);
  clips[t][i] = JSON.parse(s.data); orig[t][i] = s.data; missing.delete(s.at.join()); banner('');
  if (blank?.at === s.at.join()) { blank = null; if (cur?.join() === s.at.join()) onMove = copy(clip().notes); } // these are on the Move already, not new here
  if (s.on || !cur) selectClip(s.at); else changed();
  if (s.on) go(s.at);
}
async function transportTo(on) { if (busy || !live()) return; const why = await act(on ? 'play' : 'halt'); if (why) banner(refused(why), true); }
// ---- muted drum pads. The Move only mutes them, so solo here is: mute the others, and later bring back what was there.
const padMutes = t => new Set(live() && tp.mutes?.[t] || (set.tracks[t].pads || []).filter(p => p.muted).map(p => p.note));
let solos = new Map(); // track -> { pad, muted: which were muted before }
const main = n => n >= 36 && n <= 51;
function soloed(t, muted = padMutes(t)) { // the one pad that can be heard
  const on = set.tracks[t].pads.filter(p => main(p.note) && !muted.has(p.note)); return on.length === 1 && muted.size > 1 ? on[0].note : null;
}
function mutePad(n, solo) {
  const t = cur[0], muted = padMutes(t), all = set.tracks[t].pads.map(p => p.note).filter(main);
  if (!live() || !main(n)) return;
  let goal = new Set(muted);
  if (!solo) { goal.has(n) ? goal.delete(n) : goal.add(n); solos.delete(t); }
  else if (soloed(t, muted) === n) { goal = solos.get(t)?.pad === n ? new Set(solos.get(t).muted) : new Set(); solos.delete(t); }
  else { if (soloed(t, muted) === null || !solos.has(t)) solos.set(t, { pad: n, muted }); solos.get(t).pad = n; goal = new Set(all.filter(p => p !== n)); }
  tweak('pads', all.filter(p => goal.has(p) !== muted.has(p)).map(p => [p, goal.has(p)]), [t, 0]).then(draw);
}
// The sound of a pad or a note, played by the Move.
let heard = null, hearing = 0;
async function hear(n) {
  if (!live() || cur[0] > 3) return banner('Sounds can only be played in the set that is open on the Move, while it is connected.', true);
  if (hearing > 2) return; // clicked faster than it can play
  hearing++; heard = n; draw(); const why = await act('hear', cur, { value: [n, 100] }); hearing--; heard = null; draw();
  if (why) { banner(refused(why), true); refusal = 'hear'; } else if (refusal === 'hear') banner('');
}
function mini(c, color) {
  const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg'), ps = c.notes.map(n => n.n);
  const lo = Math.min(...ps), span = Math.max(1, Math.max(...ps) - lo), len = c.loopEnd - c.loopStart;
  s.setAttribute('viewBox', '0 0 100 28'); s.setAttribute('preserveAspectRatio', 'none');
  let d = '';
  for (const n of c.notes) if (n.t < c.loopEnd && n.t + n.d > c.loopStart) d += `M${(n.t - c.loopStart) / len * 100} ${24 - (n.n - lo) / span * 21}h${Math.max(1, n.d / len * 100 - .4)}v3h-${Math.max(1, n.d / len * 100 - .4)}z`;
  const p = document.createElementNS(ns, 'path'); p.setAttribute('d', d); p.setAttribute('fill', color); s.append(p); return s;
}

// ---- clip state
let blank = null; // the empty slot that is shown, as a clip without notes: { at: "track,slot", clip }. The first note makes it a real one.
const newBlank = at => { blank = { at: at.join(), clip: { name: '', loopStart: 0, loopEnd: bar(), audio: false, envelopes: 0, notes: [], source: null, blank: true } }; };
const clipAt = ([t, s]) => clips[t]?.[s] || (blank?.at === t + ',' + s ? blank.clip : null);
function put(at, c) { // a clip as it was before, which for a slot that is empty on the Move is still to be made there
  if (c && (c.blank || !clips[at[0]][at[1]] && blank?.at === at.join())) blank = { at: at.join(), clip: { ...c, blank: true } };
  else clips[at[0]][at[1]] = c;
}
const clip = () => cur && clipAt(cur);
const title = () => { const { upper, lower } = set.timeSignature; $('name').textContent = set.name; $('info').textContent = `${upper}/${lower}`; if (set.scale && ![...$('scale').options].some(o => o.value === set.scale)) $('scale').add(new Option(set.scale)); mixer(); };
const step = () => +$('grid').value, rate = () => tp.grid || 4; // the grid drawn here; the Move's, in steps per beat
const bar = () => set.timeSignature.upper * 4 / set.timeSignature.lower;
const barAt = t => Math.floor(t / bar() + EPS) * bar(); // the grid starts anew in every bar
const snap = (t, round = Math.round) => { const b = barAt(t); return b + Math.min(round((t - b) / step()) * step(), bar()); };
const nextEmpty = () => clips[cur[0]].findIndex((c, i) => !c && i > cur[1]) >= 0 ? clips[cur[0]].findIndex((c, i) => !c && i > cur[1]) : clips[cur[0]].findIndex(c => !c);
const snapshot = (at = cur) => ({ at, data: JSON.stringify(clipAt(at)) });
function pushUndo(s) { undo.push(s); if (undo.length > 300) undo.shift(); redo = []; }
let rewound = null; // the last step that the Move's own Undo took back
const quick = ([a, b]) => !b || !a && b[3] === 100 && Math.abs(b[2] - 1 / rate()) < EPS && Math.abs(b[1] * rate() - Math.round(b[1] * rate())) < EPS; // a tap of its step does it, and many are tapped in one go
function step_(from, to) {
  if (from[from.length - 1]?.gone) { // the Move's own Undo
    if (busy || drag) return;
    const s = from.pop(); return (from === redo ? paste(s.at, s.from, true) : s.from ? unpaste(s) : undelete(s)).then(status);
  }
  if (locked()) return banner(whyLocked(), true);
  const s = from.pop(); if (!s) return;
  if (s.double && from === redo) { redo.push(s); return doubleLive(); }
  if (s.double && pressId === s.press && !ready()) { from.push(s); return; }
  if (s.double && pressId === s.press) { // nothing since: the Move's own Undo takes it back exactly
    const c = JSON.parse(s.data), end = c.loopEnd; // notes that were left where the copy went had to go first, and stay gone
    c.notes = c.notes.filter(n => n.t < end - EPS || n.t >= 2 * end - c.loopStart - EPS);
    to.push(s); clips[s.at[0]][s.at[1]] = c; sel.clear(); markSent(c); post({ undouble: s.double });
    return selectClip(s.at, true);
  }
  to.push(snapshot(s.at));
  const c = JSON.parse(s.data);
  if (c?.blank) return unmake(s.at);
  if (stepping && c) { // notes that can't be reached, past the end of the loop, stay on the Move, whatever was undone
    if (s.double) c.notes = copy(clip().notes);
    else { const end = within(c, clip()).end; c.notes = c.notes.filter(n => n.t < end - EPS).concat(copy(onMove.filter(n => n.t >= end - EPS))); }
  }
  if (stepping && c && from === undo && tp.link && tp.steps === 'ok') { // the Move's own Undo is exact and quick: it is used where step presses can't bring the notes back, or take long
    const was = JSON.parse(s.data), now = clip(); tune(c);
    const ops = noteDiff(onMove, c.notes, within(c, now)), moved = c.loopStart !== now.loopStart || c.loopEnd !== now.loopEnd;
    if (typeof ops === 'string' || ops.filter(o => !quick(o)).length > (drum ? 3 : 1) || was.notes.some(n => n.x && !onMove.some(m => m.x && same(m) === same(n)))) { // or would lose recorded pressure
      put(s.at, was); sel.clear(); markSent(was); rewound = { s, id: pressId + 1 };
      post({ rewind: [was.notes.map(n => [n.n, n.t, n.d, n.v]), [was.loopStart, was.loopEnd]], ...(typeof ops !== 'string' && !moved && ops.length <= 256 && { ops }) }); banner('');
      return selectClip(s.at, true);
    }
  }
  put(s.at, c); sel.clear();
  bare = true; // it was made like that before, or is on its way back to it
  if (clipAt(s.at)) selectClip(s.at, true);
  else selectClip(anyClip());
  bare = false;
}
// Undo of the first note in an empty slot takes the clip away again, as on the Move.
function unmake(at) {
  return run(async () => {
    const id = set.id, why = await act('delete', at), k = at.join();
    if (set.id !== id) return;
    if (why) { redo.pop(); return banner(refused(why), true); }
    clips[at[0]][at[1]] = null; orig[at[0]][at[1]] = 'null'; for (const m of [touched, awaiting, missing]) m.delete(k);
    if (liveClip && [liveClip.track, liveClip.slot].join() === k) liveClip = null;
    newBlank(at); if (cur?.join() === k) { onMove = []; sel.clear(); buildRows(); }
    banner(''); changed();
  });
}
function create(t, s, c) { pushUndo(snapshot([t, s])); clips[t][s] = c; selectClip([t, s]); }
function selectClip(at, keep) {
  if (stepping && !(at && cur && at[0] === cur[0] && at[1] === cur[1])) leaveSteps();
  const same = keep && cur && at && cur[0] === at[0] && cur[1] === at[1];
  cur = at; sel.clear();
  for (const id of ['tools', 'edit', 'foot']) $(id).hidden = !at;
  if (at) { buildRows(); layout(); } listBehind();
  changed(); if (at && !same) { center(); draw(); } // once everything above it has its size
  autoSteps();
}
function buildRows() {
  const v = $('scroll'), half = (v.clientHeight - VEL - RULER) / 2, mid = (v.scrollTop + half) / rh, was = rows, held = rows[Math.floor(mid)]?.n; // stays in the middle
  const pads = set.tracks[cur[0]].pads; drum = !!pads;
  if (drum) {
    const m = new Map(pads.map(p => [p.note, p.name]));
    for (const n of clip().notes) if (!m.has(n.n)) m.set(n.n, 'Empty pad');
    rows = [...m].sort((a, b) => b[0] - a[0]).map(([n, name]) => ({ n, name: `${n - 35}  ${name}` })); rh = 22;
  } else {
    const up = n => (n - set.rootNote + 12) % 12, scale = SCALES[set.scale] ?? [0, (12 - set.rootNote) % 12]; // a scale unknown here: the root and every C
    rows = Array.from({ length: 128 }, (_, i) => 127 - i).map(n => ({ n, name: NAMES[n % 12] + (Math.floor(n / 12) - 2), fits: scale.includes(up(n)) })); rh = 15;
  }
  if (folded()) { const used = new Set(clip().notes.map(n => n.n)); rows = rows.filter(r => r.fits || used.has(r.n)); rh = 18; built = strays(); } else built = null;
  rowOf = new Map(rows.map((r, i) => [r.n, i]));
  if (held !== undefined && (was.length !== rows.length || was.some((r, i) => r.n !== rows[i].n))) {
    $('spacer').style.height = RULER + rows.length * rh + VEL + 'px'; v.scrollTop = (rowNear(held) + mid % 1) * rh - half;
  }
  const g = $('cv').getContext('2d'), wide = s => g.measureText(s).width; g.font = FONT; // room for the longest name, up to a point
  for (const r of rows) if (wide(r.name) > 208) { while (wide(r.name + '…') > 208) r.name = r.name.slice(0, -1); r.name = r.name.trimEnd() + '…'; }
  KEY = Math.max(128, Math.ceil(Math.max(...rows.map(r => wide(r.name)))) + 16) + (drum ? 44 : 0); // and for M and S
  lanes();
  $('hint').textContent = (drum ? 'Click a step to add or remove a hit.' : 'Click to add a note, drag to set its length, double-click to delete it.')
    + ` Drag notes or their right edge, Shift-drag to select, hold Alt to ignore the grid. ${CMD}C, ${CMD}V, ${CMD}D: copy, paste, repeat the selected notes. Click a name to hear it.`;
}
const rowNear = n => rows.reduce((best, r, i) => Math.abs(r.n - n) < Math.abs(rows[best].n - n) ? i : best, 0);
let built = null; // the notes outside the scale that the rows were made for
function layout() {
  if (!drag && folded() && built !== strays()) buildRows();
  const c = clip(), end = Math.max(c.loopEnd, ...c.notes.map(n => n.t + n.d)), z = +$('zoom').value;
  $('spacer').style.width = KEY + (Math.ceil(end / bar()) + 1) * bar() * z + 'px';
  $('spacer').style.height = RULER + rows.length * rh + VEL + 'px';
}
function center() {
  const c = clip(), v = $('scroll'); v.scrollLeft = c.loopStart * +$('zoom').value;
  const p = (c.blank ? clips[cur[0]].flatMap(x => x?.notes || []) : c.notes).map(n => n.n), mid = p.length ? (Math.min(...p) + Math.max(...p)) / 2 : 60;
  v.scrollTop = drum ? 1e6 : (rowNear(mid) + .5) * rh - (v.clientHeight - VEL - RULER) / 2;
}
function fields() { const c = clip(); $('ls').value = +(c.loopStart / bar() + 1).toFixed(3); $('ll').value = +((c.loopEnd - c.loopStart) / bar()).toFixed(3); }
function changed() {
  if (cur) { fields(); layout(); }
  if (!drag) sendSteps();
  drawClips(); status(); draw(); transport();
}
// ---- Scale lock: only the scale's rows are shown, plus those of other notes the clip has. New and moved notes stay in the scale.
let lock = true; try { lock = localStorage.getItem('scaleLock') !== 'off'; } catch { /* not kept then */ }
const folded = () => !drum && lock && !!SCALES[set.scale];
const strays = () => [...new Set(clip().notes.map(n => n.n))].filter(n => !SCALES[set.scale].includes((n - set.rootNote + 12) % 12)).sort((a, b) => a - b).join();
// The pitch a note gets when it is moved down by dr rows; locked, by dr notes of the scale. Undefined past the last one.
function moved(n, dr) {
  if (!folded()) return rows[rowOf.get(n) + dr]?.n;
  const down = rows.filter(r => r.fits).map(r => r.n), i = down.findIndex(x => x <= n), at = i < 0 ? down.length : i;
  return !dr ? n : down[at + dr - (dr > 0 && down[at] !== n ? 1 : 0)];
}
// How far down a note is dragged from its own row to another.
function distance(n, row) {
  const from = rowOf.get(n); if (!folded() || row === from) return row - from;
  const down = rows.filter(r => r.fits).map(r => r.n), i = down.findIndex(x => x <= n), at = i < 0 ? down.length : i;
  const step = row > from ? -1 : 1; while (rows[row] && !rows[row].fits && row !== from) row += step; // over a row outside the scale: the last one before it
  if (row === from || !rows[row]) return row === from ? 0 : NaN;
  const to = down.indexOf(rows[row].n); return to - at + (to >= at && down[at] !== n ? 1 : 0);
}
// The edited notes win over same-pitch neighbours, as in Live.
function resolve(touched) {
  const c = clip(), dead = new Set(), list = [...touched].sort((a, b) => a.t - b.t);
  list.forEach((a, i) => { for (const b of list.slice(i + 1)) if (!dead.has(a) && a.n === b.n && a.t + a.d > b.t + EPS) { if (b.t - a.t < EPS) dead.add(a); else a.d = b.t - a.t; } });
  for (const a of list) if (!dead.has(a)) for (const b of c.notes) {
    if (touched.has(b) || dead.has(b) || a.n !== b.n) continue;
    const early = b.t < c.loopStart - 1e-9 && a.t > c.loopStart - 1e-9; // recorded a hair before the start: the Move only cuts it short
    if (!early && b.t >= a.t - EPS && b.t < a.t + a.d - EPS) dead.add(b);
    else if (b.t < a.t && b.t + b.d > a.t + (early ? 0 : EPS)) b.d = a.t - b.t;
  }
  c.notes = c.notes.filter(n => !dead.has(n)); for (const n of dead) sel.delete(n);
}
// In the open set everything is live, so a clip that can't be edited live is only shown.
const locked = () => !!set?.open && !stepping;
const whyLocked = () => starting || tp.steps === undefined && !canStep() ? 'Still connecting to the Move.' : (canStep() || 'Not connected to the Move') + '.';
function mutate(fn) { if (!cur) return; if (locked()) return banner(whyLocked(), true); const s = snapshot(); fn(clip()); if (snapshot().data !== s.data) pushUndo(s); changed(); }
const remove = ns => mutate(c => { c.notes = c.notes.filter(n => !ns.has(n)); for (const n of [...ns]) sel.delete(n); });
function nudge(dt, dr) {
  mutate(() => {
    const ns = [...sel]; if (!ns.length) return;
    dt = Math.max(dt, -Math.max(0, Math.min(...ns.map(n => n.t))));
    const to = n => Math.abs(dr) < 12 ? moved(n, dr) : n - dr >= 0 && n - dr < 128 ? n - dr : undefined; // 12: an octave, in any scale
    if (ns.some(n => to(n.n) === undefined)) dr = 0;
    for (const n of ns) { if (dt) n.t = Math.max(0, n.t + dt); n.n = to(n.n); }
    resolve(sel);
  });
}

// ---- live
const VERSION = document.documentElement.dataset.version, CLIENT = Math.random().toString(36).slice(2, 12);
let looks = ''; // what else is drawn in the grid: muted pads, and which clip the track behind plays
let es = null, tp = {}, tpAt = 0, workAt = 0, again = 0, goTo = null;
function connect() {
  if (es) return;
  liveClip = lastClip = null; // from an earlier connection: may be out of date
  es = new EventSource(`/api/live?v=${VERSION}&c=${CLIENT}`);
  es.onmessage = e => {
    const had = tp.link, grid = tp.grid, work = String(tp.work); tp = JSON.parse(e.data); tpAt = performance.now(); if (String(tp.work) !== work) workAt = tpAt;
    if (tp.done && tp.done.id !== doneId) doneAt = tpAt; // before anything asks how long ago that was
    if (tp.grid && tp.grid !== grid && set?.open) sameGrid();
    if (tp.clip) liveClip = lastClip = tp.clip;
    for (const [id, done] of waits) if (tp.error || (tp.done?.id >= id && tp.done.id <= pressId)) { waits.delete(id); done(tp.error ? 'off' : tp.done.refused?.[id] || ''); }
    if (!tp.error) { meter(); followSong(); applyLive(); dropDeleted(); followSet(); }
    marks(); mixer();
    const look = set && cur ? JSON.stringify([tp.mutes?.[cur[0]], behind !== null && tp.now?.[behind]]) : ''; if (look !== looks) { looks = look; draw(); }
    if (goTo && tp.done?.id === goTo.id && tp.done.slot != null && clips[goTo.track]?.[tp.done.slot]?.notes && !busy && !drag) { const at = [goTo.track, tp.done.slot]; goTo = null; selectClip(at); banner(`Copied to clip ${at[1] + 1}.`); }
    if (had !== tp.link) { if (set?.open && /^(This set is open|Without the Editor)/.test($('banner').textContent)) notice(); status(); autoSteps(); }
    if (tp.error) { es.close(); es = null; lost(tp.error, /^Lost/.test(tp.error)); }
    if (tp.done && tp.done.id !== doneId) {
      doneId = tp.done.id;
      if (tp.done.lost && !tp.done.problem) banner(`${$('banner').textContent} ${tp.done.lost === 1 ? 'One of them' : tp.done.lost + ' of them'} lost recorded pressure or bend. Undo brings it back.`.trim());
      if (tp.done.missed) banner(`${tp.done.missed === 1 ? '1 note was' : tp.done.missed + ' notes were'} left out of the copy: recorded a hair before the start, and that ${drum ? 'pad has other hits on the' : 'pitch has another note on the'} first step.`);
    }
    if (stepping && tp.done?.problem && tp.done.id === pressId && failed !== pressId && !busy) {
      failed = pressId; undo = undo.filter(u => u.press !== pressId);
      if (rewound?.id === pressId && tp.done.problem === 'stopped') { redo.pop(); undo.push(rewound.s); } // the next Undo goes on from there
      const reason = (BLOCKED[tp.done.problem] || BLOCKED.failed)(), why = `Not everything reached the Move (${reason}). This is its current version.`;
      const [t, s] = pressAt.split(',').map(Number);
      // With the module, carry on from what the Move has now. Without it, wait for the Move to save.
      if (tp.filled?.[t] && !tp.filled[t].includes(s)) { gone([[t, s]]); banner(`The clip wasn’t made (${reason}).`, true); }
      else if (tp.done.problem === 'stopped' && tp.link && lastClip?.set === set.id && [lastClip.track, lastClip.slot].join() === pressAt) { resync = 'kept'; goTo = null; liveClip = lastClip; applyLive(); banner('Stopped. This is what the Move has now. Undo takes that back too.'); }
      else if (tp.link && lastClip?.set === set.id && [lastClip.track, lastClip.slot].join() === pressAt) {
        const had = JSON.parse(undo[undo.length - 1]?.data || 'null'), [a, b] = lastClip.loop || [], keep = tp.done.problem !== 'changed';
        const none = had?.notes && had.loopStart === a && had.loopEnd === b && keys(had.notes) === keys(lastClip.notes.map(([n, t, d, v]) => ({ n, t, d, v })));
        resync = keep ? 'kept' : 'lost'; goTo = null; liveClip = lastClip; applyLive(); banner(none ? `Nothing was changed (${reason}).` : why + (keep && undo.length ? ' Undo takes back what did.' : ''), true);
      }
      else if (tp.link) { // the module only shows a clip after two seconds
        resync = 'lost'; goTo = null; banner(why, true); const id = pressId;
        setTimeout(() => { if (resync === 'lost' && pressId === id && stepping) run(() => stopSteps(why)); }, 3000);
      } else run(() => stopSteps(why));
    }
    transport();
  };
  es.onerror = () => { es?.close(); es = null; tp = {}; lost('Lost the live connection.', true); };
}
// The time signature was changed on the Move. It says so before it saves; wait a moment, as it may be opening another set.
let newMeter = '', meterAt = 0;
function meter() {
  const m = tp.meter, now = m && tp.saved?.startsWith(set?.id + ':') && set.open ? m.join('/') : '';
  if (now !== newMeter) { newMeter = now; meterAt = performance.now(); }
  const { upper, lower } = set?.timeSignature || {};
  if (!now || now === upper + '/' + lower || performance.now() - meterAt < 1000 || busy || starting || drag) return;
  set.timeSignature = { upper: m[0], lower: m[1] }; if (blank) blank.clip.loopEnd = bar(); if (cur) changed(); title();
}
// The connection is gone. Try again by itself, unless that can't help.
function lost(why, retry) {
  for (const done of waits.values()) done('off'); waits.clear();
  if (stepping) leaveSteps();
  auto = retry; clearTimeout(again);
  banner(why + (retry && set?.open ? ' Trying again…' : ''), true); if (set) changed();
  if (retry) again = setTimeout(() => { if (set?.open) { connect(); autoSteps(); } }, 3000);
}
function transport() {
  const t = $('transport');
  let s = '', warn = false;
  if (set?.open && !tp.error) {
    if (stepping && live() && tp.next[cur[0]] === cur[1]) s = '● Starts at the next bar';
    else if (waits.size && tp.steps !== 'ok') s = 'Switching on the Move…';
    else if (stepping) { warn = tp.steps !== 'ok'; s = warn ? (BLOCKED[tp.steps] || (() => 'Connecting…'))() : pressing() ? '● Changing it on the Move…' + (tp.work?.[1] > 5 ? ` ${tp.work[0]} of ${tp.work[1]}` : '') : clip()?.blank ? '● Empty slot. Add a note to make a clip' : tp.link ? '● Live both ways' : '● Live: edits go to the Move'; }
    else if (starting) s = 'Connecting…';
    else if (cur) { const no = canStep(); s = no ? 'View only. ' + no : 'Connecting…'; warn = true; }
  }
  // For a moment after a clip has started, the check whether it can be edited is still from before.
  if (!(stepping && live() && tp.now[cur[0]] === cur[1] && (tp.steps === 'clip' || tp.steps === 'leaving' && tp.next[cur[0]] == null))) {
    if (t.textContent !== s) t.textContent = t.title = s;
    t.className = warn ? 'warn' : '';
  }
  const long = pressing() && tp.work?.[1] > 5; if ($('cancel').hidden === !!long) { $('cancel').hidden = !long; $('cancel').disabled = false; }
  const on = live() && tp.playing, p = $('play');
  if (p.getAttribute('aria-pressed') !== String(!!on)) p.setAttribute('aria-pressed', String(!!on));
  if (p.disabled !== !live()) p.disabled = $('halt').disabled = !live();
}
function head() {
  requestAnimationFrame(head);
  const h = $('head'), c = clip(), v = $('scroll');
  let x = -1;
  if (live() && tp.playing && tp.beat != null) {
    const b = Math.max(0, tp.beat + Math.min(.5, (performance.now() - tpAt) / 1000) * tp.bps), f = b % 1;
    if (c && tp.now[cur[0]] === cur[1]) { // it runs from where the clip was launched
      const len = c.loopEnd - c.loopStart, t = b - tp.since[cur[0]];
      x = KEY + (c.loopStart + (t % len + len) % len) * +$('zoom').value - v.scrollLeft;
    }
    if (!CALM.matches) { $('clips').style.setProperty('--pulse', (1 - .75 * f).toFixed(2)); $('clips').style.setProperty('--blink', f < .5 ? '1' : '.15'); }
  }
  h.hidden = x < KEY || x > v.clientWidth;
  if (!h.hidden) h.style.transform = `translateX(${x}px)`;
}
requestAnimationFrame(head);

// ---- live editing: each edit becomes button presses on the Move, so it lands in the open set at once.
// It is always on where it can work; `auto` is off while there is no connection.
const CALM = matchMedia('(prefers-reduced-motion: reduce)');
const sameGrid = () => { $('grid').value = String(1 / rate()); if (cur) draw(); }; // as on the Move
let stepping = false, auto = true, starting = false, onMove = [], lastPress = 0, checking = false;
let pressId = Math.floor(Math.random() * 1e9), pressAt = null, sending = Promise.resolve(), failed = 0, doneId = 0, doneAt = 0, resync = '';
const pressing = () => !!es && touched.size > 0 && tp.done?.id !== pressId && performance.now() - Math.max(lastPress, workAt) < 60000; // the Move is still being worked on, and gets on with it
const quiet = () => pressing() ? 0 : performance.now() - Math.max(lastPress, doneAt); // ms since the last press landed
const waits = new Map(); // what was asked of the Move's own controls -> who wants to know how that went
// Is the state of the Move known, and is it on this set? (or: on any set)
const live = any => !!es && !tp.error && !!tp.now && (any === true || !!set?.open && !!tp.saved?.startsWith(set.id + ':'));
const touched = new Map(); // "track,slot" -> the notes that clip should have once the Move has saved
const S16 = .25 /* what loops are trimmed by, on every grid */, same = n => `${n.n}|${n.t.toFixed(4)}|${n.d.toFixed(4)}|${n.v.toFixed(2)}`;
const keys = notes => (notes || []).map(same).sort().join(), copy = notes => notes.map(n => ({ ...n }));
const BLOCKED = {
  track: () => live() && tp.now[cur[0]] !== cur[1] ? BLOCKED.clip() : 'The Move is on another track. Click this clip to go back to it', clip: () => clip()?.blank ? 'Click this empty slot again to make a clip in it' : live() && tp.next[cur[0]] === cur[1] ? 'This clip starts at the next bar' : 'This clip isn’t playing. Click it to launch it',
  leaving: () => live() && tp.next[cur[0]] >= 0 ? 'Another clip is about to start on this track. Click this one to keep it playing' : 'This clip is about to stop. Click it to keep it playing',
  view: () => 'The Move shows something else. Click this clip to go back to its steps', loop: () => 'The Move is in Loop Mode. Click this clip to leave it', gone: () => 'that clip is no longer there', set: () => 'its place on the Move isn’t clear', bar: () => 'the Move didn’t confirm which bar it was showing', pad: () => 'the Move didn’t select the pad', grid: () => 'The Move’s step grid doesn’t fit this time signature. Choose another one there (Shift + step 3)',
  regrid: () => 'the step grid was just changed on the Move',
  module: () => 'Close the Schwung module on the Move', shift: () => 'Release Shift on the Move, or tap it if it is locked', unknown: () => 'Can’t read the Move’s state', long: () => 'the clip can’t be longer than 16 bars', full: () => 'this track has no empty clip slot',
  link: () => 'Editor Link isn’t running on the Move', off: () => 'there is no live connection', changed: () => 'the clip had just changed on the Move', crowded: () => drum ? 'two hits on one pad would share a step' : 'there was no free step nearby to make the note in',
  pads: () => 'the pads’ lights couldn’t be read', range: () => 'a note would be out of range', end: () => 'a note would start too close to the end of the clip',
  before: () => 'a note sits before the start of the loop', start: () => 'the loop doesn’t start on one of the Move’s steps', bars: () => 'the loop has to start on a bar line and end on a 1/16 step',
  early: () => 'a note sits just before the start of the clip, where the Move’s steps can’t reach it',
  stopped: () => 'you stopped it', recording: () => 'the Move is recording, so this would be recorded', muted: () => 'all pads are muted, so the Move doesn’t show which one is selected. Unmute one first',
  sets: () => 'all 32 pads of the Set Overview are taken', open: () => 'this set is open on the Move', pressure: () => (drum ? 'that hit' : 'that note') + ' has recorded pressure or bend, which would be lost', failed: () => 'the Move didn’t respond as expected',
};
function canStep() {
  const c = clip();
  if (!set?.open) return 'Only the set that is open on the Move is live';
  if (c?.blank) return tp.link ? '' : tp.link === undefined ? 'Connecting to the Move' : 'Making a clip here needs the Editor Link module, loaded in a Master FX slot of this set';
  if (!drum && !tp.link) return tp.link === undefined ? 'Connecting to the Move' : 'Melodic tracks need the Editor Link module, loaded in a Master FX slot of this set';
  if (!c || orig[cur[0]][cur[1]] === 'null') return 'Waiting for the Move to save this clip';
  if (Math.abs(c.loopStart - Math.round(c.loopStart * rate()) / rate()) > EPS) return 'Only clips whose loop starts on one of the Move’s steps can be edited live';
  return isDirty(...cur) && !stepping ? 'This clip has unsaved edits from before the set was opened. Open another set on the Move to save them, or press Reload to drop them' : '';
}
const watchClip = () => api('/api/live', { watch: { track: cur[0], slot: cur[1] } });
function adopt(d, t, s) { // take one clip from a fresh copy of the set
  const c = d.tracks[t].slots[s];
  clips[t][s] = c && { ...c, source: s }; orig[t][s] = JSON.stringify(clips[t][s]);
}
async function startSteps() {
  if (stepping || starting || !set || canStep()) return;
  starting = true; status(); transport();
  const at = cur, id = set.id;
  try {
    connect();
    // Pick up anything changed on the Move since this set was loaded.
    if (!touched.has(at.join())) {
      const d = await api('/api/sets/' + id);
      if (set.id !== id || cur !== at || isDirty(...at)) return;
      follow(d);
      if (set.id !== id || cur !== at || !clip() || canStep()) return;
    }
    await watchClip();
    if (set.id !== id || cur !== at) return;
    onMove = copy(clip().notes); sameGrid(); lastV = 100; undo = undo.filter(s => s.gone); redo = redo.filter(s => s.gone);
    stepping = true; if (/Trying again…$/.test($('banner').textContent)) notice();
  } catch (e) { lost(e.message, true); } finally {
    starting = false; if (set && cur) { buildRows(); changed(); }
    if (cur !== at) autoSteps();
  }
}
const autoSteps = () => { if (auto && !stepping && !starting && set && cur && !canStep()) startSteps(); };
function leaveSteps() { stepping = false; undo = undo.filter(s => s.gone); redo = redo.filter(s => s.gone); api('/api/live', { watch: null }).catch(() => {}); }
// Something went wrong without the module to tell what the Move has now: wait until it has saved, and go on from there.
async function stopSteps(message) {
  if (stepping) leaveSteps();
  if (touched.size) { banner('Waiting for the Move to save…'); message = await settle(17000) || message; }
  banner(message || '', !!message); if (!message) notice(); changed(); setTimeout(autoSteps);
}
// Compare what was pressed with what the Move saved (about 10 s after an edit) and continue from its version.
// Returns a message if they differ.
async function settle(limit) {
  for (;;) {
    const id = set.id, at = lastPress, d = await api('/api/sets/' + id);
    if (set.id !== id || at !== lastPress || !touched.size) return '';
    const notesOf = k => { const [t, s] = k.split(','); return d.tracks[t].slots[s]?.notes; };
    const wrong = [...touched].filter(([k, want]) => keys(notesOf(k)) !== keys(want));
    if (!pressing() && (!wrong.length || quiet() > limit)) {
      if (drag) finish(true);
      const picked = new Set([...sel].map(same));
      for (const k of touched.keys()) { adopt(d, ...k.split(',').map(Number)); awaiting.delete(k); }
      touched.clear();
      if (stepping) { if (!clip()) leaveSteps(); else onMove = copy(clip().notes); }
      sel = new Set((clip()?.notes || []).filter(n => picked.has(same(n))));
      if (wrong.length) { undo = []; redo = []; }
      follow(d); // whatever else was changed on the Move in the meantime
      drawClips(); status(); draw();
      return wrong.length ? 'The clip on the Move didn’t match the editor, so this now shows the Move’s version.' : '';
    }
    await new Promise(r => setTimeout(r, 1500));
  }
}
// ---- changes made on the Move itself: it saves about 10 s after an edit, and the new version is merged in here.
let followed = null; // the save that has been looked at
function follow(d) {
  if (d.sha === set.sha) return 0;
  if (d.tracks.length !== clips.length) { if (dirtyList().length) return -1; show(d); return 1; }
  const moved = [], seen = [];
  d.tracks.forEach((t, i) => t.slots.forEach((c, j) => {
    const k = `${i},${j}`, w = awaiting.get(k), there = tp.filled?.[i]?.includes(j);
    if (there !== undefined && there !== !!c) return; // this save is from before the clip was made or deleted: another follows
    if (touched.has(k)) return;
    if (JSON.stringify(c && { ...c, source: j }) === orig[i][j]) return awaiting.delete(k);
    const early = w?.since && performance.now() - w.since < 8000; // the save can be from before a clip was pasted
    if (w && (w.live ? keys(c?.notes) === keys(w.live) : !early)) seen.push([i, j]);
    else if (!w || !early && (w.since || !tp.link)) moved.push([i, j]); // else this save is older than what the module has shown: another follows
  }));
  // Edited in both places: keep both as they are. set.sha stays old, so saving can't overwrite the Move's version.
  if (moved.some(([i, j]) => isDirty(i, j))) return -1;
  const { open } = set, names = () => JSON.stringify([set.rootNote, set.scale, set.tracks.map(t => t.pads)]), old = names(); set = { ...d, open }; title();
  for (const at of seen) saved(d, ...at);
  for (const at of moved) { awaiting.delete(at.join()); adopt(d, ...at); }
  if (seen.length) refreshed(seen, true);
  if (moved.length) refreshed(moved);
  if (cur && clip() && names() !== old) { buildRows(); changed(); } // another key, scale, or sound on a pad
  return moved.length;
}
// These clips were replaced with the Move's version.
function refreshed(list, sameNotes) {
  const has = at => list.some(([i, j]) => at[0] === i && at[1] === j);
  if (!sameNotes) { undo = undo.filter(s => s.gone || !has(s.at)); redo = redo.filter(s => s.gone || !has(s.at)); }
  if (cur && has(cur)) {
    if (!clip() && live() && tp.empty?.[cur[0]] === cur[1]) newBlank(cur); // the Move stays on the slot, which is empty now
    if (!clip()?.notes) { // gone: on to the clip the Move shows
      const at = lastClip?.set === set.id && [lastClip.track, lastClip.slot];
      if (stepping) leaveSteps(); selectClip(at && clips[at[0]]?.[at[1]]?.notes ? at : anyClip()); return;
    }
    const picked = new Set([...sel].map(same)); sel = new Set(clip().notes.filter(n => picked.has(same(n))));
    if (stepping) { onMove = copy(clip().notes); if (canStep()) leaveSteps(); }
    buildRows();
  }
  changed(); autoSteps();
}

// ---- with the Editor Link module, the clip being edited on the Move arrives the moment it changes, before any save.
const awaiting = new Map(); // "track,slot" -> { file: last saved version, live: notes shown }, until the Move has saved them
let liveClip = null, lastClip = null;
function applyLive() {
  const m = liveClip;
  if (!m || !set?.open || m.set !== set.id || busy || starting || drag) return; // tried again with the next message
  const { track: t, slot: s } = m, k = `${t},${s}`, c = clips[t]?.[s];
  if (!clips[t] || c?.audio) { liveClip = null; return; }
  const live = m.notes.map(([n, t, d, v, x], lid) => ({ lid, n, t, d, v, x })), [a, b] = m.loop || (c ? [c.loopStart, c.loopEnd] : [0, bar()]);
  const is = x => x && keys(x.notes) === keys(live) && Math.abs(x.loopStart - a) < EPS && Math.abs(x.loopEnd - b) < EPS;
  // Presses from here are still landing: what the Move has now is on its way to what is shown.
  if (touched.has(k) && resync === 'kept' && (pressing() || quiet() < 150)) return;
  if (touched.has(k) && !is(c)) {
    if (pressing()) return;
    if (!resync && k === cur?.join() && stepping && settled(c, live, a, b)) { liveClip = null; return; }
    if (!resync && quiet() < 1000) return;
  }
  const kept = touched.has(k) && resync === 'kept'; if (touched.has(k)) resync = '';
  liveClip = null;
  if (is(c) || isDirty(t, s)) return;
  const file = touched.has(k) ? null : awaiting.get(k)?.file ?? orig[t][s];
  touched.delete(k);
  if (is(JSON.parse(file))) { clips[t][s] = JSON.parse(file); awaiting.delete(k); }
  else {
    clips[t][s] = { ...(c || { name: '', audio: false, envelopes: 0 }), loopStart: a, loopEnd: b, notes: live, source: s };
    awaiting.set(k, { file, live: copy(live) }); // a copy: the clip's own notes can be edited here
  }
  orig[t][s] = JSON.stringify(clips[t][s]);
  refreshed([[t, s]], kept);
}
// A clip that has been deleted on the Move, for longer than a set takes to load.
let missing = new Map();
function dropDeleted() {
  if (!tp.filled || !set?.open || !tp.saved?.startsWith(set.id) || busy || starting || drag || pressing()) return;
  const now = performance.now(), away = [];
  clips.forEach((t, i) => t.forEach((c, j) => {
    const k = `${i},${j}`;
    if (!c?.notes || !tp.filled[i] || tp.filled[i].includes(j)) return missing.delete(k);
    if (!missing.has(k)) missing.set(k, now); else if (now - missing.get(k) > 1500) away.push([i, j]);
  }));
  if (away.length && tp.filled.some(t => t.length)) { notice(); gone(away); }
}
function gone(list) {
  for (const [i, j] of list) { const k = `${i},${j}`; clips[i][j] = null; orig[i][j] = 'null'; for (const m of [touched, awaiting, missing]) m.delete(k); }
  if (liveClip && list.some(([i, j]) => i === liveClip.track && j === liveClip.slot)) liveClip = null;
  refreshed(list);
}
// The Move's knobs turn in small steps, so what it ends up with can be a hair off what was drawn. Take over its values.
// Up to the clip's end a length can be a whole click short: a note that reaches over it would be split there.
const ahead = n => n.t < clip().loopStart - 1e-9; // recorded before the first step, if only by a hair: never the same as one on it
const near = (drawn, there) => drawn.n === there.n && ahead(drawn) === ahead(there) && Math.abs(drawn.t - there.t) < Math.max(.0014, .0056 / rate()) && Math.abs(drawn.v - there.v) < .51
  && (Math.abs(drawn.d - there.d) < .0128 || drawn.d > there.d && drawn.d - there.d < .0265 && drawn.t + drawn.d > clip().loopEnd - .015);
function settled(c, live, loopStart, loopEnd) {
  // One from just before the start that was the rest of a note held past the end goes when that is changed, and is made again on the first step.
  for (const n of c.notes) if (ahead(n) && !live.some(m => m.n === n.n && ahead(m)) && !c.notes.some(o => o !== n && o.n === n.n && Math.abs(o.t - loopStart) < 1e-3)) { const m = live.find(m => m.n === n.n && Math.abs(m.t - loopStart) < 1e-3); if (m) n.t = m.t; }
  // What is left of a hit from just before the start, after another landed on the first step, can go at any time.
  c.notes = c.notes.filter(n => n.t > loopStart - 1e-9 || n.d > 1e-5 || live.some(m => m.n === n.n && m.t < loopStart - 1e-9));
  if (c.notes.length !== live.length || Math.abs(c.loopStart - loopStart) > EPS || Math.abs(c.loopEnd - loopEnd) > EPS) return false;
  const free = new Set(live), pairs = [];
  for (const n of c.notes) { const m = [...free].find(m => near(n, m)); if (!m) return false; free.delete(m); pairs.push([n, m]); }
  for (const [n, m] of pairs) { n.t = m.t; n.d = m.d; n.v = m.v; n.x = m.x; }
  onMove = copy(c.notes); touched.set(cur.join(), copy(c.notes)); orig[cur[0]][cur[1]] = JSON.stringify(c);
  drawClips(); status(); draw();
  return true;
}
// The Move has saved the notes that were shown live. Tie them to the saved ones, which also hold pressure and bend,
// so that edits made here in the meantime keep those.
function saved(d, t, s) {
  const k = `${t},${s}`, { live } = awaiting.get(k), pool = new Map();
  if (!live) { adopt(d, t, s); awaiting.delete(k); return; } // an audio clip
  for (const n of d.tracks[t].slots[s].notes) pool.set(same(n), n);
  const tie = notes => notes.map(n => { const f = n.lid === undefined ? null : pool.get(same(live[n.lid])); return f ? { src: f.src, n: n.n, t: n.t, d: n.d, v: n.v, x: f.x } : n; });
  const mine = isDirty(t, s) ? { ...clips[t][s], notes: tie(clips[t][s].notes) } : null;
  for (const u of [...undo, ...redo]) if (u.at[0] === t && u.at[1] === s) { const c = JSON.parse(u.data); if (c) { c.notes = tie(c.notes); u.data = JSON.stringify(c); } }
  adopt(d, t, s); if (mine) clips[t][s] = mine;
  awaiting.delete(k);
}
setInterval(async () => {
  const v = tp.saved;
  if (!v || v === followed || !set?.open || !v.startsWith(set.id) || busy || starting || checking || drag || touched.size) return;
  checking = true;
  try {
    const id = set.id, d = await api('/api/sets/' + id);
    if (set.id !== id || busy || starting || drag || touched.size) return; // look again shortly
    const n = follow(d); followed = v;
    if (n > 0) banner('Updated with what you changed on the Move.');
    if (n < 0) banner('A clip you’re editing here was also changed on the Move. Reload to get the Move’s version; your unsaved edits here would be lost.', true);
  } catch (e) { followed = v; banner(e.message, true); } finally { checking = false; }
}, 500);

const cellOf = n => Math.floor((n.t + 1e-9) * rate()); // a step holds the hits that start in it, played early or late
const finer = () => rate() < 16 ? '. A finer step grid on the Move (Shift + step 3) can make room for both' : '';
function changes(before, now) {
  const a = new Set(before.map(same)), b = new Set(now.map(same));
  return { removed: before.filter(n => !b.has(same(n))), added: now.filter(n => !a.has(same(n))), kept: before.filter(n => b.has(same(n))) };
}
// Hits that a plain press of their step adds or takes away, or null if the change needs more than that.
function stepDiff(before, now) {
  const { removed, added, kept } = changes(before, now), hits = [], { loopStart: start, loopEnd: end } = clip();
  for (const n of [...removed, ...added]) {
    const isNew = added.includes(n), k = cellOf(n), at = k / rate();
    if (n.n < 36 || n.n > 51 || at < start - EPS || at >= end - EPS) return null; // a press before the start would move the start

    if (kept.some(o => o.n === n.n && cellOf(o) === k)) return null;
    if (isNew && (Math.abs(n.t - at) > 1e-3 || Math.abs(n.d - 1 / rate()) > 1e-3 || n.v !== 100)) return null;
    hits.push([n.n, at]);
  }
  return new Set(hits.map(String)).size === hits.length ? hits : null;
}
// The same as [from, to] pairs, for the module-guided editing of time, length and velocity. A string says why it can't be done.
const EARLY = 'The Move recorded that note a hair before the clip starts, where its steps can’t reach it. It can only be changed on the Move, or deleted together with everything else on its pad';
let bare = false; // may notes that have to be made again lose their recorded pressure? Undo brings it back
function noteDiff(before, now, { start, end }) {
  const { removed, added } = changes(before, now), ops = [], out = n => n && [n.n, n.t, n.d, n.v];
  const id = n => n.lid !== undefined ? 'l' + n.lid : n.src != null ? 's' + n.src : null;
  const pair = (a, b) => { left.delete(b); ops.push([a, b]); };
  for (const a of removed.filter(n => n.t < start - 1e-9)) { // one that is only cut short by a note on the first step: the Move does that
    const b = added.find(b => b.n === a.n && b.t === a.t && b.v === a.v && b.d < a.d); if (b) { removed.splice(removed.indexOf(a), 1); added.splice(added.indexOf(b), 1); }
  }
  const left = new Set(added), rest = removed.filter(a => { const b = id(a) && [...left].find(b => id(b) === id(a)); if (b) pair(a, b); return !b; });
  for (const a of rest) {
    const b = [...left].filter(b => b.n === a.n && !id(b)).sort((x, y) => Math.abs(x.t - a.t) - Math.abs(y.t - a.t))[0];
    b ? pair(a, b) : ops.push([a, null]);
  }
  for (const b of left) ops.push([null, b]);
  if (drum && [...removed, ...added].some(n => n.n < 36 || n.n > 51)) return 'Only the 16 main pads can be changed live';
  const early = n => n && n.t < start - 1e-9 && n.t > start - (start ? 1e-3 : .05), emptied = n => drum && !now.some(o => o.n === n.n); // all hits of a pad can go at once, also those
  if (ops.some(([a, b]) => early(b) || early(a) && (b || !emptied(a)))) return EARLY;
  if ([...removed, ...added].some(n => n.t < start - 1e-9 && !early(n) || n.t >= end - EPS)) return 'Only notes inside the loop can be changed live';
  // A step press or hold works on every hit the pad has in that step. So those go together, and what stays of them is made again.
  const cell = n => n.n + '/' + cellOf(n), crowds = new Map(), stirred = new Set(removed.map(cell));
  for (const n of before) if (stirred.has(cell(n))) crowds.set(cell(n), [...(crowds.get(cell(n)) || []), n]);
  for (const n of [...crowds.values()].filter(l => l.length > 1).flat()) {
    const i = ops.findIndex(([a]) => a === n), b = i < 0 ? now.find(o => same(o) === same(n)) : ops[i][1];
    if (b && n.x && !bare) return 'Two notes share a step there, and one has recorded pressure or bend, which would be lost';
    if (i >= 0) ops.splice(i, 1);
    ops.push([n, null]); if (b) ops.push([null, b]);
  }
  if (ops.some(([, b]) => b && now.some(o => o !== b && cell(o) === cell(b)))) return drum ? 'Two hits on one pad can’t be put in the same step live' + finer() : 'The same pitch can’t be put in one step twice live' + finer();
  if (!bare && drum && ops.some(([a, b]) => a?.x && b && a.n !== b.n)) return 'That hit has recorded pressure, which would be lost on another pad';
  return ops.length > 256 ? `That’s ${ops.length} notes at once, and live it can be up to 256` : ops.map(o => o.map(out));
}
// Undo brings back values as they were drawn; where the Move already has them to within a knob's step, there is nothing to do.
function tune(c) {
  const free = new Set(onMove);
  for (const n of c.notes) { const m = [...free].find(m => same(m) === same(n)) || [...free].find(m => near(n, m)); if (m) { free.delete(m); n.t = m.t; n.d = m.d; n.v = m.v; } }
}
// Notes can only be changed inside the loop. One that gets shorter does so after them, so until then they have all of it.
const shrinks = (c, was) => c.loopStart >= was.loopStart && c.loopEnd <= was.loopEnd;
const within = (c, was) => { const l = shrinks(c, was) ? was : c; return { start: l.loopStart, end: l.loopEnd }; };
function sendSteps() {
  if (!stepping || !cur) return;
  const c = clip(), fresh = c.blank, o = fresh ? { loopStart: 0, loopEnd: bar() } : JSON.parse(orig[cur[0]][cur[1]]);
  const back = why => {
    c.notes = copy(onMove); c.loopStart = o.loopStart; c.loopEnd = o.loopEnd; sel.clear(); fields(); layout(); banner(why, true); drawClips(); draw();
    if (!tp.link) lastV = 100;
    dropIdle();
  };
  // What was refused, or changed nothing, must not stay behind as an undo step that does nothing.
  const idle = u => { const b = JSON.parse(u.data); return b && b.loopStart === c.loopStart && b.loopEnd === c.loopEnd && keys(b.notes) === keys(c.notes); };
  const dropIdle = () => { for (const l of [undo, redo]) while (l.length && !l[l.length - 1].gone && !l[l.length - 1].double && idle(l[l.length - 1])) l.pop(); };
  const moved = c.loopStart !== o.loopStart || c.loopEnd !== o.loopEnd, on = (t, grid) => Math.abs(t / grid - Math.round(t / grid)) < EPS;
  if (moved && !tp.link) return back('Changing the loop live needs the Editor Link module, loaded in a Master FX slot of this set.');
  if (moved && !((c.loopStart === o.loopStart || on(c.loopStart, bar())) && on(c.loopEnd, S16) && c.loopStart < c.loopEnd && c.loopEnd <= 16 * bar() + EPS)) return back('Live, a loop has to start on a bar line and end on a 1/16 step, and can’t go past bar 16.');
  const known = new Set(onMove.map(same));
  for (const n of c.notes) if (n.t < c.loopEnd - EPS && n.t + n.d > c.loopEnd && !known.has(same(n))) n.d = c.loopEnd - n.t;
  tune(c);
  // Pressing a step adds or removes, whichever it is, so with the module every note is looked up on the Move first.
  const hits = keys(onMove) === keys(c.notes) ? [] : drum && !tp.link ? stepDiff(onMove, c.notes) : null;
  if (hits && !hits.length && !moved) { dropIdle(); if (!fresh) orig[cur[0]][cur[1]] = JSON.stringify(c); return; } // as on the Move
  const ops = hits || (tp.link ? noteDiff(onMove, c.notes, within(c, o)) : 'That needs the Editor Link module, loaded in a Master FX slot of this set');
  if (typeof ops === 'string') return back(ops + '.');
  if (tp.steps !== 'ok') return back('Not changed. ' + (BLOCKED[tp.steps] || (() => 'Still connecting to the Move'))() + ', then try again.');
  markSent(c); banner('');
  const notes = ops.length && { [hits ? 'hits' : 'ops']: ops, ...(bare && { bare }) }, loop = moved && { loop: [c.loopStart, c.loopEnd] };
  for (const what of fresh && notes ? [{ ...notes, ...loop }] : shrinks(c, o) ? [notes, loop] : [loop, notes]) if (what) post(what);
}
function markSent(c) { // these notes are on their way to the Move, so they aren't unsaved
  if (c.blank) { delete c.blank; clips[cur[0]][cur[1]] = c; blank = null; }
  onMove = copy(c.notes); lastPress = performance.now(); pressAt = cur.join(); touched.set(pressAt, copy(c.notes));
  orig[cur[0]][cur[1]] = JSON.stringify(c);
}
function post(what) {
  undo = undo.filter(s => !s.gone); // from here on the Move's Undo would take this back instead
  const press = { id: ++pressId, track: cur[0], slot: cur[1], ...what };
  sending = sending.then(() => api('/api/live', { press })).catch(e => run(() => stopSteps(e.message))); // one after the other, in order
}
// Work the Move's own controls. Comes back with what was in the way, or ''.
function act(what, at = cur || [0, 0], more) {
  const press = { id: ++pressId, act: what, track: at[0], slot: at[1], ...more };
  const result = new Promise(done => waits.set(press.id, done));
  sending = sending.then(() => api('/api/live', { press })).catch(e => { waits.get(press.id)?.(e.message || 'off'); waits.delete(press.id); });
  transport(); return result;
}
// The Move does these itself. What it made shows up through the module.
function ready() {
  const why = locked() ? whyLocked() : tp.steps !== 'ok' ? (BLOCKED[tp.steps] || (() => 'Still connecting to the Move'))() + ', then try again.' : '';
  if (why) banner(why, true); else banner('');
  return !why;
}
function doubleLive() {
  if (!ready()) return;
  const c = clip(), before = JSON.stringify(c), n = c.loopEnd;
  markSent(c); post({ double: true }); resync = 'kept'; sel.clear();
  if (redo[redo.length - 1]?.double) redo.pop(); else redo = [];
  undo.push({ at: cur, data: before, double: n, press: pressId }); changed();
}
function duplicateLive() {
  if (!ready()) return;
  markSent(clip()); post({ dup: true }); goTo = { id: pressId, track: cur[0] }; transport();
}
setInterval(async () => {
  if (!touched.size || busy || checking || drag || quiet() < 11500) return;
  checking = true;
  try { const why = await settle(17000); if (why) banner(why, true); } catch (e) { banner(e.message, true); } finally { checking = false; }
}, 1000);
addEventListener('focus', () => { if (stepping) watchClip().catch(() => {}); }); // another tab may have taken over

// ---- drawing
function draw() {
  if (!cur) return;
  if (!$('toolsPanel').hidden) toolsFor();
  const cv = $('cv'), v = $('scroll'), W = v.clientWidth, H = v.clientHeight, dpr = devicePixelRatio || 1;
  if (!W) return;
  cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + 'px'; cv.style.height = H + 'px';
  const g = cv.getContext('2d'), c = clip(), z = +$('zoom').value, color = COLORS[cur[0] % 4], bottom = H - VEL;
  const X = t => KEY + t * z - v.scrollLeft, Y = r => RULER + r * rh - v.scrollTop; hot = pointed();
  g.scale(dpr, dpr); g.font = FONT; g.textBaseline = 'middle';
  g.fillStyle = '#1b1c1f'; g.fillRect(0, 0, W, H);
  g.save(); g.beginPath(); g.rect(KEY, RULER, W - KEY, bottom - RULER); g.clip();
  rows.forEach((r, i) => {
    const y = Y(i); if (y < -rh || y > bottom) return;
    const black = !drum && [1, 3, 6, 8, 10].includes(r.n % 12);
    g.fillStyle = !drum && r.n % 12 === set.rootNote ? '#2c2f35' : (folded() ? !r.fits : black || (drum && i % 2)) ? '#1d1f22' : '#25272b'; g.fillRect(KEY, y, W, rh - 1);
  });
  g.restore();
  let st = step(); while (st * z < 7) st *= 2;
  const beat1 = set.timeSignature.lower > 4 ? .5 : 1;
  for (let b = barAt(v.scrollLeft / z), i = 0; X(b + i * st) < W; i++) {
    if (i * st > bar() - EPS) { b += bar(); i = 0; }
    const t = b + i * st, x = Math.round(X(t)) + .5; if (x < KEY) continue;
    const inBar = !i, beat = Math.abs(i * st / beat1 - Math.round(i * st / beat1)) < EPS;
    g.strokeStyle = inBar ? '#62666d' : beat ? '#41454b' : '#303338'; g.beginPath(); g.moveTo(x, inBar ? 4 : RULER); g.lineTo(x, H); g.stroke();
    if (inBar) { g.fillStyle = '#9b9fa5'; g.fillText(Math.round(t / bar()) + 1, x + 4, 10); }
  }
  const quiet_ = drum ? padMutes(cur[0]) : new Set();
  g.save(); g.beginPath(); g.rect(KEY, RULER, W - KEY, bottom - RULER); g.clip(); drawBehind(g, X, Y, W, bottom, z);
  for (const n of c.notes) {
    const x = X(n.t), y = Y(rowOf.get(n.n)), w = Math.max(3, n.d * z - 1);
    if (x > W || x + w < KEY) continue;
    g.globalAlpha = (quiet_.has(n.n) ? .4 : 1) * (n.t >= c.loopEnd - EPS || n.t + n.d <= c.loopStart + EPS ? .3 : 1) * (.45 + .55 * n.v / 127);
    g.fillStyle = color; g.fillRect(x, y, w, rh - 1); g.globalAlpha = 1;
    if (hot.has(n)) { g.fillStyle = 'rgba(255,255,255,.6)'; g.fillRect(x, y, w, rh - 1); }
    if (sel.has(n) || hot.has(n)) { g.strokeStyle = '#fff'; g.lineWidth = 2; g.strokeRect(x + 1, y + 1, Math.max(1, w - 2), rh - 3); g.lineWidth = 1; }
  }
  if (drag?.kind === 'box') { g.strokeStyle = '#fff'; g.strokeRect(drag.x0 - v.scrollLeft, drag.y0 - v.scrollTop, drag.x - drag.x0, drag.y - drag.y0); }
  g.restore();
  g.fillStyle = '#17181a'; g.fillRect(KEY, bottom, W, VEL); g.strokeStyle = '#4a4e55'; g.beginPath(); g.moveTo(0, bottom + .5); g.lineTo(W, bottom + .5); g.stroke();
  g.save(); g.beginPath(); g.rect(KEY, bottom, W, VEL); g.clip();
  if (lane !== 'Velocity') drawLane(g, X, W, H, color); else for (const n of c.notes) { const h = n.v / 127 * (VEL - 14), x = X(n.t); g.fillStyle = sel.has(n) ? '#fff' : color; g.fillRect(x, H - 4 - h, 3, h); g.fillRect(x - 1, H - 4 - h, 7, 3); }
  for (const n of hot) { const h = n.v / 127 * (VEL - 14), x = X(n.t); g.fillStyle = '#fff'; g.fillRect(x - 1, H - 4 - h, 5, h); g.fillRect(x - 4, H - 5 - h, 11, 5); }
  g.restore();
  g.fillStyle = 'rgba(12,13,14,.55)';
  const a = Math.max(KEY, X(c.loopStart)), b = Math.max(KEY, X(c.loopEnd));
  if (a > KEY) g.fillRect(KEY, 0, a - KEY, H); if (b < W) g.fillRect(b, 0, W - b, H);
  g.fillStyle = color; if (b > a) g.fillRect(a, 0, b - a, 3);
  g.fillStyle = '#202225'; g.fillRect(0, 0, KEY, H);
  const alone = drum && soloed(cur[0], quiet_); // names first: they never run into M and S
  g.save(); g.beginPath(); g.rect(0, RULER, KEY - 4, bottom - RULER); g.clip();
  const used = new Set(c.notes.map(n => n.n)); // notes outside the scale get their name when the clip has them
  rows.forEach((r, i) => {
    const y = Y(i); if (y < -rh || y > bottom || !(drum || r.fits || used.has(r.n))) return;
    if (heard === r.n) { g.fillStyle = '#41454b'; g.fillRect(0, y, KEY, rh - 1); }
    if (drum && main(r.n)) for (const [k, on, on_] of [['M', quiet_.has(r.n) && alone === null, '#f0a03c'], ['S', alone === r.n, '#5fb8e6']]) {
      const x = KEY - (k === 'M' ? 43 : 23); g.fillStyle = on ? on_ : '#2c2f33'; g.fillRect(x, y + 3, 17, rh - 7); g.fillStyle = on ? '#17181a' : '#8b9096'; g.fillText(k, x + (k === 'M' ? 4 : 5), y + rh / 2);
    }
    g.fillStyle = drum ? quiet_.has(r.n) ? '#6d7177' : '#c9cbce' : !r.fits ? '#85898f' : r.n % 12 === set.rootNote ? '#fff' : '#c9cbce'; g.fillText(r.name, 8, y + rh / 2);
  });
  g.restore();
  if ($('lane').hidden) { g.fillStyle = '#9b9fa5'; g.fillText('Velocity', 8, bottom + 14); }
  if (hot.size) { // which ones, as they can be scrolled out of view
    const vs = [...hot].map(n => Math.round(n.v)), lo = Math.min(...vs), hi = Math.max(...vs), names = [...hot].sort((a, b) => a.n - b.n).map(n => rows[rowOf.get(n.n)]?.name).join(', ');
    g.fillStyle = '#fff'; g.fillText(g.measureText(names).width > KEY - 12 ? `${hot.size} notes` : names, 8, bottom + 36); g.fillText((lo === hi ? lo : `${lo}–${hi}`) + (drag?.from && drag.k !== 1 ? `  (${Math.round(drag.k * 100)}%)` : ''), 8, bottom + 54);
  }
}

// ---- the track behind: its notes at their own pitch or pad, or if one track has drums and the other doesn't, just when they start
let behind = null;
function behindClip() {
  if (behind === null || behind === cur[0]) return null;
  const t = clips[behind], now = live() ? tp.now[behind] : null;
  return t && (t[now]?.notes ? t[now] : t[cur[1]]?.notes ? t[cur[1]] : t.find(c => c?.notes)) || null;
}
function listBehind() {
  const o = [new Option('Nothing', '')]; set.tracks.forEach((t, i) => { if (t.kind === 'midi' && i !== cur?.[0] && clips[i].some(c => c?.notes)) o.push(new Option(trackName(i), i)); });
  if (behind !== null && !o.some(x => x.value === String(behind)) && behind !== cur?.[0]) behind = null;
  $('behind').replaceChildren(...o); $('behind').value = behind === null || behind === cur?.[0] ? '' : behind; $('behind').disabled = o.length < 2;
}
function drawBehind(g, X, Y, W, bottom, z) {
  const b = behindClip(), c = clip(); if (!b) return;
  const len = b.loopEnd - b.loopStart, alike = drum === !!set.tracks[behind].pads, color = COLORS[behind % 4]; // both loops start together, and the shorter one repeats
  g.fillStyle = color;
  for (let from = c.loopStart; from < c.loopEnd - EPS; from += len) for (const n of b.notes) {
    if (n.t < b.loopStart - EPS || n.t >= b.loopEnd - EPS) continue;
    const t = from + n.t - b.loopStart, x = X(t), w = Math.max(3, Math.min(n.d, c.loopEnd - t) * z - 1); if (t >= c.loopEnd - EPS || x > W || x + w < KEY) continue;
    const row = rowOf.get(n.n); if (alike && row === undefined) continue;
    g.globalAlpha = alike ? .3 : .16; if (alike) g.fillRect(x, Y(row), w, rh - 1); else g.fillRect(x, RULER, Math.min(w, 6), bottom - RULER);
  }
  g.globalAlpha = 1;
}
// ---- the lane at the bottom: velocity, or what was played or recorded along with the notes. That comes from the last save and can only be looked at.
let lane = 'Velocity';
const played = () => cur && set.played?.[cur.join()];
function lanes() {
  const p = played(), kinds = new Set(Object.values(p?.notes || {}).flatMap(Object.keys)), names = ['Velocity', ...['Pressure', 'PitchBend'].filter(k => kinds.has(k)), ...(p?.lanes || []).map((_, i) => 'lane' + i)];
  const label = k => k === 'PitchBend' ? 'Pitch bend' : k.startsWith('lane') ? (l => (l.pad != null ? `${l.pad - 35} ` : '') + l.name)(p.lanes[+k.slice(4)]) : k;
  if (!names.includes(lane)) lane = 'Velocity';
  $('lane').replaceChildren(...names.map(k => new Option(label(k), k))); $('lane').value = lane; $('lane').hidden = names.length < 2; $('lane').style.maxWidth = KEY - 10 + 'px';
}
function drawLane(g, X, W, H, color) {
  const p = played(), base = H - 5, tall = VEL - 14, c = clip(); if (!p) return;
  const curve = (points, x, y, end) => { // each value holds or leads to the next
    g.beginPath(); points.forEach(([t, v], i) => i ? g.lineTo(x(t), y(v)) : g.moveTo(x(t), y(v))); if (points.length) g.lineTo(end, y(points[points.length - 1][1])); g.stroke();
  };
  g.strokeStyle = color; g.lineWidth = 1.5; g.fillStyle = '#9b9fa5';
  if (lane.startsWith('lane')) {
    const { points } = p.lanes[+lane.slice(4)], vs = points.map(q => q[1]), lo = Math.min(...vs), hi = Math.max(...vs), say = v => +v.toPrecision(3);
    if (points.length) { curve(points, X, v => base - (hi > lo ? (v - lo) / (hi - lo) : .5) * tall, X(Math.max(c.loopEnd, points[points.length - 1][0]))); g.fillText(say(hi), KEY + 4, H - VEL + 9); if (hi > lo) g.fillText(say(lo), KEY + 4, H - 8); }
  } else {
    const bend = lane === 'PitchBend', file = set.tracks[cur[0]].slots[cur[1]]?.notes || [], known = new Map(file.map(n => [same(n), n.src]));
    const top = bend ? Math.max(1024, ...Object.values(p.notes).flatMap(n => (n.PitchBend || []).map(q => Math.abs(q[1])))) : 127, y = v => bend ? base - tall / 2 - v / top * tall / 2 : base - v / top * tall;
    if (bend) { g.globalAlpha = .4; g.beginPath(); g.moveTo(KEY, y(0)); g.lineTo(W, y(0)); g.stroke(); g.globalAlpha = 1; }
    for (const n of c.notes) { const q = p.notes[n.src ?? known.get(same(n))]?.[lane]; if (q?.length) curve(q, t => X(n.t + Math.min(t, n.d)), y, X(n.t + n.d)); }
  }
  g.lineWidth = 1;
}

// ---- pointer
function at(e) {
  const v = $('scroll'), r = v.getBoundingClientRect(), vx = e.clientX - r.left, vy = e.clientY - r.top;
  const x = vx + v.scrollLeft, y = vy + v.scrollTop, t = (x - KEY) / +$('zoom').value;
  return { vx, vy, x, y, t, row: Math.floor((y - RULER) / rh), vel: vy > v.clientHeight - VEL, name: vx <= KEY && vy > RULER && vy < v.clientHeight - VEL && onName(vx, Math.floor((y - RULER) / rh)), grid: vx > KEY && vy > RULER && vx < v.clientWidth && vy < v.clientHeight };
}
// What is under the pointer on the left: a name, M or S.
function onName(x, row) {
  const r = rows[row]; if (!r || !(drum || r.fits || clip()?.notes.some(n => n.n === r.n))) return '';
  return drum && main(r.n) && x >= KEY - 43 && x < KEY - 5 ? (x < KEY - 25 ? 'M' : 'S') : 'name';
}
function hit(p) {
  const z = +$('zoom').value;
  const row = [...clip().notes].reverse().filter(n => rowOf.get(n.n) === p.row);
  for (const n of row) { const w = n.d * z, x = (p.t - n.t) * z; if (x >= 0 && x <= Math.max(w, 4)) return { n, edge: x > w - Math.min(6, w / 3) }; }
  // A short note leaves no room for its handle, so there it reaches a little past the end. A click there without a drag
  // is for the step that is there.
  for (const n of row) { const w = n.d * z, x = (p.t - n.t) * z; if (w < 14 && x > w && x <= Math.max(w, 4) + 7) return { n, edge: true, past: true }; }
  return null;
}
// The notes whose velocity a press at p changes: all that start there, or only the selected ones among them.
function velocityAt(p) {
  const near = clip().notes.filter(n => Math.abs((n.t - p.t) * +$('zoom').value) < 6), some = near.filter(n => sel.has(n));
  return some.length ? some : near;
}
// At one of several selected notes it changes them all, each in proportion.
function together(p) {
  const near = velocityAt(p), all = [...sel].filter(n => clip().notes.includes(n) && inLoop(n));
  return all.length > 1 && near.some(n => all.includes(n)) ? all : null;
}
let mouse = null, hot = new Set(); // where the pointer is, and the notes that are highlighted for it
function pointed() {
  const p = cur && mouse && at(mouse);
  if (!p || lane !== 'Velocity' || !(drag ? drag.kind === 'vel' : p.vel && p.grid)) return new Set();
  return new Set(drag ? drag.from?.keys() || velocityAt(p) : together(p) || velocityAt(p));
}
function hovered(e) {
  mouse = e && { clientX: e.clientX, clientY: e.clientY };
  const now = pointed(); if (now.size !== hot.size || [...now].some(n => !hot.has(n))) draw();
}
const drawn = (p, free) => ({ src: null, n: rows[p.row].n, t: free ? p.t : snap(p.t, x => Math.floor(x + EPS)), d: step(), v: lastV, x: false });
const level = p => ($('scroll').clientHeight - 4 - p.vy) / (VEL - 14) * 127;
function setVel(p) {
  if (drag.from) { // the note that was grabbed follows the pointer, the others keep their proportion to it
    drag.k = Math.max(0, drag.held + level(p) - drag.y) / drag.held; return Notes.scale(drag.from, drag.k);
  }
  const val = Math.max(1, Math.min(127, Math.round(level(p))));
  for (const n of velocityAt(p)) { n.v = val; lastV = val; }
}
$('scroll').addEventListener('pointerdown', e => {
  if (e.button || !cur || busy) return;
  const p = at(e); mouse = { clientX: e.clientX, clientY: e.clientY };
  if (p.name) { const k = p.name, n = rows[p.row].n; return k === 'name' ? hear(n) : mutePad(n, k === 'S'); }
  if (!p.grid) return;
  if (p.vel && lane !== 'Velocity') { banner('This was played or recorded on the Move. It can only be looked at here.'); refusal = 'lane'; return; }
  if (locked()) return banner(whyLocked(), true);
  $('scroll').setPointerCapture(e.pointerId);
  const before = snapshot();
  if (p.vel) {
    const all = together(p), y = level(p), off = n => Math.abs(n.v - y); drag = { kind: 'vel', before };
    if (all) Object.assign(drag, { y, held: velocityAt(p).filter(n => all.includes(n)).reduce((a, b) => off(b) < off(a) ? b : a).v, from: new Map(all.map(n => [n, { ...n }])) });
    setVel(p); return draw();
  }
  const h = hit(p);
  if (h) {
    if (e.shiftKey) { sel.has(h.n) ? sel.delete(h.n) : sel.add(h.n); return draw(); }
    const was = sel.has(h.n); if (!was) { sel.clear(); sel.add(h.n); }
    drag = { kind: h.edge ? 'size' : 'move', before, n: h.n, p, past: h.past && { free: e.altKey }, from: new Map([...sel].map(n => [n, { ...n }])) };
  } else if (e.shiftKey) drag = { kind: 'box', x0: p.x, y0: p.y, x: p.x, y: p.y };
  else if (folded() && rows[p.row] && !rows[p.row].fits) { banner(`${rows[p.row].name} isn’t in ${NAMES[set.rootNote]} ${set.scale}. Turn off Scale lock to add it.`); refusal = true; return; }
  else if (rows[p.row] && p.t >= 0) {
    const n = drawn(p, e.altKey);
    if (refusal) banner(''); clip().notes.push(n); sel.clear(); sel.add(n);
    drag = { kind: 'size', before, n, p: { ...p, t: n.t + n.d }, from: new Map([[n, { ...n }]]), fresh: true };
  }
  draw();
});
$('scroll').addEventListener('pointermove', e => {
  if (!cur) return;
  const p = at(e);
  hovered(e);
  if (!drag) { const h = p.grid && !p.vel && hit(p); $('scroll').style.cursor = h ? (h.edge ? 'ew-resize' : 'grab') : hot.size ? 'ns-resize' : p.grid ? 'crosshair' : p.name ? 'pointer' : 'default'; $('scroll').title = p.name === 'M' ? 'Mute this pad' : p.name === 'S' ? 'Solo: mute the other pads' : ''; return; }
  if (drag.kind === 'vel') setVel(p);
  else if (drag.kind === 'box') { drag.x = p.x; drag.y = p.y; }
  else {
    if (!drag.moved && Math.hypot(p.vx - drag.p.vx, p.vy - drag.p.vy) < 4) return;
    drag.moved = true;
    const o = drag.from.get(drag.n), q = t => e.altKey ? t : snap(t), dt = p.t - drag.p.t;
    if (drag.kind === 'size') {
      const end = drag.fresh ? (e.altKey ? p.t : snap(p.t, Math.ceil)) : q(o.t + o.d + dt), dd = end - o.t - o.d;
      for (const [n, f] of drag.from) n.d = Math.max(Math.min(f.d, step(), .0625), f.d + dd);
    } else {
      const first = Math.min(...[...drag.from.values()].map(f => f.t));
      let mv = Math.abs(dt * +$('zoom').value) < 4 ? 0 : q(o.t + dt) - o.t, dr = distance(o.n, p.row);
      mv = Math.max(mv, Math.min(0, -first));
      if ([...drag.from.values()].some(f => moved(f.n, dr) === undefined)) dr = drag.dr || 0;
      drag.dr = dr;
      for (const [n, f] of drag.from) { n.t = mv ? Math.max(0, f.t + mv) : f.t; n.n = moved(f.n, dr); }
    }
  }
  draw();
});
function finish(cancel) {
  const d = drag; drag = null; if (!d) return;
  if (d.past && !d.moved && !cancel) {
    const n = drawn(d.p, d.past.free);
    if (n.t > d.n.t + EPS && !(folded() && !rows[d.p.row].fits)) { clip().notes.push(n); sel = new Set([n]); d.from = new Map([[n, { ...n }]]); d.fresh = true; }
  }
  gestures = [gestures[1], !!d.fresh];
  if (d.kind === 'box') {
    const z = +$('zoom').value, [xa, xb] = [d.x0, d.x].sort((a, b) => a - b), [ya, yb] = [d.y0, d.y].sort((a, b) => a - b);
    sel.clear(); for (const n of clip().notes) { const x = KEY + n.t * z, y = RULER + rowOf.get(n.n) * rh; if (x < xb && x + n.d * z > xa && y < yb && y + rh > ya) sel.add(n); }
    return draw();
  }
  if (cancel) { put(cur, JSON.parse(d.before.data)); sel.clear(); return changed(); }
  if (d.kind === 'move' && !d.moved && drum) { const c = clip(); c.notes = c.notes.filter(n => n !== d.n); sel.clear(); }
  else if (d.kind !== 'vel' && (d.moved || d.fresh)) resolve(new Set(d.from.keys()));
  if (snapshot().data !== d.before.data) pushUndo(d.before);
  changed();
}
$('scroll').addEventListener('pointerleave', () => hovered(null));
$('scroll').addEventListener('pointerup', () => finish());
$('scroll').addEventListener('pointercancel', () => finish(true));
$('scroll').addEventListener('dblclick', e => { if (!cur || drum) return; const p = at(e), h = p.grid && !p.vel && hit(p); if (h && !gestures[0]) remove(new Set([h.n])); });
let gestures = [false, false]; // did the last two clicks add a note? A double-click on empty space must not delete what it just added
$('scroll').addEventListener('scroll', draw);
new ResizeObserver(draw).observe($('edit'));

// ---- controls
$('play').onclick = () => transportTo(true); $('halt').onclick = () => transportTo(false);
$('save').onclick = save; $('undo').onclick = () => step_(undo, redo); $('redo').onclick = () => step_(redo, undo);
$('reload').onclick = () => { if (leave()) run(async () => { if (touched.size) await stopSteps(); auto = true; show(await api('/api/sets/' + set.id)); }); };
$('backups').onchange = e => {
  const n = e.target.value, label = e.target.selectedOptions[0].text; e.target.value = '';
  if (n && confirm(`Replace “${set.name}” on the Move with the backup from ${label}? The current version is backed up first.`))
    run(async () => { show(await api(`/api/sets/${set.id}/restore`, { backup: n })); banner('Backup restored.'); });
};
$('lock').onclick = e => {
  lock = !lock; try { localStorage.setItem('scaleLock', lock ? 'on' : 'off'); } catch { /* not kept then */ }
  if (e.detail) e.currentTarget.blur(); // so that Space plays again
  if (refusal) banner(''); buildRows(); layout(); status(); draw();
};
$('grid').onchange = draw; $('zoom').oninput = () => { layout(); draw(); };
$('ls').onchange = $('ll').onchange = e => mutate(c => { // the other field may show a rounded value
  const v = +e.target.value * bar(), s = e.target === $('ls') ? v - bar() : c.loopStart, l = e.target !== $('ll') ? c.loopEnd - c.loopStart : stepping ? Math.round(v / S16) * S16 : v;
  if (s >= 0 && l > 0 && Number.isFinite(s + l)) { c.loopStart = s; c.loopEnd = s + l; }
});
$('ls').addEventListener('change', () => { if (cur) $('scroll').scrollLeft = clip().loopStart * +$('zoom').value; });
const lengthen = by => mutate(c => { const n = (c.loopEnd - c.loopStart) / bar(); c.loopEnd = c.loopStart + (by > 0 ? Math.floor(n + EPS) + 1 : Math.max(1, Math.ceil(n - EPS) - 1)) * bar(); });
$('more').onclick = () => lengthen(1); $('less').onclick = () => lengthen(-1);
$('dbl').onclick = () => stepping ? doubleLive() : mutate(c => {
  const len = c.loopEnd - c.loopStart, add = c.notes.filter(n => n.t < c.loopEnd - EPS && n.t >= c.loopStart - EPS).map(n => ({ ...n, t: Math.max(0, n.t + len) }));
  c.notes = c.notes.filter(n => n.t < c.loopEnd - EPS || n.t >= c.loopEnd + len); c.notes.push(...add); c.loopEnd += len; resolve(new Set(add)); sel.clear();
});
$('dup').onclick = () => { if (stepping) return duplicateLive(); const s = nextEmpty(); if (s >= 0) create(cur[0], s, JSON.parse(JSON.stringify(clip()))); };
addEventListener('keydown', e => {
  if (/^(INPUT|SELECT)$/.test(e.target.tagName) && e.target.type !== 'range') return;
  const m = e.metaKey || e.ctrlKey, k = e.key.toLowerCase(), done = () => e.preventDefault();
  if (m && k === 's') { done(); if (!set?.open) save(); return; }
  if (k === ' ' && !m && set?.open && (e.target.tagName !== 'BUTTON' || e.target === $('play') || e.target === $('halt'))) { done(); if (!e.repeat) transportTo(!tp.playing); return; }
  if (placing && k === 'escape') { done(); return putDown(); }
  if (!cur || busy || drag) return;
  if (m && k === 'c' && !e.shiftKey && !String(getSelection())) { done(); sel.size ? copyNotes() : pickUp(cur); }
  else if (m && k === 'x' && !e.shiftKey && sel.size) { done(); copyNotes(); remove(new Set(sel)); }
  else if (m && k === 'v' && !e.shiftKey) { done(); if (!e.repeat) shelf ? pasteNotes() : paste(cur); }
  else if (m && k === 'd') { done(); if (!e.repeat) repeatNotes(); }
  else if (m && k === 'z') { done(); e.shiftKey ? step_(redo, undo) : step_(undo, redo); }
  else if (m && k === 'a') { done(); sel = new Set(clip().notes); draw(); }
  else if (!m && (k === 'delete' || k === 'backspace')) { done(); remove(new Set(sel)); }
  else if (k === 'escape') { sel.clear(); draw(); }
  else if (sel.size && !m && k.startsWith('arrow') && e.target.type !== 'range') {
    done(); const up = !drum && e.shiftKey ? 12 : 1;
    nudge(k === 'arrowleft' ? -step() : k === 'arrowright' ? step() : 0, k === 'arrowup' ? -up : k === 'arrowdown' ? up : 0);
  }
});
addEventListener('beforeunload', e => { if (set && dirtyList().length) e.preventDefault(); });
setInterval(() => { if (!document.hidden && !busy && !drag) refreshSets().catch(e => banner(e.message, true)); }, 10000);
run(async () => { await refreshSets(); const open = sets.filter(s => s.open); if (open.length === 1) { await load(open[0].id); await arrive(); } });
