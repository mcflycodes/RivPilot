"""Check Rivian steering continuity in card before the next CAN request."""
from opendbc.car import structs

Button = structs.CarState.ButtonEvent
# Rivian has no physical altButton2. Reserve its release for a lateral-only
# host disengagement. A released lkas already means Panda permission loss.
STEERING_OFF = Button.Type.altButton2


class SteeringContinuity:
  def __init__(self):
    self.stopped = False
    self.stop_boundary = False
    self.releasing = False

  def update(self, CS, controller, admitted, CC):
    # Inspect the previous apply after the port's turn and permission gates.
    # Torque mode survives intentional release blips and zero requests. A
    # stopped turn pause leaves both modes off even with latActive high.
    harness = controller.harness
    active = (harness.erc.angle_active or harness.erc.torque_active) if harness is not None else controller.mads.lat_active
    self.stop_boundary = self.stopped or CS.standstill
    self.stopped = CS.standstill
    fault = CS.steerFaultTemporary or CS.steerFaultPermanent
    # card has the next command before publishing carState. Report an
    # inhibition immediately so MADS cannot show a one-cycle recovery.
    interrupted = not active or (CC is not None and not CC.latActive)
    if admitted and ((self.stop_boundary and interrupted) or (self.stopped and fault)):
      self.releasing = True

  def publish(self, CS):
    # Repeat until the publishers acknowledge. A cleared admission still
    # requires a fresh physical request even if the truck has started rolling.
    if self.releasing:
      # Reassigning a capnp list invalidates its element views. Copy existing events first.
      events = [b.to_dict() for b in CS.buttonEvents]
      CS.buttonEvents = [*events, Button(type=STEERING_OFF, pressed=False)]

  def observe_command(self, CC, mads, admitted):
    # The command for the last stopped sample may arrive on the first roll frame.
    if admitted and self.stop_boundary and not CC.latActive:
      self.releasing = True
    elif not (admitted or CC.latActive or mads.enabled or mads.active):
      self.releasing = False
