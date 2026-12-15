"""RivPilot MADS for the xnor angle harness: steering that stays on without ACC.

The panda decides when steering without ACC is allowed (safety/modes/rivian.h): on the edge of the ACM
entering ACC, or of the driver pushing the stalk up one detent while ACC is off. LateralGrant follows that
decision frame by frame from the same bus signals, so the controller stops asking for steering on the very
frame the panda would start refusing it. A refused frame is a gap in the stream the EPAS watches.

openpilot decides whether to use the permission. An up-one-detent push that passes the gear-stalk filter is
reported as an lkas button press, which the host turns into steering on or off.
"""
from opendbc.car import structs
from opendbc.car.rivian.values import RivianFlags

STALK_UP_1 = 1  # VDM_UserAdasRequest


class LateralGrant:
  def __init__(self, CP: structs.CarParams):
    # the host sets the MADS flags after the interface is built, so they are read when used
    self.CP = CP
    self.granted = False
    self._stalk_up_prev = False
    self._cruise_prev = False

  def update(self, raw_requests: list[int], filtered_requests: list[int], cs: structs.CarState) -> bool:
    """Returns True on the frame the driver asks to toggle steering with the stalk."""
    flags = self.CP.flags
    mads = bool(flags & RivianFlags.MADS)
    cruise = cs.cruiseState.enabled
    # in this setting the brake ends steering, and nothing is granted while it is down
    brake_refuses = bool(flags & RivianFlags.MADS_DISENGAGE_ON_BRAKE) and cs.brakePressed
    if brake_refuses or not mads:
      self.granted = False

    # With ACC on, up one detent cancels ACC and asks for nothing else. ACC has to be off on both sides of
    # this update: the panda sees the frames in bus order, here only their state at the end is known.
    acc_off = not cruise and not self._cruise_prev
    request = cruise and not self._cruise_prev
    toggle = False
    for raw, filtered in zip(raw_requests, filtered_requests, strict=True):
      stalk_up = raw == STALK_UP_1
      if stalk_up and not self._stalk_up_prev and acc_off:
        request = True
        # a gear selection is not a request to steer
        toggle |= filtered == STALK_UP_1
      self._stalk_up_prev = stalk_up
    self._cruise_prev = cruise

    if request and mads and not brake_refuses:
      self.granted = True
    return toggle and self.granted

  def allows(self, cs: structs.CarState) -> bool:
    """Steering without ACC is allowed right now. Suspended, not ended, while the brake is down in the pause setting."""
    paused = bool(self.CP.flags & RivianFlags.MADS_PAUSE_ON_BRAKE) and cs.brakePressed
    return self.granted and not paused
