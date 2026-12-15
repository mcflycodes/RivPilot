"""RivPilot: card's side of the Rivian xnor angle harness (opendbc/car/rivian/harness.py).

card calls into this at four points and does nothing else differently. create() returns None for every
other car, and for a Rivian without the angle harness, so those run exactly as upstream.
"""
import os
import sys

import openpilot.cereal.messaging as messaging
from opendbc.car import structs
from opendbc.car.interfaces import CarInterfaceBase
from opendbc.car.rivian.harness import apply_mads
from openpilot.common.hardware import PC
from openpilot.common.params import Params
from openpilot.common.realtime import Priority


def configure_car_params(CP: structs.CarParams, params: Params) -> None:
  """Before card publishes CarParams: settings of the angle harness that the car port and the panda both go
  by. Does nothing for any other car, or for a Rivian without the angle harness."""
  if CP.brand != "rivian":
    return
  apply_mads(CP, bool(params.get("RivianMads", return_default=True)), int(params.get("RivianMadsSteeringMode", return_default=True)))


class RivianHarness:
  @staticmethod
  def create(CI: CarInterfaceBase, params: Params) -> 'RivianHarness | None':
    if CI.CP.brand != "rivian" or getattr(CI.CS, "harness", None) is None or getattr(CI.CC, "harness", None) is None:
      return None
    return RivianHarness(CI, params)

  def __init__(self, CI: CarInterfaceBase, params: Params) -> None:
    self.CS = getattr(CI.CS, "harness")  # noqa: B009
    self.CC = getattr(CI.CC, "harness")  # noqa: B009
    self.params = params
    # own subscription, so card's is left as it is
    self.sm = messaging.SubMaster(['vehicleParameters'])
    self.read_params()

    # The harness cuts the stock ACM's steering and status frames and openpilot's replace them, and under
    # openpilot longitudinal the VDM faults when the acceleration request stops for a few frames. Run one step
    # above the other control processes so these frames keep going out on time. pandad stays above card.
    if sys.platform == 'linux' and not PC:
      os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(Priority.CTRL_HIGH + 1))

  def read_params(self) -> None:
    """Off the 100 Hz loop, from card's params thread."""
    self.CS.resume_enabled = self.params.get_bool("RivianResumeEnabled")

  def update_state(self, CS: structs.CarState) -> None:
    """After CarState is parsed, before it is published: tell the driver why an ACC stalk press did nothing.

    The reason travels as buttonEnable, which makes selfdrived show its no-entry alert. selfdrived drops it
    when there is no no-entry reason (selfdrived/rivian_ext.py), so it can never engage openpilot."""
    # a gear selection on the shared stalk is not an engage attempt
    gear_operation = self.CS.stalk_gear_operation

    # the press was kept from the ACM because openpilot would have refused to engage
    if self.CC.engage_request_blocked:
      self.CC.engage_request_blocked = False
      CS.buttonEnable = not gear_operation

    # the press was passed on and the ACM declined it: not ready yet, or below its minimum speed without a lead
    if self.CC.engage_request_refused is not None:
      self.CC.engage_request_refused = None
      if not gear_operation:
        CS.buttonEnable = True
        CS.carNotReady = True

  def update_controls(self, onroad_events) -> None:
    """Before CarController runs."""
    # the angle request is built in the car port, which needs the learned roll and steering angle offset
    self.sm.update(0)
    if self.sm.all_checks(['vehicleParameters']):
      vp = self.sm['vehicleParameters']
      self.CC.update_live_params(vp.roll, vp.angleOffsetDeg)

    # While selfdrived would refuse to engage, the car port keeps the driver's ACC request from the ACM: under
    # openpilot longitudinal, an ACM in ACC with nothing answering it latches a fault until the truck sleeps.
    self.CC.openpilot_engageable = not any(e.noEntry for e in onroad_events)
