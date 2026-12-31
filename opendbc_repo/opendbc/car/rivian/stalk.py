"""Separate shared gear-selector gestures from ADAS requests before decoding/forwarding."""
import math

from opendbc.car import DT_CTRL, structs
from opendbc.car.common.conversions import Conversions as CV

# The stock ACM refuses ACC below this speed unless it has a lead; it is also its lowest set speed.
ACC_MIN_ENGAGE_SPEED = 20 * CV.MPH_TO_MS
# Below this speed a stalk movement is treated as a gear selection, never as a new ADAS request.
# A conservative admission limit, not a claimed mechanical shift limit.
STALK_MIN_REQUEST_SPEED = 5 * CV.MPH_TO_MS
LATERAL_ENGAGE_MIN_SPEED_MS = 2.0  # RIVIAN_STALK_MIN_SPEED
LATERAL_SPEED_SAMPLES = 6  # Panda MAX_SAMPLE_VALS
STALK_FRAME_GAP_NS = 50_000_000
ACM_ENGAGE_TIMEOUT_FRAMES = 50
ACM_ENGAGE_WINDOW_NS = round(ACM_ENGAGE_TIMEOUT_FRAMES * DT_CTRL * 1e9)
DOWN_TWO_HOLD_FRAMES = 50


class StalkRequestFilter:
  def __init__(self):
    self.suppressed = False
    self.gear_operation = False

  def update(self, request: int, cs: structs.CarState, prndl_request: int, *, staged=False) -> int:
    # PRNDL request is latched (including Drive=4 while driving), not an edge.
    # No request=0 is also defined by the DBC. Any other destination is unsafe
    # for ADAS even if the reported gear has not caught up yet. Before either
    # PRNDL signal changes, the speed floor below rejects the first shift frames.
    in_drive = cs.gearShifter == structs.CarState.GearShifter.drive and prndl_request in (0, 4)
    # The speed filter can undershoot slightly below zero when stopping.
    # Validate the measured speed; clamp the estimate rather than losing cancel/resume.
    speeds = (cs.vEgoRaw, max(cs.vEgo, 0.))
    valid_speed = math.isfinite(cs.vEgoRaw) and cs.vEgoRaw >= 0
    # Preserve an existing ACC session's stop-and-go resume and cancel gestures.
    admissible = in_drive and valid_speed and (staged or cs.cruiseState.enabled or (not cs.standstill and min(speeds) >= STALK_MIN_REQUEST_SPEED))
    if request == 0:
      self.suppressed = False
    elif not admissible:
      self.suppressed = True

    # A press rejected while shifting must not become an ADAS edge when speed,
    # gear, or ACM state changes underneath a held stalk. Require neutral first.
    self.gear_operation = not in_drive or self.suppressed
    return 0 if self.gear_operation else request
