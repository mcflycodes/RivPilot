"""Check Rivian steering continuity in card before the next CAN request."""
from struct import Struct

from opendbc.car import structs
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

Button = structs.CarState.ButtonEvent
# Rivian has no physical altButton2. Reserve its release for a lateral-only
# host disengagement. A released lkas already means Panda permission loss.
STEERING_OFF = Button.Type.altButton2
NATIVE_CUTOFF = "RivianSteeringCutoff"
STEERING_PAIR = "RivianSteeringPair"
PAIR = Struct(">QQQQ")  # carControl, preceding demand, first demand in this run, source carState
PAIR_WAIT_NS = 30_000_000  # three 100 Hz periods from the newer command, never from receipt


def native_cutoff(CP, CS):
  return not CP.steerAtStandstill and (CS.standstill or abs(CS.vEgo) <= max(CP.minSteerSpeed, .3))


class SteeringHistory:
  def __init__(self):
    self.previous = self.start = 0

  def params(self, stamp, cutoff, state_time):
    # Keep the first stamp across any number of conflated publications.
    # A missing demand ends the run even if neither socket delivers it.
    if not stamp:
      self.previous = self.start = 0
      return []
    self.start = self.start or stamp
    params = [{"key": STEERING_PAIR, "type": "bytes", "value": PAIR.pack(stamp, self.previous, self.start, state_time)}]
    if cutoff:
      params.append({"key": NATIVE_CUTOFF, "type": "time", "value": stamp.to_bytes(8)})
    self.previous = stamp
    return params


class SteeringContinuity:
  def __init__(self, CP):
    self.CP = CP
    self.low_speed = False
    self.boundary = False
    self.moving_since = 0
    self.cutoff = False
    self.inhibited = False
    self.resume_since = 0
    self.releasing = False
    self.waiting = 0
    self.last_command = 0

  def update(self, CS, controller, admitted, moving, now, sm):
    # Inspect the previous apply after the port's turn and permission gates.
    # Torque mode survives intentional release blips and zero requests. A
    # stopped turn pause leaves both modes off even with latActive high.
    harness = controller.harness
    active = (harness.erc.angle_active or harness.erc.torque_active) if harness is not None else controller.mads.lat_active
    self.boundary = self.low_speed or not moving
    if self.low_speed and moving:
      self.moving_since = now
    self.low_speed = not moving
    if admitted and self.boundary and not (active or self.cutoff):
      self.releasing = True
    if admitted and (self.low_speed or self.cutoff or self.waiting) and (CS.steerFaultTemporary or CS.steerFaultPermanent):
      self.releasing = True
    inhibited = native_cutoff(self.CP, CS)
    if self.inhibited and not inhibited:
      self.resume_since = now
    self.inhibited = inhibited
    if sm is not None:
      self.check_command(CS, admitted, sm["carControl"], sm["carControlSP"], sm.logMonoTime, now)

  def check_command(self, CS, admitted, CC, CC_SP, stamps, now, *, applying=False):
    if not admitted or self.releasing:
      self.waiting = self.moving_since = 0
      return False
    # Keep checking across roll-away until a matched moving command
    # proves continuity. A retained creep pair cannot clear this guard.
    if not (self.boundary or self.moving_since or self.waiting or self.cutoff):
      return False

    stamp, sp_stamp = stamps["carControl"], stamps["carControlSP"]
    torque = not self.CP.steerAtStandstill
    mads = CC_SP.mads
    pairs = [p for p in CC_SP.params if p.key == STEERING_PAIR]
    cutoffs = [p for p in CC_SP.params if p.key == NATIVE_CUTOFF]
    if (mads.available != bool(self.CP.alternativeExperience & Experience.ENABLE_MADS) or
        (mads.available and not (mads.enabled and mads.active)) or
        (torque and (not CC.enabled or (mads.available and abs(CS.steeringAngleDeg) >= MAX_STEERING_ANGLE))) or
        (not torque and (not CC.latActive or cutoffs)) or
        len(pairs) != 1 or pairs[0].type != "bytes" or len(pairs[0].value) != PAIR.size):
      self.releasing = True
      return True

    paired, previous, start, state_time = PAIR.unpack(pairs[0].value)
    # The run must cover the last command applied by card, even when the
    # immediately preceding publication was itself skipped. A repeated
    # pair is normal when card runs ahead of controlsd.
    if (not 0 < start <= self.last_command <= stamp <= now or
        not 0 < state_time <= paired <= sp_stamp <= now or paired < stamp <= sp_stamp or
        not ((start == paired and previous == 0) or start <= previous < paired) or
        (paired > self.last_command and previous < self.last_command) or
        (previous < stamp < paired) or
        (cutoffs and (len(cutoffs) != 1 or cutoffs[0].type != "time" or cutoffs[0].value != paired.to_bytes(8)))):
      self.releasing = True
      return True

    if stamp != paired:
      # Neither half can grant steering. Never slide the deadline forward
      # on successive mismatches or let an older pair resolve the wait.
      if not self.waiting:
        self.waiting = max(stamp, paired)
      if max(stamp, paired) != self.waiting or not 0 <= now - self.waiting < PAIR_WAIT_NS:
        self.releasing = True
      return True

    if self.waiting:
      if (stamp != self.waiting and previous < self.waiting) or not 0 <= now - self.waiting < PAIR_WAIT_NS:
        self.releasing = True
    if CC.latActive == bool(cutoffs):
      self.releasing = True
    if applying:
      self.waiting = 0
      # A command published after roll-away can still use a stopped
      # carState. End the guard only on evidence from the moving side.
      if state_time >= self.moving_since:
        self.moving_since = 0
    return bool(cutoffs) or self.inhibited or state_time < self.resume_since

  def publish(self, CS):
    # Repeat until the publishers acknowledge. A cleared admission still
    # requires a fresh physical request even if the truck has started rolling.
    if self.releasing:
      # Reassigning a capnp list invalidates its element views. Copy existing events first.
      events = [b.to_dict() for b in CS.buttonEvents]
      CS.buttonEvents = [*events, Button(type=STEERING_OFF, pressed=False)]

  def observe_command(self, CS, admitted, CC, CC_SP, stamps, now):
    # Record only the command reaching apply. The earlier check before
    # carState publication can revoke admission but cannot carry it forward.
    self.cutoff = self.check_command(CS, admitted, CC, CC_SP, stamps, now, applying=True)
    if not admitted or self.releasing:
      self.last_command = 0
    elif not self.waiting:
      self.last_command = stamps["carControl"]
    mads = CC_SP.mads
    if not (admitted or CC.latActive or mads.enabled or mads.active):
      self.releasing = False
