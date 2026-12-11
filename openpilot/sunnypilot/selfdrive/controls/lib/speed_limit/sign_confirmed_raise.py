"""Sign-confirmed raise: an opt-in extension of the build-4 selection ceiling (Build 6).

With `SpeedLimitSignConfirmedRaise` on, the Assist target may exceed the driver's selection, up to
min(limit + offset, vehicle ceiling), only while the qualified map limit and a fresh Rivian camera
reading agree exactly: the same value in the same units. Camera readings expire about 20 s after a
sign with no zone-end signal, so a confirmed raise is held only while the same map limit value stays
continuously qualified on the same road. The raise drops at once, back to min(selection, ...), on a
map limit change, the map going stale or invalid (no retained raised cap), the camera reading a
different value, disengagement, Resume, a lowered selection, or the toggle going off. It returns only
on a fresh exact agreement: a camera reading that was not already present when the hold was dropped
(the reading has been absent since, or it has changed), agreeing with a qualified map limit again.
Lowering is unchanged, and the setting off is exactly today's behaviour: this module then does
nothing but read its own toggle.

The camera observer in openpilot/sunnypilot/selfdrive/car publishes carStateSP.rivianCameraLimit in m/s
converted from the cluster's unit; mapd publishes the map limit in m/s converted from the tagged unit.
Both are whole numbers converted exactly and carried as float32, which moves a road speed by under
1e-5 m/s. AGREEMENT_TOLERANCE is well under the closest whole-mph to whole-km/h pair (64 mph and
103 km/h, 5.5e-4 m/s apart), so a value read in one unit never agrees with a different number in the
other, and the same number in the same unit always agrees.
"""
import math
import time

from openpilot.cereal import custom
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.limit_freshness import message_is_live

PARAM = "SpeedLimitSignConfirmedRaise"
AGREEMENT_TOLERANCE = 1e-4  # m/s: exact agreement after both sides' whole-number-to-m/s conversion and float32 transport
DROPPING_INTENTS = ("engagementCeiling", "resumeCeiling")  # FreshLimit.driver_override classifications that end a hold

SpeedLimitSource = custom.LongitudinalPlanSP.SpeedLimit.Source


def camera_reading(sm, now: float) -> float:
  """The fresh camera reading in m/s; 0 for none, invalid, non-finite, out of range or a stale carStateSP."""
  try:
    state = sm["carStateSP"]
    valid = bool(state.rivianCameraLimitValid)
    speed = float(state.rivianCameraLimit)
  except (KeyError, AttributeError, TypeError, ValueError):
    return 0.
  if not valid or not math.isfinite(speed) or not 0. < speed < 255. / 3.6:
    return 0.
  if not message_is_live(sm, "carStateSP", now):
    return 0.
  return speed


def agrees(camera: float, limit: float) -> bool:
  """Exact agreement: both present and the same value in the same units (see the module docstring)."""
  return (math.isfinite(camera) and math.isfinite(limit) and camera > 0. and limit > 0.
          and abs(camera - limit) <= AGREEMENT_TOLERANCE)


def road_name(sm) -> str:
  try:
    return str(sm["liveMapDataSP"].roadName or "")
  except (KeyError, AttributeError, TypeError):
    return ""


class SignConfirmedRaise:
  """Per-planner state of the opt-in raise. As a class attribute of the planner it hands each planner its own
  instance on first use (like FreshLimit); the shadow observer has none and keeps the build-4 contract."""

  def __init__(self):
    self.frame = -1
    self.enabled = False
    self.confirmed: tuple | None = None  # (map limit m/s, road name) latched at the last exact agreement
    self.blocked: float | None = None  # the camera reading present when a hold was dropped; it cannot confirm again
    self.active = False  # a confirmed raise is held this frame
    self.above_selection = False  # the target applied this frame exceeds the driver's selection
    self.selection_prev: float | None = None

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, planner, _owner=None):
    if planner is None:
      return self
    return planner.__dict__.setdefault(self.name, SignConfirmedRaise())

  def read_params(self, params) -> None:
    self.frame += 1
    if self.frame % int(PARAMS_UPDATE_PERIOD / DT_MDL) == 0:
      self.enabled = bool(params.get_bool(PARAM))

  def update(self, sm, fresh, sla, engaged: bool, selection: float, now: float | None = None) -> bool:
    """One planner frame after FreshLimit.update, driver_override and cruise_target: whether a raise is held.

    A driver action (engagement, Resume, a lowered selection) blocks the camera reading present at that moment
    from confirming again; a map-side drop (limit change, stale or invalid map, another road) or a disagreeing
    camera does not need to, because confirming again then takes a reading that agrees with the limit now
    qualified, and that is the fresh agreement."""
    now = time.monotonic() if now is None else now
    if not self.enabled:
      self.confirmed = self.blocked = self.selection_prev = None
      self.active = self.above_selection = False
      return False
    camera = camera_reading(sm, now)
    if camera <= 0. or (self.blocked is not None and not agrees(camera, self.blocked)):
      self.blocked = None  # the reading present at the driver's action has gone or changed: the next one is fresh
    lowered = self.selection_prev is not None and selection < self.selection_prev - 1e-4
    self.selection_prev = selection
    driver_action = lowered or getattr(fresh, "intent", "none") in DROPPING_INTENTS
    if driver_action:
      self.blocked = camera if camera > 0. else None
    qualified = (engaged and bool(sla.is_active) and not fresh.faulted and selection > 0.
                 and fresh.applied is not None and fresh.deadline is None and fresh.applied[0] == SpeedLimitSource.map
                 and fresh.last_target is not None)
    if not qualified or driver_action:
      self.confirmed = None
    else:
      key = (float(fresh.applied[1]), road_name(sm))
      if self.confirmed != key:
        self.confirmed = None  # another limit value or another road: the confirmation does not carry over
      if camera > 0.:
        if not agrees(camera, key[0]):
          self.confirmed = None
        elif self.blocked is None:
          self.confirmed = key
    self.active = self.confirmed is not None
    return self.active

  def apply(self, planner, sm, fresh, sla, engaged: bool, selection: float, target: float, now: float | None = None) -> float:
    """The frame's cruise target with a held raise applied: min(limit + offset, ceiling) from the frame's
    authorized target, never below the build-4 target. Any failure drops the raise and keeps the target."""
    self.above_selection = False
    try:
      self.read_params(sla.params)
      if self.update(sm, fresh, sla, engaged, selection, now) and fresh.last_target is not None:
        raised = max(target, float(fresh.last_target))
        self.above_selection = raised > selection + 1e-4
        return raised
    except Exception as error:
      from openpilot.sunnypilot.exception_guard import log_exception
      self.confirmed = self.blocked = None
      self.active = self.above_selection = False
      log_exception(planner, "Sign-confirmed raise failed closed", error)
    return target
