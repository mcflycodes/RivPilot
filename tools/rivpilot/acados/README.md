# Real longitudinal MPC regression

`acados-lead.yaml` builds the production CasADi model, acados solver and Cython
binding on a standard `ubuntu-24.04` runner. It has a ten-minute timeout. The cache
keys include the locked dependencies, Python version, model constants, MPC sources
and build recipe. `build.py` follows the longitudinal MPC SConscript's codegen,
source selection, libraries, defines and relative runtime library paths, without
building unrelated vehicle/UI binaries. The ordinary C8 gate remains compiler-free.

Run in a fresh process, after installing the locked testing environment:

```sh
uv run --no-sync python -m tools.rivpilot.acados.build
ACADOS_REPORT_DIR=/path/to/report uv run --no-sync --with pytest==9.2.0 --with pycryptodome \
  python -m pytest -v -s tools/rivpilot/acados/test_lead_safety.py
```

The test fails collection if the native extension is missing. It constructs the
production LongitudinalPlanner and LongitudinalMpc and feeds cereal messages through
SubMaster.update_msgs every 50 ms. Socket transport, Params, map lookup and unrelated
SP speed-cap controllers are isolated. Neither solver output, interpolation, model
arbitration nor final acceleration selection is replaced. The plant integrates the
selected acceleration immediately, with no actuator lag. Lead gaps are longitudinal
radar distances, not vehicle-center distances. Lead deceleration in the queue and
signal cases is 2 m/s² to standstill. Lead model acceleration and radar acceleration
agree, with confidence high enough to exercise FCW.

Each scenario gets independent ON/OFF planner histories. The OFF baseline keeps
LegacySpeedControl disabled (stock model behavior). The lead cases start at 29 m/s,
with a 65 mph setpoint, following an observed hand-back. A sustained -1.2 m/s² model
request is initially refused on a motorway but r14 admits it after three valid
frames. The test explicitly checks initial refusal; it does not assert that r14
refuses sustained braking indefinitely.

Artifacts retain every frame plus gap, TTC, acceleration, distance, FCW, authority,
MPC acceleration and solve-time summaries. No-closing TTC and absent stop distances
are JSON null, not fabricated finite values. Safety comparisons allow only 1 mm of
gap and 1 ms of TTC numerical tolerance. Absolute ON limits also require at least
5 m gap, 2 s TTC, no positive acceleration while closing and braking within 0.5 s.
The final acceleration cannot exceed the MPC brake (subject to the production
-3.5 m/s² acceleration limit). FCW must not occur only in ON.

The renewed-stop cases use the existing r14 stub probe's 114.111 m upper bound
(20² / (2 × 1.8) + 3). The original `late_stop_run(..., motorway=True)` stub result
is 112.885003 m, with entry accelerations -0.4, -0.8, -1.2, -1.6, -1.8 m/s².
The native cases check this entry ramp at both two and eight seconds after hand-back.
Three sanitized recorded windows repeat for 120 simulated seconds to test 48-in-65
recovery. These are planner regression tests, not vehicle or model-in-the-loop road
validation; passing them does not establish that the setting is safe to enable.

## Blocking result on the initial production implementation

The native run exposed a regression; this PR intentionally retains the failing
assertions pending a braking-policy fix and safety review. No product code changed.

| Scenario | ON / OFF min gap (m) | ON / OFF min TTC (s) | ON / OFF peak deceleration (m/s²) |
|---|---:|---:|---:|
| Closing lead | 28.835 / 29.584 | 7.881 / 8.000 | 1.205 / 1.200 |
| Cut-in | 20.799 / 21.250 | 8.232 / 8.333 | 1.200 / 1.200 |
| Queue | 8.871 / 8.862 | 3.997 / 3.992 | 3.390 / 3.350 |
| Mapped signal | 8.869 / 8.862 | 3.995 / 3.992 | 3.376 / 3.350 |

Closing and cut-in both produce +0.004713 and +0.007281 m/s² during the two
initial motorway-gated frames. OFF applies the model's -1.2 m/s² immediately.
The real MPC requests positive acceleration in those frames, so it does not supply
the protection assumed by the stub probes. Neither path triggers FCW. Fixing this
requires deciding how closing-lead evidence should affect model admission/easing
or independent braking protection; it is not a build issue or numerical tolerance.

Both renewed-stop cases stop at 112.885003 m in ON versus 111.112046 m in OFF.
ON matches the stub's 112.885003 m and 8 m/s³ entry ramp. The three recorded
windows recover to 65.000 mph in ON versus 48.196, 47.897 and 47.679 mph in OFF.
