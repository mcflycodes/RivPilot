# Speed Limit Assist on Rivian

**Driver assistance only. Watch the actual road signs and vehicle behavior. Be ready
to brake or take over. Fresh map data can still contain an incorrect speed limit.**

RivPilot removes the Rivian restriction on Speed Limit Assist (SLA) for the supported
control configuration. Assist can follow a limit both upward and downward without a
confirmation press at lower speeds or an artificial high cruise setting to start it.
When active, an eligible map limit can raise the cruise target above the driver's selected
speed. Lead following, other planner constraints and forced slowdowns still apply; a
cruise target is not a guarantee of actual speed.

## Settings

While parked, use the settings surface for your device:

| Device | Where to change mode and offset |
| --- | --- |
| comma four (mici UI) | Use sunnylink's **Cruise → Speed Limits → Speed Limit Settings**. This UI has no on-device SLA mode or offset panel. |
| comma 3X (tici UI) | On the device, open **Cruise → Speed Limit**. The same sunnylink settings also work. |

For sunnylink, the device must be awake, online, running this version of RivPilot,
and connected to your sunnylink account. In **Speed Limit Assist Mode** (`SpeedLimitMode`),
select **Assist**. Set **Speed Limit Offset Type** (`SpeedLimitOffsetType`) to
**Percentage**, then **Speed Limit Offset Value** (`SpeedLimitValueOffset`) to **15**.
On the tici panel, select **Assist**, choose **%** under **Speed Limit Offset**, and
set the offset value to **15**. The local tici panel does not require sunnylink or internet.
Assist requires longitudinal control or Intelligent Cruise Button Management (ICBM).

The sunnylink website only allows changing the mode, source (`SpeedLimitPolicy`),
offset type and offset value while parked (the device reports offroad). The website
enforces this restriction using the device-provided schema; the device's remote
settings API does not enforce it. The device's own tici Speed Limit panel has no
parked gate. Always park before changing these settings on either surface.

This is the configuration covered by this fork's tests. The target is the accepted limit × 1.15, subject to the car/model ceiling below.
Other offsets are configurable. The shipped parameter defaults are Information mode,
offset Off and value 0; the tests do not change those defaults.

To disable automatic speed changes, choose **Warning** or **Off** in the same Speed Limit
mode control. Warning retains limit information/warnings; Off disables the speed-limit
feature. Do not operate settings while driving. Changing modes is not a substitute for
immediate driver intervention when behavior is wrong.

## Safety boundary and supported configuration

RivPilot automatic following is limited to Rivian with openpilot longitudinal control,
PCM cruise and PCM cruise-speed handling. Other configurations retain upstream confirmation
behavior; they do not receive RivPilot's automatic confirmation or raising cruise source.
The final Assist target cannot exceed the lower of Rivian's 85 mph maximum and
openpilot's V_CRUISE_MAX (145 km/h). The configured offset is capped at 30 (percent or
display-speed units, depending on offset type); invalid settings use bounded defaults.

Warning/Off still run the resolver for display data. Inputs and runtime params are validated
in those modes too. Resolver/Assist exceptions are logged and contained inside the planner;
Assist becomes inactive and the fallback is the driver's selection or lower. Map bridge
exceptions invalidate the message and reset freshness observation, then retry on a later
tick. A failed invalidation send is contained too; consumer expiry still applies. Repeated
tracebacks are limited to once every 30 seconds per subsystem context and exception type;
failure containment runs on every frame. During loss, assist.vTarget reports the effective
retained/selection target, rather than a maximum-speed placeholder.
mapd_manager remains subject to process-health monitoring: genuine process death is not ignored.

## Freshness and overrides

- **Two-second hold in both directions.** The same source and limit must remain current
  continuously for 2 seconds before it applies. A source/value change restarts that hold.
  The previous accepted limit remains through grace; afterward its target is held unchanged.
- **Fresh data required.** Map data must be alive, valid and recently received, with an
  unexpired, plausible producer deadline. Invalid/expired map envelopes cannot shadow a live car limit. Both the map bridge and planner require live GPS with a fix.
  A stored or frozen value cannot activate or re-arm SLA or justify a new raise. This
  checks data freshness, not whether the mapped legal limit is correct.
- **Bounded loss grace.** When the applied limit stops being current, it may remain until
  a fixed deadline 2 seconds after its last fully qualified frame. Brief returns do not
  renew the deadline; a candidate must complete a new continuous hold. After expiry, the
  cruise target **holds the last applied target unchanged**, without capping it by a stored
  driver selection. A fresh map limit completing its two-second hold replaces the held target,
  up or down; an actual driver set-speed change wins immediately. Lead following and other
  planner constraints still limit speed throughout the hold.
- **Data-loss notification.** A sustained outage past two seconds produces one on-screen
  "Speed limit data lost, holding <N>" alert and a gentle single chime. The speed uses the
  current display units. No alert occurs before grace expiry. Returning but unqualified
  data cannot postpone notification: even a brief dropout can notify at the fixed deadline
  if the returning candidate has not yet completed its hold. A new loss can notify again after a fresh limit qualifies.
  **Speed Limit Data Loss Chime** (`SpeedLimitAssistLossChime`) defaults to On and can be
  changed in the existing SLA panel or parked-only sunnylink settings. Off suppresses only
  the sound; the visual alert still appears.
- **Disengagement is terminal for the applied limit.** No applied value, grace, or retained loss cap survives
  longitudinal disengagement. On re-engagement, a candidate can apply only if it is current
  then and has already completed the hold; candidate observation can continue while off.
  Until qualification, use the current cluster speed captured at engagement, with the normal
  Rivian 20–85 mph set-speed bounds. Later ego-speed changes do not move that baseline.
- **Car-sourced limits only lower.** A car-state limit cannot raise the target above the
  existing target because current CAN reception does not prove a fresh sign observation.
  After its normal hold, a car limit can only tighten the retained target:
  min(car target, retained target), using the engagement baseline if nothing was previously applied. A higher car limit cannot release that cap;
  a qualified map limit or manual change can. This also prevents a car-source transition
  from accelerating during loss. This fork does not establish a usable Rivian camera-limit feed.
- **Contained SLA faults retain the previous target.** A fault cannot substitute a stale stored
  selection. It emits the same once-per-loss alert; forced zero, driver changes, and lead braking
  still win. Fresh qualification is required to resume automatic map following.
- **Engagement is not a speed choice.** The engaging stalk tap and selection drift while disengaged do not arm a manual
  override. A selection change with no cruise-button indication waits for the next received carState
  frame before becoming a manual override. A Resume indication on that frame (direct event or
  accumulated release toggle) identifies a restoration and preserves the applied target.
  Rereading the same carState does not spend the window. Without Resume on the next frame,
  the change becomes a manual override, retaining its original action time and blocked limit.
  Only cruise-button evidence settles this window; unrelated events or a latched MADS LKAS bit
  do not block deferral. Explicit cruise-button indications do not wait; a speed button still wins alongside Resume.
  SLA follows a current map limit after its normal hold and engagement guard.
  The engagement policy is controlled by
  `ENGAGEMENT_IS_SPEED_CHOICE` in `limit_freshness.py`. A wheel click even one frame after engagement, or a stalk set
  change while already engaged, is a real speed choice and still overrides Assist.
- **Manual set speed wins.** A driver set-speed change while already engaged on the preceding
  frame takes precedence immediately when accompanied by a cruise-button indication; an unmarked
  selection change uses the one-carState-frame ordering window above, including during the
  engagement guard and a pending candidate's hold. Wheel/stalk events count
  even at the 20/85 mph clamp or when a unit conversion rounds to the same number.
  A candidate already present at the action cannot re-arm when its hold finishes.
  Only a genuinely different limit first seen after the action and then qualified can re-arm Assist. Losing and regaining the same limit is not
  itself a limit change.

The producer's solution window is 2.5 seconds. The planner also requires receipt within
1.5 seconds and GPS within 3 seconds, without extending the producer's deadline. The
maximum solution age authorizing a raise is therefore 2.5 + 2 = 4.5 seconds, including grace.
After that budget the last applied target can remain above the stored selection unchanged
until fresh qualification or driver intervention. DM-forced zero and lead following still win;
the cap changes the cruise input, not the MPC's lead constraints. Disabling Assist clears the cap.
These bounds assume the shared monotonic clock used by the live processes; replaying logs
on another boot requires translating that clock. This is not a guarantee about how recently
someone surveyed or updated the map.

## Evidence in this tree

- [Rivian eligibility](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/helpers.py)
  and [Assist state machine](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_assist.py).
- [FreshLimit](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/limit_freshness.py),
  [producer freshness](../openpilot/sunnypilot/mapd/live_map_data/solution_freshness.py)
  and [planner integration](../openpilot/sunnypilot/selfdrive/controls/lib/longitudinal_planner.py).
- [Offset calculation](../openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_resolver.py),
  [UI controls](../openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise_sub_layouts/speed_limit_settings.py)
  and [parameter defaults](../openpilot/common/params_keys.h).
- [sunnylink settings schema source](../openpilot/sunnypilot/sunnylink/settings_ui_src/pages/cruise.yaml)
  and [mici settings menu](../openpilot/selfdrive/ui/sunnypilot/mici/layouts/settings.py).
- [Settings eligibility tests](../tools/rivpilot/tests/test_sla_settings.py) cover Rivian,
  other brands, control capabilities and the Tesla release restriction.
- [Behavior tests](../tools/rivpilot/tests/test_sla.py) and
  [independent acceptance oracle](../tools/rivpilot/tests/test_sla_oracle.py).

## Shadow telemetry (version 1)

Every planner frame records `longitudinalPlanSP.speedLimit.assist.shadow` in every mode,
including off, Info and Warning. This is an independent, always-Assist counterfactual from
process start: its state survives real mode changes, while disengagement and driver intent
follow the C8 rules. It uses read-only settings (only the hypothetical mode is forced), its
own state/events, the resolver outputs and the live decision's exact monotonic timestamps.
It never supplies a control target, changes params, or adds real driver alerts.

`slaTarget` is the hypothetical C8 cruise source after hold, grace, manual override, loss-cap,
forced-zero and ceiling rules. `vTarget` also applies the existing independent speed-controller
minimum, using their outputs from this frame. MPC lead constraints still operate downstream;
these fields are not a predicted trajectory or a promise of acceleration. In non-Assist
modes the actual SLA cruise input remains the selection (or forced zero); independent lowering
controllers continue to work exactly as before. Compare this field with the actual plan when
reviewing Warning-mode drives.

The existing Assist fields @0–@4 retain their ordinals. `shadow @5 :ShadowDecision` is appended.
The new nested struct has the following ordinals (speeds in m/s, durations in seconds):

| Field | Ordinal | Meaning |
|---|---:|---|
| version | 0 | Contract version; 0 means absent in older logs, 1 means this contract. |
| valid | 1 | Computation succeeded; interpret targets only when true. |
| supported | 2 | Tested Rivian C8 configuration; false reports the selection without simulating unsupported behavior. |
| vTarget | 3 | Hypothetical planner cruise input with Assist, after the independent lowering sources. |
| fresh | 4 | Resolver candidate's envelope is usable now; qualification additionally requires the hold. |
| solutionExpiryMonoTime | 5 | Last received map producer expiry in monotonic nanoseconds; 0 if unavailable. May already be expired. |
| graceDeadlineMonoTime | 6 | Fixed applied-limit grace deadline in monotonic nanoseconds; 0 outside grace. |
| mayRaise | 7 | FreshLimit's applied map/grace permission; active state and manual lock still constrain the target. |
| appliedLimit | 8 | Currently applied raw limit; 0 after grace expires or while none is applied. |
| appliedSource | 9 | Existing Source enum: none=0, car=1, map=2. |
| lossGrace | 10 | An applied limit is being retained within its fixed grace. |
| lossCap | 11 | Legacy name: no applied limit remains, but a retained target hold exists. |
| cappedValue | 12 | Legacy name: held target in m/s, without a stored-selection cap or slew; 0 without retention. |
| manualLock | 13 | A genuine already-engaged driver choice blocks automatic re-arm. |
| intent | 14 | none=0, engagementIgnored=1, resumeIgnored=2, buttonOverride=3, selectionOverride=4. Override reason persists while locked. |
| candidateLimit | 15 | Current candidate's raw limit, 0 without a candidate. |
| candidateSource | 16 | Candidate's Source enum. |
| holdProgress | 17 | Continuous candidate time, clamped to [0, 2]. |
| fault | 18 | Internal telemetry or contained C8 input/decision fault; valid is false. |
| state | 19 | Hypothetical AssistState, using the existing enum. |
| slaTarget | 20 | C8 cruise source before independent lowering controllers, including driver priority and the ceiling. |
| faultReason | 21 | Desynchronization cause: none=0, realC8=1, shadowC8=2, computation=3, resyncing=4. |

For unsupported configurations, only version, valid, supported, vTarget and slaTarget are populated;
other fields use schema defaults. A computation or publication error emits version=1,
valid=false and fault=true where the writer remains usable. The rest of the plan and its
control target are preserved. Errors are rate-limited in logs. After a real C8 fault, a contained shadow C8 fault, or an unexpected computation failure,
observational history remains invalid until a healthy disengaged frame rebuilds the observer,
then stays invalid with reason `resyncing` until its own map hold completes and Assist is active. A real fault resets
qualification even in Warning mode; matching targets later does not prove equal timers or
manual locks. The original fault reason stays latched until that rebuild, then changes to
`resyncing`. A missed frame could
also have contained a driver action. The real candidate hold survives disengagement; rebuilding
the observer loses that history, so disengagement alone does not establish convergence.
Recovery requires a positive cruise selection and a qualified active map limit, which replaces
the retained target. A car limit only tightens a potentially earlier cap and cannot establish
convergence by itself. A manual action during resynchronization defers recovery to another
healthy disengagement and qualification, because its re-arm rule may depend on pre-reset history. A publication-only failure leaves its
completed decision history intact. A contained C8 failure may retain its own safe
cap, but consumers must disregard its shadow target while valid=false.

Older readers ignore the appended field. New readers see version=0/valid=false for old logs;
zero must never be interpreted as a recorded zero-speed command without checking validity.
