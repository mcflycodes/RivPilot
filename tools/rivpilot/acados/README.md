# Real longitudinal MPC regression

The standard ubuntu-24.04 job builds the production CasADi/acados solver and Cython
binding using the longitudinal MPC SConscript recipe. The source/dependency cache
avoids rebuilding unchanged native code. The job has a ten-minute timeout; the
compiler-free gate never builds or substitutes this solver.

```sh
uv run --no-sync python -m tools.rivpilot.acados.build
ACADOS_REPORT_DIR=/path/to/report uv run --no-sync --with pytest==9.2.0 --with pycryptodome \
  python -m pytest -v -s tools/rivpilot/acados/test_lead_safety.py
```

Tests construct the real LongitudinalPlanner, native MPC and SubMaster. Only Params,
map lookup, socket transport and unrelated SP speed caps are isolated. Every frame
and summary is retained, including failing runs. The default plant integrates the
command at 20 Hz; a separate case adds a 0.25-second first-order actuator lag.
These are planner regressions, not vehicle or model-in-the-loop road validation.

The original lead cases compare ON/OFF gap, TTC, maximum closing acceleration and
FCW with unchanged 1 mm / 1 ms numerical tolerances and 5 m / 2 s absolute bounds.
Closing-phase TTC excludes the first half-second, so frame zero cannot alone pass
that check. The model stops asking for −1.2 after closing ends. New scenarios cover
post-lead noisy preference recovery, track loss/flicker, invalid radar, model delay,
leadTwo, aggressive personality, severe lead braking and late stationary detection.
The latter two exercise FCW: physically unavoidable contact at the stock −3.5 m/s²
limit is reported as such, never described as a safe stop. ON must not worsen OFF.

Renewed stops at two/eight seconds retain the PR31 8 m/s³ entry ramp. Their stop
distance must be within 1.8 m of OFF: the accepted 20 m/s ramp cost was
112.885003 − 111.112046 = 1.772957 m. Recorded recovery covers the sanitized noisy
48-in-65 plans. A separate normalized ten-second review stretch adds post-lead
coverage; its fixture contains no route, location or absolute time metadata. Post-lead tests require authority release within two seconds and
recovery to the set speed.

## Safety fix and authority lifetime

The original trace showed two motorway-gated frames followed by −0.4/−0.8 easing.
The +0.004713/+0.007281 outputs came from cruise, while MPC initially requested
about +1.34/+1.00. OFF retained the model candidate and selected −1.2 immediately.

The final correction is an acceleration guard, not a new authority admission.
Either track closing >0.3 m/s inside TTC <15 s or headway <2 s applies the
unboosted model/curve candidate capped at zero, with 0.75 s dropout hysteresis
and eased release. This bounds the same-state OFF candidate within that scope.
It does not admit or prolong authority. Authority still uses main's strict-stop,
hard/FCW, mapped-control, sustained-braking and standstill rules, with its existing
reset-evidence release. See ../../../docs/COMBINED_SPEED.md for exact thresholds.

An earlier lead-only admission caused post-lead drag because its authority waited
for reset_evidence. That admission is removed. Equal-speed and remote slow-closing
traffic cannot activate the new guard; noisy post-lead recovery is a regression.


R3 adds 60-second settling cases, mild model braking during 10/15/16/30-frame
radar dropouts, and leads initially outside the entry envelope. Every ON frame
inside the original envelope asserts against a stock candidate reconstructed
from the same boost, curve, cruise and solver state. Independent ON/OFF histories
are also retained; outside the envelope they are not a same-state comparison.

Contact cases test FCW and the MPC, not collision avoidance. Their aLeadTau now
decays exactly as radard's constant-acceleration filter: alpha=0.05/(0.45+0.05),
reset to 1.5 s when |aLeadK|<0.5, otherwise multiply by 0.9 per frame. Both paths
receive the same lead motion and tau update. Source, tau, guard transitions,
acceleration sign changes and peak steps are included in the artifacts.
