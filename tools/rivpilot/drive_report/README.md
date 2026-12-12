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
  Applied torque uses `carOutput.actuatorsOutput.torqueOutputCan` and stays in
  Rivian CAN units. Wheel touch uses the vehicle's validity-gated sensor.
- Speed tracking uses the published effective base target and falls back to
  `longitudinalPlanSP.vTarget` on older recordings. Changes within one second
  of one another form a single step. The response clock starts at the final
  change. The dominant limiter is the one observed longest before reaching the
  tolerance or ending the observation. Overshoot is the largest excursion
  past the final target in the direction of the step before the target next
  changes or longitudinal control ends. The median signed error over the final
  five observed seconds estimates steady-state error.
- Recovery uses `longitudinalPlanSP.finalLimiter.recovering`. On recordings
  without that field, a positive lift over a nonbraking model during a clear-road
  speed deficit is labeled inferred. Missing observations are recorded as null.
- Audible selections count transitions to a different nonzero `alertSound`.
  Rates use observed alert-state time. A visual-only selection has no nonzero
  sound throughout its selected alert type or episode.
- Stops require a continuous longitudinal-active slowdown through 40 mph to below
  0.3 m/s. Model braking uses desired acceleration below −0.02 m/s², including
  braking already underway at 40 mph. Peak decel uses measured `aEgo`.
- Lane-change rows start with a single blinker activation. A finishing state or
  the full model's completion signal can confirm completion. A direct
  starting-to-off transition with sparse telemetry can remain undetermined.
- Engagement counts when controls are enabled or a control axis is active.
  Overrides count rising pedal or steering-press signals while engaged.
  Missing segments and telemetry gaps break continuity. Qlogs sample more
  sparsely and can miss brief alerts, controls transitions and extrema.

JSON uses numeric seconds from route start for event times, plus ISO clock times
where available. It records the input segment numbers and selected log formats.
