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
- After any veto, disabled mode or loss of an active recovery
  contribution, require one continuously eligible second before admission.
  This also applies at startup. Do not debounce the veto itself. Raw and adjusted
  model requests below -0.02 m/s², stops, leads, curves, health, driver intent and
  saturation still revoke recovery in the same planner frame.
- A target change is not a veto: retain earned clearance and active recovery in
  both directions. A falling target immediately reduces the error-dependent
  ceiling or resolves the deficit; existing braking gates remain immediate.
  Disengagement and model bypass (including Legacy) clear the timer in `update`.
  The obsolete `speed_recovery_tapering` state is removed; arrival is now entirely
  represented by the scheduled ceiling.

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
new tests, and two selftest faults revert the maintenance ceiling and remove
its clear interval. Inventory cases stay grouped with their test file.

The review regression reproduces a 12 mph deficit at 58 mph, followed by a
2 mph target increase while recovery commands 0.787622 m/s². At reviewed head
`8028234a`, frames 1–19 drop to 0.050000, frame 20 rises to 0.089381 and frame 40
returns to 0.787622. This revision holds 0.787622 through all 40 frames, for both
cruise and Speed Limit Assist target sources. The large-boost assertions remain
above 0.5 m/s²; the unnecessary measured-acceleration seed was removed.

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

With sag starting 1.5 mph short of target (the observed early-veto case), peak
plant acceleration is 0.824→0.384 m/s², peak absolute plant jerk 4.800→1.251 m/s³,
and speed range 52.166–54.760→52.160–54.508 mph.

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

Three limitations remain explicit:

- The near-target fade can settle 1–2 mph short with a steady 0.1 m/s² command
  and no re-entries. With a constant opposing load requiring that command to
  hold speed, the regression settles at 54.5 mph toward 56 mph: one recovery
  entry, no retries. The fade is not an integral speed-holding controller.
- Each flickering lead or curve gate during catch-up costs about one second
  of clearance after its release; another gate restarts the full interval.
- Slow model-sag wander of about 2–4 mph at +0.4/−0.14 m/s² remains. It is a
  follow-up on the model-brake side, not fixed by this recovery-only schedule.
  Required braking must not be suppressed to hide that wander.

The route-replay figures below and in the PR were measured at `8028234a` before
this review revision; the target-change/reset fix has new focused and native
coverage, but those private route replays have not been repeated.

In particular, large-deficit authority being unchanged does **not** promise
unchanged elapsed recovery after a veto. The clear interval deliberately delays
re-admission. A sampled catch-up window takes about one additional second to
reach 40 mph after a veto; repeated gates can delay it further. Required braking
is never delayed to recover that time. The model's sustained braking sag is also
preserved: this fix reduces propulsion pulses and overshoot, not every possible
speed oscillation or underspeed event.

Reproduce the focused suite (118 collected cases) from the repository root:

```sh
TMPDIR=<scratch>/tmp uv run --no-sync --with pytest==9.2.0 --with pycryptodome \
  python -m pytest -q tools/rivpilot/tests/test_speed_recovery.py \
  tools/rivpilot/tests/test_recovery_comfort.py tools/rivpilot/tests/test_force_decel.py
```

The full gate command and native solver procedure are in [README.md](README.md).
No device writes, parameter changes or onroad experiments are part of this work.
