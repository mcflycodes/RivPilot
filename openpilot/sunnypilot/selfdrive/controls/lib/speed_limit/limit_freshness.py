"""Fork module (device-patch sla-fresh): the resolver's current speed limit, but only while the data
behind it is live now. Everything else is "no limit now", so a remembered or frozen limit can never
raise the cruise target or activate Speed Limit Assist.

Why: upstream's SpeedLimitResolver keeps the last limit it saw (speed_limit_last,
speed_limit_final_last) for as long as the process runs and never clears it, the planner counts that
remembered limit as "has a speed limit", and the resolver's own map-data age check subtracts a GPS
epoch timestamp from a monotonic clock, so on a real device it never expires anything. Stock
sunnypilot only ever lowers the cruise target with a limit, so a stale one costs little. This fork's
sla-follows raises the cruise target to the limit, so it needs a stricter notion of "current".

A map limit is current only while all of these hold in the planner's SubMaster:
- liveMapDataSP is alive and valid and was received within MAX_MESSAGE_AGE. The bridge sets valid
  only while native mapd's solution is a fresh generation and the bridge's own GPS feed is live
  (solution_freshness in the mapd package), so this flag carries the producer's provenance here;
- the planner's monotonic clock is at or before the message's solutionExpiryMonoTime, the expiry
  the bridge fixed when it read the solution (its dated time plus the bridge's window, on the
  CLOCK_MONOTONIC every process shares). A message without one (0, or an older schema) carries no
  deadline and does not count. Receipt does not renew anything: a message delivered late counts
  for less, so the budget below holds whatever the delivery delay;
- the planner's own GPS message (the service the resolver reads, gpsLocation or gpsLocationExternal)
  is alive and valid, was received within MAX_GPS_AGE, and reports a fix. A limit is for a place,
  and without a fix nobody knows the place.
A car limit (carStateSP) is current while its message is alive, valid and received within
MAX_MESSAGE_AGE. A stand-in that cannot answer (no liveness, no GPS service, no fix field) counts as
not live: fail closed.

FreshLimit decides, on top of that, which limit SLA is given (the applied limit) and whether it may
raise the cruise target above its previously authorized target (sla-follows). Map data glitches both ways, so
both directions are debounced the same (the owner's decision, 2026-12-07): a candidate, the (source, value) current
now, is applied only once it has been current without a break for HOLD, whether it is higher or lower
than the limit applied before, which SLA keeps until then. A value or source change, or a frame
without the value, starts the candidate over.

When the applied limit stops being current (message stale or invalid, GPS dead, the bridge's solution
expired, a different value arriving) SLA keeps it until a fixed deadline, GRACE after the last frame it
was current with its hold complete, never raising it. Nothing moves that deadline: a frame or two of
the old value coming back does not renew it (that would chain through unqualified recoveries), only a
candidate that completes a full HOLD replaces the applied limit, deadline and all; past the deadline SLA
has no current limit. cruise_target holds the last applied target unchanged until a qualified map
limit replaces it, a driver speed choice clears it, or disengagement/disable clears it. Stored selections
are not new driver choices. Car qualification remains lowering-only. Other planner constraints and
forced slowdown still win. Expiry of the fixed grace triggers one notification, even if unqualified fresh frames keep
arriving. Before grace expires there is no loss alert. Fault retention also triggers that notification.

While longitudinal control is off nothing is applied or held, whatever happened before: the off path
is terminal for the applied limit, its target and may_raise. The candidate keeps being observed, so
re-engaging applies only a candidate that is current on that frame with a full hold behind it (which
may have run while off, the data being live throughout), never anything applied or held before the
disengagement. A limit that is not current is never a candidate, so a stale value never raises anything.

Only a map limit may raise the target. A car-sourced limit (carStateSP) can only lower: the car message
is fresh whenever the car's CAN is, while the sign reading inside it may be seconds old (parsers keep
the last sign frame for their timeout), so its freshness proves nothing about the limit; a cap below the
existing target can only slow the vehicle; it cannot authorize a raise. The car limit takes the same hold and grace.

Two seconds is two consecutive 1 Hz bridge messages agreeing on the limit. The planner's own forced
slowdown (v_cruise 0), the driver's set-speed changes and disengagement act on the frame they happen,
outside this module (the set-speed change in SLA's own state machine, device-patch sla-manual).

End-to-end age budget (the one budget, solution_freshness.END_TO_END_BUDGET, for the age of the
originating solution authorizing a new raise (an unchanged held target can persist),
whatever the delivery delay):
  bridge   MAX_SOLUTION_AGE  2.5 s  the solution's expiry, dated at the bridge, carried in the message
                                    and enforced here on the same monotonic clock
  planner  GRACE             2.0 s  the applied limit kept after the last frame it counted, which is
                                    at or before the expiry
                             4.5 s  every bound inclusive on one clock; a target can show on a frame
                                    exactly at the sum; thereafter only unchanged target retention is permitted
MAX_MESSAGE_AGE (1.5 s of receipt age) is ANDed with the expiry as an availability condition and adds
nothing to the budget. The planner's frames are DT_MDL (50 ms) apart, so the first frame without the
limit comes up to one frame after the last with it; the deadline counts from the last frame with it,
which is why the sum holds exactly rather than plus a frame.
"""
import time
import math

from openpilot.cereal import custom

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source

# the message each source's limit arrives in
SOURCE_SERVICE = {SpeedLimitSource.car: "carStateSP", SpeedLimitSource.map: "liveMapDataSP"}
MAX_MESSAGE_AGE = 1.5  # s a limit message counts after receipt: liveMapDataSP is published every 1.0 s (an availability condition)
MAX_GPS_AGE = 3.  # s the planner's GPS message counts: gpsLocation is published at 1 Hz, gpsLocationExternal at 10 Hz
HOLD = 2.  # s the same (source, value) must be current without a break before SLA is given it
ENGAGEMENT_IS_SPEED_CHOICE = False  # Coordinator default: tap/Resume engage; wheel/set while cruising choose speed.
GRACE = 2.  # s SLA keeps the applied limit after the last frame it was current, a fixed deadline


def message_is_live(sm, service, now: float, max_age: float = MAX_MESSAGE_AGE) -> bool:
  """The service's last message is alive and valid in the SubMaster and arrived within max_age."""
  try:
    live = bool(sm.alive[service]) and bool(sm.valid[service])
    age = now - float(sm.recv_time[service])
  except (AttributeError, KeyError, TypeError, ValueError):
    return False
  return live and 0. <= age <= max_age


def current_speed_limit(sm, resolver, now: float | None = None) -> float:
  """resolver.speed_limit while the messages behind it are live now; otherwise 0."""
  speed_limit = getattr(resolver, "speed_limit", 0.)
  source = getattr(resolver, "source", None)
  service = SOURCE_SERVICE.get(source)
  if not math.isfinite(speed_limit) or not 0. < speed_limit < 255. / 3.6 or service is None:
    return 0.
  now = time.monotonic() if now is None else now
  if not message_is_live(sm, service, now):
    return 0.
  if source == SpeedLimitSource.map:
    if not solution_is_unexpired(sm, now):
      return 0.
    gps_service = getattr(resolver, "_gps_location_service", None)
    try:
      has_fix = bool(sm[gps_service].hasFix)
    except (AttributeError, KeyError, TypeError):
      return 0.
    if not (has_fix and message_is_live(sm, gps_service, now, MAX_GPS_AGE)):
      return 0.
  return speed_limit


def solution_is_unexpired(sm, now: float) -> bool:
  """The map message carries a solution expiry (monotonic ns, from the bridge) that is not yet past."""
  try:
    expiry_ns = int(sm[SOURCE_SERVICE[SpeedLimitSource.map]].solutionExpiryMonoTime)
  except (AttributeError, KeyError, TypeError, ValueError):
    return False
  return expiry_ns > 0 and now <= expiry_ns / 1e9 <= now + 3.0


class FreshLimit:
  """The limit SLA sees: speed_limit (0 for none), with the offset target (speed_limit_final) and distance
  the resolver had for it, and may_raise: whether it may raise the cruise target above the selection.
  As a class attribute of the planner it hands each planner its own instance on first use, so a planner
  built without __init__ (upstream's planner tests do that) has one too."""

  def __init__(self):
    self.candidate: tuple | None = None  # (source, speed limit) current now
    self.candidate_since: float | None = None  # monotonic time it became current without a break
    self.applied: tuple | None = None  # (source, speed limit) SLA is given: a candidate that completed its hold
    self.applied_seen: float | None = None  # monotonic time of the last frame the applied limit was current with its hold complete
    self.deadline: float | None = None  # monotonic time the applied limit is kept until, fixed when its data stopped
    self.speed_limit = 0.
    self.speed_limit_final = 0.
    self.distance = 0.
    self.may_raise = False
    self.faulted = False
    self.last_target: float | None = None
    self.engagement_target: float | None = None
    self.loss_pending = False
    self.loss_notified = False
    self.selection_prev = None
    self.pending_selection = None  # (carState receive frame, original action time, blocked limit)
    self.manual_since = None
    self.manual_value = None
    self.last_current = None
    self.release_toggle = 0
    self.hold_release_buttons = 0
    self.hold_release_direct_echo = 0
    self.hold_release_direct_frame = None
    self.hold_release_direct_consumed = 0
    self.hold_release_toggle_echo = 0
    self.engaged_prev = False
    self.ignore_selection_change = False
    self.observed_at = None
    self.intent_observed_at = None

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, planner, _owner=None):
    if planner is None:
      return self
    return planner.__dict__.setdefault(self.name, FreshLimit())

  def update(self, sm, resolver, engaged: bool, now: float | None = None) -> float:
    now = time.monotonic() if now is None else now
    self.observed_at = now  # Read-only shadow provenance; the live decision still uses its original clock read.
    current_limit = current_speed_limit(sm, resolver, now)
    current = (getattr(resolver, "source", None), current_limit) if current_limit > 0. else None
    if current != self.candidate:
      self.candidate, self.candidate_since = current, now
    held = current is not None and self.candidate_since is not None and now - self.candidate_since >= HOLD
    if not engaged:
      self.faulted = False
      self.loss_notified = self.loss_pending = False
      self.last_target = self.engagement_target = None
      self.applied = self.deadline = None  # terminal: nothing applied or held outlives a disengagement
    elif held:
      self.loss_notified = self.loss_pending = False
      self.applied, self.applied_seen, self.deadline = current, now, None
      self.speed_limit_final = float(getattr(resolver, "speed_limit_final_last", 0.))
      self.distance = float(getattr(resolver, "distance", 0.))
    elif self.applied is not None:
      if self.deadline is None:
        assert self.applied_seen is not None
        self.deadline = self.applied_seen + GRACE
      if not now <= self.deadline:
        self.loss_pending = True
        self.applied = self.deadline = None
    if self.applied is None:
      self.speed_limit_final = self.distance = 0.
    self.speed_limit = self.applied[1] if self.applied is not None else 0.
    self.may_raise = self.applied is not None and self.applied[0] == SpeedLimitSource.map
    return self.speed_limit

  def cruise_target(self, sla, selection: float) -> float:
    """Retain only an actually authorized SLA target, independently of data freshness.

    Map qualification replaces the held target. Car qualification can only tighten it, even when
    replacing a lost map limit. Disabling/manual changes clear it; a contained fault retains it while SLA is inactive.
    After grace, hold the last applied target unchanged, regardless of the stored selection.
    A forced zero wins this frame without becoming the retained target.
    """
    if selection <= 0.:
      return selection
    if not sla.is_active:
      if self.faulted and self.last_target is not None:
        return self.last_target
      self.loss_notified = self.loss_pending = False
      self.last_target = None
      if not getattr(sla, "enabled", False):
        self.engagement_target = None
      return self.engagement_target if self.engagement_target is not None else selection
    if self.applied is not None:
      if self.may_raise:
        self.engagement_target = None
        self.last_target = sla.output_v_target
        return self.last_target
      baseline = self.last_target if self.last_target is not None else self.engagement_target
      self.last_target = min(sla.output_v_target, baseline if baseline is not None else selection)
      self.engagement_target = None
    return self.last_target if self.last_target is not None else selection

  def notify_loss(self) -> bool:
    """Notify once on grace expiry or a contained fault; flicker cannot renew the deadline."""
    if self.loss_pending and self.last_target is not None and not self.loss_notified:
      self.loss_notified = True
      return True
    return False

  def driver_override(self, sm, selection, engaged, now=None, hold_release=False):
    """Block candidates present before the action, including unreleased ones and the guard."""
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import BUTTONS, BUTTON_MASK, RESUME_BUTTON
    now = time.monotonic() if now is None else now
    self.intent_observed_at = now
    self.rearmed = False
    current = self.candidate[1] if self.candidate is not None else None
    if current is not None:
      self.last_current = current
    changed = self.selection_prev is not None and abs(selection - self.selection_prev) > 1e-4
    self.selection_prev = selection
    events = getattr(sm["carState"], "buttonEvents", ())
    # capnp enums compare equal to ints but do not share their hash: normalize before set arithmetic.
    direct_types = {int(getattr(b.type, "raw", b.type)) for b in events if b.type in BUTTONS}
    direct_mask = sum(1 << b for b in direct_types)
    pressed = sum(1 << int(getattr(b.type, "raw", b.type)) for b in events if b.pressed and b.type in BUTTONS)
    direct_released = sum(1 << int(getattr(b.type, "raw", b.type)) for b in events if not b.pressed and b.type in BUTTONS)
    direct = bool(direct_types)
    resume_mask = 1 << int(RESUME_BUTTON)
    # selfdrived accumulates releases at car rate, so a short click cannot disappear between model frames.
    try:
      state = sm["selfdriveStateSP"]
      toggle = state.buttonsReleaseToggle
      released = toggle ^ self.release_toggle
      indications = state.buttonsPressed | released
      observed = indications & BUTTON_MASK
      pressed |= state.buttonsPressed
      buttons = bool(observed)
      self.release_toggle = toggle
    except (KeyError, AttributeError):
      observed = 0
      released = 0
      buttons = False
    # Consume the whole release gesture, including a falling edge after combined go has latched.
    go_mask = (1 << int(BUTTONS[0])) | resume_mask
    gesture = self.hold_release_buttons | ((observed | direct_mask) & go_mask if hold_release else 0)
    # The same falling edge may arrive through carState and selfdriveStateSP on different frames.
    # Consume its echo once, but never consume a later ordinary press.
    direct_echo = self.hold_release_direct_echo & ~pressed
    toggle_echo = self.hold_release_toggle_echo & ~pressed
    direct_frame = getattr(sm, "recv_frame", {}).get("carState", now)
    if direct_frame != self.hold_release_direct_frame:
      self.hold_release_direct_consumed = 0
      self.hold_release_direct_frame = direct_frame
    self.hold_release_direct_consumed &= ~pressed
    consumed = gesture | (direct_echo & direct_released) | (toggle_echo & released) | self.hold_release_direct_consumed
    self.hold_release_direct_consumed |= consumed & direct_released
    self.hold_release_direct_echo = (direct_echo & ~direct_released) | (gesture & released & ~direct_released)
    self.hold_release_toggle_echo = (toggle_echo & ~released) | (gesture & direct_released & ~released)
    self.hold_release_buttons = gesture & ~(released | direct_released)
    release_action = bool(consumed & (observed | direct_mask))
    direct_types = {b for b in direct_types if not consumed & (1 << b)}
    observed &= ~consumed
    direct, buttons = bool(direct_types), bool(observed)
    # MADS can leave LKAS pressed indefinitely; only cruise-button evidence settles this window.
    indication = direct or buttons
    resume = RESUME_BUTTON in direct_types or bool(observed & resume_mask)
    speed_button = bool(direct_types - {RESUME_BUTTON}) or bool(observed & ~resume_mask)
    self.ignore_selection_change = not ENGAGEMENT_IS_SPEED_CHOICE and (not self.engaged_prev or ((resume or release_action) and not speed_button))
    self.engaged_prev = engaged
    action_time, action_value = now, self.last_current
    action = changed or direct or buttons
    if not engaged or self.ignore_selection_change:
      self.pending_selection = None
    else:
      # A planner can read the same carState repeatedly. Only the next received carState
      # spends the ordering window; explicit button evidence can settle it immediately.
      frame = getattr(sm, "recv_frame", {}).get("carState", now)
      if self.pending_selection is not None:
        pending_frame, action_time, action_value = self.pending_selection
        if frame != pending_frame or indication:
          action = True
          self.pending_selection = None
        else:
          self.ignore_selection_change = True
      elif changed and not indication:
        self.pending_selection = (frame, now, self.last_current)
        self.ignore_selection_change = True
    if not engaged:
      self.manual_since = self.manual_value = None
      return False
    if not self.ignore_selection_change and action:
      self.manual_since = action_time
      self.manual_value = action_value
      self.last_target = self.engagement_target = None
    elif (self.pending_selection is None and self.manual_since is not None and self.candidate is not None and self.candidate_since is not None
          and self.candidate_since > self.manual_since and current != self.manual_value
          and now - self.candidate_since >= HOLD):
      self.manual_since = self.manual_value = None
      self.rearmed = True
    return self.manual_since is not None
