"""Check Rivian steering continuity in card before the next CAN request."""
from opendbc.car import structs
from opendbc.safety import ALTERNATIVE_EXPERIENCE as Experience
from opendbc.sunnypilot.car.rivian.mads import MAX_STEERING_ANGLE

Button = structs.CarState.ButtonEvent
# Rivian has no physical altButton2. Reserve its release for a lateral-only
# host disengagement. A released lkas already means Panda permission loss.
STEERING_OFF = Button.Type.altButton2
NATIVE_CUTOFF = "RivianSteeringCutoff"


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
    if admitted and self.low_speed and (CS.steerFaultTemporary or CS.steerFaultPermanent):
      self.releasing = True
    inhibited = native_cutoff(self.CP, CS)
    if self.inhibited and not inhibited:
      self.resume_since = now
    self.inhibited = inhibited
    if sm is not None:
      self.check_command(CS, admitted, sm["carControl"], sm["carControlSP"], sm.logMonoTime["carControl"])

  def check_command(self, CS, admitted, CC, CC_SP, stamp):
    # A late command can still describe creep after several moving CAN frames.
    # Never infer intent from a zero request, speed or MADS alone. Only
    # controlsd sees the blinker timer and steering demand before the cutoff.
    mads = CC_SP.mads
    mismatch = mads.available != bool(self.CP.alternativeExperience & Experience.ENABLE_MADS)
    proven = (not CC.latActive and not self.CP.steerAtStandstill and CC.enabled and
              (not mads.available or (mads.enabled and mads.active)) and
              any(p.key == NATIVE_CUTOFF and p.type == "time" and p.value == stamp.to_bytes(8) for p in CC_SP.params))
    turn = not self.CP.steerAtStandstill and mads.available and abs(CS.steeringAngleDeg) >= MAX_STEERING_ANGLE
    if admitted and (self.boundary or stamp < self.moving_since) and (mismatch or turn or not (CC.latActive or proven)):
      self.releasing = True
    # Even an active command from just before the stop must not reach the
    # torque port at standstill or be reused as the truck starts to roll.
    return admitted and not self.releasing and (proven or (CC.latActive and (self.inhibited or stamp < self.resume_since)))

  def publish(self, CS):
    # Repeat until the publishers acknowledge. A cleared admission still
    # requires a fresh physical request even if the truck has started rolling.
    if self.releasing:
      # Reassigning a capnp list invalidates its element views. Copy existing events first.
      events = [b.to_dict() for b in CS.buttonEvents]
      CS.buttonEvents = [*events, Button(type=STEERING_OFF, pressed=False)]

  def observe_command(self, CS, admitted, CC, CC_SP, stamp):
    # Record only the command reaching apply. The earlier check before
    # carState publication can revoke admission but cannot carry it forward.
    self.cutoff = self.check_command(CS, admitted, CC, CC_SP, stamp)
    mads = CC_SP.mads
    if not (admitted or CC.latActive or mads.enabled or mads.active):
      self.releasing = False
