from opendbc.car import get_safety_config, structs
from opendbc.car.interfaces import CarInterfaceBase
from opendbc.car.rivian.carcontroller import CarController
from opendbc.car.rivian.carstate import CarState
from opendbc.car.rivian.harness import ANGLE_HARNESS_ADDR, HARNESS_BUS, LONG_HARNESS_ADDR, apply_vin, finish_harness_fingerprint
from opendbc.car.rivian.radar_interface import RadarInterface, TrackFreshness
from opendbc.car.rivian.values import CAR, RivianFlags, RivianSafetyFlags
from opendbc.car.vin import VIN_UNKNOWN, is_valid_vin
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP


def has_long_kit(fingerprint) -> bool:
  # WheelButtons_Fwd is seven bytes in the DBC. Accept the eight-byte AdventurePilot fixture too.
  return fingerprint.get(HARNESS_BUS, {}).get(LONG_HARNESS_ADDR) in (7, 8)


class CarInterface(CarInterfaceBase):
  CarState = CarState
  CarController = CarController
  RadarInterface = RadarInterface

  @staticmethod
  def configure_fingerprint(fingerprint, can_recv, cached, vin) -> bool:
    warm = cached is not None and cached.carFingerprint == CAR.RIVIAN_R1
    if warm and all(v != VIN_UNKNOWN and is_valid_vin(v) for v in (vin, cached.carVin)) and vin != cached.carVin:
      warm = False
    finish_harness_fingerprint(fingerprint, can_recv, cold=not warm)
    return bool(warm and (cached.dashcamOnly or cached.flags & RivianFlags.ANGLE_HARNESS)
                and ANGLE_HARNESS_ADDR not in fingerprint[HARNESS_BUS])

  def __init__(self, CP, CP_SP):
    apply_vin(CP)
    super().__init__(CP, CP_SP)
    self.unexpected_angle = False
    self.tracks = TrackFreshness() if CP.flags & RivianFlags.ANGLE_HARNESS and CP.openpilotLongitudinalControl else None

  def update(self, can_packets):
    if self.tracks is not None:
      assert isinstance(self.CS, CarState) and self.CS.harness is not None
      self.CS.harness.radar_ready = self.tracks.update(can_packets)
    if not self.CP.flags & RivianFlags.ANGLE_HARNESS and not self.unexpected_angle:
      self.unexpected_angle = any(bus == HARNESS_BUS and addr == ANGLE_HARNESS_ADDR
                                  for _, messages in can_packets for addr, _, bus in messages)
    cs, cs_sp = super().update(can_packets)
    if self.unexpected_angle:
      cs.steerFaultPermanent = True
    return cs, cs_sp

  def apply(self, c, c_sp, now_nanos=None):
    if self.unexpected_angle:
      return c.actuators.as_builder(), []
    return super().apply(c, c_sp, now_nanos)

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

    kit = has_long_kit(fingerprint)
    ret.radarUnavailable = not kit
    ret.alphaLongitudinalAvailable = kit or (not angle and (docs or not (ret.flags & RivianFlags.GEN2)))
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
    if has_long_kit(fingerprint):
      ret.flags |= RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE.value

    return ret
