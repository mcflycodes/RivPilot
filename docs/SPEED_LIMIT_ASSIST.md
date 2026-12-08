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
  The previous accepted limit may raise only within its bounded grace period; afterward it can only cap speed.
- **Fresh data required.** Map data must be alive, valid and recently received, with an
  unexpired, plausible producer deadline. Invalid/expired map envelopes cannot shadow a live car limit. Both the map bridge and planner require live GPS with a fix.
  A stored or frozen value cannot activate or re-arm SLA or justify a new raise. This
  checks data freshness, not whether the mapped legal limit is correct.
- **Bounded loss grace.** When the applied limit stops being current, it may remain until
  a fixed deadline 2 seconds after its last fully qualified frame. Brief returns do not
  renew the deadline; a candidate must complete a new continuous hold. After expiry, the
  cruise target becomes **min(driver set speed, last applied target)**. Losing data must
  never speed the truck up (owner decision, 2026-12-07). This loss cap has no timeout:
  stale/frozen data cannot renew a raise. A fresh map limit completing its normal 2-second
  hold replaces the cap, up or down; a driver set-speed change clears it on that frame.
  For example, set 60 following a 45 limit at +15% retains 51.75 after loss, not 60.
  A selection below the retained target takes precedence after grace.
- **Disengagement is terminal for the applied limit.** No applied value, grace, or retained loss cap survives
  longitudinal disengagement. On re-engagement, a candidate can apply only if it is current
  then and has already completed the hold; candidate observation can continue while off.
- **Car-sourced limits only lower.** A car-state limit cannot raise the target above the
  selected speed because current CAN reception does not prove a fresh sign observation.
  After its normal hold, a car limit can only tighten the retained target:
  min(selection, car target, retained target). A higher car limit cannot release that cap;
  a qualified map limit or manual change can. This also prevents a car-source transition
  from accelerating during loss. This fork does not establish a usable Rivian camera-limit feed.
- **Engagement is not a speed choice.** The engaging stalk tap, Resume (including its delayed
  remembered-speed restoration), and selection drift while disengaged do not arm a manual
  override. SLA follows a current map limit after its normal hold and engagement guard.
  This coordinator default is controlled by `ENGAGEMENT_IS_SPEED_CHOICE` in `limit_freshness.py`,
  pending owner confirmation. A wheel click even one frame after engagement, or a stalk set
  change while already engaged, is a real speed choice and still overrides Assist.
- **Manual set speed wins.** A driver set-speed change while already engaged on the preceding
  frame takes precedence on that frame, including during the engagement guard and a pending candidate's hold. Wheel/stalk events count
  even at the 20/85 mph clamp or when a unit conversion rounds to the same number.
  A candidate already present at the action cannot re-arm when its hold finishes.
  Only a genuinely different limit first seen after the action and then qualified can re-arm Assist. Losing and regaining the same limit is not
  itself a limit change.

The producer's solution window is 2.5 seconds. The planner also requires receipt within
1.5 seconds and GPS within 3 seconds, without extending the producer's deadline. The
maximum solution age authorizing a raise is therefore 2.5 + 2 = 4.5 seconds, including grace.
A lowering-only loss cap can persist indefinitely. DM-forced zero and lead following still win;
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
