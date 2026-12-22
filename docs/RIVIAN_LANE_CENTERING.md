# Rivian lane centering

The driving model plans a path that tends to follow wherever the truck already is in its lane, so
a truck that starts off to one side can stay there. Lane centering closes that loop. It reads the
two lane lines the model sees, works out how far the truck sits from the middle between them, and
adds a small steering correction toward the middle. It is ported from AdventurePilot, where
RivPilot's earlier builds ran it, and it is on by default on a Rivian. Other cars never run it.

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
- you are steering, and for a second after you let go, whatever else on this list is true at the time
- either line is faint or uncertain, or the lane is unusually narrow or wide
- steering assist is not active, or the model's output is not valid
- a steering maneuver test is running

On a straight road, when the model is confident and has moved well away from the middle, lane
centering progressively gives way to it, on the view that a large confident departure is
deliberate. In a curve it keeps working, with a tighter cap: a sideways push of at most 0.4 m/s².

That cap is on the correction actually being added, not only on what it is building toward. A
correction built up on a straight drops inside it on the first frame of a curve. The cap is lifted
only while both lines are trusted and measure the lane as straight, so it also holds in One-Line
Mode and while a correction is being released, where the bend of the lane is not measured. A drop
this causes goes through the same steering limits as everything else, so the wheel still moves
smoothly.

## Settings

Steering settings, on a Rivian. All of them can be changed only while parked, on the device and
through Sunnylink.

| Setting | Default | Meaning |
|---|---|---|
| Lane Centering | On | The whole feature. Off returns steering to the model's request alone. |
| Centering Strength | 0.60 | Share of the computed correction that is applied. |
| Close Enough To Center | 2 cm | Distance from the middle inside which nothing is added. |
| Let the Model Sit Off Center | 1.0 | How far a confident model may override centering on a straight road. 0 never gives way. |
| Position in Lane | 0 cm | Aim point relative to the middle. Positive is right. |
| One-Line Mode | Off | Where only one line is visible, hold a set distance from it instead. |
| One-Line Mode distances | 1.5 m | How far One-Line Mode stays from an edge line, and from a center or lane line. |

Builds updated from an earlier RivPilot or AdventurePilot build keep the on/off choice. The
defaults match what RivPilot's earlier builds ran. A stored value that is not a finite number is
read as the setting's default.

## Differences from AdventurePilot

- Runs on a Rivian only, and every setting is parked-only. AdventurePilot let strength and
  deadband change while driving.
- No on-screen indicator and no logged telemetry. AdventurePilot published the correction in a
  message field that this base does not have, and adding a field the car process does not know
  stops it. The correction can be worked out afterwards from the logged model output and car state.
- AdventurePilot's separate off-track compensation is not part of this port.
- The command of a steering maneuver test passes through uncorrected.
- The wait after you steer starts and runs down whatever else is holding centering off. In
  AdventurePilot a press during a turn signal, a lane change, a slow stretch or a disengagement
  did not start it.
- The curve cap bounds the applied correction and holds wherever the bend is not measured, as
  described above. In AdventurePilot it bounded the target in a measured curve only, so One-Line
  Mode and a fade could carry more.

## Limits

It relies on painted lines. Worn or missing paint, construction zones, splits and merges can leave
it with nothing to act on, and it then does nothing. It cannot keep the truck in its lane by
itself and it does not change what RivPilot is: a driver assistance system that needs your hands
and attention. See [LIMITATIONS.md](LIMITATIONS.md) and [SAFETY.md](SAFETY.md).
