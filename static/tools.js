'use strict';
// Copying notes, the note tools, patterns and MIDI files. What they do to the notes is in notes.js, and how that gets to the Move in app.js.
const loopGrid = c => ({ step: step(), bar: bar(), start: c.loopStart, end: c.loopEnd }), many = (n, what = 'note') => `${n} ${what}${n === 1 ? '' : 's'}`;
const inLoop = (n, c = clip()) => n.t >= c.loopStart - (stepping ? 1e-9 : EPS) && n.t < c.loopEnd - EPS;

// Changes the clip through fn, which gives the notes it made or changed, and says so if that went through.
function edit(fn, said) {
  let ns = [];
  bare = true;
  mutate(c => {
    const was = new Map(c.notes.map(n => [n, n.t]));
    ns = fn(c) || []; const room = c.loopEnd - .1 / rate(); // the Move's shortest note still has to fit
    for (const n of ns) if (n.t < c.loopEnd) { if (stepping && n.t > room && n.t !== was.get(n)) n.t = room; n.d = Math.min(n.d, c.loopEnd - n.t); }
    resolve(new Set(ns));
  });
  bare = false;
  const ok = !!clip() && ns.some(n => clip().notes.includes(n)); // what the Move can't do was put back, with the reason in the banner
  if (ok && said) banner(said);
  return ok;
}

// ---- copy, paste and repeat notes
let shelf = null; // { notes, from: the step they start in, len, loopStart, at: "set/track,slot" }
const here = () => set.id + '/' + cur.join();
function copyNotes() {
  const ns = [...sel].filter(n => clip().notes.includes(n)); if (!ns.length) return;
  shelf = { notes: copy(ns), ...Notes.span(ns, loopGrid(clip())), loopStart: clip().loopStart, at: here() };
  if (copied) { copied = null; placing = false; drawClips(); }
  banner(`${many(ns.length)} copied. Point at a step${drum && new Set(ns.map(n => n.n)).size === 1 ? ' or another pad' : ''} and press ${CMD}V, in any clip.` + (ns.some(n => n.x) ? ' Recorded pressure and bend stay behind.' : ''));
}
function pasteNotes() {
  const c = clip(), p = mouse && at(mouse), over = p?.grid && !p.vel && p.t >= 0, single = new Set(shelf.notes.map(n => n.n)).size === 1;
  let dt = over ? snap(p.t, x => Math.floor(x + EPS)) - shelf.from : c.loopStart - shelf.loopStart;
  const dn = over && drum && single && rows[p.row] ? rows[p.row].n - shelf.notes[0].n : 0;
  if (shelf.at === here()) { // where they already are, they go right after
    const there = new Set(c.notes.map(same)), all = () => Notes.copies(shelf.notes, dt, dn).every(n => there.has(same(n)));
    while (shelf.from + dt < c.loopEnd && all()) dt += shelf.len;
  }
  place(shelf.notes, dt, dn, 'pasted');
}
function repeatNotes() {
  const ns = [...sel].filter(n => inLoop(n)); if (!ns.length) return banner(`Select the notes to repeat first, by Shift-dragging around them or with ${CMD}A.`, true);
  place(ns, Notes.span(ns, loopGrid(clip())).len, 0, 'repeated');
}
function place(notes, dt, dn, how) {
  const all = Notes.copies(notes, dt, dn), c = clip(), fits = all.filter(n => !drum || main(n.n)), last = Notes.last(fits.length ? fits : all);
  const end = c.blank && last > c.loopEnd ? Math.min(16, Math.ceil(last / bar() - 1e-3)) * bar() : c.loopEnd; // a new clip gets as long as they need
  const ns = fits.filter(n => inLoop(n, { loopStart: c.loopStart, loopEnd: end })), out = all.length - ns.length;
  if (!fits.length) return banner('These notes are not on any of the 16 pads, so there is nothing to paste here.', true);
  if (!ns.length) return banner(how === 'repeated' ? 'There is no room after these notes in the loop. Add a bar first, with +.' : 'That’s outside the loop.', true);
  const why = out && [fits.length < all.length && 'aren’t on a pad', ns.length < fits.length && 'don’t fit in the loop'].filter(Boolean).join(' or ');
  if (edit(c => { c.loopEnd = end; c.notes.push(...ns); return ns; }, `${many(ns.length)} ${how}.` + (out ? ` ${many(out)} left out: ${out === 1 ? why.replace(/aren’t/, 'isn’t').replace(/don’t/, 'doesn’t') : why}.` : ''))) { sel = new Set(ns.filter(n => clip().notes.includes(n))); draw(); }
}

// ---- the note tools: for the selected notes, or all in the loop
const chosen = () => { const c = clip(), some = [...sel].filter(n => c.notes.includes(n) && inLoop(n)); return some.length ? some : c.notes.filter(n => inLoop(n)); };
const some = () => [...sel].some(n => inLoop(n));
const number = id => { const f = $(id), v = Math.max(+f.min, Math.min(+f.max, Math.round(+f.value || 0))); if (f.value !== String(v)) f.value = v; return v; };
function tool(fn, name) {
  const ns = chosen(); if (!ns.length) return banner('There are no notes in the loop.', true);
  const before = snapshot().data; if (edit(c => fn(ns, c) || ns, `${name}: ${many(ns.length)}.`) && snapshot().data === before) banner(`${name}: nothing to change.`);
}
$('quantize').onclick = () => tool((ns, c) => {
  Notes.quantize(ns, { ...loopGrid(c), amount: +$('qAmount').value / 100 });
  const kept = Notes.merge(ns); c.notes = c.notes.filter(n => !ns.includes(n) || kept.includes(n));
  for (const e of c.notes) if (stepping && e.t < c.loopStart - 1e-9 && e.t > c.loopStart - .05) { // recorded a hair before the start, where it can't be moved: the hit it meets there takes over from it
    const n = kept.find(n => n.n === e.n && n.t - c.loopStart < EPS); if (n) { n.v = Math.max(n.v, e.v); n.d = Math.max(n.d, e.d); }
  }
  return kept;
}, 'Quantized');
$('humanize').onclick = () => tool((ns, c) => Notes.humanize(ns, { ...loopGrid(c), step: stepping ? 1 / rate() : step(), time: number('hTime') / 100 * step(), vel: number('hVel'), all: c.notes }), 'Humanized');
$('ramp').onclick = () => tool(ns => Notes.ramp(ns, number('v0'), number('v1')), 'Velocity changed');
$('reverse').onclick = () => tool((ns, c) => {
  const g = loopGrid(c), from = some() ? Math.max(c.loopStart, Notes.start(ns, g)) : c.loopStart, to = some() ? Math.min(c.loopEnd, Notes.line(Notes.last(ns), g, Math.ceil)) : c.loopEnd;
  const was = ns.map(n => n.d); if (drum) for (const n of ns) n.d = step(); // hits stay on their steps, however short they are
  Notes.reverse(ns, from, to); if (drum) ns.forEach((n, i) => { n.d = was[i]; });
}, 'Reversed');
// All notes at half time make the loop twice as long. At double time they play twice in it.
$('half').onclick = () => {
  const c = clip(), ns = chosen(), all = !some(), g = loopGrid(c), from = all || !ns.length ? c.loopStart : Notes.start(ns, g);
  const need = all ? c.loopStart + 2 * (c.loopEnd - c.loopStart) : Math.max(c.loopEnd, from + 2 * (Notes.last(ns) - from)), end = need > c.loopEnd + EPS ? Math.ceil(need / bar() - 1e-3) * bar() : c.loopEnd;
  if (end > 16 * bar() + EPS) return banner('At half time these notes would go past bar 16, and a clip can’t be longer.', true);
  tool((ns, c) => { Notes.stretch(ns, 2, from); c.loopEnd = end; }, 'Half time');
};
$('twice').onclick = () => tool((ns, c) => {
  const all = !some(), from = all ? c.loopStart : Notes.start(ns, loopGrid(c));
  Notes.stretch(ns, .5, from); if (!all) return ns;
  const more = Notes.copies(ns, (c.loopEnd - c.loopStart) / 2).filter(n => inLoop(n, c)); c.notes.push(...more); return [...ns, ...more];
}, 'Double time');
$('qAmount').oninput = () => { $('qOut').textContent = `${$('qAmount').value} %`; };

// ---- patterns
function loopSteps(c) { // where the steps of the loop are; every bar starts a new grid
  const out = []; for (let b = barAt(c.loopStart); b < c.loopEnd - EPS; b += bar()) for (let t = b, i = 0; t < Math.min(b + bar(), c.loopEnd) - EPS; t = b + ++i * step()) if (t >= c.loopStart - EPS) out.push(t);
  return out;
}
const wantedPattern = count => Notes.pattern({ kind: $('pKind').value, count, vel: number('pVel'), every: number('pEvery'), offset: number('pFrom') - 1, hits: number('pHits'), of: number('pOf'), turn: number('pTurn') - 1, last: number('pLast'), from: number('pSoft') });
const beforeFrom = p => $('pKind').value === 'every' ? p.filter(([i]) => i >= number('pFrom') - 1) : p;
$('fill').onclick = () => {
  const n = +$('pPad').value;
  if (edit(c => {
    const at = loopSteps(c), was = c.notes.filter(x => x.n === n && inLoop(x)), make = beforeFrom(wantedPattern(at.length)).map(([i, v]) => ({ src: null, n, t: at[i], d: was.find(x => Math.abs(x.t - at[i]) < 1e-3)?.d ?? step(), v, x: false }));
    c.notes = c.notes.filter(x => !was.includes(x)); c.notes.push(...make); return make;
  }, `Pattern put on ${$('pPad').selectedOptions[0].text}. ${CMD}Z takes it back.`)) { sel.clear(); draw(); }
};
let pads_ = '';
function toolsFor() { // called with every draw while the panel is open
  const c = clip(); if (!c) return;
  const ns = chosen(), text = !ns.length ? 'There are no notes in the loop yet.' : some() ? `For the ${ns.length === 1 ? 'selected note' : many(ns.length).replace(' ', ' selected ')}.` : `For all ${many(ns.length)} in the loop. Select notes to change only those.`;
  if ($('toolsFor').textContent !== text) $('toolsFor').textContent = text;
  for (const id of ['quantize', 'humanize', 'ramp', 'half', 'twice', 'reverse']) $(id).disabled = !ns.length || locked();
  $('patternPart').hidden = !drum; if (!drum) return;
  const pads = rows.filter(r => main(r.n)).reverse(), key = pads.map(p => p.name).join('\n');
  if (key !== pads_) { const v = $('pPad').value; pads_ = key; $('pPad').replaceChildren(...pads.map(p => new Option(p.name, p.n))); if (v) $('pPad').value = v; }
  for (const l of $('patternPart').querySelectorAll('[data-kind]')) l.hidden = l.dataset.kind !== $('pKind').value;
  const at = loopSteps(c), p = beforeFrom(wantedPattern(at.length)), on = new Map(p), was = c.notes.filter(n => n.n === +$('pPad').value && inLoop(n)).length;
  const beat = set.timeSignature.lower > 4 ? .5 : 1, isBeat = t => { const x = (t - barAt(t)) / beat; return Math.abs(x - Math.round(x)) < EPS; };
  const per = at.filter(t => t < barAt(at[0]) + bar() - EPS).length; $('strip').style.gridTemplateColumns = `repeat(${per > 16 ? 16 : per || 1}, 1fr)`; $('strip').style.setProperty('--c', COLORS[cur[0] % 4]);
  $('strip').replaceChildren(...at.slice(0, 64).map((t, i) => { const x = document.createElement('i'); if (isBeat(t)) x.className = 'beat'; if (on.has(i)) { x.classList.add('on'); x.style.opacity = .35 + .65 * on.get(i) / 127; } return x; }));
  $('pNote').textContent = many(p.length, 'hit') + (at.length > 64 ? ` in ${many(Math.round((c.loopEnd - c.loopStart) / bar()), 'bar')}` : '') + (was ? `, instead of ${was}` : '');
  $('fill').disabled = !p.length || locked();
}
for (const id of ['pPad', 'pKind', 'pEvery', 'pFrom', 'pHits', 'pOf', 'pTurn', 'pLast', 'pSoft', 'pVel']) $(id).addEventListener('change', toolsFor);

// ---- MIDI files
let file = null; // what was read: { name, parts }
$('export').onclick = () => {
  const c = clip(), ns = copy(c.notes.filter(n => inLoop(n))); if (!ns.length) return banner('There are no notes in the loop.', true);
  for (const n of ns) n.t = Math.max(0, n.t - c.loopStart);
  const name = `${set.name} - ${trackName(cur[0])} - clip ${cur[1] + 1}`, { upper, lower } = set.timeSignature;
  const bytes = Notes.toMidi({ notes: ns, length: c.loopEnd - c.loopStart, tempo: set.tempo, upper, lower, name }), a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([bytes], { type: 'audio/midi' })); a.download = name.replace(/[\\/:*?"<>|\x00-\x1f]/g, ' ') + '.mid'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  banner(`${many(ns.length)} exported as “${a.download}”.`); shut();
};
$('import').onclick = () => $('file').click();
$('file').onchange = async e => {
  const f = e.target.files[0]; e.target.value = ''; if (!f) return;
  try {
    if (f.size > 4e6) throw new Error('This file is too big for a MIDI file.');
    file = { name: f.name, ...Notes.fromMidi(await f.arrayBuffer()) };
  } catch (x) { file = null; $('parts').hidden = true; return banner(x.message, true); }
  if (file.parts.length === 1) return take(file.parts[0]);
  $('part').replaceChildren(...file.parts.map((p, i) => new Option(`${p.name} (${many(p.notes.length)})`, i))); $('parts').hidden = false; midiFor();
};
$('take').onclick = () => take(file.parts[+$('part').value]);
async function take(part) {
  if (!cur || busy || drag) return;
  if (!clip()?.blank && nextEmpty() < 0) return banner('This track has no empty clip slot.', true);
  const b = bar(), out = [], leave_ = (n, why) => { if (n) out.push(`${many(n)} ${why}`); };
  let ns = copy(part.notes), n = ns.length;
  if (drum) { ns = ns.filter(x => main(x.n)); leave_(n - ns.length, 'not on any of the 16 pads'); n = ns.length; }
  if (!ns.length) return banner('None of these notes are on the 16 pads, so there is nothing to import here. Try a melodic track.', true);
  if (Notes.last(ns) > 16 * b) { const skip = Math.floor(Notes.first(ns) / b + EPS) * b; for (const x of ns) x.t -= skip; } // from far into a song
  ns = ns.filter(x => x.t < 16 * b - EPS); leave_(n - ns.length, 'past bar 16'); n = ns.length;
  if (set.open) { const taken = new Set(); ns = ns.filter(x => { const k = x.n + '/' + cellOf(x); return !taken.has(k) && taken.add(k); }); leave_(n - ns.length, 'in the same step as another'); }
  const whole = Math.abs(part.length / b - Math.round(part.length / b)) < .01 && part.length <= 16 * b && part.length >= Notes.last(ns) - 1e-3; // an empty bar at the end belongs to it
  const end = Math.max(1, Math.min(16, Math.ceil((whole ? part.length : Notes.last(ns)) / b - .01))) * b;
  const notes = ns.map(x => ({ src: null, n: x.n, t: x.t, d: Math.min(x.d, end - x.t), v: x.v, x: false })), said = `Imported ${many(notes.length)} from “${file.name}”.` + (out.length ? ` Left out: ${out.join(', ')}.` : '');
  if (!set.open) { create(cur[0], nextEmpty(), { name: '', loopStart: 0, loopEnd: end, audio: false, envelopes: 0, notes, source: null }); shut(); return banner(said + ' Save to put it on the Move.'); }
  if (!clip()?.blank) {
    const to = [cur[0], nextEmpty()]; await pickEmpty(to);
    for (let i = 0; i < 80 && !(stepping && cur?.join() === to.join() && clip()?.blank && tp.steps === 'ok'); i++) await new Promise(r => setTimeout(r, 50));
    if (cur?.join() !== to.join() || !clip()?.blank) return;
  }
  if (edit(c => { c.loopEnd = end; c.notes.push(...notes); return notes; }, said)) { shut(); center(); draw(); }
}
function midiFor() {
  if (!cur) return;
  const to = clip()?.blank ? cur[1] : nextEmpty();
  $('midiFor').textContent = to < 0 ? 'This track has no empty clip slot to import to.' : `Import makes clip ${to + 1} on track ${cur[0] + 1}.` + (set.open && !clip()?.blank && live() && tp.now[cur[0]] >= 0 ? ' What plays on this track stops then.' : '');
  $('import').disabled = $('take').disabled = to < 0 || set.open && !live(); $('export').disabled = !clip()?.notes.some(n => inLoop(n));
}

// ---- the panels, which stay open while notes are picked
const POPS = [['toolsButton', 'toolsPanel', () => { const on = new Set([...sel].map(n => n.n)); toolsFor(); if (drum && on.size === 1 && main([...on][0])) $('pPad').value = [...on][0]; toolsFor(); }], ['midiButton', 'midiPanel', () => { $('parts').hidden = true; midiFor(); }], ['moreButton', 'morePanel', () => {}]];
function shut(but) { for (const [b, p] of POPS) if (b !== but) { $(p).hidden = true; $(b).setAttribute('aria-expanded', 'false'); } }
for (const [b, p, fill] of POPS) {
  $(b).onclick = () => { const open = $(p).hidden; shut(b); $(p).hidden = !open; $(b).setAttribute('aria-expanded', String(open)); if (open && cur) { $(p).style.left = '0'; fill(); const over = $(p).getBoundingClientRect().right - innerWidth + 14; if (over > 0) $(p).style.left = -over + 'px'; } };
}
addEventListener('keydown', e => { if (e.key === 'Escape' && !e.defaultPrevented && POPS.some(([, p]) => !$(p).hidden)) { e.preventDefault(); e.stopImmediatePropagation(); shut(); } }, true);

// ---- the set's own settings, the track behind, the lane and the search
$('root').replaceChildren(...NAMES.map((n, i) => new Option(n, i))); $('scale').replaceChildren(...Object.keys(SCALES).map(s => new Option(s)));
const asked = new Map(); // tempo or groove -> the last value asked for: it is sent once the one before has arrived
async function songTo(what, value) {
  const running = asked.has(what); asked.set(what, value); if (running) return;
  for (let sent; sent !== asked.get(what);) { sent = asked.get(what); if (await setSong(what, sent)) break; }
  asked.delete(what);
}
for (const [id, now] of [['tempo', () => +set.tempo.toFixed(2)], ['groove', () => Math.round(set.groove ?? 0)]]) {
  const f = $(id), back = () => { f.value = now(); };
  f.onchange = () => { const v = +f.value; if (!f.value || !Number.isFinite(v)) return back(); f.value = id === 'tempo' ? +Math.max(20, Math.min(999, v)).toFixed(1) : Math.max(0, Math.min(130, Math.round(v))); songTo(id, +f.value).then(() => { if (document.activeElement !== f) setTimeout(back, 350); }); };
  f.onkeydown = e => { if (e.key === 'Enter') f.blur(); if (e.key === 'Escape') { back(); f.blur(); } };
}
$('root').onchange = $('scale').onchange = () => { const scale = $('scale').value, i = Object.keys(SCALES).indexOf(scale); if (i >= 0) setSong('key', [+$('root').value, scale, i]); else mixer(); };
$('behind').onchange = e => { behind = e.target.value === '' ? null : +e.target.value; draw(); };
$('lane').onchange = e => { lane = e.target.value; if (refusal === 'lane') banner(''); draw(); };
$('find').oninput = drawSets; $('find').onkeydown = e => { if (e.key === 'Escape') { e.target.value = ''; drawSets(); } };
$('cancel').onclick = () => { $('cancel').disabled = true; api('/api/live', { cancel: true }).catch(e => banner(e.message, true)); };
// After a click, Space plays and stops again.
addEventListener('click', e => { if (e.detail) e.target.closest?.('button')?.blur(); });
addEventListener('change', e => { if (e.target.tagName === 'SELECT' && !e.target.closest('.pop')) e.target.blur(); });
