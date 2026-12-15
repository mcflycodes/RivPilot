"""RivPilot MADS for the xnor angle harness: steering that stays on without ACC.

The panda decides when steering without ACC is allowed (safety/modes/rivian.h): on the edge of the ACM
entering ACC, or of the driver pushing the stalk up one detent while ACC is off, in Drive and under way.
LateralGrant follows that decision frame by frame from the same bus signals, so the controller stops asking
for steering on the very frame the panda would start refusing it. A refused frame is a gap in the stream the
EPAS watches.

It can only follow what it can see. The panda also takes the permission back for things that do not show on
the bus the same way here: a corrupted frame, a restart, its own watchdog. So the panda's refusals are read
back too. One refused steering frame, two speed sources that disagree, or an invalid bus ends the grant here
at once and is reported to the host, which stops, alerts the driver and waits for a new, deliberate request.

openpilot decides whether to use the permission. An up-one-detent push that passes the gear-stalk filter is
reported as an lkas button press, which the host turns into steering on or off. The permission being lost is
reported as an lkas button release.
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

  def update(self, filtered_requests: list[int], cs: structs.CarState) -> bool:
    """Returns True on the frame the driver asks to toggle steering with the stalk. filtered_requests are the
    stalk's requests with gear selections taken out (stalk.py), which is the rule the panda grants by."""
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
    for filtered in filtered_requests:
      stalk_up = filtered == STALK_UP_1
      if stalk_up and not self._stalk_up_prev and acc_off:
        request = True
        toggle = True
      self._stalk_up_prev = stalk_up
    self._cruise_prev = cruise

    if request and mads and not brake_refuses:
      self.granted = True
    return toggle and self.granted

  def withdraw(self) -> bool:
    """The panda has taken the permission back, or is about to. Returns True if there was one to lose."""
    lost = self.granted
    self.granted = False
    return lost

  def allows(self, cs: structs.CarState) -> bool:
    """Steering without ACC is allowed right now. Suspended, not ended, while the brake is down in the pause setting."""
    paused = bool(self.CP.flags & RivianFlags.MADS_PAUSE_ON_BRAKE) and cs.brakePressed
    return self.granted and not paused
