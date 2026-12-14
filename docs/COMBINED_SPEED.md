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

Combined speed control is a third behaviour (`RivPilotCombinedSpeed`). It is experimental,
**off by default**, and the settings screens lock it while driving; turn it on deliberately, while parked. Its evidence is
offline replay only; it has not been road validated. Builds 4 to 9 turned it on once for
validated Rivian openpilot longitudinal control; later builds leave it at the default and never
rewrite a stored choice, so a device that ran one of those builds keeps whatever it stores.
Turning Combined speed off restores ordinary Autospeed (model longitudinal) when Legacy is off;
it never enables Legacy. Legacy remains an independent explicit choice. Both switches are
available while parked in either UI. See [defaults and migration](SPEED_LIMIT_ASSIST.md#build-4-defaults-and-camera-signs)
and [the settings reference](SETTINGS.md#combined-speed-control).
Missing, unreadable or corrupt combined parameters still take the OFF path.

When enabled:

- Cruise holds the set speed on an open road. It follows a lead and respects the curve
  and speed-limit caps as before.
- The model gets the speed only for a reason: a forward-collision warning or hard braking
  request, a standstill, a possible stop, or a significant non-stop slowdown that the map
  does not contradict. Absence on the map never prevents a model stop.
- Ordinary hand-offs use the existing switch blending. A new strict stop, mapped-control
  brake or confirmed motorway brake starts from min(previous acceleration, 0), then
  ramps remaining soft braking at 8 m/s³. Hard requests remain immediate and cancel easing. A stop
  in progress is never handed back at a crawl; a release of the stop, or speed above 5 m/s
  with a quiet model for a second, hands back.
- Stops are released in two different ways (R5, R6). At a mapped traffic light a confirmed green (the model's
  valid go signal) or a driver press releases the stop. At a mapped stop sign nothing but the driver releases it:
  the model's go is ignored, and a held stop stays in the planner's candidates whoever has
  the speed, so handing back to cruise cannot set off either. The gas pedal or a
  resume or '+' button releases it. These driver actions also release lights and unmapped holds. At any
  stop, a lead standing within 15 m blocks the departure. Lights and unmapped stops stay
  held until six consecutive valid go frames; positive acceleration or a short plan alone
  never releases them. Hard braking overrides every release, including a driver resume.
- The set-speed box on the HUD turns amber while the model has the speed, and red with
  `NO MAP` in place of `MAX` only for **strict** model stop evidence without map
  confirmation. Ambiguous slowing and refused non-stop slowdowns do not show red NO MAP. The existing Legacy tint is unchanged, and the tap
  toggle still switches Legacy on and off.
- Invalid/stale model or radar messages, failed/nonfinite MPC output, or incomplete/nonfinite
  model plans cannot authorize go. Final acceleration is capped at zero for every candidate,
  cruise included; available braking is retained. An invalid model gets no new authority
  for mild braking; its mild braking continues only while it already has the speed.
  A valid model
with strict stop evidence also enters immediately despite degraded radar/MPC inputs.
Actual hard braking and FCW retain their immediate priority. Each go-confirmation frame must be valid.

The arbiter can only add the model to the planner's minimum. The lead MPC, cruise ramp
and caps are always there, so nothing here makes the truck faster than it is today.

## The decision

`openpilot/sunnypilot/selfdrive/controls/lib/combined_speed/arbiter.py` is pure logic,
run every 20 Hz planner frame and replayed offline on the same inputs. In priority order:

| Tier | Condition | Map gate | Entry |
|---|---|---|---|
| hard | lead MPC collision warning (this cycle's solve), or the model asks for −2.0 m/s² or harder | none | at once, not eased; every hard frame cancels any easing |
| standstill | at or below 1.5 m/s with openpilot controlling the speed | none | at once; released as below. The stop itself (the planner's shouldStop hold) is only held once actually stopped: `carState.standstill` or below 0.3 m/s, except before an unreleased mapped stop sign still ahead in its window, which is held at any crawl speed. Any other crawl is never a forced stop |
| strict stop | valid plan reaches a stop, shouldStop, or a kinematic stop within the plan distance | every map state and road class admits | at once, start from coast/existing braking with an 8 m/s³ soft-brake ramp |
| ambiguous braking | braking without a demonstrably settled non-stop plan | every map state; motorway controls/confirmed-braking exceptions below | at once where admitted; mapped braking uses bounded stop entry |
| ask | plan reaches a standstill in its 10 s horizon, drops by max(2 m/s, 25 % of speed), or asks for −0.6 m/s² or more braking | yes | after 0.15 s of asking |
| cruise | otherwise | | |

Once admitted, braking authority survives road/map transitions. Hand-back above 5 m/s
requires 20 consecutive valid frames (1 s) of affirmative reset, judged against the
plan's **own initial speed**, not the measured vehicle speed (the model often starts
below it). Acceleration at or above −0.1 m/s² counts as cruise noise only with no strict
stop, no lead reason and no mapped control ahead. A lead reason is bounded by
max(50 m, 5 s of headway). Within that bound, nearby following (2.5 s / 30 m),
closing by more than 0.5 m/s, or a slower-than-set lead consistent with the model's
forecast can retain authority. The last case requires the terminal model speed to
be no more than 3 m/s below the lead's speed; a lead merely below set speed cannot
keep an unrelated 48 mph preference. The independent radar MPC still follows after
hand-back. The 3 m/s tolerance accommodates slowing to open a following gap;
it does not excuse a 48 mph preference behind a 62.6 mph pulling-away lead.

There is no provisional confirmation acceleration cap. Any negative model request
towards a radar-confirmed closing lead within max(50 m, 5 s) contributes an immediate
transient braking candidate, without changing model authority,
with >0.3 m/s closing to enter and >0.1 m/s to retain. A firm request (at or below
−1 m/s²) plus a forecast-relevant lead also brakes at smaller positive closure:
this corroborated brake does not wait for the urgent guard's threshold. It applies
only outside an active urgent guard, preserving that guard's taper and holds, and
uses its own 1.5 s quiet-track / 0.75 s lost-track release holds and the same
0.15 m/s closing taper so radar noise cannot alternate braking and acceleration.
These timers do not change the urgent guard's timers. A nonbraking model request
ends the extra candidate; acceleration recovers at 1 m/s³. Its raw
braking candidate prevents positive acceleration, including for weak −0.05, −0.5
and −0.59 requests. Radar noise of ±0.01 m/s alone cannot latch a zero-acceleration
cap on a refused −0.65 request. The urgent closing-lead guard's TTC/headway envelope,
1.5 s reported-track hold, and 0.75 s lost-track hold remain unchanged.

The plan must lose no more than
0.1 m/s from its initial speed; its final two seconds must lie within
max(0.3 m/s, 2% of initial speed), span at most 0.25 m/s and end within ±0.1 m/s².
A forecast recovering well above its initial speed is still ambiguous, not a reset.
These conservative surface-road guards preserve the recorded stop approaches but often
fail to reset on real cruise noise; surface-road drag at unmapped controls remains a
known limitation. On a confident motorway only, the allowed intermediate dip is 0.3 m/s
and a recovering tail is permitted. Tail span, terminal acceleration, validity, strict
stop, lead/control guards and the full one-second confirmation remain unchanged.
Applying this relaxation to trunk or surface roads created recorded stop-approach gaps
and was rejected.
Once reset is confirmed, the same noisy plan cannot immediately reacquire authority;
fresh braking beyond the tolerance, changing forecasts and strict stops clear that
inhibition. Strict stops still enter on their first frame. Every new strict braking request starts
from min(previous acceleration, 0), irrespective of time since hand-back, including
a request that resumes while model authority was retained. Strict stops and ordinary slowdowns use 8 m/s³ (0.4 m/s² per 20 Hz update),
with an Autospeed timing ceiling on both paths: if that comfort ramp would
brake later than the continuously updated Autospeed model candidate, that candidate
wins. This explicitly permits Autospeed's sharper entry; an unconditional 8 m/s³
limit and OFF timing cannot both hold (from +1.52 to −1.99, the former needs 0.45 s,
while the same-state OFF regression takes 0.10 s). Tests allow at most one 20 Hz
frame (0.05 s) of timing difference, and bound the admission drop by the larger of
8 m/s³ or OFF's own entry drop. The extra boost history runs only while Combined
is active and valid. Degraded mild requests retain their existing conservative
gate/easing. Hard braking/FCW and the independent MPC candidate remain immediate;
soft braking is not labeled hard. Mapped-control and confirmed motorway braking use
the same bounded entry. The existing N2 acceleration
ramp applies on hand-back; MPC and hard braking remain immediate. A stale
`unmappedStop` reason is cleared when it no longer describes the current request.
The confirmed standstill go/hold rules below remain separate.

Option A restricts **new ambiguous admissions only** on a confidently matched
`highway=motorway`. Strict stop evidence (shouldStop, minimum planned speed below
1 m/s, or the planned deceleration stopping within the plan distance), hard braking,
FCW and holds retain priority. `CONTROL_AHEAD` also overrides the motorway gate: an
OSM motorway tag does not prove there are no signals or other controls. Three consecutive
valid model/plan frames at −1.0 m/s² or harder admit the model. Five consecutive valid
frames at the existing −0.6 braking threshold also admit it; the archived refused
requests reached −0.82 but never −1.0, so the longer confirmation covers those moderate
requests while rejecting brief noise. Invalid plans interrupt both counts. Lead MPC braking is always retained; merely having a
lead does not admit unrelated ambiguous model braking on a motorway. Motorway refusals
keep diagnostic `suppressed` telemetry but do not display red NO MAP. `motorway_link`, trunk and all surface roads use
P4; missing or ambiguous road classes also use P4. A motorway transition never revokes
braking already admitted. Missing road metadata in an older database falls back to P4;
rebuilding retains road classes for roads without mapped controls too.

Release of a stop (`Hold` in the published message):

| Stop | What the map said at the standstill | Released by |
|---|---|---|
| light (`signal`, `signalized_crossing`, `flashing`, `ramp_meter`, `level_crossing`, `emergency`, `other_signal` within 30 m ahead or 15 m behind) | control ahead | the model's go: plan past 30 m with an acceleration request for 0.3 s (R5), or driver resume/'+'/gas |
| sign (`stop`, `all_way_stop`, same window) | control ahead | the driver only: gas, or a resume/accelerate button press (R6). The model's go is ignored; the hold is latched for the whole standstill even if the evidence lapses, and a hand-back cannot set off because the held stop stays in the planner's candidates |
| unmapped (unknown, clear, or no control at the stop) | anything else | the model's valid, confirmed go, or driver resume/'+'/gas, with the hold enforced until release |

Hard braking, FCW, or a stopped lead close ahead cancels a confirmed go immediately.
Three consecutive valid stop-request frames also revoke it: shouldStop, or acceleration at
or below −0.6 m/s² with a stopping plan. After a driver release, the old stop request
is consumed. Normally, six consecutive valid non-stop frames arm a fresh soft-stop
onset. A stronger renewed stop can revoke sooner: after at least one valid non-stop
frame since release, three consecutive valid `shouldStop` frames whose final two
seconds stay below 1 m/s and whose terminal speed is at most 0.5 m/s revoke the go,
without waiting for the six-frame arm. A near-zero initial plan point is not enough.
One- and two-frame dips, or weak flag flicker before the arm, retain the go.

A **+** press permits departure from the current hold; it does not
commit to driving through a newly sustained stop request. It consumes the old request,
not future stopping evidence. Hard braking/FCW/close lead still take priority immediately.
A late mapped stop sign revokes a model release; only a driver release blocks that upgrade. Once confirmed,
go stays latched until speed exceeds 1.5 m/s, even if the model's acceleration briefly dips.
A press while the model or radar is invalid is latched and takes effect on the first valid
frame; until then acceleration stays capped at zero and the stop is held. A brief invalid frame does not clear an already
confirmed go. A release the model does not accept within 2 s (it keeps the speed with a braking
request, or the inputs stay invalid) lapses: the stop is held again and a fresh press is needed,
so no press is applied later on a stale release; a press on the lapsing frame itself is a new release. A press the model accepts (its request is at or
above zero) hands the speed back at once. Recovery ramps from the last sent acceleration using the normal 1 m/s³ switch jerk.
Resume and '+' use selfdriveStateSP's accumulated buttonsPressed/buttonsReleaseToggle, so
100 Hz edges survive 20 Hz planner sampling. The Rivian stalk emits resume only with
`RivianResumeEnabled`; with that setting off, use '+' or the gas. A press consumed as a hold release does not change the set speed or count as an
SLA speed choice. Further '+' or resume presses during the published release window
(`go`, through 1.5 m/s) are also consumed by SLA and both set-speed decoders. Above
that window, ordinary speed choices resume. A '+' with no hold or release pending
retains its ordinary speed-choice behavior.
Gas behaviour is unchanged: lifting off the gas below 1.5 m/s at a sign re-holds. Otherwise, release is blocked while a lead stands within 15 m (`radarState.leadOne`, or radar-confirmed `leadTwo`). The hold is
decided from the evidence at the standstill; a sign recognised a lookup period after the
stop upgrades the hold, never the other way. Disengaging clears it.

### The map gate

`map_corroboration.py` runs the fork's offline OSM control lookup
(`tools/rivpilot/osm/lookup.py`) on a worker thread, twice a second, on the fused GPS
fix (`gpsLocationSP`) the planner hands in, with `gpsLocationExternal` as fallback
when the fused service is missing, stale or invalid. Both use current valid fixes,
the same position/accuracy checks and the same bearing/age checks; an unusable pair
cannot refresh road-class evidence. Road class is carried through UNKNOWN for at most 2 s from the last definite evidence;
UNKNOWN cannot refresh that age. GPS fixes up to 0.1 s newer than the model timestamp
are accepted, accommodating service scheduling skew. The databases are opened on that thread
(SQLite connections belong to the thread that made them), after the planner is
constructed; `mapAvailable` is true only while a database is open on a live, healthy
worker. The lookup is asked to cover the stopping horizon:

    horizon = 1.1 × (v² / (2 × 1.2 m/s²) + v × 4.85 s) + 25 m, clamped to 60–1000 m

1.2 m/s² is the comfortable stop the model should be allowed to make; 4.85 s is the whole
delay budget before the brakes act on a control that has just entered range: the lookup
period (0.5 s), the evidence's allowed age (2 s), the entry confirmation (0.15 s), the conservative legacy easing allowance
of 1.2 s (retained even though admitted valid braking now enters faster) and the actuator (1 s); 10 % and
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
| clear | a completed directed road walk finds no mapped control within the full stopping horizon | stop-bound requests admitted; only non-stop slowdowns refused |
| excluded | the only control found is tagged for the opposite direction | stop-bound requests admitted; non-stop slowdowns refused |

The compiler retains the full drivable road graph, including stretches far from mapped controls.
CLEAR requires a continuous directed walk covering the entire stopping horizon. Every traversed
edge portion, including a horizon ending inside an edge, must have compiled tiles and coverage
bits throughout it. Missing geometry, holes, forks, or an incomplete road produce UNKNOWN;
rectangular bounds and a bitmap without travel geometry cannot prove the horizon. Existing
partial databases remain conservative; rebuild them to gain full-horizon clear evidence.

Absence on the map never prevents a stop. The map only filters slowdowns that do not
end in a stop. A valid `shouldStop`, a plan reaching below 1 m/s, or any braking request
whose plan does not demonstrably settle at a lower positive speed is admitted immediately.
That includes weak early braking and conflicting predictions (braking now, accelerating
later). When in doubt, admit; an extra slowdown is preferable to a late stop.

To classify a non-stop slowdown, the entire last two seconds of the valid plan must stay
at or above 5 m/s, span no more than 0.02 m/s, change by no more than 0.01 m/s from first
to last tail point, and finish more than 0.5 m/s below current speed. `shouldStop` and any
near-zero point override this classification. These conservative thresholds deliberately
admit many ordinary slowdowns; the measured cost is reported below. A highway plan
settling at 48 mph while travelling at 65 mph is still filtered under CLEAR.

OSM can be missing real controls. The 2026-12-06 extract omitted the southbound S Taft
Ave/WCR 14 traffic signal (node 51143451) and southbound Meadowlark Dr/WCR 8 STOP sign
(node 51115310). Both recorded approaches are now admitted immediately under CLEAR.
These admissions publish `unmappedStop` ("model stop, not on map") and use red
`NO MAP` only once strict stop evidence appears. Ambiguous admission retains ordinary easing; strict, mapped-control and confirmed
motorway braking use the bounded stop-entry ramp described above.
A phantom stop is also admitted; the driver overrides it with the gas. Driver attention
is required at every intersection. Non-stop refusals publish `suppressed` and are logged
once per episode. Stop-bound requests enter on their first qualifying frame in every map state, including UNKNOWN/no-map,
mapped controls and EXCLUDED. Non-stop slowdowns retain the existing UNKNOWN policy.
The old UNKNOWN delays came from the −0.6 m/s² / plan-drop ask thresholds and the three-frame
entry confirmation, not cached CLEAR. Retained CLEAR (up to two seconds through an uncertain
lookup) cannot veto or delay a stop-bound request either. Mapped holds and releases remain separate.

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

## Historical round-6 hand-back and performance limitation

The settling hand-back described in this historical section was superseded by the
affirmative reset above; it is not the current release policy.

An ambiguous request is still admitted immediately. It does not own the speed indefinitely
when a valid forecast subsequently settles below the independent cruise/SLA/curve target.
After 20 consecutive model frames with no mapped control, nearby lead or hold, the model
hands back if its plan remains above 5 m/s, the last two seconds span at most 0.25 m/s,
terminal acceleration magnitude is at most 0.1 m/s², and the end speed is more than
0.5 m/s below the capped cruise target. This is a time-confirmed alternative to the strict
instantaneous non-stop gate. It applies to UNKNOWN as well as CLEAR/EXCLUDED.

That completed non-stop episode cannot immediately re-admit itself on the same forecast.
Changed stopping evidence breaks the proof and enters immediately; hard braking and FCW
retain priority. Active holds, sign upgrades and go-latch rules are unchanged. Hand-back
uses the existing upward jerk ramp; MPC braking and hard model braking are not weakened.
There is no extra minimum dwell after the request has been quiet for a second.

**The requested near-round-4 drag performance is not achieved.** The main cause of round-5
model time was continuing ambiguous requests, not merely a persistence latch. The previous
drag-event cost counted only map-refused episodes; route 22 has no map, so its zero count
excluded the new UNKNOWN-path authority by construction. Many forecasts
still ask for deceleration or recovery instead of demonstrably settling. Suppressing those
would change the round-5 conservative admission rule; this patch does not make that tradeoff.

`tools/rivpilot/replay/authority_audit.py` reports current justification, entry-episode lifetime,
and recorded under-target exposure with and without each policy's model-authority mask.
It uses the recorded capped cruise target (including SLA/curves); with a radar lead present
it conservatively caps that with the recorded MPC trajectory endpoint. The latter is a proxy,
not a reconstructed counterfactual MPC target. Leads within max(50 m, five seconds of travel),
mapped controls, observed stops within the stopping horizon, gas and brake input are excluded.
Frame time is 0.05 s; distance integrates recorded speed. UNKNOWN is not proof of an empty road.

These recordings contain only one actual trajectory. Main Legacy ON, main Legacy OFF,
round 4 and round 5 cannot each have distinct measured driving-time/distance outcomes on
that same recording. The recorded exposure is common to all policies; the policy comparison
is **model-authorized exposure**, not a simulation of how the truck would have driven.
A zero in the Legacy-ON authority column does not claim zero actual underspeed.

## Round-5 replay evidence (baseline)

`tools/rivpilot/replay/combined_speed.py` runs the arbiter and the map gate over
archived rlogs, frame by frame, with the recorded model, radar, car and GPS messages,
and writes `frames.csv`, `events.csv`, `routes.csv` and `report.md` (no coordinates).
It bypasses `LongitudinalPlanner.update`, `switch_model`, transition easing, acceleration
boost, SLA/curve target selection, the live MPC solve and solution validity, final
acceleration/shouldStop selection, and wire/HUD publication. Recorded FCW substitutes
for the current MPC crash counter. It cannot establish applied-output or departure safety;
planner-output tests cover those paths separately. The replay also does not reconstruct
SubMaster alive/valid tables: model validity defaults true and the latest radar is reused
without an age check. Plan shape and finite-value validation still run. Accumulated selfdriveStateSP button indications are consumed when present; older logs without them expose only the sampled direct button events.

It is open-loop: the truck's speed is the recording's, so where the arbiter would have
held the set speed the later frames still show the recorded slowdown. Every figure below
is produced by `tools/rivpilot/replay/summarize.py` from those CSVs.

Four archived routes, Colorado database rebuilt from the archived PBF with schema 6.
Each map/no-map run processes 100,742 model frames across 87 segments (47,307 active frames).
No engaged mapped-sign hold occurs in these recordings; synthetic planner-output tests cover that case.
The full-road Colorado database is 499 MiB. The lookup remains bounded by its tile cache; the replay timings below cover lookup cost, not on-device validation. Missing or ambiguous travel geometry still admits the model conservatively.

2f/11 (generated from events.csv): model from 39 mph (stop_ahead, 15.0 s before stop); signal 19 m applies=True.

### Round-5 admission and cost

Generated from the replay CSVs. The cost is large: the conservative rule admits many ordinary slowdowns.

| Route | Model frames / active | Round-4 model share → now | Re-admitted non-stop episodes (entry mph) |
|---|---:|---:|---|
| 0000002c | 4026/6638 | 3.31% → 60.65% | 1 (40.2) |
| 0000002d | 4422/8129 | 23.16% → 54.40% | 2 (35.6, 34.4) |
| 0000002f | 7434/9847 | 7.60% → 75.50% | 5 (22.9, 49.8, 39.1, 29.0, 14.1) |
| 00000022 | 18076/22693 | 38.38% → 79.65% | 0 (none) |

Eight previously refused non-stop episodes are partially or fully re-admitted. Two additional re-admitted
slowdown labels overlap the 30-second approach to a recorded stop and are excluded from that drag count.
Episodes and speed ranges come from the unchanged pre-addendum CSV, not newly split event windows.

Onset audit: **12/12 approaches admitted at zero frames**. At the first braking frame, five have CLEAR,
one CONTROL_AHEAD, and six UNKNOWN evidence. This includes all model-driven stops plus the mapped-control approaches
(the map may still say CLEAR at their earliest braking onset). Both confirmed missing controls are
included. There are no remaining onset outliers; 30- and 120-second window checks also give 12/12 at zero frames.

Onset is the first active, non-gas frame with recorded e2e negative target AND negative model request
within 60 seconds before the stop, including arbitrarily weak braking. Delay is to arbiter authority,
not vehicle brake application. `tools/rivpilot/replay/stop_admission.py` emits every onset and the
per-map-state distribution. Planner easing and physical actuator delays are not measured by this audit.

The former UNKNOWN delays (up to 206 frames) came from ask thresholds and entry confirmation.
Cached CLEAR was not their cause: route 22 had no map lookups. Stop-bound/ambiguous admission now
bypasses those thresholds in every map state and cannot be vetoed by a retained CLEAR.

No model/system stop is now refused on approach. Of the four previously flagged stops, three are
now admitted; 2f/3 is correctly labeled **driver, brake pedal, gas**, not system/lead.
All four cease carrying a refused-stop flag; the driver turnaround is not a system stopping obligation.

| Route | Segment/time | Re-admitted non-stop speed range (mph) | Newly admitted formerly refused frames |
|---|---|---:|---:|
| 0000002c | 5/37.1 | 40.2 → 19.7 | 117 |
| 0000002d | 5/21.6 | 35.6 → 34.4 | 75 |
| 0000002d | 5/27.8 | 34.4 → 34.0 | 22 |
| 0000002f | 4/46.0 | 22.9 → 16.1 | 72 |
| 0000002f | 9/7.6 | 49.8 → 44.6 | 42 |
| 0000002f | 9/25.2 | 39.1 → 11.3 | 213 |
| 0000002f | 12/20.9 | 29.0 → 13.0 | 214 |
| 0000002f | 12/43.7 | 14.1 → 11.2 | 32 |

The soft-stop rig uses real `SubMaster`, `LongitudinalPlanner.update` and `LongControl`, with deterministic
MPC outputs and an ideal vehicle integrator (no actuator delay/tire model). At 0.52 m/s with sustained
`shouldStop` and −1.0 or −1.9 m/s²: peak 1.62 → 0.62 m/s; distance to standstill 7.587189 → 1.033855 m.
The 3-frame revoke occurs on every qualifying run; one-/two-frame dips preserve go. This is not road validation.

### With the map

| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map | Refused recorded under-speed | Recorded under-speed | Lookups mean / p99 / max | Horizon max |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| 0000002c | 6638 | 76 % | 61 % (4026 frames) | 0 frames (0.0 s) | 0.0 s | 63.5 s | 0.07 / 0.19 / 0.87 ms | 613 m |
| 0000002d | 8129 | 63 % | 54 % (4422 frames) | 9 frames (0.5 s) | 0.5 s | 100.0 s | 0.06 / 0.16 / 0.84 ms | 570 m |
| 0000002f | 9847 | 90 % | 75 % (7434 frames) | 6 frames (0.3 s) | 0.3 s | 358.1 s | 0.05 / 0.11 / 0.87 ms | 589 m |
| 00000022 | 22693 | 61 % | 80 % (18076 frames) | 0 frames (0.0 s) | 0.0 s | 98.2 s | 0.0 / 0.0 / 0.0 ms | 0 m |

| Event kind | Events | yes | review | no | n/a |
|---|---:|---:|---:|---:|---:|
| underspeed | 9 | 3 | 0 | 6 | 0 |
| stop | 29 | 12 | 0 | 0 | 17 |
| pull-away | 11 | 8 | 3 | 0 | 0 |
| slowdown | 103 | 52 | 51 | 0 | 0 |

Every event that is not a plain `yes` (the full tables are in the replay report):

| Kind | Route/seg/s | From → min mph | Set | Lead | Recorded | Map | Control | Arbiter | Meets req. | Note |
|---|---|---|---:|---|---|---|---|---|---|---|
| slowdown | 0000002c/2/8.1 | 67.0 → 67.0 | 68.0 | no | other | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002c/2/41.8 | 68.0 → 67.6 | 68.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002c/2/49.5 | 68.1 → 66.4 | 68.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002c/3/5.5 | 67.2 → 67.1 | 68.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002c/3/10.0 | 67.5 → 42.8 | 68.0 | no | model (e2e) | clear | signal 222 m applies=True | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002c/7/54.4 | 43.8 → 43.7 | 50.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| underspeed | 0000002c/7/59.8 | 43.8 → 43.8 | 50.0 | no | model (e2e) | clear |  | cruise 94% of frames | no | the model has the speed for 6% of the episode |
| pull-away | 0000002d/9/24.3 | 0.0 → 0.0 | 65.0 | yes | system/e2e | unknown | signal 24 m applies=True | lead moves at +32.0 s; no model go; model held throughout; truck moved at +61.4 s (driver); hold light; stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| slowdown | 0000002d/2/10.1 | 46.1 → 46.0 | 50.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/2/15.6 | 46.5 → 43.7 | 50.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/2/21.1 | 42.1 → 40.6 | 50.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/2/28.8 | 41.7 → 41.3 | 43.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/3/23.6 | 42.0 → 42.0 | 42.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/3/44.0 | 42.0 → 42.0 | 42.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/4/32.7 | 42.0 → 42.0 | 42.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/5/17.9 | 36.4 → 35.6 | 42.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/5/21.6 | 35.6 → 34.0 | 42.0 | no | model (e2e) | clear |  | model 93% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/7/21.2 | 61.6 → 60.9 | 62.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/7/31.3 | 63.9 → 63.6 | 65.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/7/49.4 | 65.1 → 64.8 | 65.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/7/54.6 | 65.0 → 64.9 | 65.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002d/8/16.5 | 65.0 → 64.5 | 65.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| underspeed | 0000002d/2/3.6 | 44.3 → 44.3 | 50.0 | no | model (e2e) | clear |  | cruise 93% of frames | no | the model has the speed for 7% of the episode |
| slowdown | 0000002f/1/59.8 | 26.6 → 21.5 | 26.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/2/12.7 | 23.3 → 22.9 | 29.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/2/18.6 | 23.1 → 23.0 | 34.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/2/24.7 | 23.3 → 21.9 | 34.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/2/40.5 | 27.1 → 26.1 | 34.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/3/40.9 | 20.9 → 19.5 | 20.0 | no | other | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/4/41.2 | 25.5 → 11.2 | 25.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/6/18.9 | 59.0 → 53.2 | 25.0 | no | other | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/6/27.1 | 48.5 → 43.2 | 30.0 | no | other | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/6/46.7 | 64.3 → 57.9 | 30.0 | no | other | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/7/11.2 | 66.1 → 63.8 | 68.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/8/11.0 | 49.8 → 44.9 | 70.0 | no | model (e2e) | clear | signal 290 m applies=True | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/8/58.6 | 56.1 → 43.1 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/9/16.0 | 43.7 → 11.3 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/10/8.9 | 50.5 → 48.4 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/10/16.0 | 49.0 → 45.9 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/10/36.0 | 46.1 → 43.3 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/10/55.6 | 45.0 → 44.5 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/11/0.2 | 44.7 → 44.4 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/11/9.4 | 44.7 → 37.2 | 56.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/12/4.8 | 27.9 → 27.2 | 29.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/12/10.0 | 27.9 → 27.7 | 35.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/12/20.3 | 29.0 → 11.3 | 35.0 | no | model (e2e) | clear |  | model 98% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 0000002f/12/41.7 | 15.2 → 11.2 | 35.0 | no | model (e2e) | clear |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| underspeed | 0000002f/2/32.6 | 22.4 → 22.3 | 34.0 | no | model (e2e) | clear |  | cruise 94% of frames | no | the model has the speed for 6% of the episode |
| underspeed | 0000002f/10/48.8 | 43.3 → 43.3 | 56.0 | no | model (e2e) | clear |  | cruise 93% of frames | no | the model has the speed for 7% of the episode |
| underspeed | 0000002f/12/12.3 | 27.7 → 27.6 | 35.0 | no | model (e2e) | clear |  | cruise 92% of frames | no | the model has the speed for 8% of the episode |
| underspeed | 0000002f/12/36.6 | 11.3 → 11.3 | 35.0 | no | model (e2e) | clear |  | cruise 91% of frames | no | the model has the speed for 9% of the episode |
| pull-away | 00000022/10/16.7 | 0.0 → 0.0 | 65.0 | yes | system/e2e | unknown |  | lead moves at +2.1 s; no model go; model held throughout; truck moved at +45.1 s (driver); stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| pull-away | 00000022/38/42.7 | 0.0 → 0.0 | 55.0 | yes | system/e2e | unknown |  | lead moves at +19.6 s; no model go; model held throughout; truck moved at +20.8 s (driver); stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| slowdown | 00000022/7/26.8 | 72.0 → 71.6 | 72.0 | no | other | unknown |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 00000022/7/48.9 | 71.8 → 71.6 | 72.0 | no | model (e2e) | unknown |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 00000022/7/58.4 | 71.9 → 69.9 | 72.0 | no | model (e2e) | unknown |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 00000022/8/14.5 | 72.0 → 71.8 | 72.0 | no | other | unknown |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 00000022/8/39.6 | 72.1 → 72.0 | 72.0 | no | other | unknown |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 00000022/17/31.9 | 45.1 → 45.0 | 52.0 | no | model (e2e) | unknown |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |
| slowdown | 00000022/17/41.3 | 46.4 → 45.1 | 52.0 | no | model (e2e) | unknown |  | model 100% of frames | review | no map evidence and no lead: model slowdown allowed unverified |

Mapped-control stops, holds and hand-backs:

| Kind | Route/seg/s | From → min mph | Set | Lead | Recorded | Map | Control | Arbiter | Meets req. | Note |
|---|---|---|---:|---|---|---|---|---|---|---|
| stop | 0000002c/9/18.1 | 42.0 → 0.0 | 23.0 | yes | driver, brake pedal, gas | control_ahead | signal 16 m applies=True | model from 42 mph (stop_ahead, 15.0 s before stop) | n/a | driver stop: openpilot was not controlling the speed on the approach |
| stop | 0000002d/1/11.9 | 21.7 → 0.0 | 20.0 | yes | driver, brake pedal, gas | control_ahead | all_way_stop -2 m applies=True | cruise (model did not ask) | n/a | driver stop: openpilot was not controlling the speed on the approach |
| stop | 0000002d/9/24.3 | 40.6 → 0.0 | 65.0 | no | system (model) | control_ahead | signal 24 m applies=True | model from 41 mph (braking, 15.0 s before stop) | yes | model stop at a mapped control |
| pull-away | 0000002d/9/24.3 | 0.0 → 0.0 | 65.0 | yes | system/e2e | unknown | signal 24 m applies=True | lead moves at +32.0 s; no model go; model held throughout; truck moved at +61.4 s (driver); hold light; stopped lead interlock | review | model held after the lead left and the driver moved the truck; the recorded model held too |
| stop | 0000002f/11/45.6 | 39.2 → 0.0 | 56.0 | yes | system (model), brake pedal | control_ahead | signal 19 m applies=True | model from 39 mph (stop_ahead, 15.0 s before stop) | yes | model stop at a mapped control |

### Historical replay without the map (all evidence unknown)

| Route | Active frames | Recorded e2e | Arbiter gives the model | Asks refused by map | Refused recorded under-speed | Recorded under-speed | Lookups mean / p99 / max | Horizon max |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| 0000002c | 6638 | 76 % | 66 % (4380 frames) | 0 frames (0.0 s) | 0.0 s | 63.5 s | 0.0 / 0.0 / 0.0 ms | 0 m |
| 0000002d | 8129 | 63 % | 59 % (4797 frames) | 0 frames (0.0 s) | 0.0 s | 100.0 s | 0.0 / 0.0 / 0.0 ms | 0 m |
| 0000002f | 9847 | 90 % | 80 % (7899 frames) | 0 frames (0.0 s) | 0.0 s | 358.1 s | 0.0 / 0.0 / 0.0 ms | 0 m |
| 00000022 | 22693 | 61 % | 80 % (18076 frames) | 0 frames (0.0 s) | 0.0 s | 98.2 s | 0.0 / 0.0 / 0.0 ms | 0 m |

| Event kind | Events | yes | review | no | n/a |
|---|---:|---:|---:|---:|---:|
| underspeed | 9 | 2 | 0 | 7 | 0 |
| stop | 29 | 12 | 0 | 0 | 17 |
| pull-away | 11 | 8 | 3 | 0 | 0 |
| slowdown | 103 | 47 | 56 | 0 | 0 |


## Recorded-plan validation limits

The earlier 65.00 mph preferred-speed sweep used a clean synthetic curved plan. It
did not demonstrate recovery with recorded plan noise. The committed
`tools/rivpilot/tests/recorded_plan_loop.py` now exercises the real planner/SubMaster
with twelve sanitized recorded trajectory windows from nine logs, scaled to simulated
speed with the action offset removed but its zero-mean recorded action noise retained. MPC and unrelated SLA/curve controllers remain
deterministic seams; the model is not rerun at the counterfactual speed.

The prior 191.8 s posted-limit exposure is an **open-loop lower bound**, computed by
masking the one recorded trajectory with authority. It cannot measure additional drag
that a persistent model preference creates in closed loop. Recorded surface-road
shapes still expose this limitation; do not interpret the clean sweep as a cure.

## No silent slowdown (build 4)

Owner mandate: drive the set speed or the limit; slow only for a real reason. The I-25 decay
of the 2026-12-09 drive (64 s of weak model braking, about -0.13 m/s², on a straight, empty,
clear motorway: 62 to 42 mph against an 80 mph selection, the model's plan never reaching a
stop, nothing announced) is the motivating case. Three things close it.

**The final-limiter explanation** (`longitudinalPlanSP.finalLimiter`, every planner frame):
the effective base target and the cap that set it (`baseTarget`, `baseSource`), every
candidate in the planner's minimum with its acceleration and stop flag (`candidates`:
mpc, cruise, model, leadGuard, leadBrake, holdStop, curve), which one won (`winner`), what bounded
it after the minimum (`limiter`: none, handbackEasing, invalidInputs, recoveryRamp), who owns
the stop (`stopOwner`), input validity (`modelValid`, `radarValid`, `mpcValid`, `planValid`,
`inputsHealthy`), what backs the model's authority (`modelAuthority`: cruise, autospeed,
hard, standstill, strictStop, mappedControl, lead, developingStop, request, retained) and
whether it is retained without an evidence-backed reason (`modelRetained`), whether map/junction
evidence already declined the model request (`modelRefused`), the lead guard
and lead brake timers, the recovery ramp, the hand-back blending and the final acceleration.
`speedGuard` carries the guard below: `state`, `deficit`, `deficitSeconds`, `reasons`,
`alert`, `chime`, `uncertainStop`, `recovery`, `episodes`, `sessionNonce`, `allowanceRemaining`,
`noMotionSeconds`.

**The speed guard** (`combined_speed/speed_guard.py`, pure logic fed by the planner after its
final selection; runs whenever openpilot controls the speed, in combined mode and Autospeed):

- A deficit is vEgo more than 3 mph (`DEFICIT_MPH`) below the effective base target. It is
  unexplained when no evidence-backed reason holds this frame: a lead constraint (lead MPC,
  lead guard or brake, stopped lead, lead-backed authority), a curve cap (model curve offset,
  SCC vision/map or curve source, the turn grip budget), an SLA limit transition (only while the capnp source is SLA; a stalk-bound
  source revokes this reason, and the allowance remains bounded to 5 s after the
  base target fell), an identified mapped control, a driver action (gas, brake, override), a
  forced slowdown, degraded inputs, actuator saturation (2 s of commanded acceleration the
  truck does not deliver), a credible stop (the model's strict stop evidence, or a developing
  stop for at most one 10 s horizon), a standstill, a hold, or a bounded progress allowance.
  `modelControls`, `asking` and reason none are not reasons.
- After more than 5 s (`DEFICIT_S`) of unexplained deficit the default action is the
  persistent "Speed below target / Check road / take control" alert. Recovery may expedite
  a nonbraking reset only with fresh GPS and CLEAR map evidence covering the stopping horizon,
  healthy inputs, no radar track, no curve cap, no driver intervention, and an affirmative
  nonbraking forecast. The proof is checked again on the arbitration frame. ANY model braking
  request remains eligible for its ordinary admission; uncertainty is never a reason to discard
  a brake. There is no post-recovery refusal timer. New hazards and clearance loss revoke
  recovery immediately. The primary speed-policy fix remains the map/junction arbiter.
- Recovery uses the existing handback easing and acceleration envelope. If it makes no progress
  for 5 s, the guard alerts. The alert stays until speed is within 1 mph of target, a reason
  explains the deficit for a full second, the driver acts, or longitudinal control ends.
  The alert is visual only. Start and resolution are logged. `speedGuard.chime` remains a
  diagnostic field for the first second of an episode, and `sessionNonce` and `episodes`
  identify guard episodes across planner restarts.
- Bounded progress allowance: after engage or a base-target increase, frames in which the planner
  accelerates or the speed rises are excused for the time the cruise ramp needs (deficit over
  0.3 m/s², 5 to 30 s); frames without progress still count.
- Confirmed-go / no-motion timeout: a published release or departure after which the truck does
  not move for 5 s (`NO_MOTION_S`), with no stopped lead close ahead, no hold and no pedal,
  raises the same alert on its own timer.
- An uncorroborated stop (the model stopping on its own strict evidence with no mapped control
  ahead and no lead) is visible as the "Uncertain stop ahead / Model stopping, not on map"
  alert (`uncertainStop`, no chime) and is never overridden.

**Braking retention in the arbiter**: ambiguous requests, sustained braking and finite
braking under degraded inputs retain the existing admission and retention rules. No elapsed
watchdog timeout expires them. A developing stop becomes unexplained after 10 s of continuous
forecast uncertainty, so the guard can alert, while its braking authority remains intact.
Curve braking remains an independent final candidate when model speed authority is absent.
Uncorroborated strict stops are visible in both combined mode and Autospeed. A map/junction
refusal is evidence-backed and is not classified as an unresolved model request or uncertain
stop. It does not excuse an unrelated failure to make progress toward the target.

Thresholds are starting values to validate on the road. Autospeed's accelerations are
unchanged by the guard (the alert only); combined-off behaviour stays pinned to upstream.

## Settings and telemetry

- `RivPilotCombinedSpeed` (default off; the settings screens lock it while driving, but sunnylink's remote settings interface does not check and the planner rereads it every 0.5 s; Builds 4 to 9 turned it on for Rivians): comma four driving settings
  ("combined speed control"), comma 3X Cruise panel ("Combined Speed Control"), sunnylink
  Cruise panel. Off restores Autospeed exactly. The Legacy toggle wins over both.
- `longitudinalPlanSP.combinedSpeed`: `enabled`, `modelControls`, `reason`,
  `mapEvidence`, `mapAvailable`, `mapControlDistance`, `mapControlKind`, `mapStatus`,
  `mapLookaheadDistance`, `asking`, `suppressed`, `go`, `hold` (none/sign/light),
  `holdStop`, `modelValid`.
- `longitudinalPlanSP.finalLimiter` and `longitudinalPlanSP.speedGuard`: see "No silent
  slowdown" above; published every planner frame in every mode.
- With the setting off the planner runs the upstream switching path unchanged (Legacy
  applied on its refresh frame, above 5 m/s unless nothing is controlled); the arbiter is
  idle and nothing here is in the candidates. Switching the combined setting off mid-drive
  brings the model back in on that refresh frame at any speed, as the arbiter's own
  switching rule lets it in; the held stop is dropped with it, as Autospeed has none, and
  acceleration rises from the value last sent at 1 m/s³ (a departure's ramp continues).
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
- The map can miss controls. Stop-bound model requests are admitted even under CLEAR,
  including phantom stops; use the gas to override. A finite model horizon cannot prove
  what the model will ask later. Driver attention is required at every intersection.
- A stop sign is recognised from the map evidence at the standstill. At an unmapped stop
  sign the stop is released by the model's go, as Autospeed; R6 holds only for mapped signs.
- The model's go at a standstill depends on the model; with a lead ahead the lead MPC
  takes over after the go, which pulls away more firmly than the model.
- The stop hold (the planner's shouldStop candidate) engages only once the truck has actually
  stopped: `carState.standstill` or below 0.3 m/s. A crawl at or below 1.5 m/s behind a creeping
  lead, the last metres of a stop approach, or a dip after a released sign is never a forced stop
  (the model, the lead MPC and cruise decide it, as with Autospeed). The one exception is an
  unreleased mapped stop sign still ahead inside its 30 m window: that stop is held at any crawl
  speed, so the sign cannot be rolled through. The driver's release is remembered while that
  sign stays in the window, so a creep past it that dips is not held again even if the mapped
  position reads a few metres ahead; the next unreleased sign is held again even if it is only 4 m away.
  Identity is the OSM node ID carried through lookup, cached evidence and planner
  inputs; distance changes never identify a new control. A different node revokes
  the per-control state, including hold kind and every release counter, before
  handling a fresh press. An accepted departure is separate from control identity: a
  new light or map dropout cannot cancel it. A new unreleased SIGN ahead does cancel it.
  UNKNOWN preserves the identity for at most 40 planner frames (2 s) or 15 m of
  integrated travel, whichever comes first. The same node can recover with position
  error without a mid-intersection crawl hold; a different unreleased sign ahead holds immediately.
  Definite absence / leaving the control window or expiry discards that memory.
  Evidence without a node ID cannot retain a moving sign release.
  Crawl and pull-away feel require a road check.
- A '+' or resume press the model does not accept within 2 s lapses, and the press looks dead
  for those 2 s; the gas always overrides.
- Cached CLEAR can persist up to 2 s through UNKNOWN results other than missing coverage; missing coverage invalidates it immediately.
- The lookup thread shares the planner process; a slow database read delays nothing on
  the control path (the evidence is just stale, then unknown) but does take CPU.
- The planner-level tests (`test_model_controls_speed.py`) replace the MPC solver result,
  so they run in the host gates with the setting on and off; the solver itself is not
  exercised there.

### Offline validation limits and unchanged behavior

Round 12 adds ideal-vehicle closed-loop tests through the real planner and SubMaster,
with a deterministic MPC solver and isolated unrelated cap controllers. These complement
archive authority/exposure masks; neither predicts the model's response at a different
vehicle speed. No road validation has been performed. Driver attention is required at
every intersection. The audit fixes removed the 1.5 m/s crawl hold (NB5): the hold now
engages once stopped. Ordinary non-hard entry easing (NB6) uses 8 m/s³, bounded above by Autospeed's
continuous model candidate so comfort cannot postpone the brake. This safety exception
can exceed 8 m/s³; hard braking/FCW and the urgent closing-lead guard remain immediate.
Transient corroborated braking outside that guard uses the same 8 m/s³ ramp and
Autospeed ceiling, additionally capped at zero so it never accelerates toward the lead. `test_combined_audit.py` pins
these cases closed loop and `test_combined_off_trace.py` pins OFF to the upstream planner
over a seeded 4000-frame drive.


### Closing-lead acceleration guard (combined ON only)

A radar lead alone does **not** admit model authority. Motorway authority still
requires strict stop evidence, hard braking/FCW, mapped CONTROL_AHEAD, standstill,
or the existing three-frame −1.0 / five-frame −0.6 m/s² braking confirmation.
Authority admitted by those rules retains the existing one-second reset-evidence
release; there is no separate lead-only latch.

Independently, either radar track closing by more than 0.3 m/s within 15 seconds
TTC or two seconds headway adds `min(unboosted model + curve, 0)` to acceleration
selection. The margin rejects relative-speed noise; 15 seconds covers the native
8-second closing case before the MPC brakes; two-second headway covers close
slower traffic without the former three-second authority admission. It retains
the guard until closing is at most 0.1 m/s for 1.5 seconds with a usable track
still reported. Losing all usable tracks caps the remaining hold at 0.75 seconds;
flickering quiet tracks do not restart it. Positive acceleration on release uses
the existing recovery ramp.
Disengaging or disabling combined clears the timer. Invalid radar retains the
existing degraded-input acceleration inhibition; it cannot enable acceleration.

The guard does not change the authority latch or wait for reset_evidence. Stock
boost is nonnegative for every filter history, so the unboosted candidate bounds
the OFF model candidate inside the original closing envelope, even when ON has
reset its boost filters and OFF has continuously updated them. MPC and cruise remain in the minimum. This
is a scoped command bound, not a universal ON/OFF trajectory equivalence claim.
Outside the envelope and its expiry, ordinary combined cruise resumes; equal-speed
or remote slowly closing leads do not trigger the guard.


### Settling and guard release

Guard entry remains >0.3 m/s closing in the existing TTC/headway envelope.
An active guard stays active while either track closes >0.1 m/s; exit needs
1.5 s continuously at or below 0.1 m/s while a finite, present track remains.
Without a usable track, at most 0.75 s remains. In the
0.1–0.3 m/s band, braking tapers toward 0.15 m/s closing at no more than
1 m/s³ upward jerk. The 0.15 target sits inside the hysteresis band, avoiding
repeated release/re-entry as speed quantization crosses the 0.1 threshold.
This shoulder is outside the original entry envelope; inside that envelope,
the OFF command with the same MPC, curve and pre-update cruise state is an
upper bound, independently of boost-filter history. This does not compare two
independently evolved trajectories or extend the guarantee into the shoulder.

Entry from positive acceleration requests a 1 m/s³ downward ramp, capped by
the unboosted model-plus-curve request. This history-independent safety bound
wins over comfort, even when a particular OFF boost history would permit a
softer entry. A positive entry persists only when the raw request permits it;
a negative raw request may require an immediate step. MPC braking is never eased.

The release ramp tapers braking as well as acceleration: for example, going
from −1.2 to zero at 1 m/s³ takes 1.2 s and loses about 0.72 m/s (1.6 mph)
relative to zero acceleration. This does not retain model authority.
Both tracks block authority reset. Primary leadOne blocks stopped departure;
secondary leadTwo blocks departure only when `radar` confirms a radar match.
A persistent vision-only secondary hypothesis therefore cannot indefinitely
veto “+” or gas release. Persistence alone would not resolve that phantom.
The physical gas override is unchanged. A guard-winning
candidate retains the MPC radar-lead source when available, keeping the
lead display on radar rather than switching it to model leads.

The guard does not restore following distance after radar loss. The native
30-frame dropout ends at about 0.92 of the MPC following-distance target;
pre-guard stock ACC measured 0.88–0.93. Braking during a dropout and subsequent
release are command protections, not a following-distance recovery controller.

The PR #35 follow-up raw-exit hold study found that longer quiet-track
confirmation reduces cycling, while filtered exit and minimum-on-time variants
helped little or worsened it. The guard therefore uses named 1.5 s reported-track
and 0.75 s lost-track holds, with unchanged raw entry and exit-rate thresholds.
The native noisy-settling case uses seeded AR(1) lead-speed noise with 0.29 m/s
marginal deviation and 0.47 lag-one correlation. It compares the previous 0.75 s
policy with the new hold in the same production planner and requires at least
50% fewer transitions and acceleration sign changes, without a smaller minimum
gap. Longer episodes are expected; the no-track expiry and lane-change recovery
are checked separately. Entry remains immediate and unfiltered, including the
history-independent raw-model bound that takes priority over comfort.


### Control identity and departure state (round-four audit)

`ControlState` owns the OSM node ID, hold kind, driver/model/sign releases, go latch,
confirmation counters, release expiry and UNKNOWN memory. An identity change replaces
that record wholesale and derives the new hold kind. `departing` belongs to the vehicle,
not the map node; it becomes true only after an accepted go hands authority back.

```mermaid
stateDiagram-v2
    [*] --> Held
    Held --> Pending: driver press or confirmed model go (not SIGN)
    Pending --> Held: unaccepted for 2 seconds
    Pending --> Departing: valid go and model authority handed back
    Departing --> Departing: CLEAR, UNKNOWN expiry, or new LIGHT (replace ControlState)
    Departing --> Held: new unreleased SIGN ahead, hard brake, close stopped lead, or renewed stop
    Departing --> Moving: above 1.5 m/s
    Moving --> Held: subsequent stop or unreleased sign at crawl
```

UNKNOWN keeps node identity for at most 40 frames / 15 m, as before. Expiry discards
sign-specific permission; it does not revoke an already accepted departure. If a SIGN
stop has not been released and accepted, the replacement record retains that unresolved
hold kind without the expired node identity. Map loss alone cannot turn a sign into an
unmapped model-go stop. A newly identified LIGHT still replaces the hold kind. A newly
identified sign ahead must still be released separately. A light's new identity resets
`Hold.SIGN` to `Hold.LIGHT`, so model go is available without another driver press.

**Nearby-sign limitation (N3):** two signs 24 m apart can still cause an early hold
between their stop lines. With exact positions, nearest-by-absolute-distance changes
identity just past the midpoint (the regression samples −11/+13 then −13/+11 m).
At crawl speed the existing R6 rule holds any unreleased sign inside 30 m. Choosing
“next ahead” as soon as sign 1 is behind would activate that same hold even earlier.
Deferring the hold to sign 2 needs reliable stop-line positioning and a separate approach
policy; it cannot safely be achieved by transferring sign 1's release. This limitation
is retained and tested, rather than claiming precise stop-line behavior from these inputs.

### Action-only preference and recorded-plan limits (N4)

Initial ambiguous braking remains admitted. After the existing one-second nonbraking
reset has handed back, a weak action alone cannot repeatedly reopen the same episode
on CLEAR with no relevant lead and an effectively constant-speed plan. The action must
remain above the existing −1 m/s² firm-brake threshold; the forecast must stay within
0.01 m/s of its initial speed, with a tail range at most 0.02 m/s and terminal trend at
most 0.01 m/s². This narrow rule only retains an existing inhibition. It never initiates
hand-back. A falling forecast, strict/hard stop, relevant lead, mapped control, UNKNOWN,
or invalid input ends it. The flat-plan 48-in-65 regressions cover action preferences
from −0.05 to −0.65 m/s² and recover at least 64.5 mph.

R13's fixture contains twelve recorded quiet trajectory windows from nine rlogs, but
intentionally strips original action offsets. The action preference in its loop is
synthetic. Running all twelve windows at their recorded road classes for 60 seconds
with a synthetic 48 mph preference gives 65 mph for the four motorway windows and
about 48–49.5 mph for the eight primary/trunk windows, both before and after this change.
At 48 mph their median intra-plan dips span 0.024–0.156 m/s and median tail ranges
0.033–0.087 m/s: they are not the exact flat-plan repro. This is evidence that noisy
surface-road forecasts can still retain drag in the counterfactual harness, not proof
of an original recorded 48-in-65 event. The narrow fix does not resolve that broader
limitation. Broadening the surface-road reset tolerances is deliberately deferred until
matched original action/trajectory stop and cruise sequences can distinguish harmless
noise from an early stop approach. The model's braking retains priority meanwhile.

## Autospeed clear-road recovery

With `RivPilotCombinedSpeed=0` and Legacy Speed Control off,
`RivPilotSpeedRecovery` (persistent boolean, default **1**) lets a nearly neutral
model acceleration recover toward the existing effective cruise target. Set it to
`0` to restore the original Autospeed minimum; the planner refreshes it within
0.5 seconds. Combined Speed ON does not use this feature.

Recovery starts beyond 3 mph below target (the speedBelowTarget threshold) and
continues until within 1 mph. `SPEED_RECOVERY_MIN_EGO` requires at least 25 mph
(11.18 m/s), and `SPEED_RECOVERY_MIN_TARGET` requires a target of at least 40 mph
(17.88 m/s). These floors preserve deliberate low-speed model behavior on surface
streets, including a 39 mph map target. Only float32 roundoff is tolerated at the boundaries.
Every frame reuses SpeedGuard's explanations and the arbiter's stop/lead
classification. Engagement, healthy model/plan/radar/MPC inputs, no driver override,
no forced deceleration, no lead constraint, no binding curve/map cap and no
credible/developing stop are required. Both raw and eased/boosted model acceleration
must be at least -0.02 m/s² (`SPEED_RECOVERY_BRAKE_ACCEL`, independent of
`CURVE_OFFSET_ACCEL`), and `shouldStop` must be false. The deadband tolerates tiny
model dither (about -0.003 m/s²) while preserving early stop easing; no lead, curve or stop veto is relaxed. Non-finite inputs also block recovery.

Only the model acceleration candidate can rise: it is bounded by cruise,
`get_max_accel`, turn grip and the cruise jerk table measured from the last output.
MPC and all stop candidates retain their minimum/stop veto. When the deficit
resolves within 1 mph, the command tapers down to the model candidate using that
same jerk table. Every safety exit, including a hazard during this taper, restores
the ordinary model candidate immediately: lead, stop, curve, driver override,
model braking, disengagement, saturation, unhealthy inputs or either floor.
The effective speed target is unchanged. Final-limiter `recovering` identifies
frames where recovery or its successful-exit taper raises the model candidate.

Once SpeedGuard reports actuator saturation during recovery, recovery stays off
for the rest of that deficit episode. It can re-arm only after the deficit resolves,
disengagement, or a fresh effective-target step greater than 0.5 m/s (the existing
SpeedGuard target-step threshold). A cleared saturation timer alone cannot restart it.

The thresholds do not prove the road is clear; they reuse available planner evidence.
Archived-input replay and a simulated plant cannot predict how the driving model
would respond at the recovered speed. This is experimental control behavior and
requires separate vehicle validation before relying on it on the road.
