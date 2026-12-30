# move-browser-editor

Edit Ableton Move clips in a browser. Runs on this computer.

Start: double-click `run.command`, or run `python3 server.py` and open http://localhost:8765.
Needs Python 3.9+ on this computer and Schwung 1.12 on the Move.

It reaches the Move over SSH, under the name `movedevice`. Schwung's
[desktop installer](https://github.com/charlesvestal/schwung-installer) sets that up, so there is nothing to do. If the editor can't reach the Move later, its address may have changed since then:
start with `python3 server.py --host move.local`.

Schwung's command-line script doesn't set that name up. After installing with it, start with
`python3 server.py --host ableton@move.local`.

**The set that is open on the Move is live.** What you change here happens on the Move, and what you change or record
there shows up here. The text next to the buttons says "Live both ways", or what is in the way.

**Clips, playing and sets**

- A pulsing border marks each clip that plays, a blinking dashed one a clip that is about to start or stop. The white
  outline is the clip shown below.
- Click a clip to launch it. The Move does it, at the next bar. While the Move is stopped, launching a clip starts it, as
  it does there. A clip that plays already is only shown, not started over. Shift-click shows any clip without launching
  it, but it can only be edited while it is the one its track plays.
- Click an empty slot to stop its track at the next bar and make a new clip there. The first note makes the clip, one bar
  long, and as on the Move it plays at once: it cuts off the old clip if that is still playing, and starts the Move if it
  was stopped. Undo of that note takes the clip away again. Making a clip needs Editor Link. Shift-click on an empty slot
  only stops the track, and the editor stays on the clip it shows. Slots on audio tracks can only be used to stop them.
- A clip that is about to stop or be replaced can't be edited in its last bar: a step pressed just after the bar line
  would make a new clip in the other slot. Click the clip to keep it playing.
- To copy a clip, click ⧉ on it and then the slot to put it in (Esc cancels), or press Cmd+C and, in another slot, Cmd+V.
  The Move does it with its Copy button, in about half a second: what was in that slot is replaced, and nothing starts or
  stops, except that a clip pasted in the slot you have just picked plays from the next bar if its track hadn't stopped yet.
  Works between drum and melodic tracks too; the notes keep their pitch. What is pasted is the clip as it is at that
  moment, also if it was changed after Cmd+C. Undo brings back what was there, as long as nothing else was changed since.
  Audio clips only go to audio tracks. Pasting notes there makes the Move bounce them to a new sample, so that is left to
  the Move itself. Copying works within the open set only.
- × on a clip deletes it, like Delete and its pad on the Move, and its slot is ready for a new one. Undo brings it back, as long as nothing else was changed
  since. To only empty a clip, select all its notes (Cmd+A) and press Delete.
- The number above each column launches its clips together, on every track, as the Move does it: at the next bar, and tracks
  without a clip there stop. Shift-click leaves those playing.
- ▶ and ■, or Space, start and stop the Move.
- Click a set in the list to open it on the Move, which stops nothing by itself: playback goes on with the new set. If you
  open one on the Move, the editor follows. ✎ renames a set. Sets synced with Ableton Cloud can't be renamed here.
- The map above the list is the Set Overview, with each set's colour. Click a pad to open its set, or search by name.
- ⧉ next to a set duplicates it to the next free pad. × deletes it from the Move, after making a backup of it in
  `backups/<set id>/` on this computer. The open set and sets synced with Ableton Cloud can't be deleted here.

**Tracks and song**

- Next to each track are its mute, solo and volume. A double-click on the volume sets it to 0 dB.
- Tempo, key, scale and groove can be changed at the top.
- **Behind** shows the notes of another track's clip in grey behind the one you edit.

**Drum pads**

- Click a pad's name to hear it. **M** mutes the pad, **S** leaves only that one on; click it again to bring back the pads
  that were on before.

**Editing**

- The Move has to be in step view, on the clip shown here (a click on it does that), and not recording.
- **Grid** follows the Move's own Step Grid (Shift + step 3 there), all six of them: 1/8T, 1/16, 1/16T, 1/32, 1/32T and
  1/64. A new note is one step long. With Editor Link you can draw on another grid here; the Move's stays as it is. A
  grid that doesn't divide a bar evenly, such as 1/8T in 7/8, can't be used live.
- Edits are made with the Move's own pads, steps, arrows, Volume, wheel and buttons, so its Undo works too. Before each
  press the editor checks on the Move's lights which pad and bar are showing, and stops if it can't tell. The presses make
  no sound themselves: pads are only pressed with Shift or Delete held.
- − and + remove or add a bar at the end. A removed bar keeps its notes, and they come back with the bar.
- **Double loop** repeats the clip after itself, up to 16 bars. Notes left in a removed bar are cleared first, so they
  don't end up under the copy, and stay cleared. Undo straight afterwards takes the copy back exactly; later, it goes back
  to the old length.
- **Duplicate clip** copies the clip to the next empty slot. The Move and the editor both go to the copy. To take it
  back, press Undo on the Move, then click a clip.
- Point at a line in the velocity lane to see which notes it belongs to: they light up in the grid, and their names and
  velocity show on the left. Dragging there changes all the lit notes. To change just one of several that start together,
  select it first.
- With several notes selected, drag any of them in the velocity lane to make them all louder or softer together. They are
  multiplied by the same amount, so accents stay in proportion; the left shows by how much. Notes stop at 1 and 127, and
  while you are still dragging they come back from there as they were. Escape takes the selection away.
- **Scale lock** (melodic clips) shows only the notes of the set's scale, and new notes can only go there. Dragging or the
  up and down arrows move notes by steps of the scale, so a chord stays in it; Shift + arrow is an octave. Notes outside the
  scale that a clip already has keep a row of their own, in a dimmer grey; moved up or down they join the scale. Click it
  again to show all notes. The browser remembers the choice.
- Melodic clips work the same way, with Editor Link loaded. Notes can be in any octave and outside the scale; the octave
  the pads are set to stays as it is. A note that differs from the others in its step (time, length or velocity) is
  made in an empty step nearby and moved into place, so the bar needs one empty step for that. Works with the pads
  set to In Key or Chromatic. Tried in scales of five, seven and ten notes.
- A note can't reach past the end of the clip: the Move would split it. There it can come out up to 1/40 beat short.
- Notes before or after the loop are shown but can't be changed: a press on a step out there would make the loop longer.
  **Loop from bar** moves the loop and keeps its length. **Bars** takes any length in 1/16 steps, such as 1.5.
- **Copy notes**: select some and press Cmd+C. Then point at a step, in the same or another clip, and press Cmd+V. Hits of
  one pad can go to another pad that way. In an empty slot this makes a new clip, as long as the notes need. Cmd+D repeats
  the selected notes right after themselves. Recorded pressure and bend are not copied.
- **Note tools** work on the selected notes, or on all in the loop if none are: quantize (with an amount), humanize, reverse,
  half and double time, and a velocity ramp. For drum clips they also fill one pad with a pattern: a hit every few steps, a
  number of hits spread evenly, or a roll at the end.
- The lane at the bottom shows velocity, or the recorded pressure, pitch bend or automation of the clip. Only velocity can
  be changed here.
- Plain hits and notes go in and out almost at once: 16 kicks over four bars take about half a second, starting with the bar
  that plays. Velocities change together, up to 16 steps at a time. Notes that get a time or length of their own take
  longer, as the Move's buttons are pressed for each: up to a second a note. The line below the clip shows how far it is, and **Stop** leaves it there. Undo of a
  larger change uses the Move's own Undo, so it is exact, as long as nothing was changed on the Move itself since.
- The note tools can move notes with recorded pressure or bend only by making them again without it. They say so when that
  happens, and Undo brings it back.
- **MIDI file** exports the clip, or imports a part of a file as a new clip in the next empty slot. Drum tracks take the
  notes 36 to 51, the 16 pads. What had to be left out is listed.
- In a crowded melodic clip some of these can't be done live, for lack of an empty step to make notes in. Then nothing is
  changed.
- Any time signature works. It is set on the Move, in Workflow Settings (Shift + step 3), and the editor follows. Clips
  made before keep their length, so they may not be whole bars in the new one. Tried in 3/4, 5/4, 6/8, 7/8 and 11/8,
  also with triplet grids.
- Can't be changed live, so only shown: clips whose loop doesn't start on one of the Move's steps, audio clips.
- A note played right on the first beat is sometimes recorded a hair before the loop starts. The Move's steps can't reach
  such a note, so it can't be changed here, only deleted together with everything else on its drum pad. Double loop adds
  its copy, unless that pad or pitch has another on that step.
- The Move's own limits: two hits on one pad within the same step can only be deleted together (a finer step grid may put
  them in steps of their own), and a hit with recorded pressure can't be moved to another pad, past another hit or more
  than four steps away. On melodic tracks the same pitch twice in one step can't be changed, and a note with recorded
  pressure or bend only together with the rest of its step.

**A set that can't be opened on the Move** (without a live connection) is edited as a file: **Save to Move** writes it, after copying the current version to
`backups/<set id>/`. "Restore backup" goes back. A save is refused if the clips you edited also changed on the Move.
Pressure, pitch bend and clip automation are preserved.

**Editor Link** (`module/`) is a small Schwung effect, loaded in a Master FX slot of the set. It only reads, leaves the
sound alone, and works with Schwung 1.12.0 only. Without it, only adding and removing drum hits is live, and changes made on
the Move show up when it saves, about 10 seconds later.

To install it (a built copy is included, so there is nothing to compile):

1. Check that the Move has Schwung 1.12.0. On any other version Editor Link does nothing.
2. In this folder, copy it to the Move. If you start the editor with `--host`, use that name instead of `movedevice`:

   ```bash
   scp -r module/editor-link movedevice:/data/UserData/schwung/modules/audio_fx/
   ```

3. On the Move, open the set you want to edit and hold **Shift + Volume + Menu** to open Schwung's Master FX. If it was
   open already, leave it and open it again: the list of effects is only read then. No restart is needed.
4. Go to an empty **FX** slot (not Send A or Send B) and choose **Editor Link**. It has no settings.
5. Leave the Schwung screen, reload the editor and click a clip. It should say "Live both ways".

Copying is needed once. Steps 3 and 4 are needed once in each set you want to edit. To copy a newer version over it later,
first take Editor Link out of its slot in the open set.

To build it yourself: `ZIG=/path/to/zig module/build.sh`.

Files: `server.py` (web server, SSH, backups), `device.py` (runs on the Move per request), `live.py` (runs on the Move
while the editor is open: `Steps`, `Editor` and `Keys` edit notes, `Panel` launches clips and opens sets), `song.py`
(Song.abl edits), `static/` (interface). `notes.js` in it has the note
tools. Tests: `python3 -m unittest` and `node --test test_notes.js`. GitHub runs them on every pull request.
