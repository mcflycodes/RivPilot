# RivPilot drive report

Run from the checkout root after installing the locked testing environment.

```bash
PYTHONPATH=opendbc_repo uv run --no-sync python -m tools.rivpilot.drive_report \
  --realdata /path/to/realdata --out /path/to/reports ROUTE
```

The directory must contain `ROUTE--SEGMENT` subdirectories with plain, Zstandard,
or bzip2 logs. The reader prefers rlogs in each segment by default. Use
`--logs qlog` or `--logs rlog` to require that log kind. Without `--out`, the
command prints Markdown. Use `--format json` for JSON or `--timezone America/Denver`
to show local clock times when the log contains a clock reference.

- A departure uses the last wheel angle below 0.3 m/s as its reference. Peaks
  cover up to four seconds from crossing 0.3 m/s, after confirming the truck
  reaches more than 3 m/s with lateral control active. Stopping drift measures
  the largest angle change between falling below 3 m/s and entering standstill.
  Positive steeringAngleDeg change is left and negative is right.
  `carOutput.actuatorsOutput.torqueOutputCan` is the commanded steering
  torque in Rivian CAN units. Wheel touch uses the vehicle's validity-gated sensor.
- Speed tracking uses the published effective base target and falls back to
  `longitudinalPlanSP.vTarget` on older recordings. Changes within two seconds of
  the first change form a burst. A step is graded only after at least two seconds
  within two mph of the old target. Times to within one mph are reported from the
  final target change and from the first change in the burst. A graded step
  that misses its target reports the observation time and the final and largest
  directional shortfalls. The dominant limiter is weighted by elapsed time up
  to reaching the target tolerance or ending the observation, using the
  published winner when available. A target cap labels a cruise win. Overshoot starts
  after crossing the final target and uses samples while that target governs.
  Steady error is the median signed vEgo error in the latest five-second,
  steady-speed window with confirmed lead-free and non-stopping telemetry.
- Published recovery uses `longitudinalPlanSP.finalLimiter.recovering`, which also
  includes Combined Speed acceleration ramps. The report shows whether observed
  Combined Speed states were off, assigning authority to the model, or assigning
  authority to cruise. On older recordings, planner acceleration above a
  nonbraking model during a clear-road speed deficit is labeled inferred.
- The transition count records changes into a different nonzero `alertSound`.
  The separate emulated count replays soundd starts on observed states, using the
  recorded source or prebuilt commit to choose guard episodes for Builds 4–6
  or road-edge episodes for Build 7. Unknown commits fall back to the observed
  episode families. Both outputs identify the applied rule. A new episode can start the
  same sound. Re-showing a preempted episode does not replay it. This estimates
  starts from the log and has no access to actual audio-device playback or the
  sound daemon's polling phase. Rates use observed alert-state time. Visual-only
  selections have no nonzero sound throughout the selected type or episode.
- Stop approaches start at 40 mph or above and need at least one second of
  commanded or measured deceleration at or below −0.3 m/s². The near-stop
  threshold is 5 mph. The report records standstill below 0.3 m/s when present,
  or the minimum before a speed rebound of at least 2 mph or the end of coverage.
  A rebound resets the approach and requires reaching 40 mph again. The outcome
  identifies continuous longitudinal control, interrupted control, driver
  braking during an engaged approach, or an approach with no longitudinal
  engagement. Recovery lookback uses the ten seconds before sustained braking began.
- Lane-change rows distinguish cancellation before a start, abort after a start,
  confirmed completion, and incomplete evidence. Reasons report observed signal
  changes, torque, blockers, or gaps in evidence. A direct starting-to-off
  transition with sparse telemetry can remain undetermined.
- Engagement counts when controls are enabled or a control axis is active.
  Overrides count rising pedal or steering-press signals while engaged.
  Up to 100 ms of timestamp overlap at adjacent segment boundaries is merged.
  Missing segments and telemetry gaps break continuity. Qlogs can miss brief
  alerts, control transitions and extrema.

JSON uses numeric seconds from route start for event times, plus ISO clock times
where available. Both outputs show coverage per section, including valid service
frames and counts of car-state frames that could be matched with required signals.
