# Combined speed control

**Driver assistance only. Watch the road and the car. Be ready to brake. This mode
decides who sets the speed; it does not see a traffic light or a stop sign itself.
Replay evidence below is offline and open-loop, not road validation.**

Owner requirement (2026-12-08): drive predictably and stop at lights and stop signs
predictably; no running 48 in a 65 without a valid reason such as a car ahead.

## What it does

AdventurePilot has two speed modes. Autospeed lets the driving model's acceleration
request join the planner's minimum every frame, so the model can slow the truck for a
light, a stop sign, or nothing at all. "Use Legacy (Chill) Speed Control" leaves the
model out, so cruise holds the set speed and only the lead MPC, curve and limit caps slow
it; the truck then does not stop for lights.

Combined speed control is a third behaviour, on by default (`RivPilotCombinedSpeed`),
that applies while the Legacy toggle is off:

- Cruise holds the set speed on an open road. It follows a lead and respects the curve
  and speed-limit caps as before.
- The model gets the speed only for a reason: a forward-collision warning or hard braking
  request, a standstill, or a stop or significant slowdown in its plan that the map does
  not contradict.
- Hand-offs are eased with the planner's existing switch blending, except a hard request,
  which is never delayed and cancels an easing in progress on the frame it arrives. A stop
  in progress is never handed back at a crawl; a release of the stop, or speed above 5 m/s
  with a quiet model for a second, hands back.
- Stops are released in two different ways (R5, R6). At a mapped traffic light the model's
  go signal releases the stop. At a mapped stop sign nothing but the driver releases it:
  the model's go is ignored, and a held stop stays in the planner's candidates whoever has
  the speed, so handing back to cruise cannot set off either. The gas pedal or a
  resume/accelerate press (the same inputs selfdrived treats as resume) releases it. At any
  stop, a lead standing within 15 m blocks the departure.
- The set-speed box on the HUD turns amber while the model has the speed, and red with
  `NO MAP` in place of `MAX` while the model asked to slow or stop and the map gate refused
  it: a real stop there is the driver's. The existing Legacy tint is unchanged, and the tap
  toggle still switches Legacy on and off.
- An invalid or stale `modelV2` (SubMaster `alive`/`valid`) asks for nothing; while the
  model has the speed it may still brake but never accelerate.

The arbiter can only add the model to the planner's minimum. The lead MPC, cruise ramp
and caps are always there, so nothing here makes the truck faster than it is today.

## The decision

`openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/arbiter.py` is pure logic,
run every 20 Hz planner frame and replayed offline on the same inputs. In priority order:

| Tier | Condition | Map gate | Entry |
|---|---|---|---|
| hard | lead MPC collision warning (this cycle's solve), or the model asks for −2.0 m/s² or harder | none | at once, not eased; every hard frame cancels any easing |
| standstill | at or below 1.5 m/s with openpilot controlling the speed | none | at once; released as below |
| ask | plan reaches a standstill in its 10 s horizon, drops by max(2 m/s, 25 % of speed), or asks for −0.6 m/s² or more braking | yes | after 0.15 s of asking |
| cruise | otherwise | | |

Once in, the model stays until it has not asked for 1.0 s, at least 2 s have passed, and
the truck is above 5 m/s; until the stop is released; or, while moving on a non-hard ask,
until the map has said definitely clear or excluded for 0.5 s (one lookup period), which
drops the ask (the published `suppressed` flag is then true and the HUD shows `NO MAP`).

Release of a stop (`Hold` in the published message):

| Stop | What the map said at the standstill | Released by |
|---|---|---|
| light (`signal`, `signalized_crossing`, `flashing`, `ramp_meter`, `level_crossing`, `emergency`, `other_signal` within 30 m ahead or 15 m behind) | control ahead | the model's go: plan past 30 m with an acceleration request for 0.3 s (R5) |
| sign (`stop`, `all_way_stop`, same window) | control ahead | the driver only: gas, or a resume/accelerate button press (R6). The model's go is ignored; the hold is latched for the whole standstill even if the evidence lapses, and a hand-back cannot set off because the held stop stays in the planner's candidates |
| unmapped (unknown, clear, or no control at the stop) | anything else | the model's go, as Autospeed |

Any release is blocked while a lead stands within 15 m (`radarState.leadOne`). The hold is
decided from the evidence at the standstill; a sign recognised a lookup period after the
stop upgrades the hold, never the other way. Disengaging clears it.

### The map gate

`map_corroboration.py` runs the fork's offline OSM control lookup
(`tools/rivpilot/osm/lookup.py`) on a worker thread, twice a second, on the fused GPS
fix (`gpsLocationSP`) the planner hands in. The databases are opened on that thread
(SQLite connections belong to the thread that made them), after the planner is
constructed; `mapAvailable` is true only while a database is open on a live, healthy
worker. The lookup is asked to cover the stopping horizon:

    horizon = 1.1 × (v² / (2 × 1.2 m/s²) + v × 4.85 s) + 25 m, clamped to 60–1000 m

1.2 m/s² is the comfortable stop the model should be allowed to make; 4.85 s is the whole
delay budget before the brakes act on a control that has just entered range: the lookup
period (0.5 s), the evidence's allowed age (2 s), the entry confirmation (0.15 s), easing
the model's request in at 1 m/s³ down to 1.2 m/s² (1.2 s) and the actuator (1 s); 10 % and
25 m cover GPS and map-matching error. That is 142 m at 25 mph, 267 m at 40 mph, 446 m at
56 mph, 641 m at 70 mph and 802 m at 80 mph (the old 250 m cap was too short above about
38 mph). Each lookup costs well under a millisecond on the Colorado database at any of
these ranges (figures below).

The travel bearing is the GPS bearing while moving above 2 m/s with a bearing accuracy of
20° or better. While stopped or with a poor bearing the last good bearing is kept, but
only while the truck is within 25 m of where it was taken and for at most 60 s: after a
turn at a crawl, or a long stop, there is no bearing and the evidence is unknown, never a
clear answer for the wrong direction.

The answer is classified:

| Evidence | Lookup result | Ask |
|---|---|---|
| control ahead | a signal, stop or crossing on the matched road in our direction or of unresolved direction, ahead within the horizon or just passed | honoured |
| unknown | no database, no fix, a fix older than 2 s or worse than 20 m, no usable bearing, no road match, ambiguous match or fork, incomplete road, or no coverage that proves anything (below) | honoured: without evidence either way the model is trusted, as Autospeed trusts it today |
| clear | the road matched and no control lies within the horizon; or the walk reached a tile the compiler dropped and the dropped tile proves the horizon clear (below) | refused |
| excluded | the only control found is tagged for the opposite direction | refused |

The compiler keeps road tiles only within four cells (at least 291 m) of a mapped
control, and from schema 6 it also records which cells hold any road of the extract at
all (`coverage`). A dropped tile inside the extract therefore proves there is no mapped
control within 291 m of it; a dropped tile outside the extract (a neighbouring state, a
hole in the extract) proves nothing. So no-coverage is clear only when the walk got far
enough that its distance plus 291 m covers the horizon, the dropped tile is inside the
extract, and the position is at least a horizon inside the extract's bounds; otherwise
unknown. At 25 mph a dropped tile under the truck is enough; at 56 mph the walk itself
has to reach 155 m.

Refusal is the phantom-stop gate, and it has a cost: a real stop the map does not know
about. There the model only comes in through the hard tier, so an unmapped stop sign or
signal becomes a driver stop unless the model brakes hard. The refusal is shown (red
`NO MAP` set-speed box), logged once per episode (`combined speed: model stop request
refused by the map`), published (`suppressed`, with the reason, evidence and lookup
status) and tabulated by the replay tool, but it is not prevented: the driver has to brake
at an unmapped stop. The settings descriptions say so.

The evidence expires after 2 s without a fresh lookup, and a lookup failure turns the
map off for the drive (everything unknown, logged once). The device needs the control
database at `/data/media/0/rivpilot/osm/*.sqlite3`, compiled with
`tools/rivpilot/osm/build.py` (schema 6; a schema 5 database is refused and must be
rebuilt). Copy every neighbouring state's database as well: near a database's edge the
no-coverage inference is not made.

#### Soft refusal, evaluated and not adopted

A softer refusal, holding the current speed instead of cruising to the set speed while
the model's ask is refused, was measured on the replays: every refused frame with no lead
and the truck more than 3 mph under the set speed is time the truck would have stayed
under speed (open-loop). The figures are in the route tables below (`soft refusal would
leave under-speed`). In drive 1 that brings back a large part of the under-speed the
owner complained of (R2), with no gain for a real unmapped stop (holding 25 mph does not
stop), so the refusal stays full: cruise climbs to the set speed, and the driver handles an
unmapped stop.

## Replay evidence

`tools/rivpilot/replay/combined_speed.py` runs the arbiter and the map gate over
archived rlogs, frame by frame, with the recorded model, radar, car and GPS messages,
and writes `frames.csv`, `events.csv`, `routes.csv` and `report.md` (no coordinates).
It is open-loop: the truck's speed is the recording's, so where the arbiter would have
held the set speed the later frames still show the recorded slowdown. Every figure below
is produced by `tools/rivpilot/replay/summarize.py` from those CSVs.

Four routes on release 1 (Autospeed, GWM V9), Colorado database schema 6, 2026-12-08:

| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map | Soft refusal would leave under-speed | Recorded under-speed | Lookups mean / p99 / max | Horizon max |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| 0000002c | 6638 | 76 % | 3 % (220 frames) | 120 frames (6.0 s) | 0.0 s | 63.5 s | 0.04 / 0.13 / 0.87 ms | 613 m |
| 0000002d | 8129 | 63 % | 23 % (1883 frames) | 565 frames (28.2 s) | 21.9 s | 100.0 s | 0.04 / 0.14 / 0.86 ms | 570 m |
| 0000002f | 9847 | 90 % | 8 % (749 frames) | 1269 frames (63.5 s) | 55.7 s | 358.1 s | 0.02 / 0.08 / 0.84 ms | 589 m |
| 00000022 | 22693 | 61 % | 38 % (8715 frames) | 0 frames (0.0 s) | 0.0 s | 98.2 s | 0.0 / 0.0 / 0.0 ms | 0 m |

Lookup cost is the wall time of each lookup on the host (the device is slower, but the
lookup runs on its own thread and the planner only reads the latest answer).

| Event kind | Events | yes | review | no | n/a |
|---|---:|---:|---:|---:|---:|
| underspeed | 21 | 21 | 0 | 0 | 0 |
| stop | 29 | 10 | 4 | 0 | 15 |
| pull-away | 11 | 7 | 3 | 0 | 1 |
| slowdown | 20 | 20 | 0 | 0 | 0 |

Owner requirement by event:

- **Set speed on open road (R2).** All 21 under-speed episodes (engaged, no lead,
  running more than 3 mph under the set speed for 5 s or more, recorded source e2e) are
  cruise in the arbiter, with the model in for 0 % of their frames.
- **Real light stops (R5).** The three mapped signal stops (0000002c seg 9, 0000002d seg 9,
  0000002f seg 11) are model stops from 39–41 mph, 12.7–15.0 s before the standstill, with
  the signal 16–24 m ahead at the stop. In drive 1 (0000002f segment 11) the signal entered the evidence at 251 m, 17.9 s before the standstill, with a 259 m horizon at 39 mph; the model was admitted at 197 m, 14.6 s before the standstill, at 39 mph (a 1.2 m/s² stop from that speed needs 128 m). The old speed-based lookahead (9 s of travel plus 25 m, 182 m at that
  speed) would have let it in 3.9 s later, at 182 m.
- **Refused approaches.** 4 stops were refused on the approach (all with evidence
  `clear`): 0000002d seg 5 from 37 mph with 42 set, lead no; 0000002f seg 3 from 20 mph with 20 set, lead yes; 0000002f seg 4 from 22 mph with 25 set, lead no; 0000002f seg 5 from 30 mph with 25 set, lead no.
  The logs do not say which were phantom stops and which unmapped real stops; each is a
  driver stop under this gate, shown as `NO MAP`, and is listed as `review`.
- **Stop signs (R6).** No mapped stop sign was reached with openpilot controlling the speed
  in these four routes (0000002d seg 1 is a driver stop at an all-way stop), so the sign
  hold is covered by the tests, not by replay.
- **Stop-and-go.** 11 engaged standstills; the stopped-lead interlock held at
  8 of them, and in each `review` case the recorded model held as long as the arbiter.

Every event that is not a plain `yes`:

| Kind | Route/seg/s | From → min mph | Set | Lead | Recorded | Map | Control | Arbiter | Meets req. | Note |
|---|---|---|---:|---|---|---|---|---|---|---|
| stop | 0000002d/5/0.4 | 37.2 → 0.0 | 42.0 | no | system (model) | clear |  | cruise; model ask refused by map (clear) from 37 mph | review | approach refused: yes if this was a phantom stop, no if an unmapped real stop (cause not in the logs) |
| pull-away | 0000002d/9/24.3 | 0.0 → 0.0 | 65.0 | yes | system/e2e | unknown | signal 24 m applies=True | lead moves at +32.0 s; no model go; model held throughout; truck moved at +61.4 s (driver); hold light; stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| stop | 0000002f/3/26.5 | 19.7 → 0.0 | 20.0 | yes | system (lead), gas | clear |  | cruise; model ask refused by map (clear) from 20 mph | review | approach refused: yes if this was a phantom stop, no if an unmapped real stop (cause not in the logs) |
| stop | 0000002f/4/24.5 | 22.0 → 0.0 | 25.0 | no | system (model) | clear |  | cruise; model ask refused by map (clear) from 20 mph | review | approach refused: yes if this was a phantom stop, no if an unmapped real stop (cause not in the logs) |
| stop | 0000002f/5/30.9 | 30.4 → 0.0 | 25.0 | no | system (model) | clear |  | cruise; model ask refused by map (clear) from 28 mph | review | approach refused: yes if this was a phantom stop, no if an unmapped real stop (cause not in the logs) |
| pull-away | 00000022/10/16.7 | 0.0 → 0.0 | 65.0 | yes | system/e2e | unknown |  | lead moves at +2.1 s; no model go; model held throughout; truck moved at +45.1 s (driver); stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| pull-away | 00000022/38/42.7 | 0.0 → 0.0 | 55.0 | yes | system/e2e | unknown |  | lead moves at +19.6 s; no model go; model held throughout; truck moved at +20.8 s (driver); stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |

Mapped-control stops, holds and hand-backs:

| Kind | Route/seg/s | From → min mph | Set | Lead | Recorded | Map | Control | Arbiter | Meets req. | Note |
|---|---|---|---:|---|---|---|---|---|---|---|
| stop | 0000002c/9/18.1 | 42.0 → 0.0 | 23.0 | yes | system (cruise), brake pedal, gas | control_ahead | signal 16 m applies=True | model from 41 mph (slowing, 12.7 s before stop) | yes | model stop at a mapped control |
| stop | 0000002d/1/11.9 | 21.7 → 0.0 | 20.0 | yes | driver, brake pedal, gas | control_ahead | all_way_stop -2 m applies=True | cruise (model did not ask) | n/a | driver stop: openpilot was not controlling the speed on the approach |
| stop | 0000002d/9/24.3 | 40.6 → 0.0 | 65.0 | no | system (model) | control_ahead | signal 24 m applies=True | model from 41 mph (braking, 15.0 s before stop) | yes | model stop at a mapped control |
| pull-away | 0000002d/9/24.3 | 0.0 → 0.0 | 65.0 | yes | system/e2e | unknown | signal 24 m applies=True | lead moves at +32.0 s; no model go; model held throughout; truck moved at +61.4 s (driver); hold light; stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| stop | 0000002f/11/45.6 | 39.2 → 0.0 | 56.0 | yes | system (model), brake pedal | control_ahead | signal 19 m applies=True | model from 39 mph (slowing, 14.2 s before stop) | yes | model stop at a mapped control |

Without the map (all evidence unknown, every ask honoured):

| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map | Soft refusal would leave under-speed | Recorded under-speed | Lookups mean / p99 / max | Horizon max |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| 0000002c | 6638 | 76 % | 5 % (324 frames) | 0 frames (0.0 s) | 0.0 s | 63.5 s | 0.0 / 0.0 / 0.0 ms | 0 m |
| 0000002d | 8129 | 63 % | 31 % (2493 frames) | 0 frames (0.0 s) | 0.0 s | 100.0 s | 0.0 / 0.0 / 0.0 ms | 0 m |
| 0000002f | 9847 | 90 % | 24 % (2354 frames) | 0 frames (0.0 s) | 0.0 s | 358.1 s | 0.0 / 0.0 / 0.0 ms | 0 m |
| 00000022 | 22693 | 61 % | 38 % (8715 frames) | 0 frames (0.0 s) | 0.0 s | 98.2 s | 0.0 / 0.0 / 0.0 ms | 0 m |

| Event kind | Events | yes | review | no | n/a |
|---|---:|---:|---:|---:|---:|
| underspeed | 21 | 17 | 0 | 4 | 0 |
| stop | 29 | 14 | 0 | 0 | 15 |
| pull-away | 11 | 7 | 3 | 0 | 1 |
| slowdown | 20 | 8 | 12 | 0 | 0 |

Without the map 4 under-speed episodes fail R2 (0000002f seg 4 model 11 %; 0000002f seg 9 model 8 %; 0000002f seg 11 model 9 %; 0000002f seg 12 model 21 %),
and the soft refusal evaluated above would have left 55.7 s of no-lead under-speed in drive 1 and
21.9 s in 0000002d against 358.1 s and 100.0 s recorded.

## Settings and telemetry

- `RivPilotCombinedSpeed` (default on, parked only): comma four driving settings
  ("combined speed control"), comma 3X Cruise panel ("Combined Speed Control"), sunnylink
  Cruise panel. Off restores Autospeed exactly. The Legacy toggle wins over both.
- `longitudinalPlanSP.combinedSpeed`: `enabled`, `modelControls`, `reason`,
  `mapEvidence`, `mapAvailable`, `mapControlDistance`, `mapControlKind`, `mapStatus`,
  `mapLookaheadDistance`, `asking`, `suppressed`, `go`, `hold` (none/sign/light),
  `holdStop`, `modelValid`.
- With the setting off the planner runs the upstream switching path unchanged (Legacy
  applied on its refresh frame, above 5 m/s unless nothing is controlled); the arbiter is
  idle and nothing here is in the candidates.
- `longitudinalPlanSP.modelSpeedOff` stays the Legacy indication; it is false in combined
  mode while cruise has the speed, so the amber tint is the combined indication.

## Attribution

The design follows sunnypilot's retired Dynamic Experimental Control
(`sunnypilot/selfdrive/controls/lib/dec/dec.py` on sunnypilot `release-tizi`,
Copyright (c) 2021-, rav4kumar, Haibin Wen, sunnypilot): choose between cruise and the
model from the model's trajectory, a lead, standstill and a forward collision. The code
in this repository is RivPilot's own, written against the AdventurePilot planner, and
adds the map gate. sunnypilot's custom MIT terms in [LICENSE.md](../LICENSE.md) apply to
this fork as a whole; the acknowledgment is in the README.

## Limitations

- Offline replay only. No road validation of the hand-offs, the amber indication or the
  pull-away feel.
- The map sees only mapped controls. Unmapped stop signs and signals on a mapped road are
  refused on the approach: the truck does not stop for them, the HUD shows `NO MAP`, and
  the driver brakes. Driver attention is required at every intersection.
- A stop sign is recognised from the map evidence at the standstill. At an unmapped stop
  sign the stop is released by the model's go, as Autospeed; R6 holds only for mapped signs.
- The model's go at a standstill depends on the model; with a lead ahead the lead MPC
  takes over after the go, which pulls away more firmly than the model.
- The lookup thread shares the planner process; a slow database read delays nothing on
  the control path (the evidence is just stale, then unknown) but does take CPU.
- The planner-level tests (`test_model_controls_speed.py`) replace the MPC solver result,
  so they run in the host gates with the setting on and off; the solver itself is not
  exercised there.
