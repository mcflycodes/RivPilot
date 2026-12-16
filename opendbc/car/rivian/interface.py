from opendbc.car import get_safety_config, structs
from opendbc.car.interfaces import CarInterfaceBase
from opendbc.car.rivian.carcontroller import CarController
from opendbc.car.rivian.carstate import CarState
from opendbc.car.rivian.harness import ANGLE_HARNESS_ADDR, HARNESS_BUS, LONG_HARNESS_ADDR, RADAR_TRACK_ADDR, apply_vin
from opendbc.car.rivian.radar_interface import RadarInterface
from opendbc.car.rivian.values import RivianFlags, RivianSafetyFlags
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP


def has_long_kit(cp, fingerprint) -> bool:
  # WheelButtons_Fwd is seven bytes in the DBC. Accept the eight-byte AdventurePilot fixture too.
  return not cp.flags & RivianFlags.GEN2 and fingerprint.get(HARNESS_BUS, {}).get(LONG_HARNESS_ADDR) in (7, 8)


class CarInterface(CarInterfaceBase):
  CarState = CarState
  CarController = CarController
  RadarInterface = RadarInterface

  def __init__(self, CP, CP_SP):
    apply_vin(CP)
    super().__init__(CP, CP_SP)

  @staticmethod
  def _get_params(ret: structs.CarParams, candidate, fingerprint, car_fw, alpha_long, is_release, docs) -> structs.CarParams:
    ret.brand = "rivian"

    ret.safetyConfigs = [get_safety_config(structs.CarParams.SafetyModel.rivian)]

    # GEN2 (2025+) doesn't have SCCM_WheelTouch on the bus
    if 0x321 not in fingerprint[0]:
      ret.flags |= RivianFlags.GEN2.value

    ret.steerActuatorDelay = 0.15
    ret.steerLimitTimer = 0.4
    CarInterfaceBase.configure_torque_tune(candidate, ret.lateralTuning)

    ret.steerControlType = structs.CarParams.SteerControlType.torque

    harness = fingerprint.get(HARNESS_BUS, {})
    angle = ANGLE_HARNESS_ADDR in harness
    if angle:
      # Unknown hardware must never fall through to the stock torque controller.
      ret.dashcamOnly = True
      ret.radarUnavailable = True
      if ret.flags & RivianFlags.GEN2 or harness[ANGLE_HARNESS_ADDR] != 8:
        return ret
      ret.flags |= RivianFlags.ANGLE_HARNESS.value
      ret.safetyConfigs[0].safetyParam |= RivianSafetyFlags.ANGLE_CONTROL.value
      ret.steerAtStandstill = True
      ret.steerLimitTimer = 0.8

    kit = has_long_kit(ret, fingerprint)
    ret.radarUnavailable = not (kit and harness.get(RADAR_TRACK_ADDR) == 8)
    ret.alphaLongitudinalAvailable = (docs or not (ret.flags & RivianFlags.GEN2)) and (not angle or not ret.radarUnavailable)
    if alpha_long and ret.alphaLongitudinalAvailable:
      ret.openpilotLongitudinalControl = True
      ret.safetyConfigs[0].safetyParam |= RivianSafetyFlags.LONG_CONTROL.value

    ret.longitudinalActuatorDelay = 0.35
    ret.stopAccel = 0

    if angle:
      ret.dashcamOnly = LONG_HARNESS_ADDR in harness and ret.radarUnavailable
      if kit:
        ret.longitudinalActuatorDelay = 0.3
        ret.stopAccel = -0.2
        ret.longitudinalTuning.kiBP = [0.]
        ret.longitudinalTuning.kiV = [0.2]

    return ret

  @staticmethod
  def _get_params_sp(stock_cp: structs.CarParams, ret: structs.CarParamsSP, candidate, fingerprint: dict[int, dict[int, int]],
                     car_fw: list[structs.CarParams.CarFw], alpha_long: bool, is_release_sp: bool, docs: bool) -> structs.CarParamsSP:
    if has_long_kit(stock_cp, fingerprint):
      ret.flags |= RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE.value

    return ret
