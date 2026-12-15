"""RivPilot MADS for the xnor angle harness: steering that stays on without ACC.

The panda decides when steering without ACC is allowed (safety/modes/rivian.h): on the edge of the ACM
entering ACC, or of the driver pushing the stalk up one detent while ACC is off, in Drive and under way.
LateralGrant follows that decision frame by frame from the same bus signals, so the controller stops asking
for steering on the very frame the panda would start refusing it. A refused frame is a gap in the stream the
EPAS watches.

It can only follow what it can see. The panda also takes the permission back for things that do not show on
the bus the same way here: a corrupted frame, a restart, its own watchdog. So the panda's refusals are read
back too. One refused steering frame, two speed sources that disagree, or an invalid bus is a loss.

A loss comes before everything else in that update. Every one of those also ends the panda's permission for
ACC, so nothing more is asked of it, with ACC on or off, until it gives a permission anew: the ACM entering
ACC, or the stalk. A stalk push in the same update as a loss is not passed on. The loss is reported to the
host, once, which ends steering and ACC at once with the takeover alert.

openpilot decides whether to use the permission. An up-one-detent push that passes the gear-stalk filter is
reported as an lkas button press, which the host turns into steering on or off. A loss is reported as an lkas
button release.
"""
from opendbc.car import structs
from opendbc.car.rivian.values import RivianFlags

STALK_UP_1 = 1  # VDM_UserAdasRequest


class LateralGrant:
  def __init__(self, CP: structs.CarParams):
    # the host sets the MADS flags after the interface is built, so they are read when used
    self.CP = CP
    self.granted = False
    # the panda is refusing, or about to: nothing that needs its permission is asked for
    self.blocked = False
    self._stalk_up_prev = False
    self._cruise_prev = False

  def update(self, filtered_requests: list[int], cs: structs.CarState, lost: bool) -> tuple[bool, bool]:
    """Returns (the driver asks to toggle steering with the stalk, the panda's permission was lost).
    filtered_requests are the stalk's requests with gear selections taken out (stalk.py), which is the rule
    the panda grants by. lost: the panda has taken its permissions back, or will on the frames just read."""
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
    acc_edge = cruise and not self._cruise_prev
    toggle = False
    for filtered in filtered_requests:
      stalk_up = filtered == STALK_UP_1
      if stalk_up and not self._stalk_up_prev and acc_off:
        toggle = True
      self._stalk_up_prev = stalk_up
    self._cruise_prev = cruise

    if not mads:
      self.blocked = False
      return False, False

    if lost:
      # something was being asked of the panda, or was about to be
      report = self.granted or toggle or acc_edge or (cruise and not self.blocked)
      self.granted = False
      self.blocked = True
      return False, report

    if (acc_edge or toggle) and not brake_refuses:
      self.granted = True
    if acc_edge or (toggle and self.granted):
      # the panda gives its permission anew on these
      self.blocked = False
    return toggle and self.granted, False

  def allows(self, cs: structs.CarState) -> bool:
    """Steering without ACC is allowed right now. Suspended, not ended, while the brake is down in the pause setting."""
    paused = bool(self.CP.flags & RivianFlags.MADS_PAUSE_ON_BRAKE) and cs.brakePressed
    return self.granted and not self.blocked and not paused
