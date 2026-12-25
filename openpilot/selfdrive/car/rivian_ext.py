"""RivPilot: card's side of the Rivian xnor angle harness (opendbc/car/rivian/harness.py).

Only active angle configurations install these hooks.
"""
import hashlib
import os
import re
import sys

import capnp
import msgq
import openpilot.cereal.messaging as messaging
from opendbc.car import structs
from opendbc.car.interfaces import CarInterfaceBase
from opendbc.car.rivian.values import RivianFlags
from opendbc.car.vin import VIN_UNKNOWN, is_valid_vin
from openpilot.common.hardware import PC
from openpilot.common.params import Params
from openpilot.common.realtime import Priority


def vehicle_key(vin: str) -> str:
  return hashlib.sha256(vin.encode()).hexdigest() if vin != VIN_UNKNOWN and is_valid_vin(vin) else "unknown"


def check_angle_memory(CP, params: Params, late_marker=False) -> None:
  if CP.brand != "rivian":
    return

  key = "RivianAngleHarnessMemory"
  remembered = params.get(key)
  # Params returns None for both absent and undecodable/empty strings.
  if remembered is None and os.path.exists(params.get_param_path(key)):
    remembered = "unknown"
  if remembered is not None and not re.fullmatch(r"[0-9a-f]{64}|unknown|cleared", remembered):
    remembered = "unknown"
  if remembered is None:
    # Import a previous installation before card overwrites the last route.
    raw = params.get("CarParamsPersistent")
    if raw:
      try:
        with structs.CarParams.from_bytes(raw) as previous:
          if previous.brand == "rivian" and previous.flags & RivianFlags.ANGLE_HARNESS:
            remembered = vehicle_key(previous.carVin)
            params.put(key, remembered, block=True)
      except (capnp.KjException, ValueError):
        pass

  current = vehicle_key(CP.carVin)
  if late_marker or CP.flags & RivianFlags.ANGLE_HARNESS:
    if current != "unknown" or remembered in (None, "", "cleared"):
      params.put(key, current, block=True)
  elif remembered and remembered != "cleared" and (current == remembered or "unknown" in (current, remembered)):
    CP.dashcamOnly = True
    CP.flags |= RivianFlags.ANGLE_MISSING.value


class RivianHarness:
  @staticmethod
  def create(CI: CarInterfaceBase, params: Params) -> 'RivianHarness | None':
    if CI.CP.brand != "rivian" or CI.CP.passive or getattr(CI.CS, "harness", None) is None or getattr(CI.CC, "harness", None) is None:
      return None
    return RivianHarness(CI, params)

  def __init__(self, CI: CarInterfaceBase, params: Params) -> None:
    self.CS = getattr(CI.CS, "harness")  # noqa: B009
    self.CC = getattr(CI.CC, "harness")  # noqa: B009
    self.params = params
    # own subscription, so card's is left as it is
    self.sm = messaging.SubMaster(['vehicleParameters'])
    self.release = msgq.sub_sock('rivianSteeringRelease', conflate=True)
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
    """Use the existing no-entry indication without synthesizing a buttonEnable event."""
    if self.CC.engage_request_blocked or self.CC.engage_request_refused is not None:
      self.CC.engage_request_blocked = False
      self.CC.engage_request_refused = None
      # A blocked extra down press during ACC is not a rejected cruise command.
      # RivianAdmission reports actual command refusals separately after this hook.
      if not CS.cruiseState.enabled and not self.CS.stalk_gear_operation:
        CS.carNotReady = True
    # In a sharp turn the car port rests the angle channel and steers by torque. This is up when the EPAS is not
    # taking that torque and the driver is not steering either: the existing "steering lost to a limit of the
    # car" indication, which selfdrived words for this truck.
    if self.CC.turn_pause_warn:
      CS.lowSpeedAlert = True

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
