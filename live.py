"""Live link to the Move. Runs ON the Move over one SSH session (nothing is installed there).

stdin : JSON lines. {} is a keep-alive.
        {"watch": null | {track, slot}}          report whether that clip is ready for edits
        {"press": {id, track, slot, ...}}        change it, with one of
             hits: [[pitch, beat]]               toggle the drum steps that start there
             ops: [[from, to]]                   change notes; each is [pitch, t, d, vel] or null. In the empty slot that is
                                                 picked on its track, this makes a clip
             loop: [start, end]                  set the loop, in beats
             double: true | undouble: end        double the loop | take that back, so it ends there again
             dup: true                           copy the clip to the next empty slot; done.slot says which
        {"press": {id, act, track, slot}}        or work the Move itself, see Panel: act is go, stop, empty, delete,
                                                 undelete, paste (with from: [track, slot]), unpaste, play, halt, or
                                                 open (with set: its id)
stdout: JSON lines with the transport state, about 25 a second, and the clip being edited when it changes.
        track: the selected one; now, next, since: per track, the slot that plays, the one lined up (-1: about to stop), the beat it started at;
        empty: per track, the empty slot that is picked, if any; grid: the Move's step grid, in steps per beat

Positions and notes are read from Schwung's shared memory. Presses go through Schwung's own schwung-testd, which
writes its MIDI ring safely; this file never writes to shared memory itself.
"""
import json, math, mmap, os, queue, re, select, signal, socket, struct, subprocess, sys, threading, time

SETTINGS = "/data/UserData/settings/Settings.json"
OVERLAY = "/dev/shm/schwung-overlay"
LINK = "/dev/shm/move-editor-notes"
MOVE_INFO = "/dev/shm/schwung-move-info"  # public, versioned: move_info.h in Schwung
SURFACE = "/dev/shm/schwung-surface-live"  # what the buttons' lights show: surface_live_shm.h
SCREEN = "/dev/shm/schwung-screenreader"   # what Move last announced, for example "Bar 2"
SETS = "/data/UserData/UserLibrary/Sets"
ACTIVE_SET = "/data/UserData/schwung/active_set.txt"
VERSION = "/data/UserData/schwung/host/version.txt"
TESTD = "/data/UserData/schwung/bin/schwung-testd"
PORT = 47790
# offsetof() in shadow_overlay_state_t, Schwung 1.12
PLAYING, PULSES = 45, 256
SUPPORTED = "1.12."
SILENCE = 4.0     # give up if the computer goes quiet (cable pulled, laptop asleep)
EPS = 1e-6


class Clock:
    """Turns 24-per-beat pulses into a smooth beat position. The downbeat is pulse 1."""
    def __init__(self):
        self.playing, self.pulses, self.at, self.period = False, 0, 0.0, 60 / 120 / 24
        self.mark = None

    def update(self, playing, pulses, now):
        started = playing and (not self.playing or pulses < self.pulses)
        if started:
            self.mark = None
        if started or pulses != self.pulses:
            if playing and pulses:
                if self.mark is None:
                    self.mark = (pulses, now)
                elif pulses - self.mark[0] >= 6:
                    p = (now - self.mark[1]) / (pulses - self.mark[0])
                    if 0.004 < p < 0.2:
                        self.period = p
                    if pulses - self.mark[0] >= 24:
                        self.mark = (pulses, now)
            self.pulses, self.at = pulses, now
        self.playing = playing
        return started

    def beat(self, now):
        if not self.playing or not self.pulses:
            return None
        frac = min((now - self.at) / self.period, 1.0)
        return (self.pulses - 1 + frac) / 24


class Testd:
    def __init__(self):
        env = dict(os.environ, SCHWUNG_TEST_PORT=str(PORT))
        self.proc = subprocess.Popen([TESTD], env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(30):
            try:
                self.sock = socket.create_connection(("127.0.0.1", PORT), 2)
                break
            except OSError:
                time.sleep(0.05)
        else:
            self.close()
            raise RuntimeError("Schwung's MIDI service did not start")
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.file = self.sock.makefile("r")
        self.lock = threading.Lock()

    def ask(self, line):
        with self.lock:
            self.sock.sendall((line + "\n").encode())
            r = self.file.readline()
        if not r:
            raise RuntimeError("Schwung's MIDI service stopped")
        return r

    def packet(self, *b):
        if not b[0]:
            raise ValueError("an all-zero header would crash Move")
        for _ in range(8):
            if self.ask("INJECT_MIDI %02x%02x%02x%02x" % b).startswith("OK"):
                return
            time.sleep(0.003)
        raise RuntimeError("Schwung isn't accepting MIDI")

    def state(self):
        return dict(x.split("=", 1) for x in self.ask("STATE").split() if "=" in x)

    def close(self):
        # Both handles must go: the daemon blocks reading until its client is really gone.
        for h in (getattr(self, "file", None), getattr(self, "sock", None)):
            try:
                if h:
                    h.close()
            except OSError:
                pass
        self.proc.terminate()
        try:
            self.proc.wait(1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


class Stop(Exception):
    """args[0] is the problem to report."""


class Surface:
    """Move's own lights and announcements: which bar and pad it shows, and whether it is in Loop Mode."""
    EVENTS, NOTES, CCS = 20, 24, 24 + 256
    LIT, SOUNDS = 122, 126                                   # the selected pad; any pad while it sounds

    def __init__(self):
        with open(SURFACE, "rb") as f:
            self.lights = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ)
        with open(SCREEN, "rb") as f:
            self.words = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ)
        if self.lights[:7] != b"SURFLV1" or struct.unpack_from("<I", self.lights, 8)[0] != 1:
            raise RuntimeError("Can't read the Move's lights")

    def first_bar(self):
        return self.lights[self.CCS + 62] == 0               # the left arrow is dark on bar 1

    def loop_mode(self):
        return self.lights[self.CCS + 58] > 100

    def light(self, p):
        return self.lights[self.NOTES + 68 + (p - 36) // 4 * 8 + (p - 36) % 4]

    def pad(self):
        """The selected drum pad's note, or None while no light says so."""
        return next((p for p in range(36, 52) if self.light(p) == self.LIT), None)

    def sounding(self, p):
        return self.light(p) == self.SOUNDS

    def pads(self):
        return list(self.lights[self.NOTES + 68:self.NOTES + 100])

    def steps(self):
        return list(self.lights[self.NOTES + 16:self.NOTES + 32])

    def text(self):
        return struct.unpack_from("<I", self.words, 0)[0], self.words[8:136].split(b"\0")[0].decode("utf8", "replace")

    def hands(self):
        return struct.unpack_from("<I", self.lights, self.EVENTS)[0]   # counts presses by a person, not ours


class Steps:
    """Edits a drum clip by pressing Move's own buttons, so Move makes the change itself (and can undo it)."""
    VALID, ROOT, SELECTED, METER, SCALE, STEP, CLIPS, STRIDE = 28, 33, 34, 36, 52, 288, 296, 164
    LEFT, RIGHT, LOOP, WHEEL, SHIFT, UNDO, COPY = 62, 63, 58, 14, 49, 56, 60
    DOUBLE = 30                                              # step 15, with Shift
    GRIDS = 3, 4, 6, 8, 12, 16                               # steps per beat: 1/8T, 1/16, 1/16T, 1/32, 1/32T, 1/64
    tracks = None                                            # what the tracks are about to do, if someone keeps track of it

    def __init__(self, midi, nap=time.sleep, read=None, surface=None, clock=time.monotonic):
        self.midi, self.nap, self.clock = midi, nap, clock
        self.read, self.surface = read or self._read, surface or Surface()
        self.page = self.hands = self._rate = None

    @staticmethod
    def _read():
        with open(MOVE_INFO, "rb") as f:
            return f.read()

    @classmethod
    def loop(cls, b, track, slot):
        """[start, end] of a clip's loop, or None."""
        if b[:7] != b"MOVEINF" or b[cls.VALID] != 1:
            return None
        exists, on, _, _, _, start, end = struct.unpack_from("<BBhffff", b, cls.CLIPS + track * cls.STRIDE + 4 + slot * 20)
        return [start, end] if exists and on and 0 <= start < end else None

    @classmethod
    def filled(cls, b):
        """Which clip slots hold a clip: a list of slots per track, or None if that isn't known."""
        at = [cls.CLIPS + t * cls.STRIDE for t in range(4)]
        if b[:7] != b"MOVEINF" or b[cls.VALID] != 1 or any(b[a] != 1 for a in at):
            return None
        return [[s for s in range(8) if b[a + 4 + s * 20]] for a in at]

    @classmethod
    def meter(cls, b):
        """The set's time signature, [upper, lower], or None."""
        upper, lower = b[cls.METER:cls.METER + 2]
        return [upper, lower] if b[:7] == b"MOVEINF" and b[cls.VALID] == 1 and upper and lower in (1, 2, 4, 8, 16) else None

    @classmethod
    def grid(cls, b):
        """The set's step grid, in steps per beat, or None if it isn't known or doesn't divide a bar evenly, like 1/8T in 7/8."""
        step, triplet = struct.unpack_from("<fB", b, cls.STEP)
        rate, meter = next((n for n in cls.GRIDS if abs(step * n - 1) < 1e-3), None), cls.meter(b)
        return rate if rate and meter and (rate % 3 == 0) == bool(triplet) and not rate * 4 * meter[0] % meter[1] else None

    @property
    def rate(self):
        """The grid for this job. If it is changed by hand in the meantime, problem() says so before the next press."""
        if self._rate is None:
            self._rate = self.grid(self.read())
        if self._rate is None:
            raise Stop("grid")
        return self._rate

    @property
    def row(self):
        """How many steps a page has. With triplets every fourth button is dead."""
        return 16 if self.rate % 3 else 12

    def cell(self, t):
        """A step holds the notes that start in it. The Move is exact about that: a hit it recorded at -0.0000003
        is before step 1, and no step button reaches it."""
        return int(math.floor((t + 1e-9) * self.rate))

    def beats(self):
        """How long a bar is."""
        meter = self.meter(self.read())
        if not meter:
            raise Stop("unknown")
        return 4 * meter[0] / meter[1]

    def bar(self):
        """How many steps a bar has."""
        return int(round(self.beats() * self.rate))

    def place(self, cell):
        """A step's page and button. Every bar starts on a new page, and one with more steps than fit goes on on the next."""
        n, row = self.bar(), self.row
        at = cell % n % row
        return cell // n * -(-n // row) + cell % n // row, at if row == 16 else at + at // 3

    def beside(self, cell):
        """All steps on the same page."""
        n, row = self.bar(), self.row
        first = cell - cell % n % row
        return range(first, min(first + row, cell - cell % n + n))

    def problem(self, track, slot):
        """None if presses would reach this clip, else what is in the way."""
        b = self.read()
        if struct.unpack_from("<I", b, 20)[0] < 2 or not self.meter(b):
            return "unknown"
        state = self.midi.state()
        if state.get("overtake_mode", "0") != "0":
            return "module"
        if state.get("shift_held", "0") != "0":
            return "shift"
        if struct.unpack_from("b", b, self.SELECTED)[0] != track:
            return "track"
        valid, current, _, drum = struct.unpack_from("Bbbb", b, self.CLIPS + track * self.STRIDE)
        if valid != 1 or drum not in (0, 1):
            return "track"
        if self.vacant(track, slot, b):
            pass
        elif current != slot:
            return "clip"
        elif self.tracks and self.tracks.next[track] is not None:
            return "leaving"                                 # past the bar line, a step press would land in another slot
        if state.get("move_ui_mode") != "2":
            return "view"
        if self.surface.loop_mode():                         # there, step buttons stand for bars
            return "loop"
        rate = self.grid(b)
        if not rate:
            return "grid"
        if self._rate not in (None, rate):
            return "regrid"
        return None

    def vacant(self, track, slot, b=None):
        """Is this the empty slot that is picked on its track? Then Move shows its steps, even while the old clip still
        plays until the bar line, and the first step pressed makes a clip there."""
        if not self.tracks or slot != self.tracks.empty[track]:
            return False
        b = b or self.read()
        filled = self.filled(b)
        return bool(filled) and slot not in filled[track] and (Tracks.current(b, track) is None or self.tracks.next[track] == -1)

    def drums(self, track):
        return self.read()[self.CLIPS + track * self.STRIDE + 3] == 1

    def check(self, track, slot):
        why = self.problem(track, slot)
        if why == "shift":                                   # our own, if Move is a little behind
            self.wait(lambda: self.problem(track, slot) != "shift", 0.2)
            why = self.problem(track, slot)
        if why:
            raise Stop(why)

    def wait(self, test, seconds=0.3):
        end = self.clock() + seconds
        while not test():
            if self.clock() > end:
                return False
            self.nap(0.01)
        return True

    def _tap(self, down, up):
        try:
            self.midi.packet(*down)
            self.nap(0.05)
        finally:
            self.midi.packet(*up)
        self.nap(0.04)

    def note(self, n, velocity):
        self._tap((0x09, 0x90, n, velocity), (0x08, 0x80, n, 0))

    def button(self, cc):
        self._tap((0x0B, 0xB0, cc, 127), (0x0B, 0xB0, cc, 0))

    def watch(self, pad, lit):
        """Press a pad and tell whether it lit up at any moment. One that is sounding has another light, so with hits
        on step after step it only looks selected for a moment around the press."""
        def look(seconds):
            end, seen = self.clock() + seconds, False
            while self.clock() < end:
                self.nap(0.004)
                seen = lit() or seen
            return seen
        try:
            self.midi.packet(0x09, 0x90, pad, 1)
            seen = look(0.05)
        finally:
            self.midi.packet(0x08, 0x80, pad, 0)
        return look(0.04) or seen

    def turn_to(self, key):
        """Press an arrow. Returns the page that Move then says it shows."""
        per, before, seen = -(-self.bar() // self.row), self.surface.text()[0], []
        def said():
            n, text = self.surface.text()
            m = n != before and re.fullmatch(r"Bar (\d+)(?: Page (\d+))?", text)
            if m and bool(m[2]) == (per > 1):
                seen.append((int(m[1]) - 1) * per + int(m[2] or 1) - 1)
            return seen
        self.button(key)
        if not self.wait(said):
            raise Stop("bar")
        return seen[0]

    def show(self, page):
        """Show this page. A press on any other one would land there, and past the end it would make the clip longer."""
        first = self.surface.first_bar
        if page < 0:
            raise Stop("bar")
        if self.hands != self.surface.hands():               # someone may have changed it by hand
            self.page = None
        at, self.page = self.page, None                      # until it is sure
        if (at == 0) != first():
            at = 0 if first() else None
        self.hands = self.surface.hands()
        if at is None:
            at = self.turn_to(self.LEFT)
        while at != page:
            to = at + 1 if page > at else at - 1
            if self.turn_to(self.RIGHT if page > at else self.LEFT) != to:
                raise Stop("bar")
            at = to
        if not self.wait(lambda: (page == 0) == first()):
            raise Stop("bar")
        self.page = page

    def select(self, pitch):
        """Select the drum pad. Velocity 1, so it is practically silent, and only if it isn't selected yet."""
        lit, tries = lambda: self.surface.pad() == pitch, 0
        for i in range(6):
            if lit():
                return
            if self.watch(68 + (pitch - 36) // 4 * 8 + (pitch - 36) % 4, lit) or self.wait(lit, 0.15):
                return
            if self.surface.sounding(pitch) and i < 4:       # the next hit came just when it would have lit up
                self.nap(0.02 * i)                           # so try at another moment of the step
                continue
            if tries == 2:
                break
            tries += 1
            if self.surface.pad() is None:                   # Move is focused on the whole kit and lights no pad
                self.button(self.RIGHT if self.surface.first_bar() else self.LEFT)
                self.page = None                             # show() goes back
                if self.wait(lit):
                    return
        raise Stop("pad")

    def press(self, track, slot, hits):
        """Returns None, or the problem that stopped it. Checked before every press."""
        try:
            if any(abs(self.cell(t + 1e-3) / self.rate - t) > 1e-3 for _, t in hits):
                raise Stop("regrid")
            hits = [(p, self.cell(t + 1e-3)) for p, t in hits]
            for page, p, button, cell in sorted((self.place(cell)[0], p, self.place(cell)[1], cell) for p, cell in hits):
                self.check(track, slot)
                if not self.drums(track):
                    raise Stop("track")
                if cell / self.rate < self.whole(track, slot) - 1e-3:
                    raise Stop("before")
                self.select(p)
                self.show(page)
                self.note(16 + button, 100)
            return None
        except Stop as e:
            return e.args[0]

    def start(self, track, slot):
        """Where the clip's loop starts, in beats. 0 if that isn't known."""
        return (self.loop(self.read(), track, slot) or [0, 0])[0]

    def end(self, track, slot):
        """Where it ends."""
        return (self.loop(self.read(), track, slot) or [0, 0])[1]

    def whole(self, track, slot):
        """The loop's start, which has to be on a step: a press on one that begins before it would move it to its bar's start."""
        start = self.start(track, slot)
        if abs(start - round(start * self.rate) / self.rate) > 1e-3:
            raise Stop("start")
        return start

    def shifted(self, press):
        try:
            self.midi.packet(0x0B, 0xB0, self.SHIFT, 127)
            self.nap(0.03)
            press()
        finally:
            self.midi.packet(0x0B, 0xB0, self.SHIFT, 0)
        self.nap(0.03)

    def undouble(self, track, slot, end, added=0):
        """Move's own Undo, right after a Double loop and the hits that were added to it: the clip ends at `end` again.
        If that doesn't lead back to the Double loop, redo what was undone."""
        undone = 0
        try:
            self.check(track, slot)
            self.page = None
            for _ in range(1 + 8 * added):                   # a hit and its adjustments are a few undo steps
                before = self.surface.text()[0]
                self.button(self.UNDO)
                if not self.wait(lambda: self.surface.text()[0] != before and self.surface.text()[1].startswith("Undo"), 0.6):
                    break
                undone += 1
                if self.surface.text()[1] == "Undo Loop doubled":
                    if self.wait(lambda: abs(self.end(track, slot) - end) < 1e-3):
                        return None
                    break
            for _ in range(undone):
                self.shifted(lambda: self.button(self.UNDO))
            return "failed"
        except Stop as e:
            return e.args[0]

    def duplicate(self, track, slot):
        """Copy, pressed on its own, copies the clip to the next empty slot and goes there. Returns (problem, slot)."""
        def slots():
            b = self.read()
            at = self.CLIPS + track * self.STRIDE
            return {i for i in range(8) if b[at + 4 + i * 20]}, struct.unpack_from("b", b, at + 1)[0]
        try:
            self.check(track, slot)
            before = slots()[0]
            if len(before) == 8:
                raise Stop("full")
            self.button(self.COPY)
            self.page = None
            if not self.wait(lambda: slots()[0] > before and slots()[1] in slots()[0] - before, 1.0):
                raise Stop("failed")
            return None, slots()[1]
        except Stop as e:
            return e.args[0], None

    def region(self, track, slot, start, end):
        """Loop from `start`, which has to be a bar line unless it stays, to `end`, any 1/16. In Loop Mode the step
        buttons stand for bars: pressing one while holding another loops from the one to the other, and two taps loop
        just that bar. From there, the wheel with Shift moves the end by 1/16s, whatever the step grid is."""
        def off():                                           # how many 1/16s the end is away, or None if the start is
            loop = self.loop(self.read(), track, slot)
            return int(round((end - loop[1]) * 4)) if loop and abs(loop[0] - start) < 1e-3 else None
        try:
            self.check(track, slot)
            if not self.end(track, slot):
                raise Stop("clip")
            if off() == 0:
                return None
            bar = self.beats()
            first, last = int(round(start / bar)), int(round(end / bar))
            whole = abs(first * bar - start) < 1e-3
            if not whole and off() is None or abs(round(end * 4) / 4 - end) > 1e-3:
                raise Stop("bars")
            if not 0 <= start < end <= 16 * bar + 1e-3:
                raise Stop("long")
            last = max(last, first + 1)
            try:
                self.button(self.LOOP)
                if not self.wait(self.surface.loop_mode):
                    raise Stop("failed")
                self.nap(0.03)
                if whole and (off() is None or abs(off()) > abs(end - last * bar) * 4):
                    if last - first == 1:
                        self.note(16 + first, 100)
                        self.note(16 + first, 100)
                    else:
                        try:
                            self.midi.packet(0x09, 0x90, 16 + first, 100)
                            self.nap(0.06)
                            self.note(16 + last - 1, 100)
                        finally:
                            self.midi.packet(0x08, 0x80, 16 + first, 0)
                    self.wait(lambda: off() == round((end - last * bar) * 4), 0.5)
                if off():
                    self.trim(off)
            finally:
                self.nap(0.04)
                if self.surface.loop_mode():
                    self.button(self.LOOP)
                    self.wait(lambda: not self.surface.loop_mode())
            self.page = None
            return None if off() == 0 else "failed"
        except Stop as e:
            return e.args[0]

    def trim(self, off):
        """In Loop Mode: move the loop's end by off() 1/16s."""
        try:
            self.midi.packet(0x0B, 0xB0, self.SHIFT, 127)
            self.nap(0.12)                                   # turned any sooner, the wheel still goes by bars
            for _ in range(4):
                k = off() or 0
                for _ in range(abs(k)):
                    self.midi.packet(0x0B, 0xB0, self.WHEEL, 1 if k > 0 else 127)
                    self.nap(0.04)                           # clicks in quicker succession get lost
                if self.wait(lambda: not off(), 0.3):
                    break
            self.nap(0.1)
        finally:
            self.midi.packet(0x0B, 0xB0, self.SHIFT, 0)
        self.nap(0.03)


class Tracks:
    """What each track plays, what is lined up to start or stop, and the beat at which the clip that plays started."""
    PLAYHEAD, CLIP, EMPTY = 126, 122, 123                    # lights: the playing step, and the picked clip or empty slot
    LAG = 0.04                                               # how late the playhead light is, in beats

    def __init__(self):
        self.now, self.next, self.since = [None] * 4, [None] * 4, [0.0] * 4
        self.grid, self.step, self.off, self.asked = 0.0, None, [], [None] * 4
        self.forget()

    def forget(self):
        self.empty = [None] * 4                              # the empty slot picked on a track. Only Session view shows it
        self.idle = [None] * 4                               # one that got a clip pasted in: still picked, but it won't start

    @staticmethod
    def current(b, track):
        """The slot that plays, or would after Play. None if the track is stopped."""
        _, slot, state, _ = struct.unpack_from("Bbbb", b, Steps.CLIPS + track * Steps.STRIDE)
        return slot if state == 1 and 0 <= slot < 8 else None

    @classmethod
    def picked(cls, b, pads):
        """In Session view, the slot picked on each track: it plays, or will from the next bar. None in other views."""
        filled, picked = Steps.filled(b), []
        for t in range(4):
            row = pads[24 - 8 * t:32 - 8 * t]
            marks = [s for s in range(8) if row[s] in (cls.CLIP, cls.EMPTY)]
            if not filled or len(marks) != 1 or (row[marks[0]] == cls.CLIP) != (marks[0] in filled[t]):
                return None
            if any(row[s] and s != marks[0] and s not in filled[t] for s in range(8)):
                return None
            picked.append(marks[0])
        return picked

    def update(self, b, playing, started, beat, pads):
        filled = Steps.filled(b)
        if not filled:
            return
        if started:
            self.since, self.grid = [0.0] * 4, 0.0
        for t in range(4):
            now = self.current(b, t)
            if now != self.now[t]:
                made = now is not None and now == self.empty[t]
                if now is None and self.now[t] not in filled[t]:
                    self.empty[t] = self.now[t]              # its clip was deleted, or taken back with Undo
                self.now[t] = now
                if made:
                    self.next[t] = None                      # it took over at once, maybe before the bar line
                if playing and made:                         # by a step press: it joins in as if it had always played
                    self.since[t] = self.grid
                elif playing and beat is not None:           # seen a moment after it happened, which was on a beat
                    self.since[t] = max(0.0, math.floor(beat - self.grid + 0.1) + self.grid)
        picked, (upper, lower) = self.picked(b, pads), Steps.meter(b) or (4, 4)
        bar = 4 * upper / lower
        for t in range(4):
            now, slot = -1 if self.now[t] is None else self.now[t], self.empty[t]
            if slot in filled[t] and self.next[t] == -1:
                self.next[t] = slot                          # pasted in before the bar line: the track goes on with it
            elif slot in filled[t] and now == -1:
                self.idle[t] = slot
            if self.idle[t] is not None and (now != -1 or picked and picked[t] != self.idle[t]):
                self.idle[t] = None
            elif self.idle[t] is not None and self.idle[t] not in filled[t]:
                self.empty[t], self.idle[t] = self.idle[t], None     # and taken out again
            if picked:
                self.next[t] = None if picked[t] == self.idle[t] else picked[t] if picked[t] in filled[t] else -1
            if not playing or self.next[t] == now or self.next[t] not in filled[t] + [-1]:
                self.next[t] = None
            # Outside Session view no light shows whether it is still lined up. It can't take longer than a bar.
            if self.next[t] is None or picked:
                self.asked[t] = None
            elif self.asked[t] is None or beat is None:
                self.asked[t] = beat
            elif beat - self.asked[t] > 2 * bar:
                self.next[t] = self.asked[t] = None
            if picked:
                self.empty[t] = None if picked[t] in filled[t] else picked[t]
            elif self.empty[t] in filled[t] or self.next[t] not in (None, -1) or self.now[t] is not None and self.next[t] != -1:
                self.empty[t] = None

    def follow(self, b, beat, steps, first_bar):
        """The playhead light on bar 1 shows where the selected track's clip really is. That matters if it started before
        anyone was looking here, or was started over on the Move."""
        t = struct.unpack_from("b", b, Steps.SELECTED)[0]
        loop = Steps.loop(b, t, self.now[t]) if 0 <= t < 4 and self.now[t] is not None else None
        lit = [i for i in range(16) if steps[i] == self.PLAYHEAD]
        rate = Steps.grid(b)
        if beat is None or not loop or not first_bar or len(lit) != 1 or not rate:
            self.step, self.off = None, []
            return
        step = lit[0] if rate % 3 else lit[0] - lit[0] // 4
        if step != self.step:
            moved, self.step = self.step is not None and step == self.step + 1, step
            size = loop[1] - loop[0]
            off = (beat - self.LAG - self.since[t] - step / rate + loop[0] + size / 2) % size - size / 2
            self.off = self.off + [off] if moved and abs(off) > 0.2 else []
            if len(self.off) == 4:
                if max(self.off) - min(self.off) < 0.12:
                    since = self.since[t] + sum(self.off) / 4
                    self.since[t] = float(round(since)) if abs(since - round(since)) < 0.1 else since
                    self.grid = self.since[t] % 1
                self.off = []


class Panel(Steps):
    """Launches, stops and deletes clips, opens sets and runs the transport, all with Move's own buttons. When a clip
    starts or stops is up to Move: at the next bar while it plays."""
    VIEW, PLAY, DELETE = 50, 85, 119
    COPIED, PASTED = "Clip copied", "Clip pasted"
    SESSION, NOTE, SETS_VIEW = "Session Mode", "Note Mode", "Set Overview"

    def __init__(self, midi, tracks, playing, **kw):
        super().__init__(midi, **kw)
        self.tracks, self.playing = tracks, playing

    def do(self, act, track, slot, uid=None, source=None):
        """Returns None, or what is in the way."""
        try:
            state = self.midi.state()
            if state.get("overtake_mode", "0") != "0":
                raise Stop("module")
            if state.get("shift_held", "0") != "0":
                raise Stop("shift")
            if act == "open":
                self.open(uid)
            elif act in ("play", "halt"):
                self.transport(act == "play")
            elif not self.filled(self.read()):
                raise Stop("unknown")
            elif act == "paste":
                self.paste(track, slot, source)
            else:
                {"go": self.go, "stop": self.stop, "empty": self.vacate, "delete": self.delete, "undelete": self.undelete,
                 "unpaste": self.unpaste}[act](track, slot)
            return None
        except Stop as e:
            return e.args[0]

    def mode(self):
        return self.midi.state().get("move_ui_mode")

    def says(self, press, *words):
        """Do this and return which of these Move then announces."""
        before = self.surface.text()[0]
        press()
        new = lambda: self.surface.text()[0] != before and self.surface.text()[1] in words
        return self.surface.text()[1] if self.wait(new, 0.35) else None

    def picked(self):
        return Tracks.picked(self.read(), self.surface.pads())

    def view(self, want):
        if self.mode() == {self.SESSION: "1", self.NOTE: "2"}[want] and (want == self.NOTE or self.picked()):
            return
        for _ in range(3):
            if self.says(lambda: self.button(self.VIEW), self.SESSION, self.NOTE) == want:
                if want == self.NOTE:
                    self.nap(0.04)                           # the pads' lights change 10 to 20 ms after the words
                    return
                if self.wait(self.picked, 0.3):
                    return
        raise Stop("view")

    def exists(self, track, slot):
        return slot in self.filled(self.read())[track]

    def selected(self):
        return struct.unpack_from("b", self.read(), self.SELECTED)[0]

    def choose(self, track):
        if self.selected() != track:
            self.button(43 - track)
            if not self.wait(lambda: self.selected() == track):
                raise Stop("track")

    def pad(self, track, slot):
        self.note(92 - 8 * track + slot, 100)

    def pick(self, track, slot):
        """Press a slot in Session view."""
        self.view(self.SESSION)
        self.pad(track, slot)
        if not self.wait(lambda: (self.picked() or {track: None})[track] == slot):
            raise Stop("failed")

    def aside(self, work):
        """Do this in Session view, then go back to the view and track that were there before."""
        mode, track = self.mode(), self.selected()
        try:
            work()
        finally:
            if mode != "1":
                self.view(self.NOTE)
                if 0 <= track < 4:
                    self.choose(track)

    def go(self, track, slot):
        """Show the steps of this clip, and launch it unless it plays already."""
        if not self.exists(track, slot):
            raise Stop("gone")
        if Tracks.current(self.read(), track) != slot or self.tracks.next[track] is not None:
            self.pick(track, slot)
            self.expect(track, slot)
        self.steps_of(track)

    def steps_of(self, track):
        self.view(self.NOTE)
        self.choose(track)
        if self.surface.loop_mode():
            self.button(self.LOOP)
            self.wait(lambda: not self.surface.loop_mode())

    def expect(self, track, slot):
        """In case Session view wasn't up for long enough to be seen."""
        waits = self.playing() and Tracks.current(self.read(), track) != (None if slot < 0 else slot)
        self.tracks.next[track], self.tracks.idle[track] = slot if waits else None, None
        if slot >= 0:
            self.tracks.empty[track] = None

    def vacate(self, track, slot):
        """Pick an empty slot, which stops the track, and show its steps."""
        if self.exists(track, slot):
            raise Stop("changed")
        if not self.vacant(track, slot):
            self.pick(track, slot)
            self.expect(track, -1)
            self.tracks.empty[track] = slot
        self.steps_of(track)

    def stop(self, track, slot):
        """The same, but stay where Move was."""
        if self.exists(track, slot):
            raise Stop("changed")
        def work():
            self.pick(track, slot)
            self.expect(track, -1)
        self.aside(work)

    def delete(self, track, slot):
        if not self.exists(track, slot):
            raise Stop("gone")
        def work():
            self.view(self.SESSION)
            try:
                self.midi.packet(0x0B, 0xB0, self.DELETE, 127)
                self.nap(0.06)
                self.pad(track, slot)
            finally:
                self.midi.packet(0x0B, 0xB0, self.DELETE, 0)
            if not self.wait(lambda: not self.exists(track, slot), 0.6):
                raise Stop("failed")
        self.aside(work)

    def undelete(self, track, slot):
        """Move's Undo. If that brings back something else, redo it."""
        if self.exists(track, slot):
            raise Stop("changed")
        before = self.surface.text()[0]
        self.button(self.UNDO)
        if not self.wait(lambda: self.exists(track, slot), 0.6):
            if self.surface.text()[0] != before:
                self.shifted(lambda: self.button(self.UNDO))
            raise Stop("changed")

    def paste(self, track, slot, source):
        """Hold Copy, press the clip, then the slot to put it in. That replaces what was there, and launches nothing."""
        if not self.exists(*source):
            raise Stop("gone")
        def work():
            self.view(self.SESSION)
            try:
                self.midi.packet(0x0B, 0xB0, self.COPY, 127)
                self.nap(0.06)
                self.pad(*source)
                # Move doesn't say the same thing twice in a row, so this can still be there from a copy that went nowhere.
                if not self.wait(lambda: self.surface.text()[1] == self.COPIED):
                    raise Stop("failed")
                if not self.says(lambda: self.pad(track, slot), self.PASTED):
                    raise Stop("failed")
            finally:
                self.midi.packet(0x0B, 0xB0, self.COPY, 0)
            if not self.wait(lambda: self.exists(track, slot)):
                raise Stop("failed")
        self.aside(work)

    def unpaste(self, track, slot):
        """Move's Undo, which brings back what was there. If it says it took back something else, redo that."""
        undone = "Undo " + self.PASTED
        if self.surface.text()[1] == undone:                 # it wouldn't say so again: have it say something else first
            views = [self.SESSION, self.NOTE]
            for view in views[::-1] if self.mode() == "1" else views:
                self.view(view)
        before = self.surface.text()[0]
        if not self.says(lambda: self.button(self.UNDO), undone):
            if self.surface.text()[0] != before:
                self.shifted(lambda: self.button(self.UNDO))
            raise Stop("changed")

    def transport(self, on):
        if self.playing() != on:
            self.button(self.PLAY)
            if not self.wait(lambda: self.playing() == on, 1.0):
                raise Stop("failed")

    @staticmethod
    def places():
        """Which pad of the Set Overview each set is on."""
        found = {}
        for uid in os.listdir(SETS):
            try:
                found[uid] = int(os.getxattr(os.path.join(SETS, uid), "user.song-index"))
            except (OSError, ValueError):
                pass
        return found

    @staticmethod
    def shown():
        """The open set: its pad according to Move, and its id according to Schwung, which is a little later."""
        try:
            with open(SETTINGS) as f, open(ACTIVE_SET) as g:
                return json.load(f).get("currentSongIndex"), g.readline().strip()
        except (OSError, ValueError):
            return None, None

    def open(self, uid):
        """Press the set's pad in the Set Overview."""
        places = self.places()
        at = places.get(uid)
        if at is None or not 0 <= at < 32 or list(places.values()).count(at) != 1:
            raise Stop("set")
        if self.shown() != (at, uid):
            self.tracks.forget()
            def overview():
                try:
                    self.midi.packet(0x0B, 0xB0, self.SHIFT, 127)
                    self.nap(0.06)
                    self.note(16, 100)
                finally:
                    self.midi.packet(0x0B, 0xB0, self.SHIFT, 0)
            for _ in range(3):
                if self.says(overview, self.SETS_VIEW):
                    break
                self.button(self.VIEW)                       # it was there already, and so didn't say so
                self.nap(0.15)
            else:
                raise Stop("view")
            self.nap(0.05)
            if not self.surface.pads()[at]:                  # an empty pad would start a new set
                raise Stop("set")
            self.note(68 + at, 100)
            if not self.wait(lambda: self.shown() == (at, uid), 6.0):
                raise Stop("failed")
        self.view(self.NOTE)


def saved_version():
    """"<set id>:<time>:<size>" of the open set's file: changes whenever Move saves it."""
    try:
        with open(ACTIVE_SET) as f:
            uid = f.readline().strip()
        base = os.path.join(SETS, uid)
        if not uid or os.sep in uid:
            return None
        for name in os.listdir(base):
            p = os.path.join(base, name, "Song.abl")
            if os.path.exists(p):
                st = os.stat(p)
                return "%s:%d:%d" % (uid, st.st_mtime_ns, st.st_size)
    except OSError:
        pass
    return None


class Link:
    """The notes of the clip being edited, live, from the Editor Link module (module/editor_link.c). Read-only."""
    HEAD, NOTE = struct.Struct("<8sIIIiiiIIQQ"), struct.Struct("<ifddffii")
    START, SIZE = 64, 64 + 40 * 1024

    def __init__(self, path=LINK, info=None):
        self.path, self.info = path, info or Steps._read
        self.map = self.ino = self.rev = None
        self.checked, self.seen, self.ok, self.trust = -1.0, {}, False, 0.0

    def _open(self):
        try:
            st = os.stat(self.path)
            if self.map and st.st_ino == self.ino:
                return
            self.close()
            with open(self.path, "rb") as f:
                if os.fstat(f.fileno()).st_size >= self.SIZE:
                    self.map, self.ino = mmap.mmap(f.fileno(), self.SIZE, prot=mmap.PROT_READ), st.st_ino
        except OSError:
            self.close()

    def close(self):
        if self.map:
            self.map.close()
        self.map = self.ino = self.rev = None

    def read(self):
        """(track, slot, notes as [pitch, t, d, vel, has pressure or bend]) right now, or None."""
        self._open()
        for _ in range(100):
            if not self.map:
                return None
            magic, version, seq, status, track, slot, count, _, _, _, alive = self.HEAD.unpack_from(self.map)
            if magic != b"MVEDLNK\0" or version != 1 or status != 1 or time.monotonic() - alive / 1000 > 1 or not 0 <= count <= 1024:
                return None
            raw = self.map[self.START:self.START + 40 * count]
            if not seq & 1 and struct.unpack_from("<I", self.map, 12)[0] == seq:
                return track, slot, [[p, t, d, v, bool(x)] for p, v, t, d, _, _, _, x in self.NOTE.iter_unpack(raw)]
            time.sleep(0.001)
        return None

    def poll(self, now, set_id):
        """A clip to report, or None if nothing changed. self.ok says whether the module is running."""
        if now - self.checked > 0.5:
            self.checked = now
            self._open()
        self.ok = False
        if not self.map:
            return None
        magic, version, seq, status, track, slot, count, _, rev, clip, alive = self.HEAD.unpack_from(self.map)
        if magic != b"MVEDLNK\0" or version != 1 or seq & 1 or status != 1 or not alive or now - alive / 1000 > 1:
            return None
        self.ok = True
        b, loop = self.info(), None
        if 0 <= track < 4 and 0 <= slot < 8:
            loop, filled = Steps.loop(b, track, slot), Steps.filled(b)
            if filled and slot not in filled[track]:
                return None                                  # the last clip edited, which is gone
        if (rev, set_id, loop) == self.rev:
            return None
        if not 0 <= count <= 1024 or not 0 <= track < 4 or not 0 <= slot < 8 or not set_id:
            self.rev = (rev, set_id, loop)
            return None
        # Clip ids belong to one loaded set. After a set change the set's name can lag a second behind the notes,
        # so a clip not met before in this set has to hold for a moment before it is believed.
        first = self.seen.setdefault((set_id, clip), now)
        if now < self.trust:
            first = self.seen[set_id, clip] = now - 2
        if now - first < 2:
            return None
        raw = self.map[self.START:self.START + 40 * count]
        if struct.unpack_from("<I", self.map, 12)[0] != seq:
            return None
        self.rev = (rev, set_id, loop)
        return {"set": set_id, "track": track, "slot": slot, "loop": loop,
                "notes": [[p, t, d, v, bool(x)] for p, v, t, d, _, _, _, x in self.NOTE.iter_unpack(raw)]}


class Editor:
    """Changes notes the way a person does: hold a note's step and use the arrows (time), Volume (velocity) and the
    wheel (length). What each turn did is read back through Editor Link, so it ends on the value it was asked for."""
    VEL, LEN = 105 / 109, 0.025                              # per detent of Volume; of the wheel, in beats
    CELL = property(lambda self: 1 / self.steps.rate)        # a step, in beats
    NUDGE = property(lambda self: self.CELL / 100)           # what an arrow moves with Shift; without, ten times that
    LEAST = property(lambda self: self.CELL / 10)            # the shortest note the wheel makes
    VOLUME = 79

    def __init__(self, steps, notes, halted=lambda: False):
        self.steps, self.notes, self.halted, self.clock, self.nap = steps, notes, halted, steps.clock, steps.nap
        self.cell = steps.cell

    def page(self, cell):
        return self.steps.place(cell)[0]

    made = False                                             # a new clip, that is

    def aim(self, pitch):
        self.steps.select(pitch)

    def begin(self, ops):
        """In an empty slot the first step press makes the clip: one bar long, and it plays at once, also if Move was
        stopped. Returns the changes that are left to do from there."""
        s, (track, slot) = self.steps, self.where
        if not s.vacant(track, slot):
            return ops
        if any(a for a, _ in ops):
            raise Stop("changed")
        if not all(0 <= b[1] < s.beats() - 1e-9 for _, b in ops):
            raise Stop("end")
        first = min((b for _, b in ops), key=lambda b: b[1])
        cell, before = self.cell(first[1]), s.filled(s.read())[track]
        page, button = s.place(cell)
        if page:                                             # without a clip the arrows do nothing: only page 1 is there
            first, cell = [first[0]], s.row - 1              # so a hit on its last step makes the clip, and goes again
            page, button = s.place(cell)
        s.check(track, slot)
        self.aim(first[0])
        s.show(page)
        s.check(track, slot)
        s.note(16 + button, 100)
        new = lambda: [x for x in (s.filled(s.read()) or {track: []})[track] if x not in before]
        if not s.wait(new, 0.6):
            raise Stop("failed")
        self.made = True
        if new() != [slot]:                                  # another slot was picked by hand
            s.button(s.UNDO)
            raise Stop("clip")
        s.tracks.next[track] = None                          # the old clip has made way at once
        self.nap(0.08)                                       # what was there before, in the same slot, may still show
        def look():
            r = self.notes()
            return r and r[:2] == self.where and all(self.cell(n[1]) == cell for n in r[2]) and r[2]
        if not s.wait(look, 1.0):
            raise Stop("failed" if self.notes() else "link")
        self.nap(0.04)
        made = look() or []
        if len(made) == 1 and any(b is first for _, b in ops):
            return [[made[0][:4], b] if b is first else [None, b] for _, b in ops]
        return [[n[:4], None] for n in made] + ops           # a melodic step takes the last chord that was played: start over

    def now(self):
        if self.halted():
            raise Stop("failed")
        r = self.notes()
        for _ in range(30):                                  # Schwung can lose sight of the clip for a moment
            if r:
                break
            self.nap(0.02)
            r = self.notes()
        else:
            raise Stop("link")
        if r[:2] != self.where:
            raise Stop("clip" if r[0] == self.where[0] else "track")
        return r[2]

    def find(self, note, notes, loose=False):
        """The note the editor meant. It must still be as the editor last saw it; `loose`: only pitch and time."""
        near = [n for n in notes if n[0] == note[0] and abs(n[1] - note[1]) < max(0.004, self.NUDGE * 2)
                and (loose or abs(n[2] - note[2]) < 0.02 and abs(n[3] - note[3]) < 0.8)]
        if not near:
            raise Stop("changed")
        return min(near, key=lambda n: abs(n[1] - note[1]))  # a hit played a hair before the step can be right beside it

    def alone(self, pitch, cell, notes, but=None):
        if any(n is not but and n[0] == pitch and self.cell(n[1]) == cell for n in notes):
            raise Stop("crowded")

    def reach(self, pitch, cell):
        """Select the pad and show the bar. Returns the step button."""
        self.steps.check(*self.where)
        self.steps.select(pitch)
        page, button = self.steps.place(cell)
        self.steps.show(page)
        return 16 + button

    def until(self, test, wait=0.4):
        end = self.clock() + wait
        while True:
            r = test(self.now())
            if r or self.clock() > end:
                return r
            self.nap(0.01)

    def remove(self, pitch, cell):
        """Pressing a step that has hits takes away all of the pad's hits in it."""
        self.steps.note(self.reach(pitch, cell), 100)
        if not self.until(lambda ns: not any(x[0] == pitch and self.cell(x[1]) == cell for x in ns)):
            raise Stop("failed")

    def add(self, to):
        cell, before = self.cell(to[1]), self.now()
        self.alone(to[0], cell, before)
        button = self.reach(to[0], cell)
        self.steps.note(button, 100)
        made = self.until(lambda ns: next((x for x in ns if x[0] == to[0] and self.cell(x[1]) == cell), None))
        if not made:
            if len(self.now()) == len(before) + 1:           # it went somewhere else: the same press takes it away
                self.steps.note(button, 100)
            raise Stop("failed")
        self.adjust(made, to)

    def turns(self, n, to):
        dt = int(round((to[1] - n[1]) / self.NUDGE))
        dv = int(round((to[3] - n[3]) / self.VEL)) if abs(to[3] - n[3]) > self.VEL / 2 + 0.02 else 0
        dl = int(round((to[2] - n[2]) / self.LEN)) if abs(to[2] - n[2]) > self.LEN / 2 + 1e-4 else 0
        limit, least = max(self.steps.end(*self.where), to[1] + to[2]) + 1e-6, self.LEAST
        if dt and n[1] + dt * self.NUDGE + least > limit:
            dt -= 1
        while n[1] + dt * self.NUDGE + n[2] + dl * self.LEN > limit and n[2] + dl * self.LEN > least + 1e-6:
            dl -= 1                                          # below the shortest, the wheel stops there
        return dt, dv, dl

    def over(self, n, dt):
        """Would n reach past the clip's end after this nudge? The Move then splits it: the rest becomes a note of its
        own a hair before the loop's start, where no step reaches it. So a note is made shorter first, and longer last."""
        end = self.steps.end(*self.where)
        return bool(end) and n[1] + dt * self.NUDGE + n[2] > end + 1e-6

    @staticmethod
    def early(t, start):
        """Recorded a hair before the loop's start, by a note on its first beat. Anything further ahead of a later
        start is just a note in the bar before."""
        return start - (1e-3 if start else 0.05) < t < start - 1e-9

    def within(self, notes):
        """Nothing before the loop's start: the steps there don't belong to the loop."""
        start = self.steps.whole(*self.where)
        for n in notes:
            if n[1] < start - 1e-9:
                raise Stop("early" if self.early(n[1], start) else "before")

    def fit(self, ops):
        """The same changes with no note reaching past the clip's end."""
        end, out = self.steps.end(*self.where), []
        for a, b in ops:
            if b and 0 <= b[1] < end:
                if b[1] > end - self.LEAST + 1e-6 and not (a and abs(a[1] - b[1]) <= self.NUDGE / 2 + 1e-6):
                    raise Stop("end")                        # not even the shortest note fits
                b = [b[0], b[1], min(b[2], max(self.LEAST, end - b[1])), *b[3:]]
            out.append([a, b])
        return out

    def cc(self, cc, value):
        self.steps.midi.packet(0x0B, 0xB0, cc, value)

    def arrow(self, dt):
        key = Steps.RIGHT if dt > 0 else Steps.LEFT
        try:
            self.cc(key, 127)
            self.nap(0.005)
        finally:
            self.cc(key, 0)
        self.nap(0.005)

    def arrows(self, dt, moves):
        """Nudge by dt fine steps. The first press is on its own: only if it moves the note do the others follow,
        because an arrow that isn't taken as a nudge shows another bar."""
        coarse, shift = int(dt / 10.0), Steps.SHIFT             # never past the target: it may be the start of the clip
        tested = False
        for n, fine in ((coarse, False), (dt - coarse * 10, True)):
            if not n:
                continue
            try:
                if fine:
                    self.cc(shift, 127)
                    self.nap(0.02)
                for _ in range(abs(n)):
                    self.arrow(n)
                    if not tested:
                        tested = True
                        if not moves():
                            self.steps.page = None
                            return False
            finally:
                if fine:
                    self.nap(0.02)
                    self.cc(shift, 0)
        return True

    def turn(self, cc, n):
        while n:
            k = max(-60, min(60, n))
            self.cc(cc, k if k > 0 else 128 + k)
            n -= k
            self.nap(0.02)

    def wheel(self, dl):
        """Turn the wheel by dl clicks during a hold. The first click may only bring up the length on the display,
        so without that there is just one, and the caller looks again."""
        shown = lambda: self.steps.surface.text()[1].startswith("Note Length")
        awake = shown()
        self.turn(Steps.WHEEL, dl if awake else 1 if dl > 0 else -1)
        if not awake:
            self.steps.wait(shown, 0.25)
        return awake

    def settle(self, look, was, goal, still=0.15):
        """What look(notes) finds once a change has fully arrived. Move can still be working through the last presses
        when the first ones show, and pressing on from there would go too far. So this waits for `goal`: what the
        presses add up to. If that doesn't come, because of a limit, it waits until nothing has changed for a while."""
        last, since, quiet = was, self.clock(), max(still, 0.25)
        while True:
            now = look(self.now())
            if now and goal(now):
                return now
            if now != last:
                last, since, quiet = now, self.clock(), still
            elif self.clock() - since > quiet:
                return last or was
            self.nap(0.01)

    def longer(self, n, dl):
        """Has n's length changed by dl clicks?"""
        return lambda x: abs(x[2] - n[2] - dl * self.LEN) < 1e-3 or dl < 0 and x[2] < self.LEAST + 1e-6

    def louder(self, n, dv):
        return lambda x: abs(x[3] - max(1, min(127, n[3] + dv * self.VEL))) < 0.3

    def resize(self, now, left, rest):
        """Turn the wheel until left(now) says there is no more to do. rest(now, dl) waits for the change by dl clicks,
        or for whatever happens if dl is 0."""
        idle = 0
        for _ in range(16):
            dl = left(now)
            if not dl:
                break
            was, awake = now, self.wheel(dl)
            now = rest(now, dl if awake else 0)
            idle = idle + 1 if awake and now == was else 0
            if idle == 2 and dl > 0:
                break                                        # at a limit: the next note of that pitch
        return now

    def hold(self, n, to, others):
        """One hold of n's step. Returns the note as it is afterwards. Time first, then length, then velocity:
        once Volume has been turned, Move takes the arrows for "next bar" and no longer listens to the wheel."""
        def mine(ns):                                        # the nearest: a note that was split has left a piece elsewhere
            return min((x for x in ns if x[0] == n[0] and not any(x[1] == o[1] for o in others)), key=lambda x: abs(x[1] - n[1]), default=None)

        def resized(was, dl):
            return self.settle(mine, was, self.longer(was, dl) if dl else lambda x: False)

        button, start, began = self.reach(n[0], self.cell(n[1])), n, self.clock()
        self.steps.midi.packet(0x09, 0x90, button, 100)
        try:
            self.nap(0.08)
            clicks = lambda x: self.turns(x, to)[2]
            if self.over(n, self.turns(n, to)[0]):
                n = self.resize(n, clicks, resized)
                if self.over(n, self.turns(n, to)[0]):
                    raise Stop("failed")
            for _ in range(6):
                dt, was = self.turns(n, to)[0], n
                if abs(dt) > 410 or self.over(n, dt):        # no move is that long: this isn't the note it was
                    raise Stop("failed")
                if not dt or not self.arrows(dt, lambda: self.until(lambda ns: mine(ns) not in (None, was), 0.25)):
                    break
                n = self.settle(mine, was, lambda x: abs(x[1] - was[1] - dt * self.NUDGE) < self.NUDGE / 2, 0.5)
            else:
                dt = self.turns(n, to)[0]
            if not dt:
                n = self.resize(n, clicks, resized)
                dv = self.turns(n, to)[1]
                if dv:
                    self.turn(self.VOLUME, dv)
                    n = self.settle(mine, n, self.louder(n, dv))
        finally:
            # Move takes a short hold with nothing changed for a tap, which would delete the note.
            if n == start and self.clock() - began < 0.75:
                self.nap(0.75 - (self.clock() - began))
            self.steps.midi.packet(0x08, 0x80, button, 0)
        self.nap(0.03)
        return n

    def adjust(self, n, to):
        """Bring note n to the time, length and velocity of `to`."""
        for _ in range(4):
            if self.turns(n, to) == (0, 0, 0):
                return
            others = [x for x in self.now() if x[0] == n[0] and x != n]
            self.alone(n[0], self.cell(n[1]), others)
            was, n = n, self.hold(n, to, others)
            if n == was:
                break
        if abs(n[1] - to[1]) > self.NUDGE * 1.51 or abs(n[3] - to[3]) > 1:
            raise Stop("failed")

    def clear(self, n, to, notes):
        """Can n be nudged to its new place without touching another hit on its pad?"""
        lo, hi = min(n[1], to[1]), max(n[1], to[1])
        return not any(x is not n and x[0] == n[0] and x[1] < hi + 1e-3 and x[1] + x[2] > lo + 1e-3 for x in notes)

    def apply(self, track, slot, ops):
        """Returns None, or the problem that stopped it."""
        self.where = (track, slot)
        try:
            if any(n and n[0] not in range(36, 52) for op in ops for n in op):
                raise Stop("range")
            ops = self.begin(ops)
            notes = notes0 = self.now()
            ops = self.fit(ops)
            self.within([self.find(a, notes) for a, _ in ops if a] + [b for _, b in ops if b])
            gone, adds, trims, moves, rest = [], [], [], [], []
            for a, b in ops:                                 # nothing is touched unless all of it is as expected
                n = a and self.find(a, notes)
                if a and b and a[0] == b[0]:
                    if abs(b[1] - n[1]) <= self.NUDGE / 2 + 1e-6:
                        (trims if b[2] < n[2] - self.LEN / 2 else rest).append((a, b))
                    elif self.page(self.cell(b[1])) != self.page(self.cell(n[1])) or abs(b[1] - n[1]) > 4 * self.CELL + 1e-6:
                        if n[4]:
                            raise Stop("pressure")           # making it again would lose what was played
                        gone.append(n)
                        adds.append(b)
                    else:
                        moves.append((a, b))
                else:
                    if a and b and n[4]:
                        raise Stop("pressure")
                    gone += [n] if a else []
                    adds += [b] if b else []
            cells = {(n[0], self.cell(n[1])) for n in gone}
            if any((n[0], self.cell(n[1])) in cells and n not in gone for n in notes):
                raise Stop("crowded")                        # another hit would go with it
            for a, _ in trims + moves + rest:
                n = self.find(a, notes)
                self.alone(n[0], self.cell(n[1]), notes, n)
            for pitch, cell in sorted(cells, key=lambda c: (self.page(c[1]), c[0], c[1])):
                self.remove(pitch, cell)
            for a, b in trims:
                self.adjust(self.find(a, self.now(), True), b)
            # Hits moving right go last one first, so none has to pass another that is also moving.
            right = sorted((m for m in moves if m[1][1] > m[0][1]), key=lambda m: -m[0][1])
            left = sorted((m for m in moves if m[1][1] <= m[0][1]), key=lambda m: m[0][1])
            for a, b in right + left:
                notes = self.now()
                n = self.find(a, notes, True)
                if self.clear(n, b, notes):
                    self.alone(n[0], self.cell(b[1]), notes, n)
                    self.adjust(n, b)
                elif n[4]:
                    raise Stop("pressure")
                else:
                    self.remove(n[0], self.cell(n[1]))
                    adds.append(b)
            for b in sorted(adds, key=lambda b: (self.page(self.cell(b[1])), b[0], b[1])):
                self.add(b)
            for a, b in rest:
                self.adjust(self.find(a, self.now(), True), b)
            # A hit on its way to its place may have cut another one short, also one that isn't being edited.
            ours = [self.find(a, notes0) for a, _ in ops if a]
            pads = {n[0] for pair in ops for n in pair if n}
            start = self.steps.start(*self.where)
            for b in [b for _, b in trims + moves] + adds + [n for n in notes0 if n[0] in pads and n not in ours and n[1] > start - 1e-9]:
                self.adjust(self.find(b, self.now(), True), b)
            notes = self.now()
            if any(self.turns(self.find(b, notes, True), b)[2] for _, b in ops if b):
                raise Stop("failed")
            return None
        except Stop as e:
            return e.args[0]

    def clean(self, left):
        for pitch, cell in sorted(left, key=lambda c: (self.page(c[1]), c[0], c[1])):
            self.remove(pitch, cell)

    def copies(self, pitch):
        return pitch in range(36, 52)

    def double(self, track, slot):
        """Move's own Double loop. It copies onto notes that are left from a bar taken away earlier, so those go first.
        It leaves out hits that were recorded a hair before the start, so those are added, where a step can."""
        self.where, self.added, self.missed, steps = (track, slot), 0, 0, self.steps
        def must(why):
            if why:
                raise Stop(why)
        try:
            steps.check(track, slot)
            start, end = steps.whole(track, slot), steps.end(track, slot)
            later = 2 * end - start                          # where it will end
            if end <= start or later > 16 * steps.beats() + 1e-3:
                raise Stop("long")
            early = [x for x in self.now() if self.early(x[1], start)]
            inside = sum(start - 1e-9 <= x[1] < end - 1e-3 for x in self.now())
            left = {(x[0], self.cell(x[1])) for x in self.now() if end - 1e-3 <= x[1] < later}
            if not all(self.copies(p) for p, _ in left):
                raise Stop("failed")
            if any(self.cell(x[1]) in {c for _, c in left} for x in self.now() if x[1] < end - 1e-3):
                raise Stop("crowded")                        # the loop ends within a triplet step, and it has both
            if left:
                must(steps.region(track, slot, start, later))
                self.clean(left)
                must(steps.region(track, slot, start, end))
            steps.shifted(lambda: steps.note(steps.DOUBLE, 100))
            steps.page = None
            if not steps.wait(lambda: abs(steps.end(track, slot) - later) < 1e-3, 1.0):
                raise Stop("failed")
            steps.wait(lambda: sum(x[1] >= end - 1e-3 for x in self.now()) >= inside, 0.5)
            for x in early:
                if not self.copies(x[0]) or x[4] or any(y[0] == x[0] and self.cell(y[1]) == self.cell(end) for y in self.now()):
                    self.missed += 1
                else:
                    self.added += 1
                    self.add([x[0], end, x[2], x[3]])
            return None
        except Stop as e:
            return e.args[0]


class Keys(Editor):
    """The same for a melodic track, where all pitches share the steps. Holding a step takes hold of every note
    that starts in it: arrows, Volume and the wheel change them all by the same amount, and so do Up and Down, by a
    semitone. A pad pressed during the hold adds its pitch to the step, or takes just that one away."""
    UP, DOWN = 55, 54
    SCALES = {                                               # what the pads play "In Key"; others work through the root pads
        "Major": (0, 2, 4, 5, 7, 9, 11), "Minor": (0, 2, 3, 5, 7, 8, 10), "Dorian": (0, 2, 3, 5, 7, 9, 10),
        "Mixolydian": (0, 2, 4, 5, 7, 9, 10), "Lydian": (0, 2, 4, 6, 7, 9, 11), "Phrygian": (0, 1, 3, 5, 7, 8, 10),
        "Locrian": (0, 1, 3, 5, 6, 8, 10), "Harmonic Minor": (0, 2, 3, 5, 7, 8, 11), "Melodic Minor": (0, 2, 3, 5, 7, 9, 11)}

    def __init__(self, steps, notes, halted=lambda: False, memo=None, octave=lambda track: None):
        super().__init__(steps, notes, halted)
        self.memo, self.octave = {} if memo is None else memo, octave   # which pad plays what, as far as it has been seen

    # ---- pads

    def aim(self, pitch):
        """The step takes the pitch that was played last, whatever that is. It is changed afterwards."""

    def forget(self):
        self.memo.clear()

    def pads(self):
        """{pad: pitch}, as far as known. Each press is checked against the note it made, so a wrong guess is caught."""
        s, m = self.steps, self.memo
        b = s.read()
        root, scale = struct.unpack_from("b", b, s.ROOT)[0], b[s.SCALE:s.SCALE + 24].split(b"\0")[0].decode("utf8", "replace")
        now = (self.where[0], root, scale, s.surface.hands())
        if m.get("for") != now:
            m.clear()
            m.update({"for": now, "seen": {}})
        lights = s.surface.pads()
        plain = [c for c in lights if c not in (122, 126)]   # not selected, not sounding
        colours = {c: plain.count(c) for c in set(plain)}
        if len(colours) < 2 or not 0 <= root < 12:
            raise Stop("pads")
        tint = min(colours, key=lambda c: (colours[c], c))   # the root's pads have the track's colour
        ends = [i for i in range(32) if i % 8 in (0, 7)]
        rows = all(lights[i] in (tint, 122, 126) for i in ends) and not any(lights[i] == tint for i in range(32) if i not in ends)
        if "base" not in m:
            guess = self.octave(self.where[0])
            m["base"] = root + 12 * (guess if isinstance(guess, int) and 0 <= guess <= 9 else 2)
        known = {}
        if rows:                                             # a scale of seven: every row is an octave
            for i in range(32):
                degree = 12 if i % 8 == 7 else 0 if i % 8 == 0 else (self.SCALES.get(scale) or [None] * 7)[i % 8]
                if degree is not None:
                    known[68 + i] = m["base"] + 12 * (i // 8) + degree
        else:
            first = next((i for i in range(32) if lights[i] == tint), None)
            if first is None:
                raise Stop("pads")
            known[68 + first] = m["base"]
        known.update(m["seen"])
        return {p: n for p, n in known.items() if 0 <= n <= 127}

    def learn(self, pad, expected, got):
        m = self.memo
        if got != expected:
            m["seen"].clear()
            if (got - expected) % 12 == 0:
                m["base"] += got - expected                  # another octave than thought
        m["seen"][pad] = got

    def choose(self, pitch, avoid=()):
        """The pad nearest to a pitch, and what it plays."""
        pads = self.pads()
        pad = min(pads, key=lambda p: (pads[p] in avoid, abs(pads[p] - pitch), p))
        return pad, pads[pad]

    def pad(self, n):
        self.steps.midi.packet(0x09, 0x90, n, 100)
        try:
            self.nap(0.03)
        finally:
            self.steps.midi.packet(0x08, 0x80, n, 0)
        self.nap(0.02)

    # ---- during a hold; `mine` are the notes it has, as they are now

    @staticmethod
    def locate(want, notes, t=0.002):
        """The notes that are where `want` says, in the same order. None unless all are there."""
        out = []
        for w in want:
            near = [n for n in notes if n[0] == w[0] and abs(n[1] - w[1]) < t and not any(n is o for o in out)]
            if not near:
                return None
            out.append(min(near, key=lambda n: abs(n[1] - w[1])))
        return out

    def expect(self, want, wait=0.4, t=0.002):
        got = self.until(lambda ns: self.locate(want, ns, t), wait)
        if not got:
            raise Stop("failed")
        return got

    def holding(self, cell, work):
        """Hold the step while `work(notes in it)` runs."""
        button, before, began = self.reach(cell), self.now(), self.clock()
        self.steps.midi.packet(0x09, 0x90, button, 100)
        try:
            self.nap(0.08)
            return work([n for n in before if self.cell(n[1]) == cell])
        finally:
            # A short hold with nothing changed is a tap: it would clear the step, or put a note in an empty one.
            if self.clock() - began < 0.75 and self.now_or(before) == before:
                self.nap(0.75 - (self.clock() - began))
            self.steps.midi.packet(0x08, 0x80, button, 0)
            self.nap(0.04)

    def now_or(self, other):
        try:
            return self.now()
        except Stop:
            return other

    def reach(self, cell):
        self.steps.check(*self.where)
        page, button = self.steps.place(cell)
        self.steps.show(page)
        return 16 + button

    def transpose(self, mine, k):
        if not k or not mine:
            return mine
        if not all(0 <= n[0] + k <= 127 for n in mine):
            raise Stop("range")
        key, one = (self.UP, 1) if k > 0 else (self.DOWN, -1)
        moved = lambda by: [[n[0] + by, *n[1:]] for n in mine]

        def tap():
            try:
                self.cc(key, 127)
                self.nap(0.005)
            finally:
                self.cc(key, 0)
            self.nap(0.005)
        tap()                                                # on its own: without a hold it would change the octave
        if not self.until(lambda ns: self.locate(moved(one), ns), 0.4):
            self.forget()
            raise Stop("failed")
        for _ in range(abs(k) - 1):
            tap()
        return self.expect(moved(k))

    def shift(self, mine, dt):
        """Nudge by dt fine steps."""
        if not dt:
            return mine
        was = [n[:2] for n in mine]
        if not self.arrows(dt, lambda: self.until(lambda ns: not self.locate(was, ns, 1e-4), 0.3)):
            raise Stop("failed")
        return self.expect([[n[0], n[1] + dt * self.NUDGE, *n[2:]] for n in mine], t=self.NUDGE / 2)

    def rest(self, mine, goals):
        """Wait for a change of length or velocity to arrive in all of the notes."""
        return self.settle(lambda ns: self.locate(mine, ns), mine, lambda now: all(goal(x) for goal, x in zip(goals, now)))

    def stretch(self, mine, to):
        """Turn the wheel until the first note has the length of `to`; the others change along."""
        return self.resize(mine, lambda m: self.turns(m[0], to)[2],
                           lambda m, dl: self.rest(m, [self.longer(n, dl) if dl else lambda x: False for n in m]))

    def play(self, mine, to):
        """Turn Volume until the first note has this velocity."""
        dv = self.turns(mine[0], [*mine[0][:3], to])[1]
        if dv:
            self.turn(self.VOLUME, dv)
            mine = self.rest(mine, [self.louder(n, dv) for n in mine])
        return mine

    def bring(self, mine, to):
        """Take the held notes to time, pitch, length and velocity of `to`, given for the first of them."""
        dt = self.turns(mine[0], to)[0]
        if any(self.over(n, dt) for n in mine):
            mine = self.stretch(mine, to)
            if any(self.over(n, dt) for n in mine):
                raise Stop("failed")
        mine = self.shift(mine, dt)
        mine = self.transpose(mine, to[0] - mine[0][0])
        return self.play(self.stretch(mine, to), to[3])

    def press(self, pad, plays, before):
        """Press a pad during a hold. Returns the note it added, or None if it took one away."""
        self.pad(pad)
        def look(ns):
            if len(ns) > len(before):
                new = [n for n in ns if not any(n[0] == o[0] and abs(n[1] - o[1]) < 0.002 for o in before)]
                return new if len(new) == 1 else None
            return "gone" if len(ns) < len(before) else None
        got = self.until(look, 0.4)
        if not got:
            raise Stop("failed")
        if got == "gone":
            return None
        self.learn(pad, plays, got[0][0])
        return got[0]

    # ---- what can be done to a step

    def wipe(self, cell):
        """Tap the step: all of its notes go."""
        self.steps.note(self.reach(cell), 100)
        if not self.until(lambda ns: not any(self.cell(n[1]) == cell for n in ns)):
            raise Stop("failed")

    def drop(self, cell, gone):
        """Take some of a step's notes away."""
        self.sure(cell)
        def work(mine):
            for g in gone:
                for attempt in range(3):
                    at = next(n for n in mine if n[0] == g[0])
                    pad, plays = self.choose(g[0])
                    k = plays - g[0]
                    mine = self.transpose(mine, k)
                    target = next(n for n in mine if n[0] == plays)
                    if self.press(pad, plays, self.now()) is None:
                        mine = self.expect([n for n in mine if n is not target])
                        mine = self.transpose(mine, -k)
                        break
                    self.pad(pad)                            # it played another pitch: take that away again
                    mine = self.transpose(self.expect(mine), -k)
                else:
                    raise Stop("failed")
        self.holding(cell, work)

    def add(self, b):
        cell, notes = self.cell(b[1]), self.now()
        there = [n for n in notes if self.cell(n[1]) == cell]
        if not there:
            self.create(cell, b)
        elif self.alike(there, b):
            self.join(cell, b)
        else:
            spare = self.spare(b, notes)
            if spare is None:
                raise Stop("crowded")
            self.create(spare, b)

    def alike(self, there, b):
        """A pad pressed in a step that has notes copies their time, length and velocity."""
        return all(abs(n[1] - b[1]) < self.NUDGE / 2 + 5e-5 and abs(n[2] - b[2]) < 0.0126 and abs(n[3] - b[3]) < 0.51 for n in there)

    def empty(self, notes):
        """The steps in the loop that have no notes."""
        start, end = self.steps.start(*self.where), self.steps.end(*self.where)
        whole = range(int(math.ceil((start - 1e-3) * self.steps.rate)), int(math.floor((end + 1e-3) * self.steps.rate)))
        return set(whole) - {self.cell(n[1]) for n in notes}

    def spare(self, b, notes):
        """An empty step near b's to make it in, with a free way to its place."""
        cell = self.cell(b[1])
        for c in sorted(self.empty(notes).intersection(self.steps.beside(cell)), key=lambda c: (abs(c - cell), c)):
            if 0 < abs(c - cell) <= 8 and self.clear([b[0], c * self.CELL, self.CELL], b, notes):
                return c
        return None

    def fresh(self, cell, pitch):
        """During a hold of an empty step: a new note as near to the pitch as the pads allow."""
        before = self.now()
        held = {n[0] for n in self.sounding(cell, before)}
        if not self.memo.get("seen"):                        # nor that note in another octave, as long as that isn't sure
            held = {p for p in range(128) if p % 12 in {h % 12 for h in held}}
        pad, plays = self.choose(pitch, held)                # not a pitch that is sounding there: it would be cut
        new = self.press(pad, plays, before)
        if not new:
            raise Stop("failed")
        return new

    def sounding(self, cell, notes):
        return [n for n in notes if n[1] < (cell + 1) * self.CELL and n[1] + n[2] > cell * self.CELL]

    def create(self, cell, b):
        """Make b, starting from an empty step. That takes two holds: in the one that adds the note it doesn't count
        as held yet, and arrows would show another bar."""
        self.adjust([(self.holding(cell, lambda mine: self.fresh(cell, b[0])), b)])

    def sure(self, cell):
        """In a chord, a pad that plays another octave than thought could take the wrong note away. So before the
        first press there, see on an empty step which octave the pads are in."""
        self.pads()
        if self.memo["seen"]:
            return
        notes = self.now()
        empty = self.empty(notes)
        if not empty:
            raise Stop("crowded")
        c = min(empty.intersection(self.steps.beside(cell)) or empty, key=lambda c: (len(self.sounding(c, notes)), abs(c - cell)))
        self.holding(c, lambda mine: self.fresh(c, 60))
        self.wipe(c)

    def join(self, cell, b):
        """Add b to a step whose notes have the same time, length and velocity."""
        self.sure(cell)
        def work(mine):
            for attempt in range(3):
                pad, plays = self.choose(b[0])
                k = plays - b[0]
                mine = self.transpose(mine, k)
                new = self.press(pad, plays, self.now())
                if new is None:
                    raise Stop("failed")
                if new[0] == plays:
                    self.transpose([*self.expect(mine), new], -k)
                    return
                self.pad(pad)
                mine = self.transpose(self.expect(mine), -k)
            raise Stop("failed")
        self.holding(cell, work)

    def shape(self, n, b):
        return (b[0] - n[0], *self.turns(n, b))

    def adjust(self, pairs):
        """Change all notes of one step by the same amount."""
        cell = self.cell(pairs[0][0][1])
        for _ in range(3):
            pairs = [(self.find(n, self.now(), True), b) for n, b in pairs]
            if not any(self.shape(*pairs[0])):
                return
            self.holding(self.cell(pairs[0][0][1]), lambda mine: self.bring([n for n, _ in pairs], pairs[0][1]))
            pairs = [(self.find(b, self.now(), True), b) for _, b in pairs]

    def plan(self, notes, ops):
        """Splits the change into notes to take away, steps to change as a whole, and notes to make (again)."""
        pairs = [(self.find(a, notes) if a else None, b) for a, b in ops]
        gone, adds, whole = [], [b for n, b in pairs if not n], []
        for cell in sorted({self.cell(n[1]) for n, _ in pairs if n}):
            here = [n for n in notes if self.cell(n[1]) == cell]
            if len({n[0] for n in here}) < len(here):
                raise Stop("crowded")                        # a pitch twice in one step: a pad can't tell them apart
            mine = [(n, b) for n, b in pairs if n and self.cell(n[1]) == cell]
            stay = [(n, b) for n, b in mine if b]
            gone += [n for n, b in mine if not b]
            if stay and len(mine) == len(here) and len({self.shape(n, b) for n, b in stay}) == 1 and all(
                    abs(b[1] - n[1]) <= 4 * self.CELL + 1e-6 and self.page(self.cell(b[1])) == self.page(cell) and self.clear(n, b, [x for x in notes if x not in here])
                    for n, b in stay):
                whole.append(stay)
                continue
            for n, b in stay:
                if n[4]:
                    raise Stop("pressure")                   # making it again would lose what was played
                gone.append(n)
                adds.append(b)
        # A step's notes may only arrive where nothing is waiting to leave: from then on they'd be held together.
        order = []
        while whole:
            free = next((g for g in whole if not any(o is not g and self.cell(o[0][0][1]) == self.cell(g[0][1][1]) for o in whole)), None)
            if free is None:
                free = whole[0]
                if any(n[4] for n, _ in free):
                    raise Stop("pressure")
                gone += [n for n, _ in free]
                adds += [b for _, b in free]
            else:
                order.append(free)
            whole.remove(free)
        return gone, order, adds

    def apply(self, track, slot, ops):
        """Returns None, or the problem that stopped it."""
        self.where = (track, slot)
        try:
            ops = self.begin(ops)
            notes = self.now()
            self.within([self.find(a, notes) for a, _ in ops if a] + [b for _, b in ops if b])
            if any(b and not 0 <= b[0] <= 127 for _, b in ops):
                raise Stop("range")
            ops = self.fit(ops)
            touched = [self.find(a, notes) for a, _ in ops if a]
            want = [n for n in notes if n not in touched] + [[*b[:4], False] for _, b in ops if b]
            gone, whole, adds = self.plan(notes, ops)
            self.pads()                                      # stops here if the pads can't be read
            # Nothing is touched unless every note that needs a spare step has one.
            for b in adds:
                near = [n for n in want if self.cell(n[1]) == self.cell(b[1]) and n[0] != b[0]]
                if near and not self.alike(near, b) and self.spare(b, [n for n in want if n[:4] != b[:4]]) is None:
                    raise Stop("crowded")
            for cell in sorted({self.cell(n[1]) for n in gone}):
                out = [n for n in gone if self.cell(n[1]) == cell]
                if len(out) == sum(self.cell(n[1]) == cell for n in notes):
                    self.wipe(cell)
                else:
                    self.drop(cell, out)
            for pairs in whole:
                self.adjust(pairs)
            for b in sorted(adds, key=lambda b: (self.page(self.cell(b[1])), b[1], b[0])):
                self.add(b)
            self.mend(want)
            return None
        except Stop as e:
            return e.args[0]

    def mend(self, want):
        """A note on its way to its place can have cut another one short. Then see that all is as it should be."""
        start = self.steps.start(*self.where)
        for w in want:
            n = self.find(w, self.now(), True)
            if self.turns(n, w)[2] and n[1] > start - 1e-9:
                if sum(self.cell(x[1]) == self.cell(n[1]) for x in self.now()) == 1:
                    self.adjust([(n, w)])
                elif n[4]:
                    raise Stop("failed")
                else:
                    self.drop(self.cell(n[1]), [n])
                    self.add(w)
        notes = self.now()
        ok = len(notes) == len(want) and all(not self.turns(n, w)[2] and abs(n[3] - w[3]) < 1.1 for w in want for n in [self.find(w, notes, True)])
        if not ok:
            raise Stop("failed")

    # ---- for double()

    def clean(self, left):
        for cell in sorted({c for _, c in left}):
            self.wipe(cell)

    def copies(self, pitch):
        return 0 <= pitch <= 127


class Presser(threading.Thread):
    """Does the button presses, one job after another, while the main loop keeps reporting."""
    panel = None

    def __init__(self, midi, tracks=None, playing=None):
        super().__init__(daemon=True)
        self.panel = Panel(midi, tracks, playing) if tracks else None
        self.taken, self.refused = [], {}                    # what Move's Undo would take back, latest last
        self.midi, self.jobs, self.done, self.halt, self.working = midi, queue.Queue(), {}, threading.Event(), False
        self.link, self.doubled, self.arrived, self.memo = Link(), None, False, {}
        self.start()

    @property
    def busy(self):
        return self.working or not self.jobs.empty()

    def editor(self, steps, track):
        if steps.drums(track):
            return Editor(steps, self.link.read, self.halt.is_set)
        return Keys(steps, self.link.read, self.halt.is_set, self.memo, octave)

    def act(self, p):
        act, at, hands = p["act"], (p["track"], p["slot"]), self.panel.surface.hands()
        undoes = act in ("undelete", "unpaste")
        if undoes and self.taken[-1:] != [(act, at, hands)]:
            return "changed"                                 # Undo would take back something else
        why = self.panel.do(act, *at, p.get("set"), p.get("from"))
        if undoes or act in ("delete", "paste", "open"):
            self.doubled = None
            if why or act == "open":
                self.taken = []
            elif undoes:
                self.taken.pop()
            else:
                self.taken.append(("un" + act, at, hands))
        if act in ("paste", "unpaste") and not why and Tracks.current(self.panel.read(), at[0]) == at[1]:
            self.arrived = True                              # the clip being played has other notes now
        if act == "open" and not why:
            self.memo.clear()
            self.arrived = True
        return why

    def do(self, p):
        steps, at = Steps(self.midi), (p["track"], p["slot"])
        steps.tracks = self.panel and self.panel.tracks
        self.taken = []
        why = self.change(steps, at, p)
        if why in ("pad", "bar", "failed", "changed"):       # because the clip has stopped or the view has changed?
            why = steps.problem(*at) or why
        return why

    def change(self, steps, at, p):
        if "ops" in p:
            self.doubled, e = None, self.editor(steps, at[0])
            why = e.apply(*at, p["ops"])
            self.arrived |= e.made                           # a clip that has just been made: no need to doubt it
            return why
        if steps.vacant(*at):
            return "gone"
        # Taking a Double loop back with Undo is only right if nothing has happened since.
        doubled, self.doubled = self.doubled, None
        if "double" in p:
            e = self.editor(steps, at[0])
            why = e.double(*at)
            self.missed = e.missed
            self.doubled = None if why else (at, steps.surface.hands(), e.added)
            return why
        if "undouble" in p:
            if doubled and doubled[:2] == (at, steps.surface.hands()):
                return steps.undouble(*at, p["undouble"], doubled[2])
            return steps.region(*at, steps.start(*at), p["undouble"])
        if "dup" in p:
            why, self.slot = steps.duplicate(*at)
            self.arrived = not why
            return why
        if "loop" in p:
            return steps.region(*at, *p["loop"])
        return steps.press(*at, p["hits"]) if steps.drums(at[0]) else "failed"

    def run(self):
        while not self.halt.is_set():
            p = self.jobs.get()
            if p is None:
                return
            self.working, self.slot, self.missed = True, None, 0
            try:
                why = self.act(p) if "act" in p else self.do(p)
            except Exception:
                why = "failed"
            last = p["id"]
            if why and "act" in p:                           # nothing builds on these
                self.refused, why = dict([*self.refused.items()][-7:] + [(last, why)]), None
            while why:                                       # later jobs built on this one
                try:
                    q = self.jobs.get_nowait()
                except queue.Empty:
                    break
                if q is None:
                    self.halt.set()
                else:
                    last = q["id"]
            time.sleep(0.06)                                 # let the last change come through first
            self.done, self.working = {"id": last, "problem": why, "slot": self.slot, "missed": self.missed, "refused": self.refused}, False

    def close(self):
        self.halt.set()
        self.jobs.put(None)
        self.join(3)


def octave(track):
    """The octave a track's pads were in when Move last saved the set."""
    try:
        with open(ACTIVE_SET) as f:
            base = os.path.join(SETS, os.path.basename(f.readline().strip()))
        for name in os.listdir(base):
            p = os.path.join(base, name, "Song.abl")
            if os.path.exists(p):
                with open(p) as f:
                    return json.load(f)["tracks"][track].get("uiOctaveIndex")
    except (OSError, ValueError, LookupError):
        pass


def say(**kw):
    os.write(1, (json.dumps(kw) + "\n").encode())


def main():
    def leave(*_):
        raise SystemExit
    for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(s, leave)
    try:
        with open(VERSION) as f:
            version = f.read().strip()
    except OSError:
        version = "unknown"
    if not version.startswith(SUPPORTED):
        return say(error="Live needs Schwung 1.12, but the Move has %s. The beat position may have moved." % version)
    with open(OVERLAY, "rb") as f:
        shm = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ)
    clock, midi, buf = Clock(), None, b""
    heard = said = polled = linked = 0.0
    watch, ready, done, presser = None, None, {}, None
    saved, looked, link = None, -1.0, Link()
    tracks, surface, started = Tracks(), Surface(), False
    heard = time.monotonic()
    try:
        while True:
            if select.select([0], [], [], 0.008)[0]:
                chunk = os.read(0, 65536)
                if not chunk:
                    return
                heard, buf = time.monotonic(), buf + chunk
                *lines, buf = buf.split(b"\n")
                for line in lines:
                    msg = json.loads(line or b"{}")
                    if (msg.get("watch") or "press" in msg) and not midi:
                        midi = Testd()
                        steps = Steps(midi)
                        steps.tracks = tracks
                    if "watch" in msg:
                        watch, polled = msg["watch"], 0.0
                    if "press" in msg:
                        presser = presser or Presser(midi, tracks, lambda: shm[PLAYING] == 1)
                        presser.jobs.put(msg["press"])
            now = time.monotonic()
            if now - heard > SILENCE:
                return
            playing = shm[PLAYING] == 1
            started |= clock.update(playing, struct.unpack_from("<I", shm, PULSES)[0], now)
            if presser and presser.done:
                done = presser.done
            if presser and presser.arrived:
                presser.arrived, link.trust = False, now + 1
            if midi and now - polled > 0.15 and not (presser and presser.busy):
                polled = now
                ready = steps.problem(watch["track"], watch["slot"]) if watch else None
            if now - looked > 0.5:
                was, saved, looked = saved, saved_version(), now
                if was and saved and was.split(":")[0] != saved.split(":")[0]:
                    tracks.forget()                          # another set
            if now - linked > 0.02:
                linked, b = now, Steps._read()
                tracks.update(b, playing, started, clock.beat(now), surface.pads())
                tracks.follow(b, clock.beat(now), surface.steps(), surface.first_bar())
                started = False
                clip = link.poll(now, saved and saved.split(":")[0])
                if clip:
                    say(clip=clip)
            if now - said > 0.04:
                said = now
                b, info = clock.beat(now), Steps._read()
                say(playing=playing, beat=b, bps=1 / (clock.period * 24), steps=(ready or "ok") if watch else None, done=done, saved=saved, link=link.ok, filled=Steps.filled(info), meter=Steps.meter(info), grid=Steps.grid(info),
                    track=struct.unpack_from("b", info, Steps.SELECTED)[0], now=tracks.now, next=tracks.next, empty=tracks.empty, since=[round(x, 3) for x in tracks.since])
    except Exception as e:
        say(error=str(e))
    finally:
        try:
            if presser:
                presser.close()                              # lets go of anything it is holding
        finally:
            if midi:
                midi.close()


if __name__ == "__main__":
    main()
