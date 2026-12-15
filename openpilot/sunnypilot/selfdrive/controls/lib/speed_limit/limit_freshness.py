"""Qualify live SLA limits and retain authorized targets across data loss.

A source, sign and offset target must agree for two continuous seconds. Changes in
any component restart qualification; only source/limit loss starts the fixed
two-second grace. Offset-only changes keep the applied target while qualifying. Map envelope expiry and GPS liveness are checked on the monotonic clock.

Build 4 bounds every target by the driver's selection. A qualified map limit may
replace the authorized cap, while a car limit may only tighten it (except the Rivian camera reading that the
resolver's camera-priority arbiter accepted, which is published as the car source and treated like the map). Loss retains
the last authorized target, capped by selection. Speed buttons and Resume adjust
that ceiling without disabling Assist. Forced zero wins without clearing retention;
disengagement or disabling Assist clears it. Other planner constraints still win.
"""
import time
import math

from openpilot.cereal import custom
from openpilot.sunnypilot.mapd.live_map_data.solution_freshness import MAX_SOLUTION_AGE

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
  return expiry_ns > 0 and now <= expiry_ns / 1e9 <= now + MAX_SOLUTION_AGE


class FreshLimit:
  """The limit SLA sees: speed_limit (0 for none), with the offset target (speed_limit_final) and distance
  the resolver had for it, and may_raise: whether qualified map data may replace the retained cap.
  As a class attribute of the planner it hands each planner its own instance on first use, so a planner
  built without __init__ (upstream's planner tests do that) has one too."""

  def __init__(self):
    self.candidate: tuple | None = None  # (source, speed limit) current now
    self.candidate_since: float | None = None  # monotonic time it became current without a break
    self.applied: tuple | None = None  # (source, speed limit) SLA is given: a candidate that completed its hold
    self.applied_seen: float | None = None  # monotonic time of the last frame the applied limit was current with its hold complete
    self.deadline: float | None = None  # monotonic time the applied limit is kept until, fixed when its data stopped
    self.recovering = False
    self.recovery_allowed = True
    self.hold_released = False
    self.hold_release_event = False  # one-frame driver action for sign-confirmed raise inhibition
    self.accel_event_prev = False
    self.retained_limit = 0.
    self.speed_limit = 0.
    self.speed_limit_final = 0.
    self.distance = 0.
    self.may_raise = False
    self.faulted = False
    self.last_target: float | None = None
    self.engagement_target: float | None = None
    self.loss_pending = False
    self.loss_notified = False
    self.lost_source = None  # the source of the applied limit that was last lost at its deadline
    self.selection_prev = None
    self.pending_selection = None  # (carState receive frame, original action time, blocked limit)
    self.manual_since = None
    self.manual_value = None
    self.last_current = None
    self.release_toggle = 0
    self.buttons: set[int] = set()  # this frame's cruise-button events, by raw type (driver_override)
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
    final = float(getattr(resolver, "speed_limit_final_last", 0.))
    current = (getattr(resolver, "source", None), current_limit, final) if current_limit > 0. and math.isfinite(final) else None
    if current is None:
      # Reuse qualification only for a delivery/expiry gap. An explicit unknown
      # road, invalid map or dead GPS revokes it even if the same sign returns.
      try:
        map_data = sm["liveMapDataSP"]
        gps_service = resolver._gps_location_service
        timing_gap = (self.applied is not None and self.applied[0] == SpeedLimitSource.map and
                      message_is_live(sm, "liveMapDataSP", now) and map_data.speedLimitValid and
                      0. < map_data.speedLimit < 255. / 3.6 and map_data.solutionExpiryMonoTime > 0 and
                      message_is_live(sm, gps_service, now, MAX_GPS_AGE) and sm[gps_service].hasFix)
      except (AttributeError, KeyError, TypeError, ValueError):
        timing_gap = False
      self.recovery_allowed = self.recovery_allowed and timing_gap
    previous = self.candidate
    if current != self.candidate:
      # Only a return inside the original grace can reuse qualification. A second
      # interruption cancels recovery; it does not move the original deadline.
      self.recovering = (self.recovery_allowed and current is not None and current == self.applied and
                         self.deadline is not None and now <= self.deadline)
      self.candidate, self.candidate_since = current, now
    held = current is not None and self.candidate_since is not None and now - self.candidate_since >= HOLD
    if not engaged:
      self.faulted = False
      self.loss_notified = self.loss_pending = False
      self.last_target = self.engagement_target = None
      self.retained_limit = 0.
      self.recovering = False
      self.hold_released = False
      self.applied = self.deadline = None  # terminal: nothing applied or held outlives a disengagement
    elif held:
      self.hold_released = False
      self.recovery_allowed = True
      self.loss_notified = self.loss_pending = False
      self.applied, self.applied_seen, self.deadline = current, now, None
      self.retained_limit = current_limit
      self.speed_limit_final = final
      self.distance = float(getattr(resolver, "distance", 0.))
    elif self.applied is not None:
      if self.deadline is None and current is not None and current[:2] == self.applied[:2]:
        # The source and sign are still live. Offset changes restart only the
        # qualification hold, never a data-loss deadline. Track liveness so a
        # real loss during this hold still gets the original grace duration.
        self.applied_seen = now
      elif self.deadline is None:
        assert self.applied_seen is not None
        # A live nonzero replacement starts its hold on this frame. Bridge that
        # hold from the same frame, avoiding the one-frame hole between clocks.
        # Subsequent changes/flicker cannot restart this fixed deadline.
        transition = current is not None and previous is not None and previous[:2] == self.applied[:2]
        self.deadline = (now if transition else self.applied_seen) + GRACE
      if self.deadline is not None and not now <= self.deadline and not (self.recovering and current == self.applied):
        self.loss_pending = True
        self.lost_source = self.applied[0]
        self.applied = self.deadline = None
    if self.deadline is not None:
      self.distance = 0.  # A stale approach distance cannot authorize acceleration feedforward.
    if self.applied is None:
      self.speed_limit_final = self.distance = 0.
    self.speed_limit = self.applied[1] if self.applied is not None else 0.
    # The map, and under Rivian camera priority the camera reading the resolver's arbiter accepted (the car source).
    self.may_raise = self.applied is not None and self.applied[0] in getattr(resolver, "raising_sources", (SpeedLimitSource.map,))
    return self.speed_limit

  def cruise_target(self, sla, selection: float) -> float:
    """Apply the selected ceiling to fresh, grace and retained targets."""
    if selection <= 0. or self.hold_released:
      return selection
    if not sla.is_active:
      if self.faulted and self.last_target is not None:
        return min(selection, self.last_target)
      self.loss_notified = self.loss_pending = False
      self.last_target = None
      if not getattr(sla, "enabled", False):
        self.engagement_target = None
      return selection
    if self.applied is not None and self.deadline is None:
      if self.may_raise:
        self.engagement_target = None
        self.last_target = sla.output_v_target
        return min(selection, self.last_target)
      baseline = self.last_target if self.last_target is not None else self.engagement_target
      self.last_target = min(sla.output_v_target, baseline if baseline is not None else sla.output_v_target)
      self.engagement_target = None
    return min(selection, self.last_target) if self.last_target is not None else selection

  def notify_loss(self) -> bool:
    """Notify once on grace expiry or a contained fault; flicker cannot renew the deadline."""
    if self.loss_pending and self.last_target is not None and not self.loss_notified:
      self.loss_notified = True
      return True
    return False

  def driver_override(self, sm, selection, engaged, now=None, hold_release=False):
    """A deliberate speed-up releases only an unqualified held cap, until fresh qualification."""
    from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import BUTTONS, RESUME_BUTTON
    from opendbc.car.structs import car
    self.hold_release_event = False
    self.intent_observed_at = time.monotonic() if now is None else now
    changed = self.selection_prev is not None and abs(selection - self.selection_prev) > 1e-4
    events = getattr(sm["carState"], "buttonEvents", ())
    buttons = {int(getattr(b.type, "raw", b.type)) for b in events if b.type in BUTTONS}
    try:
      state = sm["selfdriveStateSP"]
      mask = state.buttonsPressed | (state.buttonsReleaseToggle ^ self.release_toggle)
      self.release_toggle = state.buttonsReleaseToggle
      buttons.update(int(b) for b in BUTTONS if mask & (1 << int(b)))
    except (KeyError, AttributeError):
      pass
    accel = int(car.CarState.ButtonEvent.Type.accelCruise) in buttons
    accel_action = accel and not self.accel_event_prev
    self.accel_event_prev = accel  # A retained message/held button is not another action.
    raised = (self.selection_prev is not None and selection > self.selection_prev + 1e-4 and
              int(car.CarState.ButtonEvent.Type.decelCruise) not in buttons)
    held_cap = self.last_target is not None and (self.applied is None or self.faulted or
                                               (self.deadline is not None and self.candidate is None))
    if engaged and self.engaged_prev and held_cap and selection > self.last_target + 1e-4 and (accel_action or raised):
      self.hold_released = self.hold_release_event = True
      self.last_target = self.engagement_target = None
      self.retained_limit = 0.
      self.loss_pending = self.loss_notified = False
    self.buttons = buttons  # this frame's cruise-button events (edges and selfdrived's accumulated indications), by raw type
    self.intent = "none"
    if engaged:
      if not self.engaged_prev:
        self.intent = "engagementCeiling"
      elif int(RESUME_BUTTON) in buttons:
        self.intent = "resumeCeiling"
      elif changed or buttons:
        self.intent = "selectionCeiling"
    self.selection_prev = selection
    self.engaged_prev = engaged
    self.manual_since = self.manual_value = self.pending_selection = None
    self.ignore_selection_change = True
    self.rearmed = False
    return False
