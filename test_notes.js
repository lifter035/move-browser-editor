'use strict';
// node --test
const test = require('node:test'), assert = require('node:assert/strict'), N = require('./static/notes.js');
const note = (n, t, d = .25, v = 100) => ({ n, t, d, v }), at = ns => ns.map(n => +n.t.toFixed(4)), G = { step: .25, bar: 4, start: 0, end: 4 };
let seed = 7; const random = () => (seed = seed * 16807 % 2147483647) / 2147483647;

test('quantize goes all the way or part of it', () => {
  const ns = [note(36, .06), note(36, .97), note(36, 2.13)];
  N.quantize(ns, { ...G, amount: 1 }); assert.deepEqual(at(ns), [0, 1, 2.25]);
  const half = [note(36, .06), note(36, .95)]; N.quantize(half, { ...G, amount: .5 }); assert.deepEqual(at(half), [.03, .975]);
});
test('a note just ahead of the loop\'s end is quantized to its start', () => {
  const ns = [note(36, 3.95, .05)]; N.quantize(ns, { ...G, amount: 1 }); assert.deepEqual(at(ns), [0]);
  const two = [note(36, 7.95, .05)]; N.quantize(two, { ...G, start: 4, end: 8, amount: 1 }); assert.deepEqual(at(two), [4]);
});
test('quantized notes don\'t reach past the loop', () => {
  const ns = [note(36, 3.6, .4)]; N.quantize(ns, { ...G, amount: 1 }); assert.deepEqual([ns[0].t, ns[0].d], [3.5, .4]);
  const late = [note(36, 3.7, .3)]; N.quantize(late, { ...G, amount: 1 }); assert.deepEqual([late[0].t, +late[0].d.toFixed(6)], [3.75, .25]);
});
test('in a bar that isn\'t a whole number of steps, the grid starts anew', () => {
  assert.equal(N.line(3.6, { step: 1, bar: 3.5 }), 3.5); assert.equal(N.line(4.4, { step: 1, bar: 3.5 }), 4.5);
});
test('hits that end up together become one', () => {
  const ns = [note(37, .043, .01, 56), note(37, .052, .02, 127), note(38, .05), note(37, .07, .1, 1), note(37, .3)]; N.quantize(ns, { ...G, amount: 1 });
  assert.deepEqual(N.merge(ns).map(n => [n.n, n.t, n.d, n.v]), [[37, 0, .1, 127], [38, 0, .25, 100], [37, .25, .25, 100]]);
});
test('triplets quantize to thirds', () => {
  const ns = [note(60, .34), note(60, .65)]; N.quantize(ns, { ...G, step: 1 / 3, amount: 1 }); assert.deepEqual(at(ns), [.3333, .6667]);
});
test('humanize stays within its limits and keeps hits apart', () => {
  for (let i = 0; i < 200; i++) {
    const ns = Array.from({ length: 16 }, (_, k) => note(36, k * .25)); N.humanize(ns, { ...G, time: .06, vel: 20, random });
    ns.forEach((n, k) => { assert.ok(Math.abs(n.t - k * .25) <= .0601 && n.t >= 0 && n.t < 4); assert.ok(n.v >= 80 && n.v <= 120 && Number.isInteger(n.v)); });
    assert.equal(new Set(ns.map(n => Math.floor(n.t / .25 + 1e-9))).size, 16);
  }
});
test('half and double time', () => {
  const ns = [note(36, 1), note(36, 1.5)]; N.stretch(ns, 2, 1); assert.deepEqual([at(ns), ns[1].d], [[1, 2], .5]);
  N.stretch(ns, .5, 1); assert.deepEqual([at(ns), ns[1].d], [[1, 1.5], .25]);
});
test('reverse', () => { const ns = [note(36, 0), note(38, 1), note(36, 3.5, .5)]; N.reverse(ns, 0, 4); assert.deepEqual(at(ns), [3.75, 2.75, 0]); });
test('velocities scaled together: they keep their proportions, and what met the limit comes back', () => {
  const ns = [note(36, 0), note(36, 1), note(36, 2), note(36, 3)]; ns.forEach((n, i) => { n.v = [20, 50.4, 100, 1][i]; });
  const from = new Map(ns.map(n => [n, { ...n }])), at = k => { N.scale(from, k); return ns.map(n => n.v); };
  assert.deepEqual(at(.5), [10, 25, 50, 1]); assert.deepEqual(at(2), [40, 101, 127, 2]); assert.deepEqual(at(0), [1, 1, 1, 1]); assert.deepEqual(at(1), [20, 50.4, 100, 1]);
});
test('velocity ramp', () => {
  const ns = [note(36, 0), note(36, 1), note(36, 2)]; N.ramp(ns, 20, 120); assert.deepEqual(ns.map(n => n.v), [20, 70, 120]);
  const one = [note(36, 1)]; N.ramp(one, 30, 90); assert.equal(one[0].v, 30);
});
test('a repeat keeps the beat', () => {
  assert.deepEqual(N.span([note(36, 0), note(36, .5)], G), { from: 0, len: 1 });
  assert.deepEqual(N.span([note(36, 1.02, .2)], G), { from: 1, len: .25 });
  assert.deepEqual(N.span([note(36, 0), note(36, 3)], G), { from: 0, len: 4 });
  assert.deepEqual(N.span([note(36, 0), note(36, 4.5)], G), { from: 0, len: 8 });
  assert.deepEqual(N.span([note(36, 0), note(36, 2)], { step: .25, bar: 3 }), { from: 0, len: 3 });
  assert.deepEqual(N.span([note(36, .495, .12), note(36, 1.27, .12)], G), { from: .5, len: 1 }); // played a hair early
  assert.equal(N.start([note(36, .375)], G), .25); assert.equal(N.start([note(36, 3.98)], G), 4);
});
test('evenly spread hits', () => {
  assert.deepEqual(N.spread(5, 16), [0, 4, 7, 10, 13]); assert.deepEqual(N.spread(3, 8), [0, 3, 6]); assert.deepEqual(N.spread(4, 16), [0, 4, 8, 12]);
  assert.deepEqual(N.spread(3, 8, 1), [1, 4, 7]); for (let of = 1; of < 33; of++) for (let k = 1; k <= of; k++) assert.equal(N.spread(k, of).length, k);
});
test('patterns', () => {
  const p = o => N.pattern({ count: 16, vel: 100, ...o });
  assert.deepEqual(p({ kind: 'every', every: 4 }).map(x => x[0]), [0, 4, 8, 12]); assert.deepEqual(p({ kind: 'every', every: 4, offset: 2 }).map(x => x[0]), [2, 6, 10, 14]);
  assert.deepEqual(p({ kind: 'roll', last: 4, from: 40 }), [[12, 40], [13, 60], [14, 80], [15, 100]]);
  assert.equal(N.pattern({ kind: 'spread', hits: 5, of: 16, count: 32, vel: 90 }).length, 10);
});
test('a MIDI file comes back as it was', () => {
  const notes = [note(60, 0, .5, 80), note(64, 0, .5, 81), note(60, .5, .25, 90), note(67, 1 / 3, .25, 127), note(36, 3.99, .5, 1)];
  const f = N.toMidi({ notes, length: 4, tempo: 116.3, upper: 7, lower: 8, name: 'Bäss 1' }), { tempo, parts } = N.fromMidi(f);
  assert.ok(Math.abs(tempo - 116.3) < 1e-3); assert.equal(parts.length, 1); assert.equal(parts[0].name, 'Bäss 1'); assert.equal(parts[0].length, 4);
  const sort = ns => [...ns].sort((a, b) => a.t - b.t || a.n - b.n), got = sort(parts[0].notes), want = sort(notes); assert.equal(got.length, 5);
  got.forEach((n, i) => { const w = want[i]; assert.equal(n.n, w.n); assert.equal(n.v, w.v); assert.ok(Math.abs(n.t - w.t) < 2e-3 && Math.abs(n.d - Math.min(w.d, 4 - w.t)) < 3e-3, JSON.stringify([n, w])); });
});
test('other people\'s MIDI files: running status, two channels, velocity 0 as note off, notes never ended', () => {
  const track = [0, 0x90, 60, 100, 48, 60, 0, 0, 0x99, 36, 90, 24, 36, 0, 0, 0xC0, 5, 0, 0xE0, 0, 64, 0, 0xF0, 2, 1, 0xF7, 0, 0x90, 62, 70, 96, 0xFF, 0x2F, 0];
  const f = [...'MThd'].map(c => c.charCodeAt()).concat([0, 0, 0, 6, 0, 1, 0, 1, 0, 96], [...'XXXX'].map(c => c.charCodeAt()), [0, 0, 0, 1, 9], [...'MTrk'].map(c => c.charCodeAt()), [0, 0, 0, track.length], track);
  const { tempo, parts } = N.fromMidi(Uint8Array.from(f)); assert.equal(tempo, null);
  assert.deepEqual(parts.map(p => p.name), ['Track 1, channel 1', 'Track 1, channel 10']);
  assert.deepEqual(parts[0].notes, [{ n: 60, t: 0, d: .5, v: 100 }, { n: 62, t: .75, d: 1, v: 70 }]); assert.deepEqual(parts[1].notes, [{ n: 36, t: .5, d: .25, v: 90 }]);
});
test('anything else is refused', () => {
  const head = [...'MThd'].map(c => c.charCodeAt()); assert.throws(() => N.fromMidi(new Uint8Array(3)), /isn’t a MIDI file/); assert.throws(() => N.fromMidi(new Uint8Array(40)), /isn’t a MIDI file/);
  assert.throws(() => N.fromMidi(Uint8Array.from([...head, 0, 0, 0, 6, 0, 0, 0, 1, 0xE7, 40])), /seconds/); assert.throws(() => N.fromMidi(Uint8Array.from([...head, 0, 0, 0, 6, 0, 0, 0, 1, 0, 96])), /no notes/);
  const good = N.toMidi({ notes: [note(60, 0)], length: 4, tempo: 120, upper: 4, lower: 4, name: 'x' }); assert.throws(() => N.fromMidi(good.slice(0, good.length - 8)), /ends too early|isn’t/);
});
test('overlapping notes of one pitch are cut', () => {
  assert.deepEqual(N.tidy([note(60, 0, 2), note(60, 1, 1), note(62, 0, 2)]).map(n => [n.n, n.t, n.d]), [[60, 0, 1], [62, 0, 2], [60, 1, 1]]);
});
