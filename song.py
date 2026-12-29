"""Reading and editing Song.abl documents. No I/O."""
import copy, json, math
from urllib.parse import unquote


DEFAULT_TS = {"upper": 4, "lower": 4}  # sets from older Move versions do not store one


class EditError(ValueError):
    pass


def _walk(devices):
    for d in devices or []:
        yield d
        for chain in d.get("chains") or []:
            yield from _walk(chain.get("devices"))


def _file_name(uri):
    return unquote(uri.rsplit("/", 1)[-1]).rsplit(".", 1)[0]


def _sound(devices):
    """What a pad plays: its sample, or its drum synth with the preset it started from."""
    for d in _walk(devices):
        uri = (d.get("deviceData") or {}).get("sampleUri")
        if uri:
            return _file_name(uri)
        if d.get("kind") == "drumSynth":
            category = (d.get("parameters") or {}).get("SoundCategory")
            return d.get("name") or (_file_name(d["presetUri"]) if d.get("presetUri") else "") or (category if isinstance(category, str) else "Synth")
    return ""


def drum_pads(track):
    for d in _walk(track.get("devices")):
        if d.get("kind") != "drumRack":
            continue
        pads = []
        for chain in d.get("chains") or []:
            note = (chain.get("drumZoneSettings") or {}).get("receivingNote")
            if note is None:
                continue
            pads.append({"note": note, "name": chain.get("name") or _sound(chain.get("devices"))})
        return sorted(pads, key=lambda p: p["note"])
    return None


def summarize(doc):
    """What the browser needs. Notes carry `src`, their index in the original clip."""
    tracks = []
    for t in doc["tracks"]:
        slots = []
        for s in t["clipSlots"]:
            c = s.get("clip")
            if not c:
                slots.append(None)
                continue
            loop = c["region"]["loop"]
            out = {"name": c.get("name", ""), "loopStart": loop["start"], "loopEnd": loop["end"],
                   "audio": "notes" not in c, "envelopes": len(c.get("envelopes") or [])}
            if "notes" in c:
                out["notes"] = [{"src": i, "n": n["noteNumber"], "t": n["startTime"], "d": n["duration"],
                                 "v": n["velocity"], "x": bool(n.get("automations"))}
                                for i, n in enumerate(c["notes"])]
            slots.append(out)
        tracks.append({"name": t.get("name", ""), "kind": t["kind"], "pads": drum_pads(t), "slots": slots})
    return {"tempo": doc.get("tempo"), "rootNote": doc.get("rootNote"), "scale": doc.get("scale"),
            "timeSignature": doc.get("timeSignature") or DEFAULT_TS, "tracks": tracks}


def _num(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise EditError("Invalid %s" % what)
    return v


def _build_note(e, originals):
    n, t, d, v = (_num(e.get(k), w) for k, w in
                  (("n", "pitch"), ("t", "start time"), ("d", "duration"), ("v", "velocity")))
    src = e.get("src")
    if src is None:
        note, old = {"offVelocity": 0.0}, {}
    else:
        if not isinstance(src, int) or not 0 <= src < len(originals):
            raise EditError("Unknown source note")
        note = copy.deepcopy(originals[src])
        old = originals[src]
    if n != int(n) or not 0 <= n <= 127:
        raise EditError("Pitch must be 0-127")
    if t != old.get("startTime") and t < 0:
        raise EditError("Notes cannot start before the clip")
    if d <= 0:
        raise EditError("Notes need a length")
    if v != old.get("velocity") and not 1 <= v <= 127:
        raise EditError("Velocity must be 1-127")
    values = {"noteNumber": int(n), "startTime": float(t), "duration": float(d), "velocity": float(v)}
    for k, val in values.items():
        if old.get(k) != val:
            note[k] = val
    if old and d < old["duration"] and note.get("automations"):
        # Pressure / pitch-bend times are relative to the note; Move never stores points past its end.
        note["automations"] = {k: [p for p in pts if p["time"] <= d] for k, pts in note["automations"].items()}
        note["automations"] = {k: pts for k, pts in note["automations"].items() if pts}
        if not note["automations"]:
            del note["automations"]
    order = ["noteNumber", "startTime", "duration", "velocity", "offVelocity"]
    return {**{k: note[k] for k in order if k in note}, **note}


def _new_clip(doc, track):
    clip = {"name": "", "color": track.get("color", 0), "isEnabled": True}
    grooves = []
    has_ts = False
    for t in doc["tracks"]:
        for s in t["clipSlots"]:
            c = s.get("clip")
            if c and "notes" in c:
                grooves.append(c.get("grooveId"))
                has_ts = has_ts or "timeSignature" in c
    if has_ts:
        clip["timeSignature"] = copy.deepcopy(doc.get("timeSignature") or DEFAULT_TS)
    clip["region"] = {"start": 0.0, "end": 4.0, "loop": {"start": 0.0, "end": 4.0, "isEnabled": True}}
    clip["grooveId"] = grooves[0] if grooves else None
    clip.update(stepEditorScrollPosition=0.0, notes=[], envelopes=[])
    return clip


def apply_edits(original, edits):
    """Return a new document with `edits` applied; everything else is left as it was."""
    if not isinstance(edits, list) or not edits:
        raise EditError("Nothing to save")
    doc = copy.deepcopy(original)
    seen = set()
    for e in edits:
        try:
            ti, si, source = e["track"], e["slot"], e.get("source")
            if min(ti, si) < 0 or (ti, si) in seen:
                raise EditError("Invalid clip position")
            seen.add((ti, si))
            track = original["tracks"][ti]
            existing = track["clipSlots"][si].get("clip")
            if source is None:
                src_clip = None
            else:
                if source < 0:
                    raise EditError("Invalid source clip")
                src_clip = track["clipSlots"][source].get("clip")
                if not src_clip or "notes" not in src_clip:
                    raise EditError("Source clip is not a note clip")
            notes_in, ls, le = e["notes"], _num(e["loopStart"], "loop start"), _num(e["loopEnd"], "loop end")
        except (KeyError, IndexError, TypeError, AttributeError):
            raise EditError("Malformed edit")
        if track["kind"] != "midi":
            raise EditError("Only note tracks can be edited")
        if existing and source != si:
            raise EditError("That slot already has a clip")
        if ls < 0 or le <= ls:
            raise EditError("Loop end must come after loop start")

        clip = copy.deepcopy(src_clip) if src_clip else _new_clip(original, track)
        if source != si:
            clip.pop("isPlaying", None)
        originals = src_clip["notes"] if src_clip else []
        notes = sorted((_build_note(n, originals) for n in notes_in),
                       key=lambda n: (n["startTime"], n["noteNumber"]))
        ends = {}
        for n in notes:
            if ends.get(n["noteNumber"], -1) > n["startTime"] + 1e-6:
                raise EditError("Two notes of the same pitch overlap")
            ends[n["noteNumber"]] = n["startTime"] + n["duration"]
        clip["notes"] = notes
        r = clip["region"]
        if (r["loop"]["start"], r["loop"]["end"]) != (ls, le):
            r["start"] = r["loop"]["start"] = float(ls)
            r["end"] = r["loop"]["end"] = float(le)
        doc["tracks"][ti]["clipSlots"][si]["clip"] = clip
    return doc


def same_clips(a, b, edits):
    """True if every clip that `edits` reads or writes is the same in both documents."""
    def view(doc, ti, si):
        clip = doc["tracks"][ti]["clipSlots"][si].get("clip")
        return clip and {k: v for k, v in clip.items() if k not in ("isPlaying", "stepEditorScrollPosition")}
    try:
        return all(a["tracks"][e["track"]]["kind"] == b["tracks"][e["track"]]["kind"]
                   and view(a, e["track"], s) == view(b, e["track"], s)
                   for e in edits for s in {e["slot"], e.get("source")} - {None})
    except (KeyError, IndexError, TypeError):
        return False


def dumps(doc):
    return (json.dumps(doc, indent=2, allow_nan=False) + "\n").encode()
