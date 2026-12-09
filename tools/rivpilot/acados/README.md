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
request used to be refused for two motorway frames, then admitted with easing on
the third. Closing radar now admits it immediately without easing. The original
gap/TTC/FCW and nonpositive-acceleration assertions remain unchanged; a comparison
of the peak closing acceleration to OFF adds another check.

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

## Root cause and correction

The initial native run exposed a regression. The pre-fix measurements below are
retained to explain the correction; these are not the passing post-fix results.

| Scenario | ON / OFF min gap (m) | ON / OFF min TTC (s) | ON / OFF peak deceleration (m/s²) |
|---|---:|---:|---:|
| Closing lead | 28.835 / 29.584 | 7.881 / 8.000 | 1.205 / 1.200 |
| Cut-in | 20.799 / 21.250 | 8.232 / 8.333 | 1.200 / 1.200 |
| Queue | 8.871 / 8.862 | 3.997 / 3.992 | 3.390 / 3.350 |
| Mapped signal | 8.869 / 8.862 | 3.995 / 3.992 | 3.376 / 3.350 |

Closing and cut-in both produce +0.004713 and +0.007281 m/s² during the two
initial motorway-gated frames. OFF applies the model's -1.2 m/s² immediately.
The real MPC requests positive acceleration in those frames, so it does not supply
the protection assumed by the stub probes. Neither path triggers FCW. The +0.004713/+0.007281 outputs came from cruise, not the MPC: its first two
closing-lead candidates were about +1.34/+1.00. OFF kept the model in the minimum
and immediately selected -1.2. On the third frame ON admitted the model but eased
it through -0.4 and -0.8 before reaching -1.2, extending the deficit.

Both renewed-stop cases stop at 112.885003 m in ON versus 111.112046 m in OFF.
ON matches the stub's 112.885003 m and 8 m/s³ entry ramp. The three recorded
windows recover to 65.000 mph in ON versus 48.196, 47.897 and 47.679 mph in OFF.

The fix is confined to combined ON. A valid radar lead closing by more than 0.1 m/s
on a motorway admits model braking immediately inside 10 seconds TTC or 3 seconds
headway. Both tracks are checked. Ten seconds matches the model horizon; the headway
condition covers close traffic with small closing speed. Equal-speed following does
not meet this admission criterion.

Independently, any finite nonnegative-distance radar track closing at any positive
rate adds min(unboosted model + curve, 0) to the final candidates. It bypasses both
authority and easing and is never distance-gated. Stock boost is nonnegative, so the
unboosted candidate is at least as restrictive as the stock model candidate. MPC and
cruise candidates are retained, and ON's cruise limits are no higher than OFF's.
Monotone final clipping preserves that inequality. This proves a conservative
same-input, same-state OFF-equivalent command bound without another MPC solve or
mutating the stock boost filters. It does not claim identical trajectories after
independent histories diverge; the native ON/OFF loops check those scenarios.

After the fix, all nine native cases pass. Closing/cut-in minimum gaps and TTC are
equal to OFF, with no positive acceleration while closing. Queue and signal gaps
are 8.864664 / 8.861761 m (ON/OFF); TTC is 3.991923 / 3.991979 s, a 56 microsecond
difference within the original 1 ms numeric tolerance. No FCW in either path.
