import copy, json, unittest
import song


def note(n, t, d=0.25, **kw):
    return {"noteNumber": n, "startTime": t, "duration": d, "velocity": 100.0, "offVelocity": 0.0, **kw}


def doc():
    clip = {"isPlaying": True, "name": "a", "color": 1, "isEnabled": True,
            "region": {"start": 0.0, "end": 4.0, "loop": {"start": 0.0, "end": 4.0, "isEnabled": True}}, "grooveId": 1,
            "notes": [note(36, -2.6e-07), note(40, 1.0, 2.0, automations={"Pressure": [{"time": .5, "value": 9.0}, {"time": 1.5, "value": 3.0}]})],
            "stepEditorScrollPosition": 0.0, "envelopes": [{"parameterId": 5}]}
    slots = [{"hasStop": True, "clip": clip}, {"hasStop": True, "clip": None}]
    return {"tempo": 120.0, "timeSignature": {"upper": 4, "lower": 4},
            "tracks": [{"kind": "midi", "color": 3, "devices": [], "clipSlots": slots},
                       {"kind": "audio", "devices": [], "clipSlots": [{"clip": None}]}]}


def edit(d, slot=0, source=0, **kw):
    c = song.summarize(d)["tracks"][0]["slots"][0]
    return {"track": 0, "slot": slot, "source": source, "notes": c["notes"], "loopStart": 0, "loopEnd": 4, **kw}


class T(unittest.TestCase):
    def test_pad_names(self):
        cell = lambda uri: {"kind": "drumCell", "name": "", "deviceData": {"sampleUri": uri}}
        synth = lambda **kw: {"kind": "drumSynth", "presetUri": None, "name": "", "deviceData": {}, "parameters": {"SoundCategory": "Kick"}, **kw}
        preset = "ableton:/packs/x/Drum%20Synth%20Presets/Kick/Kick%2090x%20Bass%20Driver.json"
        pads = (("", [cell("ableton:/x/Kick%20909%201.wav")], "Kick 909 1"), ("Sub", [cell("ableton:/x/14-Sub.wav")], "Sub"), ("", [cell(None)], ""), ("", [], ""),
                ("", [synth(name="Kick 90x Bass Driver", presetUri=preset)], "Kick 90x Bass Driver"), ("", [synth(presetUri=preset)], "Kick 90x Bass Driver"),
                ("", [synth()], "Kick"), ("", [synth(parameters={})], "Synth"), ("Mine", [synth(name="Other")], "Mine"))
        rack = {"kind": "drumRack", "chains": [{"name": n, "devices": d, "drumZoneSettings": {"receivingNote": 36 + i}} for i, (n, d, _) in enumerate(pads)]}
        self.assertEqual(song.drum_pads({"devices": [{"kind": "instrumentRack", "chains": [{"devices": [rack]}]}]}), [{"note": 36 + i, "name": want, "muted": False} for i, (_, _, want) in enumerate(pads)])
        rack["chains"][1]["mixer"] = {"speakerOn": False}; self.assertEqual([p["note"] for p in song.drum_pads({"devices": [rack]}) if p["muted"]], [37])

    def test_what_was_played(self):
        cell = {"kind": "drumCell", "parameters": {"Voice_Filter_Frequency": {"value": 1.0, "id": 7}, "Enabled": True}}
        rack = {"kind": "drumRack", "parameters": {"Macro3": {"value": 0, "id": 2}}, "chains": [{"devices": [cell], "drumZoneSettings": {"receivingNote": 40}}]}
        d = doc(); t = d["tracks"][0]; t["devices"] = [rack]; c = t["clipSlots"][0]["clip"]
        c["envelopes"] = [{"parameterId": i, "breakpoints": [{"time": 0.5, "value": v}], "region": None} for i, v in ((7, 200.0), (2, True), (99, 1))]
        c["notes"][0]["automations"] = {"Pressure": [{"time": 0.0, "value": 3}, {"time": 0.1, "value": 90.0}]}
        got = song.summarize(d)["played"]["0,0"]
        self.assertEqual(got["lanes"], [{"name": "Frequency", "pad": 40, "points": [[.5, 200.0]]}, {"name": "Macro 3", "pad": None, "points": [[.5, 1.0]]}, {"name": "Automation", "pad": None, "points": [[.5, 1.0]]}])
        self.assertEqual(got["notes"], {0: {"Pressure": [[0.0, 3.0], [.1, 90.0]]}, 1: {"Pressure": [[.5, 9.0], [1.5, 3.0]]}})

    def test_noop_changes_nothing(self):
        d = doc()
        self.assertEqual(json.dumps(song.apply_edits(d, [edit(d)])), json.dumps(d))

    def test_move_keeps_expression_and_input(self):
        d = doc(); before = copy.deepcopy(d); e = edit(d); e["notes"][1]["n"] = 43
        out = song.apply_edits(d, [e])["tracks"][0]["clipSlots"][0]["clip"]["notes"][1]
        self.assertEqual(out["noteNumber"], 43)
        self.assertEqual(len(out["automations"]["Pressure"]), 2)
        self.assertEqual(d, before)

    def test_shorten_trims_expression(self):
        d = doc(); e = edit(d); e["notes"][1]["d"] = 1
        out = song.apply_edits(d, [e])["tracks"][0]["clipSlots"][0]["clip"]["notes"][1]
        self.assertEqual(out["automations"]["Pressure"], [{"time": .5, "value": 9.0}])

    def test_duplicate_new_and_loop(self):
        d = doc()
        c = song.apply_edits(d, [edit(d, slot=1, loopEnd=8)])["tracks"][0]["clipSlots"][1]["clip"]
        self.assertNotIn("isPlaying", c)
        self.assertEqual((c["region"]["end"], c["region"]["loop"]["end"]), (8.0, 8.0))
        c = song.apply_edits(d, [edit(d, slot=1, source=None, notes=[{"n": 60, "t": 1, "d": .5, "v": 90}])])["tracks"][0]["clipSlots"][1]["clip"]
        self.assertEqual(c["notes"], [{**note(60, 1.0, .5), "velocity": 90.0}])
        self.assertEqual(c["envelopes"], [])

    def test_same_clips(self):
        a, b = doc(), doc()
        clip = b["tracks"][0]["clipSlots"][0]["clip"]
        b["tempo"] = 99.0; clip["isPlaying"] = False
        self.assertTrue(song.same_clips(a, b, [edit(a)]))
        clip["notes"].pop()
        self.assertFalse(song.same_clips(a, b, [edit(a)]))
        self.assertFalse(song.same_clips(a, b, [edit(a, slot=1)]))
        self.assertTrue(song.same_clips(a, b, [edit(a, slot=1, source=None)]))

    def test_rejects_bad_edits(self):
        d = doc(); base = {"n": 60, "t": 0, "d": 1, "v": 90}
        bad = [edit(d, source=None), edit(d, loopEnd=0), {**edit(d), "track": 1}, {**edit(d), "track": -1}, {"track": 0}]
        for ch in ({"n": 128}, {"n": 60.5}, {"t": -1}, {"d": 0}, {"v": 0}, {"v": float("nan")}, {"src": 99}):
            bad.append(edit(d, notes=[{**base, **ch}]))
        bad.append(edit(d, notes=[base, {**base, "t": .5}]))
        for e in bad:
            with self.assertRaises(song.EditError, msg=str(e)):
                song.apply_edits(d, [e])


if __name__ == "__main__":
    unittest.main()
