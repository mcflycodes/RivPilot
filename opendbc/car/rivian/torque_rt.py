import math
from collections import deque

from opendbc.can import CANParser

# Panda real-time torque check (safety/lateral.h): a request may not be more than 125 away from a reference torque
# that the panda refreshes every 250 ms. A full-rate ramp (3 counts/frame) climbs faster than that. When the check
# fails the panda refuses the frame and zeroes its torque memory, and the rest of the ramp is refused too; the EPAS
# then sees a broken torque stream and can latch ToiFlt. TorqueRtLimiter keeps every request within a margin of every
# torque the panda could be holding as its reference. It allows for a reference that is older than one interval
# around a release of the torque request, which is more than the angle harness safety mode needs (it holds its
# torque memory through a release without touching the reference).
TORQUE_RT_MAX_DELTA = 120   # panda allows 125
HIST_FRAMES = 30            # reference is at most one 250 ms interval (26 frames) old, plus margin
REF_AGE_FRAMES = 28         # how far before a blip the stale reference can have been taken, plus margin
HIST_MAX = HIST_FRAMES + 2 * REF_AGE_FRAMES

# After the panda refuses a torque frame, the next request is this small, toward the side the driver is turning
# the wheel. With its memory zeroed by the refusal the panda takes that whatever the driver torque limit says
# (lateral.h, driver_limit_check), unless it has no permission to steer at all. So a refusal of this one is not
# the torque limiter's business: the permission is gone (harness_carstate.py, lateral_permission_lost).
TORQUE_PROBE = 1
TORQUE_PROBE_FRAMES = 20     # how long after it a refused frame of that size is taken for the probe

# The panda refuses an acceleration request that is not zero when it has no permission for ACC, and for nothing
# else the car port sends: the request is clipped to the panda's limits, and it is zero whenever the ACM is out
# of ACC or a pedal is down. A single refused cycle can still be timing: the pedal or the ACM changed between
# reading the bus and sending, or while pandad was repeating the last frame for a stalled card
# (rivian_keepalive.h). In the next cycle the car port has seen that change and asks for nothing. So a request
# refused in this many cycles in a row, each with the ACM in ACC and no pedal down, is the permission gone.
LONG_REFUSED_CYCLES = 2


class TorqueRtLimiter:
  def __init__(self):
    self.history: deque[int] = deque(maxlen=HIST_MAX)  # torque sent with the request bit high (not blip frames)
    self.frames_since_blip = HIST_MAX

  def reset(self):
    """torque is not being sent: the panda's memory is zero too"""
    self.history.clear()
    self.frames_since_blip = HIST_MAX

  def refused(self):
    """the panda refused a frame: it has zeroed its rate-limit and real-time memory"""
    self.history.clear()
    self.history.append(0)

  def limit(self, torque: int) -> int:
    # Until the panda refreshes its reference (about 26 frames after a blip) it can be holding any torque sent from
    # REF_AGE_FRAMES before the blip onward; otherwise any torque from the last interval.
    n = HIST_FRAMES
    if self.frames_since_blip < REF_AGE_FRAMES:
      n = self.frames_since_blip + REF_AGE_FRAMES
    recent = list(self.history)[-n:]
    if not recent:
      return torque
    upper = max(min(recent), 0) + TORQUE_RT_MAX_DELTA
    lower = min(max(recent), 0) - TORQUE_RT_MAX_DELTA
    return max(lower, min(upper, torque))

  def sent(self, torque: int):
    """a frame with the request bit high went out"""
    self.history.append(torque)
    self.frames_since_blip += 1

  def blip(self):
    """a frame with the request bit low (torque 0) went out"""
    self.frames_since_blip = 0


def refused_torque_parser(dbc_name: str) -> CANParser:
  """Frames the panda refuses to send come back on bus 192 (128 + 64). Read from it: ACM_lkaHbaCmd (the torque
  request), the two frames that ask for angle steering, ACM_SteeringControl and ACM_Status, and the acceleration
  request, ACM_longitudinalRequest. These frames are rare and not a continuous stream, so exempt the parser from
  the timeout, counter and checksum validity checks that would otherwise raise canError."""
  parser = CANParser(dbc_name, [("ACM_lkaHbaCmd", math.nan), ("ACM_SteeringControl", math.nan), ("ACM_Status", math.nan),
                                ("ACM_longitudinalRequest", math.nan)], 192)
  for state in parser.message_states.values():
    state.ignore_counter = True
    state.ignore_checksum = True
  return parser
