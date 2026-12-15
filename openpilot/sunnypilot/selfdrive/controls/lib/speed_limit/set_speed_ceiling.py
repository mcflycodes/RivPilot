"""Set-speed ceiling for Speed Limit Assist on the supported Rivian (`RivPilotSetSpeedCeiling`).

0  Always (default): the driver's set speed is the ceiling. Assist lowers the target below it and never raises it
   above, whatever `SpeedLimitSignConfirmedRaise` is.
1  Highways only: the set speed is the ceiling while the limit in force is 65 mph (about 105 km/h) or more. Below
   that, Assist may go above the set speed, to limit + offset. The map publishes no road class, so the limit itself
   is the proxy for "highway": a 65 mph two-lane road counts, a 55 mph freeway does not.
2  Never: Assist aims for limit + offset whatever the set speed.

This setting alone decides whether the target may exceed the set speed. `SpeedLimitSignConfirmedRaise` only decides
what that takes, in the modes that allow it: off, any live qualified limit; on, a sign confirmation in force under
sign_confirmed_raise.py's own rules, unchanged. A confirmation starts with an exact agreement between the qualified map
limit and the camera sign and is then held while the camera shows no sign (it blanks about 20 s after each sign), on
the same road with the same qualified map limit, for up to 8 km. It ends on a map limit or road change, a camera
reading that disagrees, a camera fault, loss of the qualified map limit, a driver action, Resume or disengagement.
If that setting cannot be read it is neither on nor off: nothing exceeds the set speed until a read succeeds.

  ceiling   sign-confirmed raise off            sign-confirmed raise on
  0         never above the set speed           never above the set speed
  1         limit + offset below 65 mph limits  the same, only while a sign confirmation is in force
  2         limit + offset                      limit + offset only while a sign confirmation is in force

Going above the set speed needs what a sign-confirmed raise needs from the limit: engaged, Assist active, a limit that
passed its two-second qualification and is live now (not in the data-loss grace, not retained after a loss, not after
a fault) and no driver release of the held limit. Without that the target is the capped one, so losing the limit
returns the truck to the set speed and never speeds it up. The target is the frame's authorized limit + offset, the
same number whether the truck's camera or the map supplied the limit, and never above the vehicle ceiling. A lead
car, curve control, stops and the accelerator act on the result exactly as on any cruise target.

Any failure in here is logged and the capped target is used.
"""
from openpilot.common.constants import CV
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.exception_guard import log_exception
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD

PARAM = "RivPilotSetSpeedCeiling"
ALWAYS, HIGHWAY, NEVER = 0, 1, 2
HIGHWAY_LIMIT = 65. * CV.MPH_TO_MS  # m/s: at or above it the limit counts as a highway limit
# m/s (about 0.1 mph, 0.2 km/h): a limit this close under 65 mph is 65 mph after unit rounding and counts as a highway
# limit. Whole km/h limits are unaffected: 105 km/h (65.2 mph) is a highway limit, 104 km/h (64.6 mph) and below are not.
TOLERANCE = 0.05


def read_mode(params) -> int:
  """The stored mode; anything unreadable or out of range is Always."""
  try:
    mode = int(params.get(PARAM, return_default=True))
  except (TypeError, ValueError, OverflowError):
    return ALWAYS
  return mode if mode in (ALWAYS, HIGHWAY, NEVER) else ALWAYS


class SetSpeedCeiling:
  """Per-planner state. As a class attribute of the planner it hands each planner its own instance on first use (like
  FreshLimit and SignConfirmedRaise); the shadow observer has none and keeps the capped target."""

  def __init__(self):
    self.frame = -1
    self.mode = ALWAYS
    self.above_selection = False  # the target applied this frame exceeds the driver's selection because of the mode

  def __set_name__(self, _owner, name):
    self.name = name

  def __get__(self, planner, _owner=None):
    if planner is None:
      return self
    return planner.__dict__.setdefault(self.name, SetSpeedCeiling())

  def read_params(self, params) -> None:
    self.frame += 1
    if self.frame % int(PARAMS_UPDATE_PERIOD / DT_MDL) == 0:
      self.mode = ALWAYS  # a read that fails leaves the cap in place until one succeeds
      self.mode = read_mode(params)

  def allows(self, fresh, sla, engaged: bool, selection: float) -> bool:
    """Whether this frame's limit may take the target above the selection."""
    if self.mode == ALWAYS or not engaged or not sla.is_active or selection <= 0.:
      return False
    if fresh.faulted or fresh.applied is None or fresh.deadline is not None or fresh.last_target is None:
      return False  # only a qualified limit that is live now
    if getattr(fresh, "hold_released", False):
      return False
    return self.mode == NEVER or float(fresh.applied[1]) < HIGHWAY_LIMIT - TOLERANCE

  def apply(self, planner, fresh, sla, engaged: bool, selection: float, capped: float, confirmed: float | None = None,
            sign_raise=None) -> float:
    """The frame's cruise target. capped: the target under the selection. confirmed: the sign-confirmed raise's target
    (capped itself unless that setting is on and an agreement is held). sign_raise: its state, or None without one."""
    self.above_selection = False
    try:
      self.read_params(sla.params)
      if self.allows(fresh, sla, engaged, selection):
        if sign_raise is not None and not sign_raise.setting_known:
          raised = capped  # that setting is unread or its read failed: not permission to exceed the selection
        elif sign_raise is not None and sign_raise.enabled:
          raised = max(capped, float(capped if confirmed is None else confirmed))  # only a sign confirmation goes above
        else:
          raised = max(capped, float(fresh.last_target))
        self.above_selection = raised > selection + 1e-4
        if sign_raise is not None and not self.above_selection:
          sign_raise.above_selection = False
        return raised
    except Exception as error:
      self.above_selection = False
      log_exception(planner, "Set-speed ceiling failed closed", error)
    if sign_raise is not None:
      sign_raise.above_selection = False  # an agreement may still be held, but nothing is above the selection
    return capped
