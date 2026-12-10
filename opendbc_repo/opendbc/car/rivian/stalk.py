"""Separate shared gear-selector gestures from ADAS requests before decoding/forwarding."""
import math

from opendbc.car import structs
from opendbc.car.common.conversions import Conversions as CV

# Existing Rivian ACC minimum/set-speed floor and default MADS minimum engagement speed.
# These are conservative ADAS admission limits, not claimed mechanical shift limits.
ACC_MIN_ENGAGE_SPEED = 20 * CV.MPH_TO_MS
MADS_MIN_ENGAGE_SPEED = 5 * CV.MPH_TO_MS


class StalkRequestFilter:
  def __init__(self):
    self.suppressed = False
    self.gear_operation = False

  def update(self, request: int, cs: structs.CarState, prndl_request: int, mads_enabled: bool = False) -> int:
    # PRNDL request is latched (including Drive=4 while driving), not an edge.
    # No request=0 is also defined by the DBC. Any other destination is unsafe
    # for ADAS even if the reported gear has not caught up yet.
    in_drive = cs.gearShifter == structs.CarState.GearShifter.drive and prndl_request in (0, 4)
    speeds = (cs.vEgoRaw, cs.vEgo)
    valid_speed = all(math.isfinite(speed) and speed >= 0 for speed in speeds)
    minimum = ACC_MIN_ENGAGE_SPEED if request in (3, 4) else MADS_MIN_ENGAGE_SPEED
    # Preserve an existing ACC session's stop-and-go resume and cancel gestures.
    admissible = in_drive and valid_speed and (cs.cruiseState.enabled or
                                               (not cs.standstill and min(speeds) >= minimum))
    # Keep cancellation available for a lateral-only session at a stop. Map it
    # to the disable-only full pull: delayed session feedback must never turn
    # an UP_1 toggle into a fresh enable when MADS has already disengaged.
    cancel_only = (in_drive and valid_speed and mads_enabled and request in (1, 2) and
                   not cs.cruiseState.enabled and (cs.standstill or min(speeds) < MADS_MIN_ENGAGE_SPEED))
    if request == 0:
      self.suppressed = False
    elif not admissible and not cancel_only:
      self.suppressed = True

    # A press rejected while shifting must not become an ADAS edge when speed,
    # gear, or ACM state changes underneath a held stalk. Require neutral first.
    self.gear_operation = not in_drive or self.suppressed
    return 0 if self.gear_operation else (2 if cancel_only else request)
