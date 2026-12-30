'use strict';
// What can be done to notes without a page: used by app.js and tools.js, tested by test_notes.js.
// A note is { n: pitch, t: start, d: length, v: velocity, ... }, in beats. Where notes are changed, that is done in place.
const Notes = (() => {
  const EPS = 1e-6, clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x)), first = ns => Math.min(...ns.map(n => n.t)), last = ns => Math.max(...ns.map(n => n.t + n.d));

  // The grid line at or near t. Every bar starts a new grid.
  function line(t, { step, bar }, round = Math.round) {
    const b = Math.floor(t / bar + EPS) * bar, at = (t - b) / step;
    return b + Math.min((round === Math.floor ? Math.floor(at + EPS) : round === Math.ceil ? Math.ceil(at - EPS) : round(at)) * step, bar);
  }

  // Towards the grid by amount, 0 to 1. A note played just ahead of the loop's end belongs to its start.
  function quantize(ns, { step, bar, start, end, amount }) {
    for (const n of ns) {
      if (n.t < start) continue;
      const to = line(n.t, { step, bar }), t = n.t + (to - n.t) * amount;
      n.t = Math.abs(t - to) < EPS ? to : t;
      if (n.t >= end - EPS) n.t = start;
      n.d = Math.min(n.d, Math.max(end - n.t, step / 10));
    }
  }

  // Notes of one pitch that start together become one, as loud as the loudest and as long as the longest. Returns what is left.
  function merge(ns) {
    const at = new Map();
    for (const n of ns) {
      const k = n.n + '/' + n.t.toFixed(6), o = at.get(k);
      if (o) { o.v = Math.max(o.v, n.v); o.d = Math.max(o.d, n.d); } else at.set(k, n);
    }
    return [...at.values()];
  }

  // Up to `time` beats early or late and `vel` softer or louder. Two notes of one pitch never end up in the same step:
  // the Move couldn't tell them apart. `all` are the clip's notes.
  function humanize(ns, { step, start, end, time, vel, all = ns, random = Math.random }) {
    const cell = t => Math.floor(t / step + 1e-9), swing = () => random() * 2 - 1;
    for (const n of ns) {
      const t = clamp(n.t + swing() * time, start, end - Math.min(n.d, step / 2)), v = clamp(n.v + swing() * vel, 1, 127);
      if (n.t >= start && !all.some(o => o !== n && o.n === n.n && cell(o.t) === cell(t))) n.t = t;
      n.v = Math.round(v);
    }
  }

  // k = 2: half time, twice as long. k = .5: double time.
  function stretch(ns, k, from) { for (const n of ns) { n.t = from + (n.t - from) * k; n.d *= k; } }

  function reverse(ns, from, to) { for (const n of ns) n.t = Math.max(from, from + to - n.t - n.d); }

  function ramp(ns, v0, v1) {
    const a = first(ns), b = Math.max(...ns.map(n => n.t));
    for (const n of ns) n.v = clamp(Math.round(v0 + (v1 - v0) * (b > a ? (n.t - a) / (b - a) : 0)), 1, 127);
  }

  // Louder or softer by a factor, from how the notes were: a map of note to { v }. What reaches the limit comes back when k does.
  function scale(from, k) { for (const [n, { v }] of from) n.v = k === 1 ? v : clamp(Math.round(v * k), 1, 127); }

  // The step that notes start in. One played a little early belongs to the step it was meant for.
  const start = (ns, grid) => line(first(ns), grid, x => Math.floor(x + .25));
  // And how far on a repeat of them belongs: the next length that keeps the beat.
  function span(ns, { step, bar }) {
    const from = start(ns, { step, bar }), len = last(ns) - from;
    const fit = [step, .5, 1, 2, bar].filter(x => x <= bar + EPS).sort((a, b) => a - b).find(x => x >= len - 1e-3);
    return { from, len: fit || Math.ceil(len / bar - 1e-3) * bar };
  }

  // New notes, moved by dt beats and dn semitones.
  const copies = (ns, dt, dn = 0) => ns.map(n => ({ src: null, n: n.n + dn, t: n.t + dt, d: n.d, v: n.v, x: false }));

  // ---- patterns: which of `count` steps get a hit, as [step, velocity]
  const spread = (hits, of, turn = 0) => Array.from({ length: of }, (_, i) => i).filter(i => ((i - turn) % of + of) % of * hits % of < hits);
  function pattern({ kind, count, vel, every = 1, offset = 0, hits = 1, of = 16, turn = 0, last = 4, from = vel }) {
    const all = Array.from({ length: count }, (_, i) => i);
    if (kind === 'every') return all.filter(i => i % every === offset % every).map(i => [i, vel]);
    if (kind === 'spread') { const on = new Set(spread(Math.min(hits, of), of, turn)); return all.filter(i => on.has(i % of)).map(i => [i, vel]); }
    const n = Math.min(last, count); // a roll into the end, getting louder
    return all.slice(count - n).map((i, k) => [i, Math.round(from + (vel - from) * (n > 1 ? k / (n - 1) : 1))]);
  }

  // ---- MIDI files
  const PPQ = 480;
  function toMidi({ notes, length, tempo, upper, lower, name }) {
    const out = [], events = [], bytes = (...b) => out.push(...b), big = (x, n) => Array.from({ length: n }, (_, i) => x >>> 8 * (n - 1 - i) & 255);
    const size = x => { const b = [x & 127]; while (x >>= 7) b.unshift(x & 127 | 128); return b; }, tick = t => Math.round(t * PPQ);
    for (const n of notes) {
      const a = tick(n.t), b = Math.max(a + 1, tick(Math.min(n.t + n.d, length)));
      events.push([a, 1, [0x90, n.n, clamp(Math.round(n.v), 1, 127)]], [b, 0, [0x80, n.n, 0]]);
    }
    events.sort((a, b) => a[0] - b[0] || a[1] - b[1]); // a note that ends goes before one that starts
    const text = [...new TextEncoder().encode(name)].slice(0, 100), beat = Math.round(6e7 / tempo);
    bytes(0, 0xFF, 3, ...size(text.length), ...text, 0, 0xFF, 0x51, 3, ...big(beat, 3), 0, 0xFF, 0x58, 4, upper, Math.log2(lower), 24, 8);
    let at = 0; for (const [t, , e] of events) { bytes(...size(t - at), ...e); at = t; }
    bytes(...size(Math.max(0, tick(length) - at)), 0xFF, 0x2F, 0);
    return Uint8Array.from([...'MThd'].map(c => c.charCodeAt()).concat(big(6, 4), 0, 0, 0, 1, big(PPQ, 2), [...'MTrk'].map(c => c.charCodeAt()), big(out.length, 4), out));
  }

  // { tempo, parts: [{ name, notes, length }] }: one part per track and channel that has notes.
  function fromMidi(data) {
    const b = data instanceof Uint8Array ? data : new Uint8Array(data), bad = why => { throw new Error('This isn’t a MIDI file the editor can read' + (why ? `: ${why}.` : '.')); };
    let i = 0;
    const byte = () => i < b.length ? b[i++] : bad('it ends too early'), num = n => { let x = 0; while (n--) x = x * 256 + byte(); return x; }, tag = () => String.fromCharCode(byte(), byte(), byte(), byte());
    const size = () => { let x = 0, c; do { c = byte(); x = x * 128 + (c & 127); } while (c & 128); return x; };
    if (b.length < 14 || tag() !== 'MThd') bad();
    const skip = num(4) - 6; num(2); num(2); const div = num(2); i += skip;
    if (div & 0x8000 || !div) bad('its times are in seconds, not beats');
    const parts = []; let tempo = null, k = 0;
    while (i + 8 <= b.length) {
      const kind = tag(), end = i + 4 + num(4); if (kind !== 'MTrk') { i = end; continue; }
      const open = new Map(), notes = new Map(); let t = 0, status = 0, name = ''; k++;
      const close = key => { const n = open.get(key)?.shift(); if (n) n.d = Math.max(t - n.t, 1) / div; };
      while (i < Math.min(end, b.length)) {
        t += size(); let s = byte(); if (s < 128) { i--; s = status; } else if (s < 0xF0) status = s;
        const high = s >> 4, ch = s & 15;
        if (s === 0xFF) {
          const what = byte(), n = size(), at = i; i += n;
          if (what === 0x2F) break;
          if (what === 3 && !name) name = new TextDecoder().decode(b.subarray(at, at + n)).trim();
          if (what === 0x51 && n === 3 && !tempo) tempo = 6e7 / (b[at] * 65536 + b[at + 1] * 256 + b[at + 2]);
        } else if (s === 0xF0 || s === 0xF7) { const n = size(); i += n; }
        else if (high === 9 || high === 8) {
          const p = byte(), v = byte(), key = ch * 128 + p;
          if (high === 9 && v) {
            const n = { n: p, t, d: 0, v };
            if (!notes.has(ch)) notes.set(ch, []); notes.get(ch).push(n);
            if (!open.has(key)) open.set(key, []); open.get(key).push(n);
          } else close(key);
        } else if (high === 0xC || high === 0xD) byte(); else if (high > 7) { byte(); byte(); } else bad();
      }
      for (const key of open.keys()) while (open.get(key).length) close(key);
      for (const [ch, ns] of notes) {
        for (const n of ns) n.t /= div;
        parts.push({ name: (name || `Track ${k}`) + (notes.size > 1 ? `, channel ${ch + 1}` : ''), notes: tidy(ns), length: Math.max(t / div, last(ns)) });
      }
      i = end;
    }
    if (!parts.length) throw new Error('This MIDI file has no notes.');
    return { tempo, parts };
  }

  // Notes of one pitch that overlap: the later one cuts the earlier short, as on the Move.
  function tidy(ns) {
    const out = [], held = new Map();
    for (const n of [...ns].sort((a, b) => a.t - b.t || a.n - b.n)) {
      const o = held.get(n.n);
      if (o && n.t - o.t < 1e-3) { o.d = Math.max(o.d, n.d); o.v = Math.max(o.v, n.v); continue; }
      if (o && o.t + o.d > n.t) o.d = n.t - o.t;
      held.set(n.n, n); out.push(n);
    }
    return out;
  }
  return { line, start, quantize, merge, humanize, stretch, reverse, ramp, scale, span, copies, spread, pattern, toMidi, fromMidi, tidy, first, last };
})();
if (typeof module !== 'undefined') module.exports = Notes;
