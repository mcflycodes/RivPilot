# Junction-priority gate, phase 2

The optional combined-speed mode can hand ambiguous model slowing back to cruise
on primary, trunk and secondary roads after one second of uninterrupted positive
junction clearance. No defaults, speed-limit policy, lateral control, acceleration
limits, stop-release policy or device files change. The longitudinal planner has
no new hook; its existing combined controller carries one additional input.

## Evidence rules

- The ordinary control lookup must be CLEAR, with no applicable or unresolved
  control ahead, at the line, or inside the passed-control retention window.
- On the map worker, match a directed road edge, reconstruct its position in OSM
  way order, and walk the corridor for `max(120 m, 2 * stopping_horizon_m(speed))`.
  The stopping horizon includes the existing lookup, evidence-age, braking and
  actuator delay margins. Do not clamp the doubled horizon back to 1 km.
- Every traversed way must have complete noncircular phase-1 geometry, the eligible
  road class, legal direction, matching reconstructed length and retained coverage.
  Way splits require exactly one legal continuation within 45 degrees, matching
  road identity, exactly one cross-approach record for the continuation, and its
  complete noncircular geometry even when the horizon ends at the split. Competing projections, forks, loops and missing geometry deny.
  Reconstruction is capped at 4096 edges and cached for at most 64 ways per map.
- Every junction in the corridor must lack control evidence and have positive
  priority evidence for its incoming cross approaches. Unknown or minor incoming
  approaches deny. A proven continuation alone is not a cross road. A split at a
  real intersection that the phase-1 flags mark unknown remains unknown.
- The replication timestamp must be timezone-aware, not in the future, and no more
  than 30 days old. Missing timestamps, unsupported/legacy extensions, integrity
  failures, malformed payloads and partial horizons deny. Thirty days is a
  conservative freshness policy, not a guarantee that the road is unchanged.
- All loaded extracts whose road-coverage cell contains the position must agree.
  Extracts outside that cell do not vote; an overlapping stale or legacy map vetoes.
- Clearance is separate from ordinary control evidence. It is never held through
  UNKNOWN, invalid GPS, stale samples, stale evidence or worker failure. The
  controller also rejects a proof whose speed horizon is shorter than the current
  ego-speed horizon. Older replay evidence lacking the field means false.

The arbiter requires valid model, plan and longitudinal inputs, at least 5 m/s,
CLEAR, no relevant lead and no stop hold. Strict stop predictions, shouldStop,
FCW/hard braking and sustained braking always win. Loss of proof, a relevant lead,
a mapped control or a strict stop re-admits an ambiguous braking request on the
next planner frame. Existing MPC and curve candidates remain in the minimum.

## Verification

`test_combined_junction.py` contains synthetic map construction, adapter, arbiter
and planner replay checks. The planner replay goes through the actual SQLite
lookup and controller, with the existing deterministic MPC seam. Its five cases
are green-through-style drag, red, stop, unknown junction and missing data.
Running those cases with the three combined-speed product modules from baseline
`2335943d9` produces **one behavioral failure (green-through) and four passes**;
with phase 2 all five pass. No private drive samples or coordinates are copied.

`osm/tests/test_junction_route.py` additionally builds maps through the actual OSM
compiler: priority, unknown, signal, minor-road and ambiguous-fork cases, both
with and without an OSM way split. Existing combined OFF and stop/lead regressions
remain in the full C8 inventory. The inventory adds cases only; no expected
failure or upstream requirement is changed.

## Limits and residual risks

This gate does not identify signal colour. A real signal inside the doubled
horizon vetoes release even when green. The synthetic green-through case proves
release only for a corridor meeting the clearance contract; it does **not** prove
that the entire recorded green-light slowdown is resolved. Strict or sustained
model braking also remains authoritative. Resolving slowing at a nearby green
signal requires separate positive signal-state evidence, not weakening this gate.

OSM can omit or misdescribe real roads and controls despite a structurally complete
extract. Projection ambiguity, missing timestamps and conservative continuation
rules can reduce grant rates. Full-way reconstruction and additional range queries
run off the planner thread, but ARM latency and memory still need profiling.
The synthetic planner uses a deterministic MPC seam; production acados CI covers
existing lead safety separately. Neither proves on-road safety or validates a
vehicle deployment. No device access or release promotion is part of this change.
