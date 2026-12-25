"""Check Rivian steering continuity in card before the next CAN request."""
from opendbc.car import structs
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

Button = structs.CarState.ButtonEvent
# Rivian has no physical altButton2. Reserve its release for a lateral-only
# host disengagement. A released lkas already means Panda permission loss.
STEERING_OFF = Button.Type.altButton2
NATIVE_CUTOFF = "RivianSteeringCutoff"
STEERING_PAIR = "RivianSteeringPair"
PAIR_WAIT_NS = 30_000_000  # three 100 Hz periods from the newer command, never from receipt


def native_cutoff(CP, CS):
  return not CP.steerAtStandstill and (CS.standstill or abs(CS.vEgo) <= max(CP.minSteerSpeed, .3))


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

  def torque_inhibited(self, CC, CC_SP, stamp, sp_stamp, now):
    # Each positive steering demand names its carControl and the immediately
    # preceding positive demand. A blinker pause, fault or disabled session
    # breaks that link. Conflation may skip the second half of a split pair.
    pairs = [p for p in CC_SP.params if p.key == STEERING_PAIR]
    cutoffs = [p for p in CC_SP.params if p.key == NATIVE_CUTOFF]
    mads = CC_SP.mads
    if not CC.enabled or (mads.available and not (mads.enabled and mads.active)):
      self.releasing = True
      return True
    # An already active, synchronously stamped request needs no cutoff
    # exception. It cannot resolve a split or justify an inactive command.
    if not pairs and not cutoffs and not self.waiting and CC.latActive and stamp == sp_stamp:
      return self.inhibited or stamp < self.resume_since
    if len(pairs) != 1 or pairs[0].type != "bytes" or len(pairs[0].value) != 16:
      self.releasing = True
      return True
    paired = int.from_bytes(pairs[0].value[:8])
    previous = int.from_bytes(pairs[0].value[8:])
    if (not 0 <= previous < paired <= sp_stamp <= now or paired < stamp <= sp_stamp or
        (cutoffs and (len(cutoffs) != 1 or cutoffs[0].type != "time" or cutoffs[0].value != paired.to_bytes(8)))):
      self.releasing = True
      return True

    if stamp != paired:
      # Neither half can grant steering. Never slide the deadline forward
      # on successive mismatches or let an older pair resolve the wait.
      if not self.waiting:
        self.waiting = max(stamp, paired)
      if (max(stamp, paired) != self.waiting or not 0 <= now - self.waiting < PAIR_WAIT_NS or
          (stamp < paired and not CC.latActive and previous != stamp)):
        self.releasing = True
      return True

    if self.waiting:
      if self.waiting not in (stamp, previous) or not 0 <= now - self.waiting < PAIR_WAIT_NS:
        self.releasing = True
      self.waiting = 0
    if CC.latActive == bool(cutoffs):
      self.releasing = True
    return bool(cutoffs) or self.inhibited or stamp < self.resume_since

  def check_command(self, CS, admitted, CC, CC_SP, stamps, now):
    stamp = stamps["carControl"]
    # A late command can still describe creep after several moving CAN frames.
    if not admitted or self.releasing:
      self.waiting = 0
      return False
    if not (self.boundary or stamp < self.moving_since or self.waiting or self.cutoff):
      return False
    mads = CC_SP.mads
    mismatch = mads.available != bool(self.CP.alternativeExperience & Experience.ENABLE_MADS)
    turn = not self.CP.steerAtStandstill and mads.available and abs(CS.steeringAngleDeg) >= MAX_STEERING_ANGLE
    if mismatch or turn:
      self.releasing = True
    elif not self.CP.steerAtStandstill:
      return self.torque_inhibited(CC, CC_SP, stamp, stamps["carControlSP"], now)
    elif not CC.latActive:
      self.releasing = True
    return False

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
    self.cutoff = self.check_command(CS, admitted, CC, CC_SP, stamps, now)
    mads = CC_SP.mads
    if not (admitted or CC.latActive or mads.enabled or mads.active):
      self.releasing = False
