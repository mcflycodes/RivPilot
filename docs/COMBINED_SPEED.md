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
  stop, a lead standing within 15 m blocks the departure. Lights and unmapped stops stay
  held until six consecutive valid go frames; positive acceleration or a short plan alone
  never releases them. Hard braking overrides every release, including a driver resume.
- The set-speed box on the HUD turns amber while the model has the speed, and red with
  `NO MAP` in place of `MAX` while the model asked to slow or stop and the map gate refused
  it: a real stop there is the driver's. The existing Legacy tint is unchanged, and the tap
  toggle still switches Legacy on and off.
- Invalid/stale model or radar messages, failed/nonfinite MPC output, or incomplete/nonfinite
  model plans cannot authorize go. Final acceleration is capped at zero for every candidate,
  cruise included; available braking is retained. Each go-confirmation frame must be valid.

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
the truck is above 5 m/s; until the stop is released; or, at or above 5 m/s on a non-hard ask,
until the map has said definitely clear or excluded for 0.5 s (one lookup period), which
drops the ask (the published `suppressed` flag is then true and the HUD shows `NO MAP`).

Release of a stop (`Hold` in the published message):

| Stop | What the map said at the standstill | Released by |
|---|---|---|
| light (`signal`, `signalized_crossing`, `flashing`, `ramp_meter`, `level_crossing`, `emergency`, `other_signal` within 30 m ahead or 15 m behind) | control ahead | the model's go: plan past 30 m with an acceleration request for 0.3 s (R5) |
| sign (`stop`, `all_way_stop`, same window) | control ahead | the driver only: gas, or a resume/accelerate button press (R6). The model's go is ignored; the hold is latched for the whole standstill even if the evidence lapses, and a hand-back cannot set off because the held stop stays in the planner's candidates |
| unmapped (unknown, clear, or no control at the stop) | anything else | the model's valid, confirmed go, with the hold enforced until confirmation |

Hard braking or invalid inputs block every release. Otherwise, release is blocked while a lead stands within 15 m (`radarState.leadOne`). The hold is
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
| unknown | no database, no fix, a fix older than 2 s or worse than 20 m, no usable bearing, no road match, ambiguous match or fork, incomplete road, or missing coverage (below) | honoured: without evidence either way the model is trusted, as Autospeed trusts it today |
| clear | a completed directed road walk proves no control within the full stopping horizon | refused |
| excluded | the only control found is tagged for the opposite direction | refused |

The compiler retains road geometry near mapped controls. Once that geometry ends, a
coverage bitmap or rectangular extract bounds cannot prove the remaining route through
the full stopping horizon. Every `no_coverage` result is therefore UNKNOWN. This includes
the boundary case with the truck at 650 m, coverage ending at 700 m, and a 124 m stopping
horizon. Retained geometry that covers the entire horizon can still establish CLEAR.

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

The route tables count recorded refused frames with no lead and speed more than 3 mph
below the set speed. These counts are observations of recorded inputs, not a simulation
of what a soft-refusal policy would do to the vehicle or its subsequent model outputs.

## Replay evidence

`tools/rivpilot/replay/combined_speed.py` runs the arbiter and the map gate over
archived rlogs, frame by frame, with the recorded model, radar, car and GPS messages,
and writes `frames.csv`, `events.csv`, `routes.csv` and `report.md` (no coordinates).
It bypasses `LongitudinalPlanner.update`, `switch_model`, transition easing, acceleration
boost, SLA/curve target selection, the live MPC solve and solution validity, final
acceleration/shouldStop selection, and wire/HUD publication. Recorded FCW substitutes
for the current MPC crash counter. It cannot establish applied-output or departure safety;
planner-output tests cover those paths separately. The replay also does not reconstruct
SubMaster alive/valid tables: model validity defaults true and the latest radar is reused
without an age check. Plan shape and finite-value validation still run.

It is open-loop: the truck's speed is the recording's, so where the arbiter would have
held the set speed the later frames still show the recorded slowdown. Every figure below
is produced by `tools/rivpilot/replay/summarize.py` from those CSVs.

Four archived routes, Colorado database rebuilt from the archived PBF with schema 6.
Each map/no-map run processes 100,742 model frames across 87 segments (47,307 active frames).
No engaged mapped-sign hold occurs in these recordings; synthetic planner-output tests cover that case.
The conservative coverage rule admits the model more often where a full road walk cannot be proved.

2f/11 (generated from events.csv): model from 39 mph (slowing, 14.2 s before stop); signal 19 m applies=True. The previous lookup used 9 s of travel plus 25 m, capped at 250 m; it was not a flat 250 m horizon.

### With the map

| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map | Refused recorded under-speed | Recorded under-speed | Lookups mean / p99 / max | Horizon max |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| 0000002c | 6638 | 76 % | 5 % (324 frames) | 0 frames (0.0 s) | 0.0 s | 63.5 s | 0.03 / 0.11 / 0.95 ms | 613 m |
| 0000002d | 8129 | 63 % | 30 % (2426 frames) | 60 frames (3.0 s) | 1.1 s | 100.0 s | 0.03 / 0.11 / 0.91 ms | 570 m |
| 0000002f | 9847 | 90 % | 18 % (1781 frames) | 461 frames (23.1 s) | 15.3 s | 358.1 s | 0.02 / 0.08 / 0.16 ms | 589 m |
| 00000022 | 22693 | 61 % | 38 % (8715 frames) | 0 frames (0.0 s) | 0.0 s | 98.2 s | 0.0 / 0.0 / 0.0 ms | 0 m |

| Event kind | Events | yes | review | no | n/a |
|---|---:|---:|---:|---:|---:|
| underspeed | 21 | 19 | 0 | 2 | 0 |
| stop | 29 | 13 | 1 | 0 | 15 |
| pull-away | 11 | 7 | 3 | 0 | 1 |
| slowdown | 20 | 13 | 7 | 0 | 0 |

Every event that is not a plain `yes` (the full tables are in the replay report):

| Kind | Route/seg/s | From → min mph | Set | Lead | Recorded | Map | Control | Arbiter | Meets req. | Note |
|---|---|---|---:|---|---|---|---|---|---|---|
| pull-away | 0000002d/9/24.3 | 0.0 → 0.0 | 65.0 | yes | system/e2e | unknown | signal 24 m applies=True | lead moves at +32.0 s; no model go; model held throughout; truck moved at +61.4 s (driver); hold light; stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| slowdown | 0000002d/5/21.6 | 35.6 → 34.4 | 42.0 | no | model (e2e) | unknown |  | model 95% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/5/27.8 | 34.4 → 34.0 | 42.0 | no | model (e2e) | unknown |  | model 92% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| stop | 0000002f/5/30.9 | 30.4 → 0.0 | 25.0 | no | system (model) | clear |  | cruise; model ask refused by map (clear) from 28 mph | review | approach refused: yes if this was a phantom stop, no if an unmapped real stop (cause not in the logs) |
| slowdown | 0000002f/3/2.0 | 27.6 → 26.4 | 34.0 | no | model (e2e) | unknown |  | model 64% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/9/7.6 | 49.8 → 44.6 | 56.0 | no | model (e2e) | unknown |  | model 93% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/9/25.2 | 39.1 → 11.3 | 56.0 | no | model (e2e) | unknown |  | model 96% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/12/20.9 | 29.0 → 13.0 | 35.0 | no | model (e2e) | unknown |  | model 97% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/12/43.7 | 14.1 → 11.2 | 35.0 | no | model (e2e) | unknown |  | model 94% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| underspeed | 0000002f/9/9.9 | 44.5 → 42.5 | 56.0 | no | model (e2e) | unknown |  | cruise 92% of frames | no | the model has the speed for 8% of the episode |
| underspeed | 0000002f/12/35.1 | 12.1 → 11.3 | 35.0 | no | model (e2e) | unknown |  | cruise 79% of frames | no | the model has the speed for 21% of the episode |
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

### Without the map (all evidence unknown)

| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map | Refused recorded under-speed | Recorded under-speed | Lookups mean / p99 / max | Horizon max |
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
