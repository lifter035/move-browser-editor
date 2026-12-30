import math
import random
import threading
import unittest
import struct
from types import SimpleNamespace
from live import Clock, Editor, Keys, Link, Presser, Steps, Tracks


class T(unittest.TestCase):
    def test_clock(self):
        c, period = Clock(), 60 / 118 / 24
        self.assertTrue(c.update(True, 0, 0)); self.assertIsNone(c.beat(0))
        for i in range(1, 200): c.update(True, i, i * period)
        self.assertAlmostEqual(c.beat(199.5 * period), 198.5 / 24, 3)
        self.assertAlmostEqual(c.period, period, 6)
        self.assertTrue(c.update(True, 1, 300 * period))   # restarted
        c.update(False, 1, 301 * period); self.assertIsNone(c.beat(301 * period))

    def fake(self, notes=(), bars=1, page=0, track=0, slot=1, drum=1, step=None, mode="2", loop_mode=False, kit=False, start=0, meter=(4, 4), rate=4, busy=0):
        """A stand-in for Move's step view, with the behaviour measured on the device (2.1.0, Schwung 1.12.0)."""
        long = 4 * meter[0] / meter[1]; size = round(long * rate); row = 16 if rate % 3 else 12; per = -(-size // row)     # a bar's beats, steps and pages
        class Move:
            def __init__(m):
                m.t, m.notes, m.start, m.end = 0.0, [list(n) for n in notes], round(start * long, 6), round((start + bars) * long, 6)
                m.sel, m.bar, m.loop_on, m.words = 40, page, loop_mode, (1, "Kit")
                m.down, m.tapped, m.wiping = set(), None, False
                m.steps = {}; m.held, m.shift, m.loop_held, m.hand, m.sent, m.where, m.mode, m.master, m.kit, m.past, m.slots = None, False, False, 0, [], (0, slot), mode, 0, kit, [], {slot}; m.future = []
            # what live.py reads
            def state(m): return dict(move_ui_mode=m.mode, overtake_mode="0", shift_held="1" if m.shift else "0")
            def nap(m, s): m.t += s
            def info(m):
                b = bytearray(952); b[:7] = b"MOVEINF"; struct.pack_into("<I", b, 20, 2); b[28] = 1
                struct.pack_into("b", b, 34, track); b[36:38] = bytes(meter); struct.pack_into("<fB", b, 288, step or 1 / rate, rate % 3 == 0)
                struct.pack_into("Bbbb", b, 296 + track * 164, 1, m.where[1], 1, drum)
                for i in m.slots: b[296 + track * 164 + 4 + i * 20] = 1
                struct.pack_into("<BBhffff", b, 296 + track * 164 + 4 + slot * 20, 1, 1, 0, m.start, m.end, m.start, m.end)
                return bytes(b)
            def read(m): return m.where[0], m.where[1], [list(n) for n in sorted(m.notes, key=lambda n: (n[1], n[0]))]
            def first_bar(m): return m.bar == 0 or m.shift
            def arrows(m): return (0, 0) if m.shift else (24 * (m.bar > 0), 24)
            locked = False
            def pressed(m, cc): return m.shift or m.locked if cc == 49 else m.wiping
            def loop_mode(m): return m.loop_on
            loud, let_go = None, -9                                                        # a pad with a hit on every step
            def pad(m):
                quiet = m.sel != m.loud or (m.let_go + .015) // .129 == m.t // .129 and m.t > m.let_go + .015
                return m.sel if quiet and not m.kit and m.sel not in m.mutes else None     # focused on the kit: no pad is lit
            mutes = ()                                                                     # muted pads look the same selected or not
            def muted(m, p): return p in m.mutes
            def lit(m, p): return p not in m.mutes and (p == m.pad() or m.sounding(p))
            def sounding(m, p): return p == m.loud and m.pad() != p
            def text(m): return m.words
            def hands(m): return m.hand
            tied = False
            def rest(m, hand):                                                             # of a note held past the end: gone once that one is changed
                if m.tied: m.notes[:] = [n for n in m.notes if n[1] > m.start - 1e-9 or not any(h[0] == n[0] and h[1] + h[2] > m.end - 1e-9 for h in hand)]
            # what it does
            def keep(m, what): m.past.append((what, [list(n) for n in m.notes], m.start, m.end)); m.future = []      # an undo step
            def say(m, w): m.words = (m.words[0] + 1, w)
            def length_shown(m): return m.words[1].startswith("Note Length")
            def cell(m, k): return [n for n in m.notes if n[0] == m.sel and k / rate - 1e-9 <= n[1] < (k + 1) / rate - 1e-9]
            def cap(m, n):
                after = [o[1] for o in m.notes if o is not n and o[0] == n[0] and o[1] > n[1]]
                n[2] = min([n[2]] + [max(.1 / rate, a - n[1]) for a in after])
                if n[1] < m.end < n[1] + n[2] - 1e-6 and id(n) not in m.out:                # split at the clip's end, unless it was past it already
                    m.notes.append([n[0], m.start - 2.6e-7, n[1] + n[2] - m.end, n[3], False]); n[2] = m.end - n[1]
            def go(m, s):
                m.kit = False
                m.bar = max(0, min(16 * per - 1, m.bar + s)); m.say(self.bar_name(m.bar, per)); m.dead = True   # ends the hold's edits
            def packet(m, cin, st, d1, d2):
                assert cin and 0 <= d1 < 128 and 0 <= d2 < 128
                m.sent.append((st, d1, d2))
                if st == 0x90 and 68 <= d1 < 100:
                    assert m.shift or m.wiping, "that can be heard"                        # a pad on its own sounds
                    p = 36 + (d1 - 68) // 8 * 4 + (d1 - 68) % 8
                    if m.wiping: m.keep("notes deleted"); m.notes = [n for n in m.notes if n[0] != p]
                    else: m.sel, m.let_go = p, m.t
                elif st == 0xB0 and d1 == 119: m.wiping = d2 > 0
                elif st == 0x90 and d1 == 30 and m.shift:
                    m.keep("Loop doubled"); m.notes += [[n[0], n[1] + m.end - m.start, *n[2:]] for n in m.notes if m.start <= n[1] < m.end]; m.end += m.end - m.start; m.say("Loop doubled")
                elif st == 0x80 and m.held is None: m.down.discard(d1 - 16)
                elif st == 0xB0 and d1 == 56 and d2:
                    past, future, word = (m.future, m.past, "Redo ") if m.shift else (m.past, m.future, "Undo ")
                    if not past: return
                    what, notes, start, end = past.pop(); future.append((what, m.notes, m.start, m.end)); m.notes, m.start, m.end = notes, start, end
                    if m.words[1] != word + what: m.say(word + what)                       # it doesn't say the same thing twice in a row
                elif st == 0xB0 and d1 == 60 and d2:
                    new = min(i for i in range(8) if i not in m.slots); m.slots.add(new); m.where = (0, new); m.say("Clip duplicated")
                elif st == 0x90 and 16 <= d1 < 32 and m.loop_on:                            # steps stand for bars
                    k, other, m.tapped = d1 - 16, next(iter(m.down), None), (d1 - 16, m.t, m.tapped)
                    twice = other is None and m.tapped[2] and m.tapped[2][0] == k and m.t - m.tapped[2][1] < .3
                    m.down.add(k)
                    if other is not None or twice: m.keep("Loop"); m.start, m.end = min(k, k if other is None else other) * long, max(k, k if other is None else other) * long + long
                elif st == 0x90 and 16 <= d1 < 32 and m.held is not None:                    # more steps, held together
                    in_bar = m.bar % per * row + self.button(d1 - 16, rate); assert in_bar < size and not m.new and not m.dead and not m.used
                    m.steps[d1] = m.cell(m.bar // per * size + in_bar); assert m.steps[d1], "an empty step"; m.held = sum(m.steps.values(), []); m.since = m.t
                elif st == 0x80 and 16 <= d1 < 32 and len(m.steps) > 1:
                    mine = m.steps.pop(d1); m.held = sum(m.steps.values(), [])
                    if not m.used and m.t - m.since < .5: m.notes = [n for n in m.notes if not any(n is h for h in mine)]
                elif st == 0x90 and 16 <= d1 < 32:
                    in_bar = m.bar % per * row + self.button(d1 - 16, rate); assert in_bar < size
                    k = m.bar // per * size + in_bar; m.keep("Notes toggled"); m.debt = {}; m.out = {id(n) for n in m.cell(k) if n[1] + n[2] > m.end + 1e-6}
                    m.held, m.since, m.used, m.new, m.dead, m.louder = m.cell(k), m.t, False, False, False, False; m.say("Kit")
                    if not m.held:
                        n = [m.sel, k / rate, 1 / rate, 100.0, False]; m.notes.append(n); m.held, m.new = [n], True; m.out.add(id(n))
                        if k / rate >= m.end - 1e-9: m.end = (m.bar // per + 1) * long        # outside the loop: it grows
                        if k / rate < m.start - 1e-9: m.start = m.bar // per * long
                        m.cap(n)
                    m.steps = {d1: m.held}
                elif st == 0x80 and 16 <= d1 < 32:
                    if not m.new and not m.used and m.t - m.since < .5: m.notes = [n for n in m.notes if not any(n is h for h in m.held)]
                    m.held = None
                elif st == 0xB0 and d1 == 49: m.shift, m.shift_at = d2 > 0, m.t
                elif st == 0xB0 and d1 == 58:
                    m.loop_held = d2 > 0
                    if d2: m.leaving, m.loop_on = m.loop_on, True; m.say("Kit" if m.leaving else "Loop Length: x")
                    elif m.leaving: m.loop_on = False
                elif st == 0xB0 and d1 in (62, 63) and d2:
                    s = 1 if d1 == 63 else -1
                    if m.held is None or m.dead or m.louder: m.go(s)                   # after Volume, arrows change the bar
                    else:
                        m.rest(m.held); m.used = True; m.say("Notes nudged")
                        for n in m.held:
                            n[1] = round(n[1] + s * (.01 if m.shift else .1) / rate, 11); assert m.start - 1e-9 <= n[1] < m.end
                            for o in m.notes:
                                if o[0] == n[0]: m.cap(o)
                elif st == 0xB0 and d1 in (79, 14):
                    v = d2 if d2 < 64 else d2 - 128
                    if d1 == 14 and m.loop_on:                                             # by bars, or with Shift by steps, one a click
                        m.keep("Loop length"); fine = m.shift and m.t - m.shift_at > .09
                        m.end = max(m.start + .25, min(16 * long, m.end + ((v > 0) - (v < 0)) * (.25 if fine else long))); m.say("Loop Length: x")
                    elif m.held is None or m.dead: m.master += v if d1 == 79 else 0
                    elif d1 == 14 and not m.length_shown(): m.say("Note Length: x")        # the first click only shows it
                    elif d1 == 79 or not m.louder:
                        for n in m.held:
                            was = list(n)
                            if d1 == 79: n[3] = max(1.0, min(127.0, n[3] + v * 105 / 109)); m.louder = True
                            else: n[2] = self.wheel(m.debt, n, v, rate); m.cap(n)
                            m.used |= n != was
        m = Move(); self.slow(m, busy)
        return m, Steps(m, nap=m.nap, read=m.info, surface=m, clock=lambda: m.t)

    @staticmethod
    def slow(m, busy):
        """Move can be up to 0.1 s behind with what was pressed, and then do several presses at once."""
        if not busy: return
        do, queue, rnd = m.packet, [], random.Random(3)
        def nap(s):
            end = m.t + s
            while queue and queue[0][0] <= end: t, b = queue.pop(0); m.t = max(m.t, t); do(*b)
            m.t = end
        m.packet = lambda *b: queue.append((max(queue[-1][0] if queue else 0, m.t + rnd.choice((0, 0, 0, rnd.uniform(0, busy)))), b)); m.nap = nap

    @staticmethod
    def button(i, rate):
        """Which of the page's steps a button is. With triplets every fourth button is dead."""
        assert rate % 3 or i % 4 < 3
        return i if rate % 3 else i - i // 4

    @staticmethod
    def wheel(debt, n, v, rate):
        """A click is 1/40 beat on every grid. The shortest is a tenth of a step; clicks past that have to be turned back first."""
        to, least = n[2] + debt.get(id(n), 0) + v * .025, .1 / rate
        debt[id(n)] = min(0, to - least)
        return max(least, to)

    @staticmethod
    def bar_name(page, per):
        return "Bar %d" % (page // per + 1) + (" Page %d" % (page % per + 1) if per > 1 else "")

    def move(self, notes, bars=1, **kw):
        m, s = self.fake(notes, bars, **kw)
        return m, Editor(s, m.read)

    def test_steps(self):
        m, s = self.fake(bars=2, page=1)
        self.assertIsNone(s.press(0, 1, [[39, 5.5], [39, 1.5], [51, 3.75]]))
        self.assertEqual(sorted((n[0], n[1]) for n in m.notes), [(39, 1.5), (39, 5.5), (51, 3.75)])
        self.assertEqual(sum(b[0] == 0x90 for b in m.sent), sum(b[0] == 0x80 for b in m.sent))
        self.assertEqual(m.end, 8)

    def test_quick_and_silent(self):
        """The stand-in refuses a pad on its own, as that can be heard. And what can be done in one go is."""
        kicks, hat = [[36, float(i), .25, 100.0, False] for i in range(16)], [42, 2.5, .25, 80.0, False]
        steps = lambda m: [x[1] - 16 for x in m.sent if x[0] == 0x90 and 16 <= x[1] < 32]
        m, e = self.move([hat], bars=4); e.at_beat = lambda track: 9.5                         # the playhead is in bar 3: that one goes first, then bar 4
        self.assertIsNone(e.apply(0, 1, [[None, n[:4]] for n in kicks])); self.check(m, [hat, *kicks]); self.assertEqual(m.bar, 1); self.assertLess(m.t, 1.5)
        self.assertEqual((steps(m), [n[1] for n in m.notes[1:]]), ([0, 4, 8, 12] * 4, [*range(8, 16), *range(8)])); m.sent.clear()
        self.assertIsNone(e.apply(0, 1, [[n[:4], None] for n in kicks])); self.check(m, [hat]); self.assertEqual(steps(m), [])      # Delete and the pad
        m, e = self.move(kicks + [[36, 17.0, .25, 100.0, False]], bars=4)                      # but not if a hit stays, as past the end of the loop
        self.assertIsNone(e.apply(0, 1, [[n[:4], None] for n in kicks])); self.check(m, [[36, 17.0, .25, 100.0]]); self.assertEqual(len(steps(m)), 16)
        early = [36, -2.6e-7, .2, 100.0, False]; m, e = self.move([early, hat, *kicks[1:]], bars=4)      # one no step reaches goes with the rest of its pad
        self.assertIsNone(e.apply(0, 1, [[n[:4], None] for n in (early, *kicks[1:])])); self.check(m, [hat]); self.assertEqual(e.apply(0, 1, [[None, kicks[1][:4]]]), None)
        m, e = self.move([early, *kicks[1:]], bars=4); self.assertEqual((e.apply(0, 1, [[n[:4], None] for n in (early, *kicks[1:8])]), m.sent), ("early", []))
        m, e = self.keys([], bars=2); tune = [[p, t / 2, .25, 100.0] for t, p in enumerate((51, 54, 58, 51, 56, 54, 51, 49) * 2)]
        self.assertIsNone(e.apply(3, 0, [[None, n] for n in tune])); self.check_keys(m, tune); self.assertLess(m.t, 2.5); self.assertEqual(len(steps(m)), 16)
        m.sent.clear(); self.assertIsNone(e.apply(3, 0, [[n, None] for n in tune])); self.check_keys(m, []); self.assertLess(len(m.sent), 40)

    def test_many_velocities_at_once(self):
        """Scaled together: the steps of a page are held together, and each is let go when it has its clicks."""
        rnd = random.Random(4); steps = lambda m: [x[1] for x in m.sent if x[0] == 0x90 and 16 <= x[1] < 32]
        hits = [[p, t, .25, float(rnd.randint(20, 120)), False] for p, ts in ((36, range(8)), (42, [i / 4 + 4 for i in range(16)])) for t in ts]
        for change in (lambda v: v * .6, lambda v: v * 1.5, lambda v: 70.0, lambda v: rnd.randint(1, 127), lambda v: v):
            for busy in (0, .03):
                to = [[*n[:3], max(1, min(127, round(change(n[3]))))] for n in hits]
                m, e = self.move(hits, bars=2, busy=busy); self.assertIsNone(e.apply(0, 1, [[n[:4], b] for n, b in zip(hits, to)])); self.check(m, to)
                if not busy: self.assertLessEqual(len(steps(m)), len(hits)); self.assertLess(m.t, 3)      # one by one it takes 6
                m.sent.clear(); self.assertIsNone(e.apply(0, 1, [[n[:4], [*n[:3], 100.0]] for n in m.read()[2]])); self.check(m, [[*n[:3], 100.0] for n in hits])
        tune = [[p, t, .25, v, False] for t, v in ((0, 90.0), (.5, 50.0), (1.25, 110.0), (4, 60.0), (4.25, 61.0)) for p in ((51, 54, 58) if t != .5 else (56,))]
        for k in (.3, 1.4, 1):
            to = [[*n[:3], max(1, min(127, round(n[3] * k)))] for n in tune]
            m, e = self.keys(tune, bars=2); self.assertIsNone(e.apply(3, 0, [[n[:4], b] for n, b in zip(tune, to)])); self.check_keys(m, to); self.assertLess(m.t, 1.2)
            self.assertLessEqual(len(steps(m)), 5)

    def test_velocities_that_do_not_change(self):
        """Volume isn't heard, or the edit is cancelled during the hold: nothing gets deleted, and every step is let go."""
        hits = [[36, i / 4, .25, 50.0 + i, False] for i in range(16)]; ops = [[n[:4], [*n[:3], 90.0]] for n in hits]
        for keys in (False, True):
            m, e = self.keys(hits) if keys else self.move(hits); do = m.packet; m.packet = lambda *b: None if b[2] == 79 else do(*b)
            self.assertEqual(e.apply(3 if keys else 0, 0 if keys else 1, ops), "failed"); self.assertEqual(m.read()[2], hits); self.assertIsNone(m.held)
            for after in (3, 8, 16, 19, 25, 40):
                m, e = self.keys(hits) if keys else self.move(hits); do = m.packet
                def packet(*b):
                    do(*b)
                    if len(m.sent) >= after: e.halted = lambda: True
                m.packet = packet; self.assertIn(e.apply(3 if keys else 0, 0 if keys else 1, ops), ("stopped", None)); self.assertIsNone(m.held)
                self.assertEqual([n[:3] for n in m.read()[2]], [n[:3] for n in hits]); self.assertEqual(sum(b[0] == 0x90 for b in m.sent), sum(b[0] == 0x80 for b in m.sent)); self.assertEqual(m.master, 0)

    def test_locked_shift(self):
        m, s = self.fake(); m.locked = True; self.assertEqual((s.press(0, 1, [[36, 0]]), m.sent), ("shift", []))      # a step would open a menu

    def test_steps_of_muted_pads(self):
        m, s = self.fake(); m.mutes = (36, 38)
        self.assertIsNone(s.press(0, 1, [[36, 0], [36, 1], [38, 0], [37, 0], [36, 2]])); self.assertEqual({tuple(n[:2]) for n in m.notes}, {(36, 0), (36, 1), (36, 2), (38, 0), (37, 0)})
        for sel in (36, 38, 45):                                                           # whichever was selected before, nobody can tell
            m, e = self.move([[36, 0.0, .25, 100.0, False]]); m.mutes, m.sel = (36, 38), sel
            self.assertIsNone(e.apply(0, 1, [[[36, 0, .25, 100], [36, .5, .25, 80]], [None, [38, 0, .25, 100]]])); self.check(m, [(36, .5, .25, 80), (38, 0, .25, 100)])
        m, s = self.fake(); m.mutes = tuple(range(36, 52)); self.assertEqual((s.press(0, 1, [[36, 0]]), m.notes), ("muted", []))

    def test_halfway_between_two_fine_steps(self):
        for t in (.63625, 1.63625, 2.63625, 3.13875, .00125, 2.24875):                        # neither is nearer: either will do
            m, e = self.move([[36, 2.75, .25, 98.0, False]])
            self.assertIsNone(e.apply(0, 1, [[[36, 2.75, .25, 98], [36, t, .1, 70]]]), t); n = m.notes[0]
            self.assertTrue(abs(n[1] - t) < .0013 and abs(n[2] - .1) < .013 and abs(n[3] - 70) < 1, n)

    def test_rest_of_a_note_held_past_the_end(self):
        for drum in (True, False):
            notes = [[40, -2.6e-7, .339, 70.0, False], [38, .75, .4, 11.0, False], [40, 3.97, .03 + 2.6e-7, 68.0, False]]
            m, e = self.move(notes) if drum else self.keys(notes); m.tied = True
            self.assertIsNone(e.apply(*m.read()[:2], [[notes[2][:4], [40, 3.93, .03, 68]]]))
            (self.check if drum else self.check_keys)(m, [(40, 0, .339, 70), (38, .75, .4, 11), (40, 3.93, .03, 68)])

    def test_a_nudge_that_shows_late(self):
        for drum in (True, False):
            m, e = self.move([[36, 1.0, .25, 90.0, False]]) if drum else self.keys([[36, 1.0, .25, 90.0, False]])
            read, stale, late = m.read, [], []
            def slow():                                      # the first time it moves, that is only seen 0.6 s later
                now = read()
                if now and now[2] and now[2][0][1] != 1.0 and not late: stale.append(m.t); late.append(m.t + .6)
                return (*now[:2], [[36, 1.0, .25, 90.0, False]]) if late and m.t < late[0] else now
            e.notes = slow; self.assertIsNone(e.apply(*read()[:2], [[[36, 1, .25, 90], [36, 1.5, .25, 90]]])); self.assertEqual(len(stale), 1)
            (self.check if drum else self.check_keys)(m, [(36, 1.5, .25, 90)])

    def test_note_from_before_the_start_meets_another(self):
        early, rest = [29, -2.6e-7, .339, 70.0, False], [[35, .75, .4, 11.0, False], [29, 2.0459, .3054, 78.0, False]]
        for op, left in (([None, [29, 0, .25, 100]], rest), ([rest[1][:4], [29, 0, .25, 78]], rest[:1])):
            m, e = self.keys([early, *rest]); self.assertIsNone(e.apply(*m.read()[:2], [op]))
            self.check_keys(m, [(29, -2.6e-7, 2.6e-7, 70), tuple(op[1]), *(tuple(n[:4]) for n in left)])

    def test_pressure_is_only_lost_if_asked(self):
        for drum in (1, 0):
            for bare in (False, True):
                notes = [[36, 0.0, .25, 100.0, True], [40, 1.0, .25, 90.0, False]]; ops = [[[36, 0, .25, 100], [36, 3, .25, 100]], [[40, 1, .25, 90], [40, 2, .25, 90]]]
                m, e = self.move(notes) if drum else self.keys(notes); at = m.read()[:2]; e.bare = bare; n = len(m.sent)
                self.assertEqual(e.apply(*at, ops), None if bare else "pressure"); self.assertEqual(e.lost, int(bare))
                (self.check if drum else self.check_keys)(m, [(36, 3, .25, 100), (40, 2, .25, 90)] if bare else [tuple(n[:4]) for n in notes])
                if not bare: self.assertFalse(any(st == 0x90 and 16 <= d1 < 32 for st, d1, _ in m.sent[n:]))      # refused before anything was touched

    def test_progress_and_cancel(self):
        notes = [[36, i * .25, .25, 100.0, False] for i in range(16)]; seen = []
        m, e = self.move(notes); e.report = lambda at, of: seen.append((at, of))
        self.assertIsNone(e.apply(0, 1, [[n[:4], [36, n[1], .15, 60]] for n in notes])); self.assertEqual(seen, [(i, 16) for i in range(17)])
        for drum, make in ((1, Editor), (0, None)):
            m, s = self.fake(notes, drum=1); e = Editor(s, m.read, lambda: len(seen) > 5); seen.clear(); e.report = lambda at, of: seen.append((at, of))
            self.assertEqual(e.apply(0, 1, [[n[:4], [36, n[1], .15, 60]] for n in notes]), "stopped")
            self.assertEqual((m.held, m.shift, sum(n[3] < 61 for n in m.notes), len(m.notes)), (None, False, 5, 16))    # nothing is left half done or held

    def test_a_new_clip_with_a_longer_loop(self):
        ops = [[None, [38, t, .25, 100]] for t in (1, 5, 14.5)]
        m, e = self.move([], slot=4); self.vacant(m, e, 0, 4); region, loops = e.steps.region, []
        def longer(t, s, a, b): loops.append((a, b)); m.end = b
        e.steps.region = longer
        self.assertIsNone(e.apply(0, 4, ops, [0, 16])); self.assertEqual(loops, [(0, 16)]); self.check(m, [(38, 1, .25, 100), (38, 5, .25, 100), (38, 14.5, .25, 100)])
        m, e = self.move([], slot=4); self.vacant(m, e, 0, 4); self.assertEqual((e.apply(0, 4, ops), m.notes), ("end", []))    # without, there is one bar

    def test_steps_from_past_the_end(self):
        # The bug: with an empty bar past the end on screen, a press made the clip longer.
        for page in (1, 2, 7):
            m, s = self.fake([[37, 3.375, .25, 45.0, False]], page=page)
            self.assertIsNone(s.press(0, 1, [[39, .5]])); self.assertEqual(m.end, 4); self.assertIn([39, .5, .25, 100.0, False], m.notes)
            m, e = self.move([[37, 3.375, .25, 45.0, False]], page=page)
            self.assertIsNone(e.apply(0, 1, [[[37, 3.375, .25, 45], [39, 3.375, .25, 45]]]))
            self.assertEqual((m.end, m.bar), (4, 0)); self.check(m, [[39, 3.375, .25, 45]])

    def test_loop_that_starts_later(self):
        # A press before the start would move the start there.
        m, s = self.fake(start=1); self.assertIsNone(s.press(0, 1, [[36, 4]])); self.assertEqual((m.start, m.end, m.notes[0][1]), (4, 8, 4.0))
        m, s = self.fake(start=1); self.assertEqual((s.press(0, 1, [[36, 3.75]]), m.sent), ("before", []))
        m, s = self.fake(start=.25); self.assertIsNone(s.press(0, 1, [[36, 1]])); self.assertEqual((m.start, m.end), (1, 5))   # in the middle of a bar
        m, s = self.fake(start=.26); self.assertEqual((s.press(0, 1, [[36, 1.25]]), m.sent), ("start", []))
        for made in (self.move, self.keys):
            outside, early, A = [39, 3.0, .25, 100.0, False], [44, 4 - 2.6e-7, .1, 100.0, False], [39, 5.0, .25, 100.0, False]
            for op, why in (([outside[:4], None], "before"), ([None, [40, 3.5, .25, 100.0]], "before"), ([A[:4], [39, 2.0, .25, 100.0]], "before"), ([[44, 3.9779, .0221, 127.0], None], "before"), ([early[:4], None], "early")):
                m, e = made([outside, early, A, [44, 3.9779, .0221, 127.0, False]], start=1); self.assertEqual((e.apply(*m.read()[:2], [op]), m.sent), (why, []))
            m, e = made([A], start=.26); self.assertEqual((e.apply(*m.read()[:2], [[A[:4], None]]), m.sent), ("start", []))

    def test_link_gaps(self):
        A = [39, 1.0, .25, 100.0, False]
        for gap, why in ((3, None), (10 ** 9, "link")):
            for made in (self.move, self.keys):
                m, e = made([A]); real, left = e.notes, [0]
                def notes():
                    left[0] += 1
                    return None if left[0] % 50 < gap else real()
                e.notes = notes
                self.assertEqual(e.apply(*m.read()[:2], [[A[:4], [39, 1.5, .5, 60.0]]]), why)
                if not why: self.assertEqual(len(m.read()[2]), 1); self.assertLess(abs(m.read()[2][0][1] - 1.5), .002)

    def test_double_later(self):
        A, B, before = [36, 5.0, .25, 90.0, False], [38, 11.0, .25, 60.0, False], [40, 2.0, .25, 70.0, False]
        m, e = self.move([before, A, B, [41, 13.0, .25, 90.0, False]], 2, start=1)              # the last is left from a bar taken away
        self.assertIsNone(e.double(0, 1)); self.assertEqual((m.start, m.end), (4, 20)); self.check(m, [before, A, B, [36, 13.0, .25, 90.0], [38, 19.0, .25, 60.0]])
        self.assertIsNone(e.steps.undouble(0, 1, 12, m.read)); self.assertEqual((m.start, m.end), (4, 12)); self.check(m, [before, A, B])
        early, last = [36, 4 - 2.6e-7, .08, 127.0, False], [37, 3.9779, .0221, 127.0, False]            # last: played at the end of bar 1
        before = [before, last]
        m, e = self.move([*before, early], 1, start=1)
        self.assertIsNone(e.double(0, 1)); self.assertEqual((m.end, e.added), (12, 1)); self.check(m, [*before, early, [36, 8.0, .08, 127.0]]); before = before[0]
        m, e = self.move([A], 6, start=5); self.assertEqual((e.double(0, 1), m.sent), ("long", []))     # it would end after bar 16
        for n, why in ((4, None), (2, None), (1, "long")):
            m, e = self.move([before, A], 2, start=1); self.assertEqual(e.steps.region(0, 1, 4, n * 4), why); self.assertEqual((m.start, m.end, len(m.notes)), (4, 12 if why else n * 4, 2))

    def test_steps_refuse(self):
        for kw, why in ((dict(track=1), "track"), (dict(slot=0), "clip"), (dict(drum=0), "track"), (dict(mode="1"), "view"), (dict(step=.5), "grid"), (dict(loop_mode=True), "loop")):
            m, s = self.fake(**kw)
            self.assertEqual((s.press(0, 1, [[36, 0]]), m.sent), (why, []))
        m, s = self.fake(); m.pad = lambda: 50                                           # the pad can't be selected
        self.assertEqual((s.press(0, 1, [[36, 0]]), m.notes), ("pad", []))
        m, s = self.fake(bars=2); m.text = lambda: (1, "Kit")                            # the bar can't be confirmed
        self.assertEqual((s.press(0, 1, [[36, 4]]), m.notes), ("bar", []))
        m, s = self.fake(bars=2); s.press(0, 1, [[36, 4]]); m.bar, m.hand = 0, 1       # someone paged by hand
        self.assertIsNone(s.press(0, 1, [[36, 5]])); self.assertEqual(sorted(n[1] for n in m.notes), [4, 5])

    def test_bars(self):
        for a, b in ((1, 3), (3, 1), (1, 16), (2, 2), (.75, 1)):
            m, s = self.fake([[36, 5.0, .25, 90.0, False]], bars=a, page=int(a > 2))
            self.assertIsNone(s.region(0, 1, 0, b * 4)); self.assertEqual((m.end, m.loop_on, m.loop_held, len(m.notes)), (b * 4, False, False, 1))
        m, s = self.fake(loop_mode=True)
        self.assertEqual((s.region(0, 1, 0, 8), m.sent), ("loop", []))

    def test_region(self):
        A = [36, 5.0, .25, 90.0, False]
        for start, bars, first, end in ((0, 1, 1, 2), (0, 1, 2, 4), (2, 2, 0, 1), (1, 3, 0, 16), (0, 4, 15, 16), (1, 2, 1, 2), (.25, 1, 1, 3)):
            m, s = self.fake([A], start=start, bars=bars, page=3)
            self.assertIsNone(s.region(0, 1, first * 4, end * 4)); self.assertEqual((m.start, m.end, m.loop_on, m.down, m.notes), (first * 4, end * 4, False, set(), [A]))
            self.assertEqual(len(m.past), 1); m.sent.clear(); self.assertIsNone(s.region(0, 1, first * 4, end * 4)); self.assertEqual(m.sent, [])      # one undo step; already there
            self.assertIsNone(s.press(0, 1, [[36, first * 4 + 1]])); self.assertEqual((m.start, m.end), (first * 4, end * 4))
        for first, end in ((2, 2), (3, 1), (-1, 1), (15, 17)):
            m, s = self.fake([A]); self.assertEqual((s.region(0, 1, first * 4, end * 4), m.sent), ("long", []))
        m, s = self.fake([A]); m.loop_mode = lambda: False                               # Loop Mode doesn't come on: no step is pressed
        self.assertEqual(s.region(0, 1, 4, 8), "failed"); self.assertFalse(any(16 <= x[1] < 32 and x[0] == 0x90 for x in m.sent))

    def test_time_signatures(self):
        # Where the Move showed these steps: (page, button), its pages' names, and the beat.
        for meter, cell, at, name, t in (((3, 4), 11, (0, 11), "Bar 1", 2.75), ((3, 4), 12, (1, 0), "Bar 2", 3), ((3, 4), 15, (1, 3), "Bar 2", 3.75), ((7, 8), 14, (1, 0), "Bar 2", 3.5),
                ((5, 4), 16, (1, 0), "Bar 1 Page 2", 4), ((5, 4), 19, (1, 3), "Bar 1 Page 2", 4.75), ((5, 4), 20, (2, 0), "Bar 2 Page 1", 5), ((11, 8), 43, (3, 5), "Bar 2 Page 2", 10.75), ((4, 4), 16, (1, 0), "Bar 2", 4)):
            m, s = self.fake(bars=3, page=2, meter=meter); self.assertEqual(s.place(cell), at)
            page = [c for c in range(64) if s.place(c)[0] == at[0]]; self.assertTrue(all(list(s.beside(c)) == page for c in page))
            self.assertIsNone(s.press(0, 1, [[36, cell / 4]])); self.assertEqual((m.notes[0][1], m.end), (t, 3 * meter[0] * 4 / meter[1])); self.assertEqual(self.bar_name(m.bar, 1 + (meter[0] * 16 // meter[1] > 16)), name)
        # Loops, and Double loop, up to bar 16; a loop from before the signature was changed doesn't have to be whole bars.
        A = [36, 1.0, .25, 90.0, False]
        for meter, start, end, why in (((3, 4), 3, 9, None), ((3, 4), 45, 48, None), ((3, 4), 0, 51, "long"), ((3, 4), 0, 4, None), ((3, 4), 3, 7.25, None), ((3, 4), 0, .5, None), ((5, 4), 5, 13, None), ((4, 4), 0, 64, None), ((4, 4), 4, 5.5, None), ((3, 4), 4, 9, "bars"), ((3, 4), 0, 4.1, "bars"), ((5, 4), 75, 80, None), ((7, 8), 3.5, 10.5, None), ((11, 8), 0, 88, None), ((3, 0), 0, 3, "unknown"), ((3, 5), 0, 3, "unknown")):
            m, s = self.fake([A], bars=2, meter=meter if meter[1] in (4, 8) else (4, 4))
            if meter[1] not in (4, 8): s.read = lambda b=m.info(): b[:36] + bytes(meter) + b[38:]
            self.assertEqual(s.region(0, 1, start, end), why); self.assertEqual((m.start, m.end) == (start, end), not why); self.assertFalse(m.shift or m.loop_on or m.down); self.assertTrue(why is None or not m.sent)
        m, e = self.move([A], 4 / 3, meter=(3, 4)); self.assertIsNone(e.double(0, 1)); self.assertEqual(m.end, 8); self.check(m, [A, [36, 5.0, .25, 90.0]])
        self.assertIsNone(e.steps.undouble(0, 1, 4, m.read)); self.assertEqual(m.end, 4)
        m, e = self.move([A, [37, 5.0, .25, 90.0, False]], 4 / 3, meter=(3, 4)); self.assertIsNone(e.double(0, 1)); self.assertEqual(m.end, 8); self.check(m, [A, [36, 5.0, .25, 90.0]])
        m, e = self.move([A, [36, 7.0, .25, 90.0, False]], 1.5, start=.25)                 # it starts in the middle of a bar, and stays there
        for end in (3, 9.75, 2, 7): self.assertIsNone(e.steps.region(0, 1, 1, end)); self.assertEqual((m.start, m.end, m.shift), (1, end, False))
        m, e = self.move([A, [37, 4.0, .25, 90.0, False]], meter=(3, 4)); self.assertIsNone(e.double(0, 1)); self.assertEqual(m.end, 6); self.check(m, [A, [36, 4.0, .25, 90.0]])
        m, e = self.move([A], 9, meter=(3, 4)); self.assertEqual((e.double(0, 1), m.sent), ("long", []))

    def test_double(self):
        A, B = [36, 1.0125, .0975, 127.0, False], [38, 3.0, .25, 60.0, True]
        both = [A, B, [36, 5.0125, .0975, 127.0], [38, 7.0, .25, 60.0]]
        m, e = self.move([A, B], page=2, kit=True)
        self.assertIsNone(e.double(0, 1)); self.assertEqual(m.end, 8); self.check(m, both)
        self.assertIsNone(e.steps.undouble(0, 1, 4, m.read)); self.assertEqual(m.end, 4); self.check(m, [A, B])
        # Notes left from a bar that was taken away must not end up under the copies.
        m, e = self.move([A, B, [36, 5.0125, .0975, 127.0, False], [40, 6.0, .25, 90.0, False]])
        self.assertIsNone(e.double(0, 1)); self.assertEqual(m.end, 8); self.check(m, both)
        # Hits recorded a hair before the start: Move leaves them out, so they are added where a step press can.
        early, flam = [36, -2.6e-7, .0809, 127.0, False], [[38, -2.6e-7, .04, 127.0, False], [38, .0432, .01, 56.0, False]]
        m, e = self.move([early, *flam])
        self.assertIsNone(e.double(0, 1)); self.assertEqual((m.end, e.added, e.missed), (8, 1, 1))
        self.check(m, [early, *flam, [36, 4.0, .0809, 127.0], [38, 4.0432, .01, 56.0]])
        self.assertIsNone(e.steps.undouble(0, 1, 4, m.read, e.added)); self.assertEqual(m.end, 4); self.check(m, [early, *flam])
        m, e = self.move([A], 9)
        self.assertEqual((e.double(0, 1), m.sent), ("long", []))
        m, e = self.move([A], loop_mode=True)
        self.assertEqual((e.double(0, 1), m.sent), ("loop", []))

    def test_early_hits_are_left_alone(self):
        early = [36, -2.6e-7, .08, 127.0, False]
        for to in (None, [36, 1.0, .08, 127.0], [40, 0.0, .08, 127.0], [36, 0.0, .08, 50.0]):
            m, e = self.move([early, [36, 1.5, .25, 100.0, False]])
            self.assertEqual((e.apply(0, 1, [[early[:4], to]]), m.sent), ("early", []))

    def test_pad_that_never_stops_sounding(self):
        # It only looks selected from its release to the next hit, which can be no time at all.
        for ms in range(0, 129, 3):
            m, e = self.move([[43, 1.0, .25, 100.0, False]]); m.loud, m.t = 43, 5 + ms / 1000
            for _ in range(3):
                self.assertIsNone(e.apply(0, 1, [[None, [43, 2.0, .25, 100.0]]])); self.assertIsNone(e.apply(0, 1, [[[43, 2.0, .25, 100.0], None]]))
            self.assertFalse([x for x in m.sent if x[0] == 0xB0 and x[1] in (62, 63)])                     # and the bar isn't changed for it
        m, e = self.move([], kit=True); m.loud = 43
        self.assertIsNone(e.apply(0, 1, [[None, [43, 2.0, .25, 100.0]]])); self.check(m, [[43, 2.0, .25, 100.0]])

    def vacant(self, m, e, track, slot, playing=None, lands=None):
        """Turns the stand-in's clip into an empty slot that is picked. The first note makes the clip, in `lands` if someone
        picked another slot meanwhile; `playing` is a clip that plays until the bar line. As measured on the device."""
        info, read, was = m.info, m.read, []
        def notes(): return m.notes if hasattr(m, "notes") else m.src
        def changed():
            b = bytearray(info()); o = 296 + track * 164
            for t in range(4): b[296 + t * 164] = 1
            if notes() and not was: was.append(m.t)
            if not was or lands is not None:                                                   # without its last note it is still a clip
                struct.pack_into("Bbb", b, o, 1, -1 if playing is None else playing, 2 if playing is None else 1); b[o + 4 + slot * 20] = 0
            if playing is not None: b[o + 4 + playing * 20] = 1
            if notes() and lands is not None: b[o + 4 + lands * 20] = 1
            return bytes(b)
        def seen():
            changed()
            if not was: return track, 6, [[36, 1.0, .25, 90.0, False]]                      # still the last clip that was edited
            return read() if m.t > was[0] + .03 else (track, slot, [[50, 3.0, .25, 90.0, False]])   # and one that was in this slot before
        do = m.packet
        def packet(*b):
            if b[1] == 0xB0 and b[2] in (62, 63) and not was: return m.sent.append(b[1:])     # no clip, no pages
            do(*b)
        m.info = e.steps.read = changed; e.notes = seen; m.packet = packet
        e.steps.tracks = SimpleNamespace(empty=[slot if t == track else None for t in range(4)], next=[None if playing is None else -1] * 4)
        return m, e

    def test_first_note_makes_a_clip(self):
        A, B, C = [38, 1.0, .25, 100.0], [36, 2.3, .4, 61.0], [38, 1.5, .1, 30.0]
        for playing in (None, 6):
            for want in ([A], [B], [C], [A, B, C], [C, B]):
                m, e = self.vacant(*self.move([]), 0, 1, playing)
                self.assertIsNone(e.steps.problem(0, 1)); self.assertEqual(e.steps.problem(0, 2), "clip")
                self.assertIsNone(e.apply(0, 1, [[None, n] for n in want])); self.assertTrue(e.made); self.check(m, want); self.assertEqual((m.start, m.end), (0, 4))
                self.assertIsNone(e.apply(0, 1, [[want[0], None]]))                             # and goes on as with any clip
                m, e = self.vacant(*self.keys([]), 3, 0, playing)
                self.assertIsNone(e.apply(3, 0, [[None, n] for n in want])); self.assertTrue(e.made); self.check_keys(m, want)
                for chord in ([66, 69, 71], [38, 45], [60]):                                    # the Move makes the last chord that was played
                    m, e = self.vacant(*self.keys([]), 3, 0, playing); m.chord = chord
                    self.assertIsNone(e.apply(3, 0, [[None, n] for n in want])); self.assertTrue(e.made); self.check_keys(m, want)
        for meter, t in (((3, 4), 2.75), ((5, 4), 4.5), ((7, 8), 3.25)):
            m, e = self.vacant(*self.move([], meter=meter), 0, 1); self.assertIsNone(e.apply(0, 1, [[None, [36, t, .25, 100.0]]])); self.check(m, [[36, t, .25, 100.0]])
            m, e = self.vacant(*self.move([], meter=meter), 0, 1); self.assertEqual((e.apply(0, 1, [[None, [36, t + .5, .25, 100.0]]]), m.sent), ("end", []))
        for rate in Steps.GRIDS:                                                                # also on a page the arrows can't reach yet
            for t in (0, 1, 3, 4 - 1 / rate):
                for more in ([], [[41, 2.5, 1 / rate, 70.0]]):
                    want = [[39, t, 1 / rate, 100.0], *more]
                    m, e = self.vacant(*self.move([], rate=rate), 0, 1); self.assertIsNone(e.apply(0, 1, [[None, n] for n in want])); self.check(m, want); self.assertEqual((m.start, m.end), (0, 4))
                    m, e = self.vacant(*self.keys([], rate=rate), 3, 0); self.assertIsNone(e.apply(3, 0, [[None, n] for n in want])); self.check_keys(m, want)
        chord = [[60, 1.0, .25, 100.0], [63, 1.0, .25, 100.0], [67, 1.0, .25, 100.0]]
        m, e = self.vacant(*self.keys([]), 3, 0); self.assertIsNone(e.apply(3, 0, [[None, n] for n in chord])); self.check_keys(m, chord)

    def test_first_note_in_the_wrong_slot(self):
        for op, why in (([[36, 1.0, .25, 100.0], None], "changed"), ([None, [36, 4.0, .25, 100.0]], "end")):
            m, e = self.vacant(*self.move([]), 0, 1); self.assertEqual((e.apply(0, 1, [op]), m.sent, e.made), (why, [], False))
        m, e = self.vacant(*self.move([]), 0, 1); e.steps.tracks.empty[0] = 3                       # another empty slot is picked by now
        self.assertEqual((e.apply(0, 1, [[None, [36, 1.0, .25, 100.0]]]), m.sent), ("clip", []))
        m, e = self.vacant(*self.move([]), 0, 1, lands=4)                                           # or nobody saw that: taken back
        self.assertEqual((e.apply(0, 1, [[None, [36, 1.0, .25, 100.0]]]), m.notes, m.words[1]), ("clip", [], "Undo Notes toggled"))

    def test_a_hit_beside_an_early_one(self):
        # The bug: the hit on step 1 was taken for the one played a hair before it, which no step button reaches.
        early = [36, -2.6e-7, 2.6e-7, 127.0, False]
        m, e = self.move([early, [36, 0.0, .25, 100.0, False]]); m.sent.clear()
        self.assertIsNone(e.apply(0, 1, [[None, [36, 1.0, .25, 100.0]]])); self.check(m, [early, [36, 0.0, .25, 100.0], [36, 1.0, .25, 100.0]])
        self.assertIsNone(e.apply(0, 1, [[[36, 0.0, .25, 100.0], None]])); self.check(m, [early, [36, 1.0, .25, 100.0]])

    def test_undouble_puts_back_what_it_should_not_undo(self):
        m, e = self.move([[36, 1.0, .25, 90.0, False]])
        redone = []
        e.steps.press(0, 1, [[40, 1.25]]); m.sent.clear()
        e.steps.shifted = lambda press: redone.append(1)
        self.assertEqual(e.steps.undouble(0, 1, 4, m.read), "failed"); self.assertEqual(len(redone), 1)

    def test_undouble_only_undoes_that(self):
        m, e = self.move([[36, 1.0, .25, 90.0, False]])
        class P(Presser):
            trail = None
            def __init__(p): p.midi, p.halt, p.quit, p.doubled, p.link, p.slot, p.arrived = m, threading.Event(), threading.Event(), None, m, None, False
        import live
        real, live.Steps = live.Steps, lambda midi: e.steps
        try:
            at = dict(track=0, slot=1)
            for between, notes in ((None, 1), ("press", 3), ("hand", 2)):
                p = P(); m.notes, m.end = [[36, 1.0, .25, 90.0, False]], 4.0
                self.assertIsNone(p.do({**at, "double": True})); self.assertEqual((m.end, len(m.notes)), (8, 2))
                if between == "press": self.assertIsNone(p.do({**at, "hits": [[40, 0]]}))
                if between == "hand": m.hand += 1
                self.assertIsNone(p.do({**at, "undouble": 4})); self.assertEqual((m.end, len(m.notes)), (4, notes))
            p = P(); self.assertIsNone(p.do({**at, "dup": True})); self.assertEqual((p.slot, p.arrived), (0, True))
        finally:
            live.Steps = real

    def test_rewind(self):
        notes = [[37, .043, .009, 56.0, False], [37, .052, .017, 72.0, False], [37, .069, .095, 1.0, False], [40, 1.0, .25, 90.0, False]]     # three in a step: no press can make that
        m, e = self.move(notes); back = [[n[:4] for n in notes], [0, 4]]; hits = [[n[:4], None] for n in notes[:3]] + [[None, [37, 0, .1, 72]]]
        class P(Presser):
            trail = doubled = slot = None
            arrived = False
            def __init__(p): p.midi, p.halt, p.quit, p.link = m, threading.Event(), threading.Event(), m
        import live
        real, live.Steps = live.Steps, type("S", (Steps,), {"__new__": lambda c, midi: e.steps})
        try:
            p, at = P(), dict(track=0, slot=1); do = lambda **k: p.do({**at, **k})
            self.assertEqual(do(rewind=back), "changed"); self.assertEqual(m.notes, notes)            # nothing was done from here
            self.assertIsNone(do(ops=hits)); self.assertEqual(len(m.notes), 2); self.assertIsNone(do(ops=[[[40, 1, .25, 90], [40, 2, .25, 60]]]))
            self.assertIsNone(do(rewind=back)); self.check(m, [tuple(n[:4]) for n in notes])
            self.assertIsNone(do(ops=hits)); now = sorted(map(str, m.notes))
            self.assertEqual(do(rewind=[[[44, 0, .25, 100]], [0, 4]]), "changed"); self.assertEqual(sorted(map(str, m.notes)), now)      # never was like that: all of it is redone
            self.assertIsNone(do(rewind=[[[40, 1, .25, 90]], [0, 4]], ops=[[[37, 0, .1, 72], None]])) ; self.check(m, [(40, 1, .25, 90)])    # one way or the other
            self.assertIsNone(do(ops=[[None, [44, k / 4, .1, 80]] for k in range(16)])); self.assertEqual(len(m.notes), 17); told = []
            real_editor = p.editor
            def editor(*a):
                e = real_editor(*a); e.report = lambda at, of: (told.append((at, of)), len(told) > 4 and p.halt.set()); return e
            p.editor = editor; one = [[[40, 1, .25, 90]], [0, 4]]
            self.assertEqual(do(rewind=one), "stopped"); self.assertTrue(1 < len(m.notes) < 17); self.assertTrue(all(of == 1 for _, of in told))      # left where it is
            p.halt.clear(); p.editor = real_editor; self.assertIsNone(do(rewind=one)); self.check(m, [(40, 1, .25, 90)])                              # and the next one goes on from there
            m.hand += 1; n = len(m.past); self.assertEqual((do(rewind=back), len(m.past)), ("changed", n))                            # someone has used the Move since
        finally:
            live.Steps = real

    def test_filled(self):
        b = bytearray(952); b[:7] = b"MOVEINF"; b[28] = 1
        self.assertIsNone(Steps.filled(b))
        for t in range(4): b[296 + t * 164] = 1
        b[296 + 4] = b[296 + 4 + 7 * 20] = b[296 + 3 * 164 + 4 + 20] = 1
        self.assertEqual(Steps.filled(b), [[0, 7], [], [], [1]])

    def test_duplicate(self):
        m, s = self.fake([[36, 1.0, .25, 90.0, False]])
        self.assertEqual(s.duplicate(0, 1), (None, 0)); self.assertEqual(m.slots, {0, 1})
        m, s = self.fake(); m.slots = set(range(8))
        self.assertEqual((s.duplicate(0, 1), m.sent), (("full", None), []))

    def test_end_of_the_clip(self):
        """A note that reaches past the end is split by the Move, so none may, not even on its way."""
        for made in (self.move, lambda notes: self.keys(notes)):
            m, e = made([[39, 3.5, .25, 100.0, False]]); at = m.read()[:2]
            now = lambda: m.read()[2][0][:4]
            for to, got in (([39, 3.85, .15, 100.0], None), ([39, 3.95, .05, 60.0], None), ([39, 3.5, .5, 60.0], None), ([39, 3.6, .9, 60.0], [39, 3.6, .4, 60.0])):
                self.assertIsNone(e.apply(*at, [[now(), to]])); (self.check if made == self.move else self.check_keys)(m, [got or to])
            m.sent.clear(); self.assertEqual((e.apply(*at, [[now(), [39, 3.99, .25, 60.0]]]), m.sent), ("end", []))

    def test_order_in_a_hold(self):
        m, e = self.move([[36, 1.0125, .0975, 127.0, False]])                            # all three at once
        self.assertIsNone(e.apply(0, 1, [[[36, 1.0125, .0975, 127], [36, 1.375, .5, 45]]]))
        self.check(m, [[36, 1.375, .5, 45]]); self.assertEqual((m.bar, m.master), (0, 0))

    def check(self, m, want):
        got, want = (sorted(ns, key=lambda n: (n[0], n[1])) for ns in (m.read()[2], want))
        self.assertEqual(len(got), len(want), (got, want))
        for a, b in zip(got, want):
            self.assertEqual(a[0], b[0])
            nudge = struct.unpack_from("<f", m.info(), 288)[0] / 100
            for i, tol in ((1, max(.0013, nudge * .52)), (2, .0127), (3, .51)):
                short = i == 2 and b[1] + b[2] > m.end - .02 and -.0265 < a[2] - b[2] <= 1e-9   # up to a click short, never over the end
                self.assertTrue(short or abs(a[i] - b[i]) < tol, (a, b))
        self.assertIsNone(m.held); self.assertFalse(m.shift); self.assertEqual(m.master, 0)

    def test_edit_recorded(self):
        A, B, C = [36, 1.0125, .0975, 127.0, False], [36, 2.0025, .1125, 86.0, True], [38, 1.0, .25, 100.0, False]
        for ops, want in (
            ([[A[:4], None]], [B, C]),                                                   # delete
            ([[A[:4], [36, 1.0, .0975, 127]]], [[36, 1.0, .0975, 127], B, C]),           # onto the grid
            ([[B[:4], [36, 2.0025, .1125, 40]]], [A, [36, 2.0025, .1125, 40], C]),       # velocity keeps pressure
            ([[B[:4], [36, 2.0025, .5, 86]]], [A, [36, 2.0025, .5, 86], C]),             # length
            ([[A[:4], [40, 1.0125, .0975, 127]]], [B, C, [40, 1.0125, .0975, 127]]),     # another pad
            ([[A[:4], [36, 3.0, .25, 60]]], [B, C, [36, 3.0, .25, 60]]),                 # past another hit
            ([[None, [36, .305, .3, 55]]], [A, B, C, [36, .305, .3, 55]])):              # new, off the grid
            m, e = self.move([A, B, C])
            self.assertIsNone(e.apply(0, 1, ops)); self.check(m, want)

    def test_edit_refuses(self):
        A, B, P = [36, 1.0, .1, 90.0, False], [36, 1.15, .1, 70.0, False], [38, 2.01, .25, 80.0, True]
        for ops, why in (
            ([[A[:4], None]], "crowded"), ([[A[:4], [36, 1.0, .1, 50]]], "crowded"),     # B would change too
            ([[P[:4], [40, 2.01, .25, 80]]], "pressure"), ([[[38, 2.01, .25, 90], None]], "changed")):
            m, e = self.move([A, B, P])
            self.assertEqual((e.apply(0, 1, ops), m.sent), (why, []))
        m, e = self.move([A, B, P])                                                      # both together is fine
        self.assertIsNone(e.apply(0, 1, [[A[:4], None], [B[:4], None]])); self.check(m, [P])
        m, e = self.move([A, P]); m.where = (0, 2)
        self.assertEqual((e.apply(0, 1, [[A[:4], None]]), m.sent), ("clip", []))
        m, e = self.move([A, P]); e.notes = lambda: None
        self.assertEqual((e.apply(0, 1, [[A[:4], None]]), m.sent), ("link", []))

    def test_edit_lets_go(self):
        m, e = self.move([[36, 1.0, .1, 90.0, False]]); real = m.read
        e.notes = lambda: (0, 2, []) if m.held is not None else real()                   # the clip changes mid-hold
        self.assertEqual(e.apply(0, 1, [[[36, 1.0, .1, 90], [36, 1.0, .1, 40]]]), "clip")
        self.assertIsNone(m.held); self.assertFalse(m.shift)

    def shape(self, rnd, rate=4):
        """A time signature, a bar's length in beats, and that of a loop in it. Not always whole bars, nor whole triplet steps."""
        meter = rnd.choice([m for m in ((4, 4), (4, 4), (3, 4), (7, 8), (5, 4), (11, 8)) if not rate * 4 * m[0] % m[1]]); long = 4 * meter[0] / meter[1]
        return meter, long, rnd.choice((long, 2 * long, 2 * long, long + rnd.randrange(4, 16) / 4))

    def later(self, rnd, notes, want, ops, size, long, rate=4):
        """The same clip and edits, in a loop that may start later, with notes around it that must stay."""
        unit = {3: 1, 6: .5}.get(rate, .25)                                              # on a 1/16 and on a step
        off = rnd.choice((0, 0, long, 2 * long, rnd.randrange(round(1 / unit), round(2 * long / unit)) * unit)); to = lambda n: n and [n[0], round(n[1] + off, 11), *n[2:]]
        around = [[36, off + size + .5, .1, 90.0, False], [39, off + size + 1.0, .3, 90.0, False]]
        if off: around += [[37, off - 2.6e-7, .02, 80.0, False], [38, off - 1.0, .5, 70.0, False], [39, off - .25, .1, 70.0, False]]
        around = [n for n in around if n[1] > off or not any(o[0] == n[0] and o[1] < 1 / rate for o in [*notes, *want])]   # made on step 1, a hit cuts that one short
        return [*map(to, notes), *map(list, around)], [*map(to, want), *map(list, around)], [[to(a), to(b)] for a, b in ops], off

    def edit_random(self, rate, rounds, seed=7, busy=0):
        rnd, count, u = random.Random(seed), 0, 1 / rate
        for _ in range(rounds):
            (meter, long, size), cells = self.shape(rnd, rate), {}
            for _ in range(rnd.randint(1, 14)):
                p, k = rnd.randint(36, 39), rnd.randrange(math.ceil(size * rate - 1e-6))
                t = round(k * u + rnd.choice((0, 0, rnd.randrange(90) * u / 100)), 11)
                if t < size - .1 * u: cells[p, k] = [p, t, .1, rnd.uniform(5, 127), False]
            notes = list(cells.values())
            for n in notes:
                room = min([o[1] for o in notes if o[0] == n[0] and o[1] > n[1]] + [size]) - n[1]
                n[2] = max(.1 * u, min(room, rnd.choice((.1, .25, .6))))
            want, ops = [list(n) for n in notes], []
            for n in rnd.sample(notes, rnd.randint(1, len(notes))) if notes else ():
                w = next(x for x in want if x == n); kind = rnd.choice(("cut", "vel", "move", "pad", "len", "add"))
                if kind == "cut": want.remove(w); ops.append([n[:4], None]); continue
                new = list(w)
                if kind == "vel": new[3] = rnd.uniform(1, 127)
                elif kind == "len": new[2] = rnd.choice((.05, .25, 1.0))
                elif kind == "pad": new[0] = rnd.randint(36, 39)
                else: new[1] = round(rnd.randrange(int(size * rate * 10)) * u / 10, 11)
                cell = lambda x: (x[0], int(x[1] * rate + 1e-5)); rest = [x for x in want if x is not w or kind == "add"]
                if any(cell(x) == cell(new) or x[0] == new[0] and (x[1] < new[1] < x[1] + x[2] + 1e-6 or new[1] < x[1] < new[1] + new[2] + 1e-6) for x in rest) or new[1] + new[2] > size or new == w: continue
                ops.append([None if kind == "add" else n[:4], new[:4]])
                if kind != "add": want.remove(w)
                want.append(new)
            if not ops: continue
            notes, want, ops, off = self.later(rnd, notes, want, ops, size, long, rate)
            m, e = self.move(notes, size / long, page=rnd.randrange(4), kit=rnd.random() < .3, start=off / long, meter=meter, rate=rate, busy=busy); why = e.apply(0, 1, ops); m.nap(.5)
            if why == "crowded": continue                                                # a passing clash: refused, not wrong
            self.assertIsNone(why, (rate, meter, off, size, notes, ops)); self.check(m, want); self.assertEqual((m.start, m.end), (off, off + size)); count += 1
        return count

    def test_edit_random(self):
        self.assertGreater(self.edit_random(4, 3000), 2000)

    def test_edit_random_on_other_grids(self):
        for rate in (3, 6, 8, 12, 16): self.assertGreater(self.edit_random(rate, 600), 400)

    def test_busy_move(self):
        """A hit near the end, nudged while Move was behind, went past the end, was split, and the piece at the start was taken for it."""
        for i in range(40):
            m, e = self.move([[38, 7.6 - i / 400, .4, 62.4, False], [38, .5, .3, 100.0, False]], bars=2, busy=.1); a, to = m.read()[2][-1][:4], [38, 7.62, .375, 62.4]
            self.assertIsNone(e.apply(0, 1, [[a, to]])); m.nap(.5); self.check(m, [[38, .5, .3, 100.0], to])
        for rate in Steps.GRIDS: self.assertGreater(self.edit_random(rate, 200, 5, .1), 150); self.assertLess(self.keys_random(rate, 100, .1), 10)

    def test_grids(self):
        """As measured on the Move: what a button stands for, and what the page is called."""
        for rate, button, page, t, name in ((3, 14, 0, 11 / 3, "Bar 1"), (3, 0, 1, 4, "Bar 2"), (3, 5, 0, 4 / 3, "Bar 1"), (4, 15, 1, 7.75, "Bar 2"), (6, 13, 0, 5 / 3, "Bar 1 Page 1"), (6, 0, 1, 2, "Bar 1 Page 2"), (6, 4, 2, 4.5, "Bar 2 Page 1"),
                (8, 15, 1, 3.875, "Bar 1 Page 2"), (8, 5, 2, 4.625, "Bar 2 Page 1"), (12, 6, 3, 3 + 5 / 12, "Bar 1 Page 4"), (12, 0, 4, 4, "Bar 2 Page 1"), (16, 5, 0, .3125, "Bar 1 Page 1"), (16, 15, 7, 7.9375, "Bar 2 Page 4")):
            for at in range(0, 32, 5):
                m, s = self.fake(bars=2, page=at, rate=rate); self.assertEqual(s.place(s.cell(t)), (page, button))
                self.assertIsNone(s.press(0, 1, [[36, t]])); self.assertEqual((m.notes, m.end), ([[36, t, 1 / rate, 100.0, False]], 8)); self.assertEqual(self.bar_name(m.bar, -(-4 * rate // (16 if rate % 3 else 12))), name)
                self.assertLess(sum(x[0] == 0xB0 and x[1] in (62, 63) and x[2] > 0 for x in m.sent), abs(min(at, m.bar + 40) - page) + 3)       # straight there, not by way of bar 1
                same = [c for c in range(8 * rate) if s.place(c)[0] == page]; self.assertTrue(all(list(s.beside(c)) == same for c in same))
                self.assertIsNone(s.press(0, 1, [[36, t]])); self.assertEqual(m.notes, [])

    def test_grids_refuse(self):
        for kw in (dict(rate=3, meter=(7, 8)), dict(rate=4, step=.5), dict(rate=6, step=1 / 5), dict(rate=8, step=1e-9)):      # 1/8T doesn't divide a bar of 7/8
            m, s = self.fake(**kw); self.assertEqual((s.problem(0, 1), s.press(0, 1, [[36, 0]]), m.sent), ("grid", "grid", []))
        m, s = self.fake(rate=6); b = bytearray(m.info()); b[292] = 0; m.info = s.read = lambda: bytes(b); self.assertEqual(s.problem(0, 1), "grid")        # triplets, or not?
        for rate, t in ((4, .125), (3, .25), (8, 1 / 3)):                                  # the page had another grid in mind
            m, s = self.fake(rate=rate); self.assertEqual((s.press(0, 1, [[36, t]]), m.sent), ("regrid", []))
        for made in (self.move, self.keys):                                              # changed by hand, before and during a job
            m, e = made([[39, 1.0, .25, 100.0, False]], rate=8); at, info = m.read()[:2], m.info; fine = made([], rate=4)[0].info()[288:293]
            self.assertIsNone(e.steps.problem(*at)); self.assertEqual(e.steps.rate, 8); e.steps.read = lambda: info()[:288] + fine + info()[293:]
            self.assertEqual((e.steps.problem(*at), e.apply(*at, [[[39, 1.0, .25, 100.0], None]]), m.sent), ("regrid", "regrid", []))

    def test_two_hits_in_a_sixteenth(self):
        A, B = [36, 1.0, .125, 100.0], [36, 1.125, .125, 60.0]
        m, e = self.move([], rate=8); self.assertIsNone(e.apply(0, 1, [[None, A], [None, B]])); self.check(m, [A, B]); self.assertIsNone(e.apply(0, 1, [[A, None]])); self.check(m, [B])
        m, e = self.move([], rate=4); self.assertEqual((e.apply(0, 1, [[None, A], [None, B]]), m.sent), ("crowded", []))

    def test_loop_that_ends_within_a_step(self):
        """1/8T steps go 7.667 to 8. The loop ends at 7.75, as the wheel always trims by 1/16s."""
        for made, p in ((self.move, 38), (self.keys, 39)):
            for want in ([p, 23 / 3, 1 / 3, 100.0], [p, 23 / 3, .05, 70.0], [p, 7.7, .05, 100.0]):
                m, e = made([], bars=31 / 16, rate=3); at = m.read()[:2]; self.assertIsNone(e.apply(*at, [[None, want]]))
                (self.check if made == self.move else self.check_keys)(m, [[*want[:2], min(want[2], 7.75 - want[1]), want[3]]]); self.assertEqual(m.end, 7.75)
            for end, bars in ((7.75, 31 / 16), (6.5, 6.5 / 4)):
                m, e = made([], bars=bars, rate=3); at = m.read()[:2]
                for to in (end - .25, end - 1.75, end + .5, end): self.assertIsNone(e.steps.region(*at, 0, to) if made == self.move else None)
            left = [[p, 7.8, .1, 90.0, False], [p, 7.7, .05, 90.0, False]]                 # one step, with a note in the loop and one left behind it
            if made == self.move: m, e = made(left, bars=31 / 16, rate=3); self.assertEqual((e.double(*m.read()[:2]), m.sent, len(m.notes)), ("crowded", [], 2))

    def test_playhead_light(self):
        """A clip that started 1.5 beats after beat 0: its lights tell. It lights button 0, 1, 2, 4 with triplets."""
        for rate in Steps.GRIDS:
            m, _ = self.fake(bars=2, rate=rate); k, b, beat = Tracks(), m.info(), 9.0; k.now = [1, None, None, None]
            while beat < 40:
                pos = (beat - k.LAG - 1.5) % 8; i = int(pos * rate + 1e-9); row = 16 if rate % 3 else 12
                k.follow(b, beat, [126 if i < row and x == (i if rate % 3 else i + i // 3) else 0 for x in range(16)], i < row); beat += .02
            self.assertLess(abs((k.since[0] - 1.5 + 4) % 8 - 4), .06, (rate, k.since)); self.assertAlmostEqual(k.grid % 1, k.since[0] % 1)

    def keys(self, notes=(), octave=2, bars=1, page=0, guess=2, root=3, scale="Minor", chromatic=False, slot=0, start=0, meter=(4, 4), rate=4, busy=0):
        """A stand-in for a melodic track, with the behaviour measured on the device (2.1.0, Schwung 1.12.0)."""
        steps = SCALE = dict(Keys.SCALES, Odd=(0, 1, 4, 6, 7, 9, 10))[scale]
        long = 4 * meter[0] / meter[1]; size = round(long * rate); row = 16 if rate % 3 else 12; per = -(-size // row)
        class Move:
            def __init__(m):
                m.t, m.src, m.start, m.end, m.bar, m.words = 0.0, [list(n) for n in notes], round(start * long, 6), round((start + bars) * long, 6), page, (1, "Synth")
                m.chord = [39]; m.held, m.shifted, m.oct, m.hand, m.sent, m.lcd, m.master = None, False, octave, 0, [], False, 0
            def state(m): return dict(move_ui_mode="2", overtake_mode="0", shift_held="1" if m.shifted else "0")
            def nap(m, s): m.t += s
            def info(m):
                b = bytearray(952); b[:7] = b"MOVEINF"; struct.pack_into("<I", b, 20, 2); b[28] = 1; b[33] = root
                b[34] = 3; b[36:38] = bytes(meter); b[52:52 + len(scale)] = scale.encode(); struct.pack_into("<fB", b, 288, 1 / rate, rate % 3 == 0)
                struct.pack_into("Bbbb", b, 296 + 3 * 164, 1, slot, 1, 0)
                struct.pack_into("<BBhffff", b, 296 + 3 * 164 + 4 + slot * 20, 1, 1, 0, m.start, m.end, m.start, m.end)
                return bytes(b)
            tied = False
            def rest(m, hand):                                                             # of a note held past the end: gone once that one is changed
                if m.tied: m.src[:] = [n for n in m.src if n[1] > m.start - 1e-9 or not any(h[0] == n[0] and h[1] + h[2] > m.end - 1e-9 for h in hand)]
            # Notes in the hand don't change the others until the step is let go.
            def view(m):
                out, hand = [list(n) for n in m.src], m.held or []
                mine = [(o, n) for o, n in zip(out, m.src) if any(n is h for h in hand)]
                for h, was in mine:
                    for o in out:
                        if o is not h and o[0] == h[0]:
                            if o[1] < h[1] < o[1] + o[2] - 1e-9: o[2] = h[1] - o[1]
                            elif h[1] < o[1] < h[1] + h[2] - 1e-9: h[2] = o[1] - h[1]
                    if h[1] + h[2] > m.end + 1e-6 and id(was) not in m.out:                # split at the clip's end, unless it was past it already
                        out.append([h[0], m.start - 2.6e-7, h[1] + h[2] - m.end, h[3], False]); h[2] = m.end - h[1]
                return out
            def read(m): return 3, slot, sorted(m.view(), key=lambda n: (n[1], n[0]))
            def first_bar(m): return m.bar == 0 or m.shifted
            def arrows(m): return (0, 0) if m.shifted else (24 * (m.bar > 0), 24)
            def pressed(m, cc): return m.shifted
            def loop_mode(m): return False
            def pitch(m, i):
                if chromatic: return root + 12 * m.oct + i % 8 + i // 8 * 5
                return root + 12 * (m.oct + i // 8) + (*SCALE, 12)[i % 8]
            def pads(m): return [16 if (m.pitch(i) - root) % 12 == 0 else 123 if (m.pitch(i) - root) % 12 in SCALE else 0 for i in range(32)]
            def text(m): return m.words
            def hands(m): return m.hand
            def say(m, w): m.words, m.lcd = (m.words[0] + 1, w), w.startswith("Note Length")
            def packet(m, cin, st, d1, d2):
                assert cin and 0 <= d1 < 128 and 0 <= d2 < 128
                m.sent.append((st, d1, d2)); mine = m.held
                assert mine is None or not m.fresh or st != 0xB0 or d1 == 49                          # a note added in this hold isn't held yet
                if st == 0x90 and 68 <= d1 < 100:
                    p = m.pitch(d1 - 68); assert m.shifted, "that can be heard"
                    if mine is None: m.chord = [p]; return
                    old = [n for n in mine if n[0] == p]
                    if old: m.src = [n for n in m.src if n is not old[0]]; m.held = [n for n in mine if n is not old[0]]
                    else:
                        n = [p, min(n[1] for n in mine), max(n[2] for n in mine), sum(n[3] for n in mine) / len(mine), False] if mine else [p, m.cellno / rate, 1 / rate, 100.0, False]
                        m.src.append(n); mine.append(n); m.out.add(id(n))
                    m.used = True
                elif st == 0x80 and 68 <= d1 < 100: pass
                elif st == 0x90 and 16 <= d1 < 32 and mine is not None:                      # more steps, held together
                    k = m.bar // per * size + m.bar % per * row + self.button(d1 - 16, rate); assert not m.fresh and not m.used
                    m.steps[d1] = [n for n in m.src if k / rate - 1e-9 <= n[1] < (k + 1) / rate - 1e-9]; assert m.steps[d1], "an empty step"
                    m.held, m.since = sum(m.steps.values(), []), m.t; m.out |= {id(n) for n in m.steps[d1] if n[1] + n[2] > m.end + 1e-6}
                elif st == 0x80 and 16 <= d1 < 32 and len(m.steps) > 1:
                    some = m.steps.pop(d1); m.held = sum(m.steps.values(), [])
                    if not m.used and m.t - m.since < .5: m.src = [n for n in m.src if not any(n is h for h in some)]
                elif st == 0x90 and 16 <= d1 < 32:
                    in_bar = m.bar % per * row + self.button(d1 - 16, rate); assert in_bar < size
                    m.cellno, m.since, m.used, m.debt = m.bar // per * size + in_bar, m.t, False, {}; assert m.start - 1e-9 <= m.cellno / rate < m.end - 1e-9
                    m.held = [n for n in m.src if m.cellno / rate - 1e-9 <= n[1] < (m.cellno + 1) / rate - 1e-9]; m.fresh = not m.held; m.out = {id(n) for n in m.held if n[1] + n[2] > m.end + 1e-6}; m.steps = {d1: m.held}
                elif st == 0x80 and 16 <= d1 < 32:
                    if not m.used and m.t - m.since < .5:
                        if mine: m.src = [n for n in m.src if not any(n is h for h in mine)]
                        else: m.src += [[p, m.cellno / rate, 1 / rate, 100.0, False] for p in m.chord]     # what was played last
                    m.src = m.view() if m.held else m.src; m.held = None; m.say("Synth")
                elif st == 0xB0 and d1 == 49: m.shifted = d2 > 0
                elif st == 0xB0 and d1 in (54, 55) and d2:
                    k = 1 if d1 == 55 else -1
                    if mine: 
                        for n in mine: n[0] += k; assert 0 <= n[0] <= 127
                        m.used = True; m.say("Notes transposed")
                    elif mine is None: m.oct += k; m.say("Octave")
                elif st == 0xB0 and d1 in (62, 63) and d2:
                    s = 1 if d1 == 63 else -1
                    if not mine: m.bar = max(0, m.bar + s); m.say(self.bar_name(m.bar, per)); return
                    m.rest(mine)
                    for n in mine: n[1] = round(n[1] + s * (.01 if m.shifted else .1) / rate, 11); assert m.start - 1e-9 <= n[1] < m.end
                    m.used = True; m.say("Notes nudged")
                elif st == 0xB0 and d1 in (14, 79):
                    v = d2 if d2 < 64 else d2 - 128
                    if not mine: m.master += v; return
                    if d1 == 14 and not m.lcd: return m.say("Note Length: x")            # the first click only shows it
                    for n in mine:
                        if d1 == 14: n[2] = self.wheel(m.debt, n, v, rate)
                        else: n[3] = max(1.0, min(127.0, n[3] + v * 105 / 109))
                    m.used = True
        m = Move(); self.slow(m, busy)
        e = Keys(Steps(m, m.nap, m.info, m, lambda: m.t), m.read, octave=lambda track: guess)
        return m, e

    def check_keys(self, m, want):
        got, nudge = m.read()[2], struct.unpack_from("<f", m.info(), 288)[0] / 100
        self.assertEqual(sorted(n[0] for n in got), sorted(n[0] for n in want), (got, want))
        for w in want:
            g = min((n for n in got if n[0] == w[0]), key=lambda n: abs(n[1] - w[1])); got.remove(g)
            self.assertLess(abs(g[1] - w[1]), max(.0014, nudge * .52), (g, w)); self.assertLess(abs(g[2] - w[2]), .0277 if m.end - w[1] - w[2] < .02 else .02, (g, w)); self.assertTrue(g[1] + g[2] < m.end + 2e-6 or g[1] > m.end - 1e-9 or g[1] < m.start, (g, w)); self.assertLess(abs(g[3] - w[3]), 1.1, (g, w))
        self.assertIsNone(m.held); self.assertFalse(m.shifted); self.assertEqual(m.master, 0)

    def test_keys(self):
        A, B, C = [39, 1.0, .25, 100.0], [42, 1.0, .25, 100.0], [46, 1.0, .5, 60.0]
        f = lambda *ns: [[*n, False] for n in ns]
        for notes, ops, want in (
                ([], [[None, A]], [A]),                                                    # one note
                ([], [[None, [40, 1.0, .25, 100.0]]], [[40, 1.0, .25, 100.0]]),            # outside the scale
                ([], [[None, [99, 1.3, 1.5, 30.0]]], [[99, 1.3, 1.5, 30.0]]),              # out of view
                ([A], [[A, None]], []), ([A, B], [[A, None]], [B]), ([A, B, C], [[A, None], [B, None], [C, None]], []),
                ([[40, 1.0, .25, 100.0], B], [[[40, 1.0, .25, 100.0], None]], [B]),        # one note of a chord, outside the scale
                ([A], [[None, B]], [A, B]), ([A, B], [[None, C]], [A, B, C]),              # into a chord: alike, and not
                ([A], [[A, [44, 2.0, .5, 80.0]]], [[44, 2.0, .5, 80.0]]),
                ([A, C], [[C, [46, 1.0, .5, 90.0]]], [A, [46, 1.0, .5, 90.0]]),            # velocity of one of a chord
                ([A, C], [[A, [41, 1.5, .25, 100.0]], [C, [48, 1.5, .5, 60.0]]], [[41, 1.5, .25, 100.0], [48, 1.5, .5, 60.0]]),  # a whole chord
                ([A, B], [[A, B[:1] + [2.0, .25, 100.0]], [B, [45, 2.0, .25, 100.0]]], [[42, 2.0, .25, 100.0], [45, 2.0, .25, 100.0]])):
            for guess in (2, 4, None):
                m, e = self.keys(f(*notes), guess=guess)
                self.assertIsNone(e.apply(3, 0, ops), ops); self.check_keys(m, want); self.assertEqual(m.oct, 2)

    def test_keys_along_the_scale(self):
        """The editor's Scale lock moves a chord by notes of the scale: each of its notes by its own number of semitones."""
        scale = [n for n in range(128) if (n - 3) % 12 in (0, 2, 3, 5, 7, 8, 10)]
        along = lambda n, k: scale[scale.index(n) + k]
        for at in (((51, 1.0), (54, 1.0), (58, 1.0)), ((51, 1.0), (54, 1.0), (58, 1.0), (61, 2.5)), ((63, 0.0), (66, 0.0), (51, 3.75))):
            for k in (-7, -4, -2, -1, 1, 2, 3, 5):
                for v in ((100.0,) * 4, (100.0, 80.0, 60.0, 90.0)):
                    was = [[n, t, .25, x] for (n, t), x in zip(at, v)]; stay = [[53, 2.0, .5, 70.0]]; to = [[along(n, k), t, d, x] for n, t, d, x in was]
                    m, e = self.keys([[*n, False] for n in was + stay]); self.assertIsNone(e.apply(3, 0, [[a, b] for a, b in zip(was, to)]), (at, k, v)); self.check_keys(m, to + stay)

    def test_keys_other_pads(self):
        for kw in (dict(scale="Odd"), dict(chromatic=True), dict(chromatic=True, root=0, scale="Major", guess=5), dict(scale="Lydian", root=11, octave=4)):
            m, e = self.keys([[50, 1.0, .25, 100.0, False]], **kw)
            self.assertIsNone(e.apply(3, 0, [[None, [53, 1.0, .25, 100.0]], [None, [61, 1.0, .25, 40.0]], [None, [33, 3.0, .75, 100.0]]]), kw)
            self.check_keys(m, [[50, 1.0, .25, 100.0], [53, 1.0, .25, 100.0], [61, 1.0, .25, 40.0], [33, 3.0, .75, 100.0]])
            self.assertIsNone(e.apply(3, 0, [[[53, 1.0, .25, 100.0], None]]))
            self.check_keys(m, [[50, 1.0, .25, 100.0], [61, 1.0, .25, 40.0], [33, 3.0, .75, 100.0]])

    def test_keys_refuses(self):
        A = [39, 1.0, .25, 100.0]
        for notes, ops, why in (
                ([[*A, False]], [[[40, 1.0, .25, 100.0], None]], "changed"), ([[39, -2.6e-7, .25, 100.0, False]], [[[39, 0.0, .25, 100.0], None]], "early"),
                ([[*A, True], [42, 1.0, .25, 100.0, False]], [[A, [39, 1.0, .25, 50.0]]], "pressure"),
                ([[*A, False], [39, 1.1, .1, 100.0, False]], [[A, None]], "crowded")):
            m, e = self.keys(notes)
            self.assertEqual((e.apply(3, 0, ops), m.sent), (why, []))

    def test_keys_double(self):
        A, B = [39, 1.0, .25, 100.0, False], [42, 1.0, .5, 70.0, False]
        m, e = self.keys([A, B]); e.where = (3, 0)
        e.clean({(39, 4), (42, 4)}); self.check_keys(m, [])

    seed = 5

    def keys_random(self, rate, rounds, busy=0):
        rnd, refused, u = random.Random(self.seed), 0, 1 / rate; cell = lambda t: int(t * rate + 1e-6)
        for _ in range(rounds):
            notes, (meter, long, size) = [], self.shape(rnd, rate)
            def free(p, t, d): return not any(n[0] == p and n[1] < t + d + .01 and t < n[1] + n[2] + .01 for n in notes)
            def new():
                for _ in range(50):
                    c = rnd.randrange(math.ceil(size * rate - 1e-6)); t = round(c * u + rnd.choice((0, 0, 0, rnd.randrange(1, 90) * u / 100)), 11)
                    p, d = rnd.choice((27, 34, 39, 42, 44, 46, 51, 40, 60, 80)), rnd.choice((rnd.randrange(2, 40) * .025, u))
                    d = min(d, size - t)
                    if d >= .05 and free(p, t, d) and not any(n[0] == p and cell(n[1]) == c for n in notes):
                        return [p, t, d, rnd.choice((100.0, 100.0, float(rnd.randrange(5, 127)))), False]
            for _ in range(rnd.randrange(1, 9)):
                n = new()
                if n: notes.append(n)
                if n and rnd.random() < .4:                                                # a chord
                    q = n[0] + rnd.choice((3, 7))
                    if free(q, n[1], n[2]) and not any(x[0] == q and cell(x[1]) == cell(n[1]) for x in notes): notes.append([q, *n[1:]])
            start, ops = [list(n) for n in notes], []
            if start and rnd.random() < .4:                                                # a whole step, moved together
                c = cell(rnd.choice(start)[1]); group = [n for n in notes if cell(n[1]) == c]
                rest = [n for n in notes if cell(n[1]) != c]; notes[:] = rest
                dt, dp = rnd.choice((0, u, -u, 2 * u, .2 * u)), rnd.choice((0, 0, 1, -2, 12))
                to = [[n[0] + dp, round(n[1] + dt, 11), *n[2:]] for n in group]
                if all(b[1] >= 0 and b[1] + b[2] <= size and free(b[0], b[1], b[2]) and not any(x[0] == b[0] and cell(x[1]) == cell(b[1]) for x in rest) for b in to) \
                        and len({(b[0], cell(b[1])) for b in to}) == len(to):
                    ops += [[n[:4], b[:4]] for n, b in zip(group, to) if n != b]; moved = {id(n) for n in group}; notes += to
                else: notes += group; moved = set()
            else: moved = set()
            for n in [] if moved else rnd.sample(start, min(len(start), rnd.randrange(0, 3))):
                notes.remove(n)
                b = rnd.choice((None, new(), new()))
                if b: notes.append(b)
                ops.append([n[:4], b and b[:4]])
            for _ in range(rnd.randrange(0, 3)):
                b = new()
                if b: notes.append(b); ops.append([None, b[:4]])
            if not ops: continue
            start, notes, ops, off = self.later(rnd, start, notes, ops, size, long, rate)
            m, e = self.keys(start, bars=size / long, page=rnd.randrange(4), guess=rnd.choice((2, 1, 5)), start=off / long, meter=meter, rate=rate, busy=busy)
            why = e.apply(3, 0, ops); m.nap(.5)
            if why:
                refused += 1
                self.assertIn(why, ("crowded",), (rate, meter, off, size, start, ops))
                self.assertEqual(m.sent, [], (rate, start, ops))
            else:
                self.check_keys(m, notes); self.assertEqual((m.start, m.end), (off, off + size))
        return refused

    def test_keys_random(self):
        self.assertLess(self.keys_random(4, 1500), 60)

    def test_keys_random_on_other_grids(self):
        for rate in (3, 6, 8, 12, 16): self.assertLess(self.keys_random(rate, 400), 30)

    def test_link(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "notes")
        def write(rev, clip, notes, seq=2, status=1, alive=100_000, track=0, slot=1):
            b = bytearray(Link.SIZE)
            Link.HEAD.pack_into(b, 0, b"MVEDLNK", 1, seq, status, track, slot, len(notes), 7, rev, clip, alive)
            for i, (p, t, d, v) in enumerate(notes):
                Link.NOTE.pack_into(b, Link.START + i * 40, p, v, t, d, 0, 1, 1, 0)
            with open(path, "r+b" if os.path.exists(path) else "wb") as f:
                f.write(b)
        info = bytearray(952); info[:7] = b"MOVEINF"; info[28] = 1
        struct.pack_into("<BBhffff", info, 296 + 4 + 20, 1, 1, 0, 0, 8, 0, 8)
        l = Link(path, info=lambda: bytes(info))
        self.assertEqual((l.poll(100.0, "a"), l.ok), (None, False))          # no module
        write(1, 5, [(36, 0.0, .25, 100.0)])
        self.assertEqual((l.poll(100.6, "a"), l.ok), (None, True))           # a clip not met before is held back
        got = l.poll(100.9, "a") or l.poll(100.95, "a"); self.assertIsNone(got)
        write(1, 5, [(36, 0.0, .25, 100.0)], alive=102_700)
        self.assertEqual(l.poll(102.7, "a"), {"set": "a", "track": 0, "slot": 1, "loop": [0, 8], "notes": [[36, 0, .25, 100, False]]})
        self.assertIsNone(l.poll(102.72, "a"))                               # nothing new
        write(2, 5, [(36, 0.0, .25, 100.0), (38, 1.0, .25, 90.0)], alive=102_800)
        self.assertEqual(len(l.poll(102.8, "a")["notes"]), 2)                # and then immediate
        write(3, 5, [], seq=3, alive=102_800); self.assertIsNone(l.poll(102.81, "a"))   # being written
        write(3, 5, [], alive=102_800); self.assertEqual(l.poll(102.82, "a")["notes"], [])
        write(4, 5, [], alive=102_800); self.assertEqual((l.poll(104.0, "a"), l.ok), (None, False))   # module gone quiet
        write(4, 5, [], status=2, alive=104_000); self.assertEqual((l.poll(104.1, "a"), l.ok), (None, False))  # unsupported


if __name__ == "__main__":
    unittest.main()
