# Rivian lane centering

The driving model plans a path that tends to follow wherever the truck already is in its lane, so
a truck that starts off to one side can stay there. Lane centering closes that loop. It reads the
two lane lines the model sees, works out how far the truck sits from the middle between them, and
adds a small steering correction toward the middle. It is ported from AdventurePilot, where
RivPilot's earlier builds ran it. It runs on a Rivian only, and only where it has been turned on:
the switch is off until you turn it on while parked. Other cars never run it.

It is a correction, not a second steering system. It is added to the model's steering request
before every limit: the planner's lateral jerk and lateral acceleration limits, the car port's own
angle limits and the panda safety checks all bound the sum exactly as they bound the model's
request alone. The correction itself is capped as well. It treats both sides the same: a truck
sitting left is steered right by the same amount a truck sitting right is steered left, and there
is no fixed trim.

## When it acts

Both lines must be clearly seen and the lane must be an ordinary width. It then acts only above a
low speed and only outside a small deadband around the middle. It steps aside, releasing what it
was adding over a fraction of a second, when:

- a turn signal is on or a lane change is under way
- you are steering, and for a full second after you let go, whatever else on this list is true at
  the time. The part of RivPilot that steers also waits that second whenever it starts, including a
  restart in the middle of a drive: it cannot know when you last steered
- either line is faint or uncertain, or the lane is unusually narrow or wide
- the model's own measure of how sure it is of its path cannot be read
- steering assist is not active, or the model's output is not valid
- a steering maneuver test is running

Two more cases are not a fade. Lane centering is added only to a steering request the driving model's
process has said holds nothing of Blendful. On any other request it adds nothing and drops what it was
adding at once. The same happens when the two settings stop selecting lane centering in any way but
lane centering plainly turned off with Blendful off: both read as on, Blendful on, or a setting that
cannot be read. Only your own plain choice to turn it off is eased out. The steering this leaves
still passes through the same limits as any other change. See
[Lane centering and Blendful](#lane-centering-and-blendful).

With One-Line Mode off, one line going faint is on that list like anything else: what was being
added fades out whichever way it points, inside the cap described below. With One-Line Mode on,
that mode takes over instead, and has stricter rules of its own.

On a straight road, when the model is confident and has moved well away from the middle, lane
centering progressively gives way to it, on the view that a large confident departure is
deliberate. A curve is the exception: there the model is given no say, whatever Let the Model Sit
Off Center is set to, because a model well off the middle in a bend is usually cutting the corner.
Centering keeps working there with a tighter cap instead: a sideways push of at most 0.4 m/s².

That cap is on the correction actually being added, not only on what it is building toward. A
correction built up on a straight drops inside it on the first frame of a curve. The cap is lifted
only while both lines are trusted and measure the lane as straight, so it also holds in One-Line
Mode and while a correction is being released, where the bend of the lane is not measured. A drop
this causes goes through the same steering limits as everything else, so the wheel still moves
smoothly.

## Lane centering and Blendful

Blendful is a separate, optional feature of the downloadable driving models. It also nudges the
steering request toward the middle of the lane, but inside the model's process, before lane
centering sees the request. With both running, the two corrections would be added together in the
same steering frame. On a Rivian that never happens:

- **One at a time.** A feature runs only when it is stored on and the other is stored off. With
  both stored on, or with a setting that cannot be read, neither runs and the truck steers on the
  model's request alone. Nothing picks one for you and nothing rewrites either setting. The two
  are read as one pair, as they were stored at one moment: while they are read, the settings store
  is held so that no change to either can land in between, whatever is making it: a screen,
  Sunnylink, a backup being put back, or anything else that saves a setting. Read one after the
  other without that, a pair could hold one setting from before a change and the other from after
  it, and select a feature that was never chosen. Steering never waits for the store. If a setting
  is being saved at the moment the pair is wanted, the pair read last stays in use and the store is
  asked again on every steering frame. That lasts a second from the first time the store was
  found busy, or as many steering frames as fit in a second, whichever ends first, and being busy
  again does not start the wait over. After that neither feature runs until a pair is read. The
  second is counted on the steering loop's own clock. On the road that is a clock that only runs
  forward, so a loop that stalls does not stretch the wait. In a replay it is the time recorded
  with each frame, so the wait is the same however fast the replay runs. The same goes for how
  often the pair is read again, every three seconds: on the road that is counted on the running
  clock, and in a replay on the recorded time, so a replay reads its settings at the same frames
  however fast it runs.
- **Only a plain on or off counts.** A setting is on when its stored value is exactly `1` and off
  when it is exactly `0`. A value that is empty, holds anything else, or cannot be read is neither,
  and is never taken for a default or for off: neither feature runs. Only a save in progress is
  waited out as above. A store that cannot be read is an answer at once. A setting that was never
  stored counts as off, lane centering and Blendful alike, and only when the stored values
  themselves could be opened and that setting is simply not among them.
- **On only where it was turned on.** Lane centering runs only where its stored value is exactly
  on, and the only things that store that are a settings screen, Sunnylink and a backup being put
  back, each of which checks that the truck is parked. No default turns it on: where no value is
  stored it is off, and that does not depend on what any build declares as its default. A stored
  value can go missing without anyone choosing that. A build that does not have the setting
  deletes it when it starts, so an update from such a build, or going back to one and forward
  again, leaves nothing stored. RivPilot then starts with lane centering off and stores off, with
  the archive of earlier settings left unread, and it stays off until you turn it on again while
  parked. An empty value, which a write cut short can leave, is stored as off at the next start
  too. Any other value that is not a plain on or off is left as it is: neither feature runs, both
  screens show lane centering off, and turning it on while parked stores a plain on. Choosing the
  setting is not the same as steering with it: everything under [When it acts](#when-it-acts)
  still decides, frame by frame, whether anything is added.
- **Chosen while parked.** On a Rivian both switches can be changed only while parked. A switch that
  is on can always be turned off. One that is off can be turned on only while the other is off: turn
  the other off first. This holds on both device screens and for Sunnylink, which refuses a remote
  change that would leave both on and saves nothing from that request. A screen and Sunnylink take
  turns at it: whichever turns one on reads the other setting and stores its own in one step that
  nothing else can get between, so two changes made at the same moment cannot both go through.
  That step is the only time a screen stores either setting: a switch does not write its value a
  second time after the press, so a remote change that lands right behind a press is not undone.
  Off here means stored as exactly off: beside a value that is unreadable or anything else,
  nothing is turned on. Turning either off is never held up or refused for the other's sake,
  whatever model is selected, so both on can always be cleared from a screen or from Sunnylink.
- **Stored, then shown.** A press is stored away from the screen's drawing, one press at a time in
  the order they were made, so the screen keeps responding while a setting waits its turn or for
  the disk. Right before a screen stores either setting it checks again that the truck is parked:
  by the stored parked flag reading exactly on, and by a device state that arrived within the last
  two seconds and is valid. Without both, nothing is stored. That check is the last thing before
  the write, for a screen and for Sunnylink alike. Whatever a change has to wait for, its turn or
  the other setting being read while something else is saved, comes before it, and the check
  itself waits for nothing, so a drive that starts during any of that wait is seen. Every change
  is read back from the store afterwards, and only the stored value itself counts: a setting that
  was never stored is not taken for its default here. That leaves three outcomes. Read back as
  written, it is saved. Not there, it is not saved. And where it was handed to the store and
  could not be read back, because the store stayed busy, it is called neither. A switch shows
  what is stored as soon as that can be read, so a change that did not land is not shown and one
  that did is. Sunnylink reports a setting as saved only once it has been read back, says so when
  one could not be confirmed, and tells the page to look again whenever anything was or may have
  been changed. A request it could not store in full says which settings were saved and which
  were not.
- **The same for lane centering's own settings.** Everything on the Customize Lane Centering
  screen (position in the lane, how far the model may sit off center, strength, tolerance, and
  One-Line Mode with its two distances) is stored the same way. The screen locks those controls
  as soon as the device says a drive has started, without waiting to see the ignition, and
  whenever it has no valid device state from the last two seconds to go by. A touch is stored
  away from the screen's drawing, the parked check with the stored parked flag is the last thing
  before the write, and the value is read back. A control shows what is stored, so a change
  that did not land is not shown, and one made from Sunnylink while the screen is open is, and
  is what the next touch steps from. Sunnylink, and a backup being put back, report each of
  these settings as saved only once it has been read back: one that could not be stored stops
  the request there and is named, with what was saved before it, and one that could not be
  read back is called neither saved nor not saved. That holds on every car.
- **The same parked evidence for every writer of them.** Sunnylink and a backup being put back
  store these settings only on what the screen needs: a valid device state of their own, no
  more than two seconds old, that says no drive has started. The stored parked flag still reads
  parked at the start of a drive, so it is not enough on its own. Without that evidence a
  request that names one of them is refused whole, and it is asked again right before each
  write. A value that is not a finite number is stored by nobody. The screen shows the value
  lane centering uses for what is stored: its default when that is no number, and the end of
  its range when it lies outside it.
- **Checked on every steering frame.** The two features run in different processes that read their
  settings at different moments, so the settings alone cannot keep one frame clean. The model's
  process says, with every steering request it publishes, whether it has ever run Blendful, and
  names the one message it is talking about: by the time that message was made, which no later
  message has, and by the frame and the request in it. Lane centering is added only to a request it
  holds exactly that statement for, saying it has not. A request with no statement, a statement
  about a different message, a statement from a build that does not make one or does not name the
  message, one that arrives marked invalid, or one that says Blendful gets no correction, and what
  lane centering was adding is dropped on that frame. A model process that restarts and sends the
  same frame and the same request again sends a new message: nothing said before covers it. The
  wait after you steer still counts down on such frames. Only the last two statements are kept,
  and one that names no message takes a place like any other, so nothing is kept longer because
  later statements could not be matched to a message. What a statement said is not lost when it
  is dropped to make room: a later statement about that message, or about an older one, counts as
  nothing said. So a statement that a request holds Blendful cannot be pushed out and then
  answered by another calling the same request clean. The model's process names its messages in
  rising order, so nothing it sends is affected.
- **Once Blendful has run, that process says so until it restarts.** The steering request is smoothed
  against the one before it and held still at a standstill, so part of an old Blendful correction can
  stay in later requests after Blendful is turned off. There is no frame on which it is certainly
  gone, so the process does not claim one. A model process that starts afresh has no such history.
  Starting a drive starts one.

The Default model cannot run Blendful and says so with every request, so lane centering works with
it whenever the settings select lane centering.

**Can the settings change while they are being read?** Hardly, in normal use. The settings are read
only during a drive, and a screen, Sunnylink and a backup being put back each check that the truck
is parked right before saving each one, after anything the save had to wait for. A change could
reach a drive only if the drive started between that check and the write that follows it at once,
and each such request has one setting in hand at most. Reading the pair as one does not rely on that: it holds for any number of changes, in any
order. It covers every change saved through the settings store. A file written into the store's
folder by hand is not such a change. The check on every steering frame holds either way.

**If you had Blendful on before updating to a build with lane centering:** lane centering starts
off, so Blendful goes on running as it did, and lane centering cannot be turned on until Blendful
is turned off. The same holds after going back to a build without lane centering and forward again
with Blendful stored on: that build keeps Blendful's stored value and deletes lane centering's, so
afterwards Blendful runs, also where both had been on before and neither ran. If both are stored
on, from values an earlier build left or a restored backup, neither runs. Both settings screens
show this. Turn off the one you do not want. Nothing is changed for you, and a restored backup
that holds both on is put back as it is, with the same result.

Other cars are not affected. Lane centering never runs there and Blendful follows its own setting,
which can still be changed while driving.

## Settings

Steering settings, on a Rivian. All of them can be changed only while parked, on the device and
through Sunnylink.

| Setting | Default | Meaning |
|---|---|---|
| Lane Centering | Off | The whole feature. Off returns steering to the model's request alone. Runs only while Blendful is off, and cannot be turned on while Blendful is on. |
| Centering Strength | 0.60 | Share of the computed correction that is applied. |
| Close Enough To Center | 2 cm | Distance from the middle inside which nothing is added. |
| Let the Model Sit Off Center | 1.0 | How far a confident model may override centering on a straight road. 0 never gives way. Has no effect in a curve or in One-Line Mode. |
| Position in Lane | 0 cm | Aim point relative to the middle. Positive is right. |
| One-Line Mode | Off | Where only one line is visible, keep a set distance from it instead. It only ever steers away from that line, and only as far as the other side of the road leaves room. What it adds is taken away at once, not faded, when it stops acting. |
| One-Line Mode distances | 1.5 m | How far One-Line Mode stays from an edge line, and from a center or lane line. |

The tuning defaults match what RivPilot's earlier builds ran. The switch does not: those builds
ran lane centering unless it was turned off, and here it is off until it is turned on. A stored
tuning value that is not a finite number is read as the setting's default.

What carries over from an earlier build depends on which build the truck ran last:

- Updated straight from a RivPilot or AdventurePilot build that had lane centering: what is
  stored is kept, the switch on or off and the tuning values beside it. A switch found stored on
  stays on whether you turned it on or that build stored it as its own default: the two cannot be
  told apart afterwards. Check the switch after updating.
- Updated from a RivPilot 1.0 build without lane centering, or returned to this build after going
  back to one: nothing carries over. Those builds remove the stored values when they start, so
  this build starts with lane centering off and the tuning at the defaults above, also if you had
  it on before. The values the first migration found are still in
  `/data/params/d.rivpilot-v1.json`, the archive it saved, but nothing is put back from it, and it
  never held anything set on this build. Turn lane centering on again while parked if you want
  it, and set the tuning again.
- Going back to an earlier build that had lane centering on by default is outside what this
  build controls: that build stores on where it finds no value, and this build keeps what it
  finds stored.

## Differences from AdventurePilot

- Off until it is turned on, and off again wherever its stored value has gone missing.
  AdventurePilot ran it by default.
- Runs on a Rivian only, and every setting is parked-only. AdventurePilot let strength and
  deadband change while driving.
- No on-screen indicator and no logged telemetry. AdventurePilot published the correction in a
  message field that this base does not have, and adding a field the car process does not know
  stops it. The correction can be worked out afterwards from the logged model output and car state.
- AdventurePilot's separate off-track compensation is not part of this port.
- The command of a steering maneuver test passes through uncorrected.
- Never added on top of Blendful, as described above. AdventurePilot's lane centering did not look
  at Blendful.
- The wait after you steer starts and runs down whatever else is holding centering off, and
  lasts the whole second after you let go. In AdventurePilot a press during a turn signal, a lane
  change, a slow stretch or a disengagement did not start it, and it ended a frame early.
- One-Line Mode never adds more than it asks for on that frame. In AdventurePilot only what it
  asked for was limited, and what was added was smoothed toward it. So when the visible line
  changed sides or took over from two-line centering, the old push pointed at the new line for
  about a quarter of a second, and when a road edge or the middle of the lane left less room on
  the far side, the old push carried on toward it for longer. Here the push is cut to what the
  frame permits at once: nothing toward the line, no more than the far side leaves room for, and
  nothing on a frame the mode is not acting, whether its line is still there or not. What One-Line
  Mode adds is never faded out, and only building up is smoothed. When the other line comes back
  and centering between two lines takes over, it keeps no more of that push than it asks for
  itself on that frame, and none of it the other way; from the next frame on it is ordinary
  two-line centering. The steering limits still shape how the wheel moves.
- A frame where the model's path uncertainty cannot be read is not acted on, in One-Line Mode as
  well, which does not otherwise use it. In AdventurePilot two-line centering treated it as a
  model with no confidence, which gave centering its full strength, and One-Line Mode did not
  look at it.
- The curve cap bounds the applied correction and holds wherever the bend is not measured, as
  described above. In AdventurePilot it bounded the target in a measured curve only, so One-Line
  Mode and a fade could carry more.

## Limits

It relies on painted lines. Worn or missing paint, construction zones, splits and merges can leave
it with nothing to act on, and it then does nothing. It also does nothing on a steering request it
has no statement for, which includes every request from a model process built before the statement
existed, and a replay of a drive logged by such a build. It cannot keep the truck in its lane by
itself and it does not change what RivPilot is: a driver assistance system that needs your hands
and attention. See [LIMITATIONS.md](LIMITATIONS.md) and [SAFETY.md](SAFETY.md).
