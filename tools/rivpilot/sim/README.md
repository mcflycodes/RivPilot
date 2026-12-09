# Synthetic Rivian launch plant

This is test infrastructure. It changes no vehicle code and uses no logs, route
coordinates, recorded trajectories, GPS, network map services or device access.

The same scenario runner calls the production planner at 20 Hz, serializes its
actual `longitudinalPlan` publication, runs production LongControl at 100 Hz,
executes the Rivian CarController and CAN packer, independently decodes the 0x160
acceleration request, and feeds it into a 100 Hz plant. Wheel speed and filtered
wheel-derived acceleration feed the next cycle. The CP comes from the production
Rivian interface, including stopAccel, integral gain and actuator delay. The
controller's echoed acceleration is deliberately not used as the wire command.

Only Params, sockets, map evidence and unrelated SP speed-cap controllers and
publication fields are isolated. Lateral control is inactive. This does not run
selfdrived, panda safety, perception, or the vehicle firmware. Brake/gas cases
keep longActive asserted to exercise the controller's immediate pedal zeroing
before a supervisory disengagement; cancellation clears longActive. Driver gas
is an override flag, not simulated pedal torque. Neither scenario permission nor
planner shouldStop is passed to the physical plant.

## Plant and scenarios

The forward-only plant separates transport delay, brake-release delay, static
breakaway threshold, moving drag, grade, mass/inertia multiplier, wheel-speed
quantization and stop-brake holding capacity. Static friction is only a threshold
at rest; it is not subtracted as drag while moving. Brake hold can resist grade;
negative acceleration stops without reversing. The model does not describe
rollback, tire slip, brake pressure dynamics or a calibrated Rivian drivetrain.
An ideal control removes delay, friction, drag and quantization. The seeded sweep
covers breakaway 0–1 m/s², actuator delay 0.2–0.4 s and independent grade/load/sensor
variations. These are stress assumptions, not calibrated facts or safe settings.

The full matrix crosses three personalities and Combined OFF/ON with ideal and
breakaway plants. It includes green go, departing leadOne/leadTwo, shouldStop
flicker, renewed red, lead re-stop, brake/gas/cancel edges, explicit sign release,
stale/invalid model and radar, and low-speed feedback around 0/0.8/1.5 m/s.
The seeded green-light sweep supplements the full matrix.

The degraded-input cases retain a stop observation during invalidity and resume
when fresh messages return. Staleness actually omits SubMaster updates until its
alive flag expires. These cases establish hold preservation and recovery, not
fail-closed behavior for invalid positive actions after departure. Sign tests
include a stopped model until the release button; they do not establish the
Combined-OFF policy for a model that incorrectly says go at a sign. These
boundaries must remain visible when proposing more permissive actuation.

## Oracles and reports

Every case gates finite outputs, CAN caps, exact pedal/cancel zeroing, PID reset
while off/stopping, no contact, and zero motion/positive CAN during stationary
holds. Initial/red/sign holds are independently prescribed by the scenario; a
renewed stop latches a hold once physically stopped. A stop request while already
moving has a stopping distance, rather than an impossible instantaneous halt.

Artifacts retain every 100 Hz frame and JSON/Markdown summaries: sustained motion
(0.3 m/s for 0.2 s), 5 m/s for 0.1 s, first physical motion, positive-command
stationary time, hold violations, minimum gap/TTC, ON-minus-OFF gap/TTC, stopping
distance after renewal, physical/CAN jerk and LongControl state transitions
(chatter). Timings start at the synthetic go cue at 1 s and are censored at the
first pedal/cancellation; null means no milestone before censor/end. No launch
improvement, jerk or chatter threshold is gated in this baseline PR. A hard static
threshold and pure delay naturally produce discontinuous physical acceleration.
The 0/0.8/1.5 cases are feedback probes, not departures from rest.

Host mode controls only the solver-result boundary with a deterministic trajectory
seam that responds to ego and both lead tracks. It is useful for control-path
regressions, not MPC safety claims. Native mode requires the compiled production
acados class and never falls back. Run the modes in separate processes. The
existing native lead-safety tests are unchanged and remain required in CI.

```sh
# Use a task scratch directory outside the worktree for TMPDIR and artifacts.
LAUNCH_REPORT_DIR=/path/to/report TMPDIR=/path/to/tmp \
  uv run --no-sync --with pytest==9.2.0 --with pycryptodome \
  python -m pytest -q tools/rivpilot/sim/test_launch.py

uv run --no-sync python -m tools.rivpilot.acados.build
LAUNCH_NATIVE=1 LAUNCH_REPORT_DIR=/path/to/native-report TMPDIR=/path/to/tmp \
  uv run --no-sync --with pytest==9.2.0 --with pycryptodome \
  python -m pytest -q tools/rivpilot/sim/test_launch.py

# Optional exhaustive parameter cross, beyond the modest CI matrix:
uv run --no-sync --with pytest==9.2.0 --with pycryptodome \
  python -m tools.rivpilot.sim.launch --report /path/to/report --sweep
```

CI uses standard ubuntu-24.04 for both modes, uploads reports even on assertion
failure, and reuses the existing native solver build/cache. The host job has a
five-minute timeout. A successful run supports further simulation and review;
it is not road or device validation.

For a future candidate, retain this run's `launch.json` and set
`LAUNCH_BASELINE=/path/to/baseline/launch.json` (or CLI `--baseline`). The report
adds gap, TTC, stopping-distance, CAN-jerk and chatter deltas for exact matches of
scenario, personality, mode, solver and plant parameters. Unmatched cases are
explicitly marked; no missing baseline becomes a zero regression. These deltas
are observations for review, not preselected safety margins.

The initial host green-light baseline against product revision `ea46ee623` is
below. Entries are go-to-sustained-motion / go-to-5-m/s in seconds; the full matrix
and seeded sweep are in CI artifacts. These numbers are not hardcoded test gates.

| Personality | Combined | Ideal | Breakaway 0.7 m/s² |
|---|---|---:|---:|
| Aggressive | OFF | 0.69 / 3.70 | 1.27 / 4.14 |
| Standard | OFF | 0.77 / 3.88 | 1.42 / 4.34 |
| Relaxed | OFF | 0.86 / 4.12 | 1.61 / 4.59 |
| Aggressive | ON | 1.00 / 4.12 | 1.56 / 4.53 |
| Standard | ON | 1.00 / 4.12 | 1.56 / 4.53 |
| Relaxed | ON | 1.00 / 4.12 | 1.56 / 4.53 |

With the default stress plant, positive requests leave the vehicle stationary
for 1.05–1.31 s across personalities with Combined OFF. Relaxed first physical
motion is at 1.22 s; the ideal plant moves at 0.09 s. This reproduces the
qualitative command-to-motion deficit without fitting any private trajectory.
It does not prove that the assumed threshold is the cause on a real vehicle.
