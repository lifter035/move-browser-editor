"""The mixer, the set's own settings, whole columns, and copying and deleting sets."""
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import live
import server
from live import Mutes, Panel, Presser, Steps, Tracks
from song import EditError
from test_panel import A, B, C, Move

SCALES = "Major", "Minor", "Dorian", "Mixolydian", "Lydian", "Phrygian", "Locrian", "Whole Tone"


class Desk(Move):
    """Adds the mixer, the dialogs of Shift and a step, the drum pads' lights, and Copy and Delete in the Set Overview, as measured."""
    def __init__(m, **kw):
        super().__init__(**kw)
        m.mix, m.tempo, m.groove, m.root, m.scale = [[False, False, 0.0] for _ in range(4)], 116.0, 0.0, 3, "Minor"
        m.at = [20.0] * 4; m.sel, m.mutes, m.dialog, m.item, m.inside, m.rec, m.heard, m.armed, m.names = 36, set(), None, 1, False, False, [], None, {A: "One", B: "Two"}
        m.layout = "In-Key"; m.deaf = 0; m.wait = [None] * 4
    # what live.py reads
    def info(m):
        b = bytearray(super().info()); struct.pack_into("<ff", b, 40, m.tempo, m.groove); b[33] = m.root; b[52:52 + len(m.scale)] = m.scale.encode()
        for t, (mute, solo, db) in enumerate(m.mix): struct.pack_into("<BBxxxf", b, 112 + t * 44 + 35, mute, solo, db)
        return bytes(b)
    def light(m, p): return 123 if p in m.mutes else 122 if p == m.sel else 5
    def lit(m, p): return m.light(p) in (122, 126)
    def muted(m, p): return m.view == "Note Mode" and m.track < 2 and m.light(p) in (123, 80)
    def pad(m): return next((p for p in range(36, 52) if m.light(p) == 122), None)
    def recording(m): return m.rec
    # what it does
    def menu(m):
        if m.inside: n, what = (12, "N%d" % m.root) if m.item == 2 else (len(SCALES), m.scale); at = (m.root if m.item == 2 else SCALES.index(m.scale)) + 1; m.say("%s. Menu item. %d of %d" % (what, at, n))
        else: m.say("%s. %s. %d of 3" % ((m.layout, "N%d" % m.root, m.scale)[m.item - 1], "Menu item" if m.item == 1 else "Submenu", m.item))
    def packet(m, cin, st, d1, d2):
        if cin >> 4: assert cin >> 4 == 2 and cin & 15 == st >> 4; m.heard.append((st, d1, d2)); return
        down, wheel = d2 > 0, d2 if d2 < 64 else d2 - 128
        if m.deaf and down and st == 0x90 and d1 >= 68: m.deaf -= 1; m.held.add(d1); return      # a pad that isn't noticed
        if st == 0xB0 and 40 <= d1 <= 43 and down and 88 in m.held:
            t = 43 - d1; m.held.add(d1)
            if 49 in m.held:
                on = not m.mix[t][1]
                for x in m.mix: x[1] = False
                m.mix[t][1] = on; m.say("Kit " + ("soloed" if on else "unsoloed"))
            else: m.mix[t][0] = not m.mix[t][0]; m.say("Kit " + ("muted" if m.mix[t][0] else "unmuted"))
        elif st == 0xB0 and d1 == 79:
            t = next(43 - c for c in (40, 41, 42, 43) if c in m.held)
            m.at[t] = max(0, min(132, m.at[t] - wheel)); k, f = int(m.at[t] // 4), Panel.FADER
            m.mix[t][2] = round(f[k] + (f[min(k + 1, 33)] - f[k]) * (m.at[t] % 4) / 4, 2); m.say("Track Volume")
        elif st == 0x90 and d1 in (20, 22, 24) and 49 in m.held:
            m.loop_on = False
            if m.dialog == d1: m.dialog = None; m.say("Kit"); return                       # it was open
            m.dialog, m.item, m.inside = d1, 1, False
            m.say("Tempo: %g" % m.tempo) if d1 == 20 else m.say("Groove: %g %%" % m.groove) if d1 == 22 else m.menu()
        elif st == 0xB0 and d1 == 14:
            assert m.dialog, "the wheel would change something else"
            fine = 49 in m.held
            if m.dialog == 20: m.tempo = max(20.0, min(999.0, round(m.tempo + wheel * .1, 1) if fine else float(int(m.tempo + wheel)))); m.say("Tempo: %g" % m.tempo)
            elif m.dialog == 22: m.groove = max(0.0, min(131.25, m.groove + wheel * (1 if fine else 5))); m.say("Groove: %g %%" % m.groove)
            else:
                if not m.inside: m.item = max(1, min(3, m.item + wheel))
                elif m.item == 2: m.root = max(0, min(11, m.root + wheel))
                else: m.scale = SCALES[max(0, min(len(SCALES) - 1, SCALES.index(m.scale) + wheel))]
                m.menu()
        elif st == 0xB0 and d1 == 3:
            if down: assert m.dialog == 24 and m.item > 1 and not m.inside, "that would change the pads' layout"; m.inside = True; m.menu()
        elif st == 0xB0 and d1 == 51:
            if not down: return
            assert m.dialog, "Back would leave something else"
            if m.inside: m.inside = False; m.menu()
            else: m.dialog = None; m.say(m.view if m.view != "Note Mode" else "909 Kit")
        elif st == 0x90 and d1 >= 68 and down and m.view == "Note Mode":
            assert m.track < 2 and (d1 - 68) % 8 < 4; p = 36 + (d1 - 68) // 8 * 4 + (d1 - 68) % 8
            assert 88 in m.held, "a note was played"
            m.mutes ^= {p}; m.say("Pad")
        elif st == 0xB0 and d1 == 85 and down:                                              # clips that were waiting for the next bar start with Play
            if not m.playing: m.now = [n if q is None else q for n, q in zip(m.now, m.wait)]; m.wait = [None] * 4
            m.playing = not m.playing; m.beat, m.queue = 0.0, [None] * 4
        elif st == 0xB0 and d1 == 60 and m.view == "Set Overview": (m.held.add if down else m.held.discard)(60); m.armed = None
        elif st == 0x90 and d1 >= 68 and down and m.view == "Set Overview" and m.held & {60, 119}:
            uid = next((u for u, i in m.sets.items() if i == d1 - 68), None)
            if 60 in m.held:
                if m.armed is None: assert uid; m.armed = uid; m.say(m.names[uid] + " copied")
                else: assert uid is None; m.sets[C] = d1 - 68; m.names[C] = m.names[m.armed] + " Copy"; m.say(m.names[C] + " pasted"); m.armed = None
            elif m.armed == uid: del m.sets[uid]; m.say("deleted")
            else: m.armed = uid; m.say("Press pad again to delete " + m.names[uid])
        else:
            was = list(m.now); first = st == 0x90 and d1 >= 68 and down and not m.playing; second = st == 0x90 and d1 >= 68 and down and m.playing and m.beat < .1 and m.view == "Session Mode"
            if first: m.wait = [None] * 4
            super().packet(cin, st, d1, d2)
            if second: t = 3 - (d1 - 68) // 8; m.wait[t], m.now, m.queue = m.queue[t], was, [m.queue[i] if i == t else m.queue[i] for i in range(4)]


class T(unittest.TestCase):
    def desk(self, **kw):
        m = Desk(**kw); tracks = Tracks(); p = Panel(m, tracks, lambda: m.playing, nap=m.nap, read=m.info, surface=m, clock=lambda: m.t)
        p.shown, p.places, p.called = m.shown, lambda: dict(m.sets), lambda uid: m.names[uid]
        tracks.update(m.info(), m.playing, False, m.beat if m.playing else None, m.pads()); return m, p, tracks

    def clean(self, m, view="Note Mode", track=0): self.assertEqual((m.held, m.view, m.track, m.dialog), (set(), view, track, None))

    def test_column(self):
        for view in ("Note Mode", "Session Mode"):
            m, p, tr = self.desk(playing=True, view=view); m.clips[1].add(2)
            self.assertIsNone(p.do("column", 0, 2, value=False)); self.assertEqual(m.queue, [2, 2, None, -1]); self.assertEqual((tr.next, tr.empty), ([2, 2, None, -1], [None, None, 2, 2]))
            self.assertEqual((m.held, m.view), (set(), view))
            down = [i for i, x in enumerate(m.sent) if x[0] == 0x90]; self.assertEqual(down, list(range(down[0], down[0] + 4)))                    # all at once
        m, p, tr = self.desk(); m.clips[1].add(2); m.clips[3].add(2); self.assertIsNone(p.do("column", 0, 2, value=False)); self.assertEqual((m.now, m.playing, tr.next), ([2, 2, -1, 2], True, [None] * 4)); self.clean(m)
        m, p, tr = self.desk(playing=True); m.clips[1].add(2); self.assertIsNone(p.do("column", 0, 2, value=True)); self.assertEqual((m.queue, m.now), ([2, 2, None, None], [0, -1, -1, 0]))
        self.assertEqual((p.do("column", 0, 5, value=True), m.queue), ("gone", [2, 2, None, None]))

    def test_mute_and_solo(self):
        m, p, _ = self.desk()
        for t in range(4):
            for on in (True, True, False): self.assertIsNone(p.do("mute", t, 0, value=on)); self.assertEqual([x[0] for x in m.mix], [on and i == t for i in range(4)]); self.clean(m)
        for t in (2, 0): self.assertIsNone(p.do("solo", t, 0, value=True)); self.assertEqual([x[1] for x in m.mix], [i == t for i in range(4)]); self.clean(m)
        self.assertIsNone(p.do("solo", 0, 0, value=False)); self.assertFalse(any(x[1] for x in m.mix)); self.assertFalse(any(x[0] for x in m.mix))

    def test_volume(self):
        m, p, _ = self.desk()
        for t, db in ((0, -6), (0, 6), (3, -70), (3, -30), (3, 0), (1, -18.2), (2, .1), (2, -45)):
            self.assertIsNone(p.do("volume", t, 0, value=db)); got = m.mix[t][2]; self.assertLess(abs(p.clicks(got) - p.clicks(db)), .6, (db, got)); self.clean(m)
        n = len(m.sent); p.do("volume", 2, 0, value=m.mix[2][2]); self.assertFalse(any(x[1] == 79 for x in m.sent[n:]))
        for db in (6, 0, -20, -70, -90): self.assertTrue(0 <= p.clicks(db) <= 132)

    def test_pads(self):
        for view, track in (("Note Mode", 3), ("Session Mode", 0), ("Note Mode", 0)):
            m, p, _ = self.desk(view=view, track=track); m.mutes = {40}
            self.assertIsNone(p.do("pads", 0, 0, value=[[36, True], [40, True], [51, True]])); self.assertEqual(m.mutes, {36, 40, 51}); self.assertEqual((m.held, m.view), (set(), view)); self.assertTrue(view != "Note Mode" or m.track == track)
            m.deaf = 1; self.assertIsNone(p.do("pads", 0, 0, value=[[i, i != 38] for i in range(36, 52)])); self.assertEqual(m.mutes, set(range(36, 52)) - {38})      # a press got lost: again
        self.assertEqual(p.do("pads", 3, 0, value=[[36, True]]), "track"); self.assertEqual(m.held, set())

    def test_mutes_are_seen(self):
        m, p, _ = self.desk(); mu = Mutes(); m.mutes = {38, 41}; look = lambda: mu.look(m.info(), m.state(), m)
        look(); self.assertEqual(mu.now[0], None); look(); self.assertEqual(mu.now, [[38, 41], None, None, None])
        m.track = 1; m.mutes = set(); look(); look(); self.assertEqual(mu.now[:2], [[38, 41], []]); m.view = "Session Mode"; m.mutes = {36}; look(); look(); self.assertEqual(mu.now[:2], [[38, 41], []])
        m.view, m.track = "Note Mode", 3; look(); look(); self.assertIsNone(mu.now[3]); mu.forget(); self.assertEqual(mu.now, [None] * 4)

    def test_hear(self):
        m, p, _ = self.desk(); self.assertIsNone(p.do("hear", 3, 0, value=[61, 90])); self.assertEqual((m.heard, m.track, m.launched), ([(0x93, 61, 90), (0x83, 61, 0)], 3, []))
        m.rec = True; self.assertEqual((p.do("hear", 0, 0, value=[36, 90]), len(m.heard), m.track), ("recording", 2, 3))

    def test_tempo_and_groove(self):
        for view in ("Note Mode", "Session Mode"):
            for start in (116.0, 115.7, 20.0):
                m, p, _ = self.desk(view=view); m.tempo = start
                for goal in (116.3, 90, 174.9, 999, 20, 120): self.assertIsNone(p.do("tempo", 0, 0, value=goal)); self.assertAlmostEqual(m.tempo, goal, 3); self.clean(m, view)
            for goal in (57, 3, 130, 0): self.assertIsNone(p.do("groove", 0, 0, value=goal)); self.assertEqual(m.groove, goal); self.clean(m, view)
        n = len(m.sent); self.assertIsNone(p.do("tempo", 0, 0, value=120)); self.assertEqual(len(m.sent), n)                                       # nothing to do
        m.dialog = 20; m.say("Tempo: 120"); self.assertIsNone(p.do("tempo", 0, 0, value=121)); self.assertEqual((m.tempo, m.dialog), (121, None))     # someone had it open

    def test_key(self):
        for view in ("Note Mode", "Session Mode"):
            m, p, _ = self.desk(view=view)
            for root, scale in ((0, "Minor"), (11, "Whole Tone"), (11, "Major"), (11, "Major"), (4, "Locrian")):
                self.assertIsNone(p.do("key", 0, 0, value=[root, scale, SCALES.index(scale)])); self.assertEqual((m.root, m.scale, m.layout), (root, scale, "In-Key")); self.clean(m, view)
        self.assertEqual(p.do("key", 0, 0, value=[4, "Minor", 0]), "failed"); self.clean(m, view)                                                    # Move's list isn't the one the page has

    def test_copy_and_delete_sets(self):
        for view in ("Note Mode", "Session Mode"):
            m, p, _ = self.desk(view=view, track=1 if view == "Note Mode" else 0)
            self.assertIsNone(p.do("copyset", 0, 0, uid=B)); self.assertEqual((m.sets, m.names[C], m.set), ({A: 5, B: 9, C: 10}, "Two Copy", A)); self.clean(m, view, m.track)
            self.assertIsNone(p.do("dropset", 0, 0, uid=B)); self.assertEqual(m.sets, {A: 5, C: 10}); self.clean(m, view, m.track)
            self.assertEqual((p.do("dropset", 0, 0, uid=A), p.do("dropset", 0, 0, uid=B)), ("open", "set")); self.assertEqual(m.sets, {A: 5, C: 10})
        m, p, _ = self.desk(); m.names[B] = "Other"; p.called = lambda uid: "Two"; self.assertEqual(p.do("dropset", 0, 0, uid=B), "failed"); self.assertIn(B, m.sets); self.clean(m)   # not the set that was meant
        m, p, _ = self.desk(); m.sets.update({"%032d" % i: i for i in range(32) if i not in (5, 9)}); self.assertEqual(p.do("copyset", 0, 0, uid=B), "sets")

    def test_undo_no_longer_reaches_a_deleted_clip(self):
        m, p, _ = self.desk(); pr = Presser(m); self.addCleanup(pr.close); pr.panel = p; do = lambda act, **k: pr.act(dict(act=act, track=0, slot=2, **k))
        self.assertIsNone(do("delete")); self.assertIsNone(do("mute", value=True)); self.assertEqual((do("undelete"), m.mix[0][0]), ("changed", True))

    def test_cancel_drops_what_waits(self):
        m, p, _ = self.desk(); pr = Presser(m); self.addCleanup(pr.close); pr.panel = p; gate, ran = live.threading.Event(), []
        def do(job): ran.append(job["id"]); gate.wait(2); return "stopped" if pr.quit.is_set() else None
        pr.do = do; pr.cancel(); self.assertFalse(pr.quit.is_set())                                                                                  # nothing to stop
        for i in (1, 2, 3): pr.jobs.put({"id": i, "track": 0, "slot": 0, "ops": []})
        while not ran: live.time.sleep(.005)
        pr.cancel(); gate.set(); end = live.time.monotonic() + 2
        while pr.done.get("id") != 3 and live.time.monotonic() < end: live.time.sleep(.005)
        self.assertEqual((ran, pr.done["problem"], pr.done["id"], pr.quit.is_set()), ([1], "stopped", 3, False))
        pr.jobs.put({"id": 4, "track": 0, "slot": 0, "ops": []})
        while pr.done.get("id") != 4 and live.time.monotonic() < end: live.time.sleep(.005)
        self.assertEqual((ran, pr.done["problem"]), ([1, 4], None))

    def test_server_checks_values(self):
        sent = []; s = server.Live.__new__(server.Live); s.cond = server.threading.Condition(); s._send = lambda m: sent.append(m) or True; s.proc = mock.Mock(poll=lambda: None); s.move = mock.Mock()
        do = lambda **k: s.steps({"press": {"id": 1, "track": 0, "slot": 0, **k}}) or sent.pop()["press"]
        for act, v, want in (("column", 1, True), ("mute", True, True), ("solo", 0, False), ("volume", -12.5, -12.5), ("tempo", 116.34, 116.3), ("groove", 12.6, 13), ("pads", [[36, 1], [51, False]], [[36, True], [51, False]]),
                             ("hear", [60, 100], [60, 100]), ("key", [3, "Minor", 1], [3, "Minor", 1])): self.assertEqual(do(act=act, value=v)["value"], want)
        for act, v in (("volume", 7), ("volume", "x"), ("tempo", 19), ("tempo", None), ("groove", 131), ("pads", [[35, 1]]), ("pads", []), ("hear", [128, 1]), ("hear", [60, 0]), ("key", [12, "Minor", 1]), ("key", [1, "", 1]), ("wipe", 1)):
            with self.assertRaises(EditError, msg=(act, v)): do(act=act, value=v)
        self.assertEqual(do(ops=[[None, [36, 5, .25, 100]]], loop=[0, 8]), {"track": 0, "slot": 0, "id": 1, "ops": [[None, [36, 5, .25, 100]]], "loop": [0, 8]})
        with self.assertRaises(EditError): do(ops=[[None, [36, 5, .25, 100]]], loop=[8, 0])
        back = [[[36, -2.6e-7, 1e-7, 127], [37, 1, .25, 5]], [0, 4]]; self.assertEqual(do(rewind=back)["rewind"], back); self.assertEqual(do(rewind=back, ops=[[None, [36, 5, .25, 100]]])["ops"], [[None, [36, 5, .25, 100]]])
        for bad in ([[[36, -2, .1, 1]], [0, 4]], [[], [4, 0]], [[[36, 1, 0, 1]], [0, 4]]):
            with self.assertRaises(EditError): do(rewind=bad)
        s.steps({"cancel": True}); self.assertEqual(sent.pop(), {"cancel": True}); self.assertEqual(do(act="copyset", set=A)["set"], A)
        s.move.keep.side_effect = server.MoveError("no")                                                                                               # without a backup, nothing is deleted
        with self.assertRaises(server.MoveError): do(act="dropset", set=A)
        self.assertEqual(sent, []); s.move.keep.side_effect = None; self.assertEqual(do(act="dropset", set=A)["act"], "dropset"); s.move.keep.assert_called_with(A)

    def test_backup_before_deleting(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Sets"; (root / A / "Zü 1" / "Samples").mkdir(parents=True); (root / A / "Zü 1" / "Song.abl").write_text('{"a": 1}'); (root / A / "Zü 1" / "Samples" / "x.wav").write_bytes(b"\0\1")
            m = server.Move("x", str(root), Path(d) / "b"); info = dict(id=A, name="Zü 1", cloud="notSynced", open=False); m.find = lambda i: info
            m.remote = lambda script, *a, data=b"": subprocess.run([sys.executable, "-I", "-c", script, *a], input=data, capture_output=True, check=True).stdout
            f = Path(m.keep(A)["backup"])
            with tarfile.open(f) as t: self.assertEqual(t.extractfile("Zü 1/Samples/x.wav").read(), b"\0\1")
            self.assertEqual(len(m.list_backups(A)), 1)
            for bad in ({"open": True}, {"cloud": "synced"}):
                info = {**dict(id=A, name="Zü 1", cloud="notSynced", open=False), **bad}
                with self.assertRaises(server.MoveError): m.keep(A)


if __name__ == "__main__":
    unittest.main()
