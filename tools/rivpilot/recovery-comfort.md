# Recovery comfort schedule

Recovery is an optional upward adjustment to the nonbraking model candidate. The
model, cruise and MPC still arbitrate through the existing minimum. This change
keeps the setting's default and the 25 mph ego / 40 mph target floors.

## Design

- At deficits of at least 8 mph, keep the existing cruise acceleration ceiling and
  cruise upward jerk. This is the catch-up region.
- Between 8 and 4 mph, interpolate both limits using smoothstep (`3x² - 2x³`).
- At 4 mph and below, recovery has a 0.4 m/s² ceiling and a 0.2 m/s³ upward ramp.
  Between the existing 3 mph admission and 1 mph exit thresholds, multiply the
  ceiling by `(deficit - 1 mph) / 2 mph`. The ceiling reaches zero at the exit;
  no positive recovery tail survives that exit. A stronger model request is
  never capped by these recovery limits.
- After any veto, disabled mode, target reset or loss of an active recovery
  contribution, require one continuously eligible second before admission.
  This also applies at startup. Do not debounce the veto itself. Raw and adjusted
  model requests below -0.02 m/s², stops, leads, curves, health, driver intent and
  saturation still revoke recovery in the same planner frame.

The maintenance excursion motivating this change spans about 4 mph, including
3 mph re-entry. A 4 mph gentle region therefore contains it; it is not restricted
to the last fraction of a mph. The observed large-deficit acceleration episode
spans about 12–20 mph initially, and a later interval starts around 9 mph. An
8 mph full-authority boundary preserves that acceleration schedule. The 4–8 mph
transition separates those regimes without a discontinuous limit. The 0.4 m/s²
ceiling is the midpoint of the investigated 0.3–0.5 range and roughly half the
old maintenance command. The 0.2 m/s³ ramp is about one quarter of the cruise
ramp at these speeds. One second exceeds the observed sub-second retries.
These are vehicle-independent error/authority rules, with no driver, model,
location, grade or load lookup.

## Verification and limits

`test_recovery_comfort.py` pins the pre-change recovery method and update body
from `8a61cf15ae8ecdbb86e18e05e8b569055a9876e4` by SHA-256. It compares the
recovery-disabled planner bit for bit over 1,000 randomized frames in each of
model, legacy and combined modes. The existing hazard matrix still checks
immediate exits during recovery and arrival. The gate inventory includes the
new tests, and the selftest reverts the maintenance ceiling to verify detection.

The deterministic closed-loop test uses a model that alternates nonbraking
recovery opportunities with -0.14 m/s² sag, a 0.2 s first-order acceleration
plant and a constant 56 mph target. It is a mechanism test, not a reconstruction
of Cheddar or a fitted vehicle model. Over 120 s:

| Metric | Before | After |
|---|---:|---:|
| Peak plant acceleration, m/s² | 0.824 | 0.384 |
| Peak absolute plant jerk, m/s³ | 4.720 | 0.800 |
| Speed range, mph | 52.167–55.302 | 52.162–55.052 |
| Peak absolute command jerk, m/s³ | 18.226 | 3.200 |

Every sag/braking frame in this loop must immediately receive the braking
candidate. Large-deficit catch-up from 40 to 62 mph toward 70 mph takes 12.00 s
both before and after, with peak acceleration 0.965 m/s² in both. Arrays agree
to 1e-12 for plant lags of 0.05, 0.2 and 0.5 s. This comparison starts with
clear admission already earned: it isolates the unchanged catch-up schedule.

The native MPC recovery fixture now checks gentle progress and a quiet settled
tail within 0.1 mph of the 1 mph exit band, rather than requiring a hard charge
through that band in seven seconds. Native lead-safety and launch suites run
separately with the compiled production solver.

Real-drive comparisons are local-only. Open-loop planner replay uses full model
trajectories from completed rlogs and the recorded MPC approximation; it cannot
predict a changed speed trajectory. All compared runs explicitly enable recovery
and disable Combined/Legacy so historical defaults do not hide the difference.
The PR records coverage and measured deltas. Closed-loop native replay uses the
Rivian plant but retains recorded model outputs: the model did not see simulated
motion. These are diagnostic comparisons, not cross-architecture or road-safety
qualification.

In particular, large-deficit authority being unchanged does **not** promise
unchanged elapsed recovery after a veto. The clear interval deliberately delays
re-admission. A sampled catch-up window takes about one additional second to
reach 40 mph after a veto; repeated gates can delay it further. Required braking
is never delayed to recover that time. The model's sustained braking sag is also
preserved: this fix reduces propulsion pulses and overshoot, not every possible
speed oscillation or underspeed event.

Reproduce the focused suite (108 collected cases) from the repository root:

```sh
TMPDIR=<scratch>/tmp uv run --no-sync --with pytest==9.2.0 --with pycryptodome \
  python -m pytest -q tools/rivpilot/tests/test_speed_recovery.py \
  tools/rivpilot/tests/test_recovery_comfort.py tools/rivpilot/tests/test_force_decel.py
```

The full gate command and native solver procedure are in [README.md](README.md).
No device writes, parameter changes or onroad experiments are part of this work.
