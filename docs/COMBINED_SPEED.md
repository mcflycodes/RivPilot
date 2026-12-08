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
  which is never delayed. A stop in progress is never handed back at a crawl; the model's
  own go signal, or speed above 5 m/s with a quiet model for a second, hands back.
- The set-speed box on the HUD turns amber while the model has the speed. The existing
  Legacy tint is unchanged, and the tap toggle still switches Legacy on and off.

The arbiter can only add the model to the planner's minimum. The lead MPC, cruise ramp
and caps are always there, so nothing here makes the truck faster than it is today.

## The decision

`openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/arbiter.py` is pure logic,
run every 20 Hz planner frame and replayed offline on the same inputs. In priority order:

| Tier | Condition | Map gate | Entry |
|---|---|---|---|
| hard | lead MPC collision warning, or the model asks for −2.0 m/s² or harder | none | at once, not eased |
| standstill | at or below 1.5 m/s with openpilot controlling the speed | none | at once; hands back on the model's go (plan past 30 m for 0.3 s and an acceleration request) |
| ask | plan reaches a standstill in its 10 s horizon, drops by max(2 m/s, 25 % of speed), or asks for −0.6 m/s² or more braking | yes | after 0.15 s of asking |
| cruise | otherwise | | |

Once in, the model stays until it has not asked for 1.0 s, at least 2 s have passed, and
the truck is above 5 m/s, or the model says go.

### The map gate

`map_corroboration.py` runs the fork's offline OSM control lookup
(`tools/rivpilot/osm/lookup.py`) in a background thread on the fused GPS fix
(`gpsLocationSP`), twice a second, and classifies the answer:

| Evidence | Lookup result | Ask |
|---|---|---|
| control ahead | a signal, stop or crossing on the matched road in our direction or of unresolved direction, ahead within the speed-based lookahead or just passed | honoured |
| unknown | no database, no fix, a fix older than 2 s or worse than 20 m, no road match, ambiguous match or fork, incomplete road, or no coverage within four cells of a database edge | honoured: without evidence either way the model is trusted, as Autospeed trusts it today |
| clear | the road matched and no control lies within the lookahead; or the position is inside a database but outside its retained tiles, which the compiler keeps only within four cells (at least 291 m, more than the 250 m maximum lookahead) of a control | refused |
| excluded | the only control found is tagged for the opposite direction | refused |

Refusal is the phantom-stop gate, and it has a cost: a real stop the map does not know
about. There the model only comes in through the hard tier, so an unmapped stop sign or
signal becomes a driver stop unless the model brakes hard. Nothing hides a real stop
silently: the published `longitudinalPlanSP.combinedSpeed` carries the reason, map
evidence, lookup status, and whether an ask was refused, and the replay tool tabulates
every refusal.

The evidence expires after 2 s without a fresh lookup, and a lookup failure turns the
map off for the drive (everything unknown, logged once). The device needs the control
database at `/data/media/0/rivpilot/osm/*.sqlite3`, compiled with
`tools/rivpilot/osm/build.py` (schema 5). Copy every neighbouring state's database as
well: near a database's edge the no-coverage inference is not made.

## Replay evidence

`tools/rivpilot/replay/combined_speed.py` runs the arbiter and the map gate over
archived rlogs, frame by frame, with the recorded model, radar, car and GPS messages,
and writes `frames.csv`, `events.csv` and `report.md` (no coordinates). It is
open-loop: the truck's speed is the recording's, so where the arbiter would have held
the set speed the later frames still show the recorded slowdown.

Four routes on release 1 (Autospeed, GWM V9), Colorado database, 2026-12-08:

| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map |
|---|---:|---:|---:|---:|
| 0000002c | 6638 | 76 % | 0 % | 295 frames |
| 0000002d | 8129 | 63 % | 20 % | 756 frames |
| 0000002f (drive 1) | 9847 | 90 % | 8 % | 1304 frames |
| 00000022 | 22693 | 61 % | 38 % | 0 (no GPS fix in the log, map unknown throughout) |

Owner requirement by event (full tables in the PR and the replay report):

- **Set speed on open road.** All 21 under-speed episodes (engaged, no lead, running more
  than 3 mph under the set speed for 5 s or more, recorded source e2e) are cruise in the
  arbiter: US-287 in drive 1 (52.7 → 44.9 mph with 70 set, 41.6 s) climbs to the set speed.
- **Real light stops.** The three mapped signal stops (0000002c seg 9, 0000002d seg 9,
  0000002f seg 11) are model stops from 39–41 mph, 12.7–15 s before the standstill, with
  the signal 16–24 m ahead at the stop.
- **Phantom stops in drive 1.** Both model stops with no lead and no control
  (seg 4, from 22 mph with 25 set; seg 5, from 30 mph with 25 set; nearest signals 658 m
  and 285 m away) are refused on the approach: cruise holds 25 mph. The three
  slowdowns-to-a-crawl with no stop (seg 4 at 46 s, seg 9 at 25 s, seg 12 at 21 s) and
  six smaller ones are refused as well.
- **Unmapped stops.** 0000002d seg 5 (37 mph, 42 set, no lead, no control within 1 km,
  6 s standstill, model pull-away) is refused on the approach. The logs do not say whether
  that was an unmapped stop sign or a phantom; if real, the gate makes it a driver stop.
  This is the trade-off and it is reported, not hidden. In 00000022, the map had no fix,
  so every model stop and slowdown was honoured (unknown evidence), as Autospeed does.
- **Stop-and-go.** At 11 engaged standstills, 4 end with the model's go handing back to
  the lead MPC or cruise 0.1–0.9 s before the truck moved. At 7 the model held and the
  driver moved the truck; in each the recorded model held too (a lead turning off at a
  red, or a long light).

## Settings and telemetry

- `RivPilotCombinedSpeed` (default on, parked only): comma four driving settings
  ("combined speed control"), comma 3X Cruise panel ("Combined Speed Control"), sunnylink
  Cruise panel. Off restores Autospeed exactly. The Legacy toggle wins over both.
- `longitudinalPlanSP.combinedSpeed`: `enabled`, `modelControls`, `reason`,
  `mapEvidence`, `mapAvailable`, `mapControlDistance`, `mapControlKind`, `mapStatus`,
  `asking`, `suppressed`, `go`.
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
  refused on the approach. Driver attention is required at every intersection.
- The model's go at a standstill depends on the model; with a lead ahead the lead MPC
  takes over after the go, which pulls away more firmly than the model.
- The lookup thread shares the planner process; a slow database read delays nothing on
  the control path (the evidence is just stale, then unknown) but does take CPU.
- `test_model_controls_speed.py` (planner-level, needs the solver) runs only on a scons
  host, not in the host gates.
