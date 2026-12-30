import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import live
import server
from live import Panel, Presser, Tracks
from song import EditError

A, B, C = ("%08d-0000-0000-0000-000000000000" % i for i in (1, 2, 3))


class Move:
    """A stand-in for Move's Session view, Note view and Set Overview, as measured on the device (2.1.0, Schwung 1.12.0)."""
    def __init__(m, clips=((0, 2), (0,), (), (0,)), now=(0, None, None, 0), track=0, view="Note Mode", playing=False):
        m.t, m.clips, m.playing, m.beat = 0.0, [set(c) for c in clips], playing, 1.0 if playing else 0.0
        m.now, m.queue = [n if n is not None else -1 for n in now], [None] * 4
        m.pick = [n if n is not None else min({0, 1, 2} - set(c)) for n, c in zip(now, clips)]       # an empty slot, if stopped
        m.track, m.view, m.words, m.held, m.loop_on, m.past, m.sent, m.hand = track, view, (1, view), set(), False, [], [], 0
        m.source, m.over = None, 0; m.launched, m.set, m.sets, m.lag, m.overtake, m.since = [], A, {A: 5, B: 9}, None, "0", [0.0] * 4
        m.midi = m
    # what live.py reads
    def state(m):
        return dict(move_ui_mode={"Session Mode": "1", "Note Mode": "2", "Set Overview": "3"}[m.view], overtake_mode=m.overtake, shift_held="1" if 49 in m.held else "0")
    def info(m):
        b = bytearray(952); b[:7] = b"MOVEINF"; struct.pack_into("<I", b, 20, 2); b[28] = 1; b[36:38] = 4, 4
        struct.pack_into("b", b, 34, m.track); struct.pack_into("<f", b, 288, .25)
        for t in range(4):
            struct.pack_into("Bbbb", b, 296 + t * 164, 1, m.now[t], 1 if m.now[t] >= 0 else 2, t < 2)
            for s in m.clips[t]: struct.pack_into("<BBhffff", b, 300 + t * 164 + s * 20, 1, 1, 0, 0, 8, 0, 8)
        return bytes(b)
    def pads(m):
        if m.view == "Set Overview": return [8 if i in m.sets.values() else 0 for i in range(32)]
        if m.view == "Note Mode": return [5, 5, 5, 5, 74, 123, 123, 123] * 4
        rows = [[(122 if s in m.clips[t] else 123) if s == m.pick[t] else 0 if s == m.now[t] and m.queue[t] is not None else 5 if s in m.clips[t] else 0 for s in range(8)] for t in range(4)]
        return sum(reversed(rows), [])
    def text(m): return m.words
    def hands(m): return m.hand
    locked = False
    def pressed(m, cc): return cc in m.held or cc == 49 and m.locked
    def loop_mode(m): return m.loop_on
    def shown(m): return m.sets.get(m.set), m.set
    # what it does
    def say(m, w): m.words = (m.words[0] + 1, w) if w != m.words[1] else m.words                      # never the same thing twice
    def nap(m, s):
        m.t += s
        if m.lag and m.t > m.lag[0]: m.set, m.lag = m.lag[1], None
        if m.playing:
            bar = int(m.beat // 4); m.beat += s * 2                                                      # 120 BPM
            if int(m.beat // 4) > bar:
                for t in range(4):
                    if m.queue[t] is not None: m.now[t], m.queue[t], m.since[t] = m.queue[t], None, 4.0 * (bar + 1)
    def packet(m, cin, st, d1, d2):
        assert cin and 0 <= d1 < 128 and 0 <= d2 < 128
        m.sent.append((st, d1, d2)); down = st == 0x90 or st == 0xB0 and d2
        (m.held.add if down else m.held.discard)(d1)
        if not down: return
        if st == 0xB0:
            if d1 == 50: m.view = "Session Mode" if m.view != "Session Mode" else "Note Mode"; m.loop_on = False; m.say(m.view)
            elif d1 == 85: m.playing = not m.playing; m.beat = 0.0; m.queue = [None] * 4; m.since = [0.0] * 4
            elif 40 <= d1 <= 43: m.track = 43 - d1; m.view = "Note Mode"; m.say("909 Kit")
            elif d1 == 58: m.loop_on = not m.loop_on
            elif d1 == 60: m.source = None; assert m.view == "Session Mode"                                # elsewhere it copies the clip that is shown
            elif d1 == 56 and m.past: what, m.clips, m.now, m.pick = m.past.pop(); m.say("Undo " + what)
            elif d1 == 56 and 49 in m.held: m.say("Redo")
        elif d1 == 16 and 49 in m.held:
            if m.view != "Set Overview": m.view = "Set Overview"; m.say(m.view)                       # already there: says nothing
        elif 16 <= d1 < 32: raise AssertionError("a step was pressed")
        elif m.view == "Set Overview":
            uid = next(u for u, i in m.sets.items() if i == d1 - 68)                                     # an empty pad would make a new set
            m.lag = (m.t + 1.2, uid); m.say("name")
        elif m.view == "Note Mode": raise AssertionError("a note was played")
        else:
            t, s = 3 - (d1 - 68) // 8, (d1 - 68) % 8
            if 60 in m.held:                                                                             # one clip, one target, no launch
                if m.source is None: m.source = (t, s) if s in m.clips[t] else None; m.source and m.say("Clip copied")
                elif m.source != "used":
                    m.past.append(("Clip pasted", [set(c) for c in m.clips], list(m.now), list(m.pick))); m.over += s in m.clips[t]
                    if m.queue[t] == -1 and m.pick[t] == s: m.queue[t] = s
                    m.clips[t].add(s); m.source = "used"; m.say("Clip pasted")
                return
            if 119 in m.held:
                if s in m.clips[t]:
                    m.past.append(("Clip deleted", [set(c) for c in m.clips], list(m.now), list(m.pick))); m.clips[t].discard(s); m.say("Clip deleted")
                    if m.now[t] == s: m.now[t] = -1
                return
            m.track, m.pick[t], new = t, s, s if s in m.clips[t] else -1; m.launched.append((t, s))
            if m.playing: m.queue[t] = None if new == m.now[t] == -1 else new
            else:
                m.now[t] = new
                if new >= 0: m.playing, m.beat = True, 0.0


class T(unittest.TestCase):
    def panel(self, **kw):
        m = Move(**kw); tracks = Tracks()
        p = Panel(m, tracks, lambda: m.playing, nap=m.nap, read=m.info, surface=m, clock=lambda: m.t); p.shown, p.places = m.shown, lambda: dict(m.sets)
        self.look(m, tracks); return m, p, tracks

    def look(self, m, tracks, started=False):
        tracks.update(m.info(), m.playing, started, m.beat if m.playing else None, m.pads())

    def bar(self, m):
        now = int(m.beat // 4)
        while int(m.beat // 4) == now: m.nap(.01)

    def lets_go(self, m): self.assertEqual(m.held, set())

    def test_go(self):
        m, p, tr = self.panel(playing=True)
        self.assertIsNone(p.do("go", 0, 2)); self.look(m, tr)
        self.assertEqual((m.view, m.track, m.now[0], m.queue[0], tr.now[0], tr.next[0]), ("Note Mode", 0, 0, 2, 0, 2))
        self.bar(m); self.look(m, tr); self.assertEqual((m.now[0], tr.now[0], tr.next[0], tr.since[0]), (2, 2, None, 4))
        self.lets_go(m)

    def test_go_to_what_plays_only_shows_it(self):
        for view in ("Note Mode", "Session Mode", "Set Overview"):
            m, p, _ = self.panel(playing=True, view=view)
            self.assertIsNone(p.do("go", 3, 0)); self.assertEqual((m.view, m.track, m.launched), ("Note Mode", 3, [])); self.lets_go(m)
        m, p, _ = self.panel(); m.loop_on = True                                                         # and stopped, it doesn't start
        self.assertIsNone(p.do("go", 0, 0)); self.assertEqual((m.loop_on, m.playing, m.launched), (False, False, []))

    def test_go_while_stopped_starts_like_the_move(self):
        m, p, tr = self.panel(); self.assertIsNone(p.do("go", 1, 0)); self.look(m, tr, True)
        self.assertEqual((m.playing, m.now[1], tr.next, tr.since[1]), (True, 0, [None] * 4, 0))

    def test_go_back_before_the_bar(self):
        m, p, tr = self.panel(playing=True); p.do("go", 0, 2); self.assertEqual(tr.next[0], 2)
        self.assertIsNone(p.do("go", 0, 0)); self.look(m, tr); self.assertEqual((m.launched, m.queue[0]), ([(0, 2), (0, 0)], 0))
        self.bar(m); self.look(m, tr); self.assertEqual((m.now[0], tr.next[0]), (0, None))

    def test_no_edits_while_it_is_about_to_change(self):
        # The bug: a step pressed just after the bar line made a new clip in the empty slot.
        for act, at in (("stop", (0, 4)), ("go", (0, 2))):
            m, p, tr = self.panel(playing=True); self.assertIsNone(p.problem(0, 0)); self.assertIsNone(p.do(act, *at)); self.look(m, tr)
            self.assertEqual((p.problem(0, 0), p.problem(3, 0)), ("leaving", "track")); m.sent.clear()
            pr = Presser(m); self.addCleanup(pr.close); pr.panel = p
            with mock.patch.object(live, "Steps", lambda midi: Panel(m, tr, None, nap=m.nap, read=m.info, surface=m, clock=lambda: m.t)):
                self.assertEqual((pr.do({"track": 0, "slot": 0, "hits": [[36, 0]]}), m.sent), ("leaving", []))
            self.assertIsNone(p.do("go", 0, 0)); self.look(m, tr); self.bar(m); self.look(m, tr); self.assertIsNone(p.problem(0, 0))   # taken back
        m, p, tr = self.panel(playing=True); tr.next[0] = 2                                              # lined up, but then nothing came of it
        for beat, left in ((1, 2), (8, 2), (9.1, None)): m.beat = beat; self.look(m, tr); self.assertEqual(tr.next[0], left)

    def test_stop(self):
        for view, after in (("Note Mode", "Note Mode"), ("Session Mode", "Session Mode")):
            m, p, tr = self.panel(playing=True, track=0, view=view)
            self.assertIsNone(p.do("stop", 3, 4)); self.look(m, tr)
            self.assertEqual((m.view, m.track, tr.now[3], tr.next[3]), (after, 0 if view == "Note Mode" else 3, 0, -1))
            self.bar(m); self.look(m, tr); self.assertEqual((m.now[3], tr.now[3], tr.next[3], m.now[0]), (-1, None, None, 0)); self.lets_go(m)
        self.assertEqual(p.do("stop", 0, 2), "changed")                                                  # a clip arrived there: that would launch it

    def test_empty_slot_is_ready_for_a_new_clip(self):
        for playing in (True, False):
            m, p, tr = self.panel(playing=playing, track=3); self.assertIsNone(p.do("empty", 0, 4)); self.look(m, tr)
            self.assertEqual((m.view, m.track, m.pick[0], tr.empty, tr.next[0]), ("Note Mode", 0, 4, [4, None, None, None], -1 if playing else None))
            self.assertEqual([p.problem(0, s) for s in (0, 2, 4, 5)], ["leaving" if playing else "clip", "clip", None, "clip"])        # before the bar line too
            if playing: self.bar(m); self.look(m, tr); self.assertEqual((tr.now[0], tr.empty[0], p.problem(0, 4), p.problem(0, 0)), (None, 4, None, "clip"))
            n = len(m.launched); self.assertIsNone(p.do("empty", 0, 4)); self.assertEqual(len(m.launched), n)                          # it is picked already
            m.clips[0].add(4); m.now[0] = 4; m.beat = 9.6 if playing else 0; self.look(m, tr)                                         # a step made a clip
            self.assertEqual((tr.now[0], tr.empty[0], tr.next[0], tr.since[0], p.problem(0, 4)), (4, None, None, 0, None))
            m.clips[0].discard(4); m.now[0] = -1; self.look(m, tr); self.assertEqual((tr.empty[0], p.problem(0, 4)), (4, None))        # Undo takes it back
            self.assertIsNone(p.do("go", 0, 2)); self.look(m, tr); self.assertIsNone(tr.empty[0]); self.lets_go(m)
        self.assertEqual(p.do("empty", 1, 0), "changed")

    def test_first_step_before_the_bar_line(self):
        m, p, tr = self.panel(playing=True); p.do("empty", 0, 4); self.look(m, tr); m.clips[0].add(4); m.now[0], m.queue[0] = 4, None; self.look(m, tr)
        self.assertEqual((tr.now[0], tr.next[0], p.problem(0, 4)), (4, None, None))                    # it took over at once

    def test_only_notes_can_be_made_in_an_empty_slot(self):
        m, p, tr = self.panel(); p.do("empty", 0, 4); self.look(m, tr); pr = Presser(m); self.addCleanup(pr.close); pr.panel = p; m.sent.clear()
        class Steps(Panel):
            def __init__(s, midi): super().__init__(m, tr, None, nap=m.nap, read=m.info, surface=m, clock=lambda: m.t)
        with mock.patch.object(live, "Steps", Steps):
            for job in ({"double": True}, {"dup": True}, {"loop": [0, 8]}, {"hits": [[36, 0]]}): self.assertEqual((pr.do({"track": 0, "slot": 4, **job}), m.sent), ("gone", []))

    def test_delete(self):
        m, p, _ = self.panel(playing=True, track=1)
        self.assertIsNone(p.do("delete", 0, 2)); self.assertEqual((m.clips[0], m.now[0], m.track, m.view, m.launched), ({0}, 0, 1, "Note Mode", [])); self.lets_go(m)
        self.assertIsNone(p.do("undelete", 0, 2)); self.assertEqual(m.clips[0], {0, 2})
        self.assertEqual(p.do("delete", 0, 5), "gone"); self.assertEqual(p.do("go", 0, 5), "gone")
        self.assertEqual(p.do("undelete", 0, 5), "changed"); self.lets_go(m)

    def test_paste(self):
        for view in ("Note Mode", "Session Mode"):
            for playing in (True, False):
                m, p, tr = self.panel(playing=playing, track=1, view=view); now = list(m.now)
                for to in ((2, 5), (0, 0), (0, 7)):                                                      # an empty slot, one that plays, another
                    self.assertIsNone(p.do("paste", *to, source=(3, 0))); self.look(m, tr); self.assertIn(to[1], m.clips[to[0]])
                    self.assertEqual((m.view, m.track, m.now, m.launched, tr.next), (view, 1, now, [], [None] * 4)); self.lets_go(m)
                self.assertEqual((m.over, len(m.past)), (1, 3))
                for to in ((0, 7), (0, 0), (2, 5)): self.assertIsNone(p.do("unpaste", *to))               # though it says the same each time
                self.assertEqual((m.clips, m.past), ([{0, 2}, {0}, set(), {0}], [])); self.lets_go(m)
        self.assertEqual(p.do("paste", 0, 1, source=(2, 5)), "gone"); self.assertEqual(p.do("unpaste", 0, 1), "changed")
        m.words = (9, "Clip copied"); self.assertIsNone(p.do("paste", 0, 1, source=(3, 0)))               # left from a copy that went nowhere
        p.do("delete", 0, 1); self.assertEqual(p.do("unpaste", 0, 1), "changed"); self.assertIn((0xB0, 49, 127), m.sent); self.lets_go(m)

    def test_paste_that_goes_wrong(self):
        for lost in (92, 94):                                                                            # a pad that isn't noticed
            m, p, _ = self.panel(playing=True); real = m.packet
            p.midi = type("Midi", (), {"state": m.state, "packet": lambda s, c, st, d1, d2: None if d1 == lost else real(c, st, d1, d2)})()
            self.assertEqual(p.do("paste", 0, 2, source=(0, 0)), "failed"); self.assertEqual((m.past, m.view, m.launched), ([], "Note Mode", [])); self.lets_go(m)

    def test_paste_into_the_picked_slot(self):
        m, p, tr = self.panel(playing=True); p.do("empty", 0, 4); self.look(m, tr); self.assertEqual(tr.next[0], -1)
        self.assertIsNone(p.do("paste", 0, 4, source=(3, 0))); self.look(m, tr); self.assertEqual((tr.next[0], tr.empty[0]), (4, None))    # before the bar line: on it goes
        self.bar(m); self.look(m, tr); self.assertEqual((tr.now[0], tr.next[0]), (4, None))
        for view in ("Note Mode", "Session Mode"):
            m, p, tr = self.panel(playing=True); p.do("empty", 0, 4); self.look(m, tr); self.bar(m); self.look(m, tr)
            self.assertIsNone(p.do("paste", 0, 4, source=(3, 0))); m.view = view
            for _ in range(3): self.look(m, tr); self.assertEqual((tr.now[0], tr.next[0], tr.empty[0], p.problem(0, 4)), (None, None, None, "clip"))   # it won't start
            self.assertIsNone(p.do("unpaste", 0, 4)); self.look(m, tr); self.look(m, tr); self.assertEqual((tr.empty[0], tr.idle[0]), (4, None))
            self.assertIsNone(p.do("paste", 0, 4, source=(3, 0))); self.look(m, tr); self.assertIsNone(p.do("go", 0, 4)); self.look(m, tr)
            self.assertEqual((tr.next[0], tr.idle[0]), (4, None)); self.bar(m); self.look(m, tr); self.assertEqual((tr.now[0], tr.next[0]), (4, None))
        m, p, tr = self.panel(playing=True); p.do("empty", 0, 4); self.look(m, tr); self.bar(m); self.look(m, tr); p.do("paste", 0, 4, source=(3, 0)); self.look(m, tr)
        p.do("empty", 0, 5); self.look(m, tr); self.assertEqual((tr.empty[0], tr.idle[0], tr.next[0]), (5, None, None))

    def test_undo_in_turn(self):
        m = Move(); pr = Presser(m); self.addCleanup(pr.close); p = pr.panel = Panel(m, Tracks(), lambda: m.playing, nap=m.nap, read=m.info, surface=m, clock=lambda: m.t)
        do = lambda act, t, s, **k: pr.act(dict(act=act, track=t, slot=s, **k)); was = [set(c) for c in m.clips]
        self.assertIsNone(do("paste", 0, 5, **{"from": [3, 0]})); self.assertFalse(pr.arrived); self.assertIsNone(do("delete", 0, 2)); self.assertIsNone(do("paste", 0, 0, **{"from": [1, 0]})); self.assertTrue(pr.arrived)
        self.assertEqual(do("undelete", 0, 2), "changed")                                                 # not its turn yet
        for act, s in (("unpaste", 0), ("undelete", 2), ("unpaste", 5)): self.assertIsNone(do(act, 0, s))
        self.assertEqual((m.clips, do("unpaste", 0, 5)), (was, "changed"))
        do("paste", 0, 5, **{"from": [3, 0]}); m.hand += 1; self.assertEqual(do("unpaste", 0, 5), "changed"); self.assertIn(5, m.clips[0])       # someone used the Move
        do("paste", 0, 6, **{"from": [3, 0]})
        with mock.patch.object(live, "Steps", lambda midi: p): pr.do({"track": 0, "slot": 0, "loop": [0, 8]})
        self.assertEqual(do("unpaste", 0, 6), "changed")       # or a note was changed

    def test_undelete_only_right_after(self):
        m = Move(); pr = Presser(m)
        self.addCleanup(pr.close); p = pr.panel = Panel(m, Tracks(), lambda: m.playing, nap=m.nap, read=m.info, surface=m, clock=lambda: m.t)
        self.assertIsNone(pr.act(dict(act="delete", track=0, slot=2))); self.assertIsNone(pr.act(dict(act="go", track=3, slot=0)))
        self.assertIsNone(pr.act(dict(act="undelete", track=0, slot=2))); self.assertEqual(m.clips[0], {0, 2})
        self.assertIsNone(pr.act(dict(act="delete", track=0, slot=2))); m.hand += 1                      # someone used the Move
        self.assertEqual(pr.act(dict(act="undelete", track=0, slot=2)), "changed"); self.assertEqual((m.clips[0], len(m.past)), ({0}, 1))

    def test_transport(self):
        m, p, _ = self.panel()
        for act, want in (("halt", False), ("play", True), ("play", True), ("halt", False)):
            self.assertIsNone(p.do(act, 0, 0)); self.assertEqual(m.playing, want)
        self.assertEqual(sum(b == (0xB0, 85, 127) for b in m.sent), 2)

    def test_refuses(self):
        m, p, _ = self.panel(); m.overtake = "1"; self.assertEqual(p.do("go", 0, 2), "module")
        m.overtake = "0"; m.held.add(49); self.assertEqual(p.do("play", 0, 0), "shift"); self.assertEqual(m.sent, [])
        m.held.clear(); m.locked = True; self.assertEqual(p.do("play", 0, 0), "shift"); self.assertEqual(m.sent, []); m.locked = False      # by tapping it twice

    def test_open(self):
        for view in ("Note Mode", "Session Mode", "Set Overview"):
            m, p, _ = self.panel(view=view)
            self.assertIsNone(p.do("open", 0, 0, B)); self.assertEqual((m.set, m.view), (B, "Note Mode")); self.lets_go(m)
        self.assertEqual(p.do("open", 0, 0, C), "set")
        m.sets[C] = 9; n = len(m.sent); self.assertEqual(p.do("open", 0, 0, C), "set"); self.assertEqual(len(m.sent), n)       # two sets claim one pad
        m, p, _ = self.panel(); p.places = lambda: {A: 5, C: 20}; self.assertEqual(p.do("open", 0, 0, C), "set")               # Move shows that pad empty

    def test_places(self):
        with mock.patch.object(live.os, "listdir", lambda p: [A, B, C]), mock.patch.object(live.os, "getxattr", lambda p, k: {A: b"5", B: b"x", C: b"9"}[os.path.basename(p)], create=True):
            self.assertEqual(Panel.places(), {A: 5, C: 9})

    def test_picked(self):
        m = Move(); m.view = "Session Mode"; self.assertEqual(Tracks.picked(m.info(), m.pads()), [0, 1, 0, 0])
        for view in ("Note Mode", "Set Overview"): m.view = view; self.assertIsNone(Tracks.picked(m.info(), m.pads()))
        m, _, tr = self.panel(playing=True, view="Session Mode"); m.packet(9, 0x90, 94, 100); self.look(m, tr); self.assertEqual(tr.next, [2, None, None, None])   # by hand
        m.packet(8, 0x80, 94, 0); m.packet(9, 0x90, 93, 100); self.look(m, tr); self.assertEqual(tr.next[0], -1)
        m.playing = False; self.look(m, tr); self.assertEqual(tr.next[0], None)

    def play(self, tr, m, begin, a, b, first=True):
        """The playhead light of a two-bar clip that started at beat `begin`, seen a little late, from beat a to b."""
        for k in range(int(a * 50), int(b * 50)):
            beat = k / 50; at = (beat - .04 - begin) % 8; steps = [0] * 16
            if at < 4: steps[int(at * 4)] = 126
            tr.follow(m.info(), beat, steps, first)

    def test_playhead(self):
        m, _, tr = self.panel(playing=True)
        self.play(tr, m, 0, 0, 16); self.assertEqual(tr.since[0], 0)
        self.play(tr, m, 4, 16, 22, first=False); self.assertEqual(tr.since[0], 0)                       # can't tell which bar
        self.play(tr, m, 4, 16, 22); self.assertEqual(tr.since[0] % 8, 4)                                # had been launched at another time
        self.play(tr, m, 30.6, 31, 36); self.assertAlmostEqual((tr.since[0] - 30.6 + 4) % 8 - 4, 0, 1)   # started over off the beat, with Shift+Play
        m.now[0] = 2; m.beat = 38.65; self.look(m, tr); self.assertAlmostEqual(tr.since[0], 38.6, 1)      # so that is where bars start now

    def test_server(self):
        sent = []; s = server.Live.__new__(server.Live); s.cond = server.threading.Condition(); s._send = lambda m: sent.append(m) or True
        s.proc = mock.Mock(poll=lambda: None)
        s.steps({"press": {"id": 1, "act": "go", "track": 0, "slot": 7}}); s.steps({"press": {"id": 2, "act": "open", "track": 0, "slot": 0, "set": A}})
        self.assertEqual(sent, [{"press": {"id": 1, "act": "go", "track": 0, "slot": 7}}, {"press": {"id": 2, "act": "open", "track": 0, "slot": 0, "set": A}}])
        sent.clear(); s.steps({"press": {"id": 4, "act": "paste", "track": 0, "slot": 0, "from": [3, 7]}}); self.assertEqual(sent, [{"press": {"id": 4, "act": "paste", "track": 0, "slot": 0, "from": [3, 7]}}])
        for bad in ({"act": "paste", "from": [0, 0]}, {"act": "paste", "from": [4, 0]}, {"act": "paste", "from": [0, 9]}, {"act": "wipe"}, {"act": "go", "slot": 8}, {"act": "open", "set": "../x"}):
            with self.assertRaises(EditError): s.steps({"press": {"id": 3, "track": 0, "slot": 0, **bad}})

    def test_rename(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Sets"; (root / A / "One").mkdir(parents=True); (root / A / "One" / "Song.abl").write_text("{}")
            m = server.Move("x", str(root), Path(d) / "b"); cloud = "notSynced"
            m.remote = lambda script, *a, data=b"": subprocess.run([sys.executable, "-I", "-c", script, *a], input=data, capture_output=True, check=True).stdout
            m.find = lambda i: dict(id=i, name=os.listdir(root / i)[0], cloud=cloud)
            self.assertEqual(m.rename(A, "  Züri – 2 "), {"name": "Züri – 2"}); self.assertEqual(os.listdir(root / A), ["Züri – 2"])
            self.assertTrue((root / A / "Züri – 2" / "Song.abl").exists()); m.rename(A, "Züri – 2")
            for bad in ("", "  ", "a/b", "..", ".x", "a\nb", "x" * 61, "a:b"):
                with self.assertRaises(server.MoveError): m.rename(A, bad)
            cloud = "synced"
            with self.assertRaises(server.MoveError): m.rename(A, "Two")
            self.assertEqual(os.listdir(root / A), ["Züri – 2"])


if __name__ == "__main__":
    unittest.main()
