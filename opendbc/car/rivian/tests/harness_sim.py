"""RivPilot: a simulated Rivian for the harness tests.

Packs the buses the way the truck does, runs the real CarInterface on them, and passes every frame the
interface sends through the panda safety mode configured from the same CarParams. A frame the panda would
refuse is a test failure unless the test asks for it: on the truck a refused frame is a gap in a stream the
EPAS and the VDM watch.
"""
from collections import deque
from typing import Any

from opendbc.can import CANPacker
from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.rivian.harness import ANGLE_HARNESS_ADDR, LONG_HARNESS_ADDR, RADAR_TRACK_ADDR
from opendbc.car.rivian.interface import CarInterface
from opendbc.car.rivian.values import CAR, DBC
from opendbc.safety.tests.libsafety import libsafety_py

DT_NS = 10_000_000
R1T_VIN = "7FCT" + "0" * 13
R1S_VIN = "7PDS" + "0" * 13

PT_MSGS = ("ESP_Status", "VDM_PropStatus", "iBESP2", "EPAS_AdasStatus", "EPAS_SystemStatus", "VDM_AdasSts", "RCM_Status",
           "SCCM_WheelTouch")
ADAS_MSGS = ("Cluster", "IndicatorLights")
CAM_MSGS = ("ACM_Status", "ACM_AebRequest", "ACM_lkaHbaCmd")
ALT_MSGS = ("WheelButtons_Fwd", "BSM_BlindSpotIndicator_Fwd")


def fingerprint(angle=False, long_kit=False, gen2=False, radar=False):
  fp = gen_empty_fingerprint()
  if not gen2:
    fp[0][0x321] = 7  # SCCM_WheelTouch
  if angle:
    fp[1][ANGLE_HARNESS_ADDR] = 8
  if long_kit:
    fp[1][LONG_HARNESS_ADDR] = 7
  if radar:
    fp[1][RADAR_TRACK_ADDR] = 8
  return fp


def get_params(angle=False, long_kit=False, alpha_long=False, gen2=False, vin=R1S_VIN, radar=False):
  CP = CarInterface.get_params(CAR.RIVIAN_R1, fingerprint(angle, long_kit, gen2, radar), [], alpha_long, False, False)
  CP.carVin = vin
  CP_SP = CarInterface.get_params_sp(CP, CAR.RIVIAN_R1, fingerprint(angle, long_kit, gen2, radar), [], alpha_long, False, False)
  return CP, CP_SP


class Truck:
  def __init__(self, angle=True, long_kit=False, alpha_long=False, vin=R1T_VIN, check_safety=True, radar=True, gen2=False):
    self.CP, self.CP_SP = get_params(angle, long_kit, alpha_long, gen2, vin, radar)
    self.CI = CarInterface(self.CP, self.CP_SP)
    self.CS: Any = getattr(self.CI.CS, "harness", None)
    self.CC: Any = getattr(self.CI.CC, "harness", None)
    self.frame = 0
    self.refused: list[tuple[int, int]] = []
    self.echo: list[tuple[int, bytes, int]] = []
    self.sent: list[tuple[int, bytes, int]] = []
    self.tx_delay = 0
    self.tx_queue: deque[list[tuple[int, bytes, int]]] = deque()
    self.car_state = structs.CarState()

    pt_dbc = DBC[self.CP.carFingerprint][Bus.pt]
    self.packers = {name: CANPacker(dbc) for name, dbc in (("pt", pt_dbc), ("alt", DBC[self.CP.carFingerprint][Bus.alt]))}
    self.counters = {}
    for packer in self.packers.values():
      for msg in packer.dbc.name_to_msg.values():
        self.counters[msg.name] = [s for s in msg.sigs if "Counter" in s]

    # the truck: what the next frame of every message says
    self.speed = 20.0
    self.speed_vdm: float | None = None  # the VDM's own speed, when it is to differ from the ESP's
    self.gear = 4  # VDM_Prndl_Status_Drive
    self.gear_request = 4
    self.gas = 0.0
    self.brake = False
    self.angle = 0.0
    self.angle_rate = 0.0
    self.driver_torque = 0.0
    self.hands_on_level = 1
    self.eac_status = 1  # available
    self.eac_error_code = 0
    self.toi_fault = False
    self.toi_active = True
    self.acc = False  # the stock ACM is in ACC
    self.acc_hold = False
    self.door_open = False
    self.seatbelt_unlatched = False
    self.acm_supervisor = 0  # ACM_FaultSupervisorState
    self.vdm_fault = 0
    self.stalk = 0  # VDM_UserAdasRequest
    self.metric = False
    self.increase = False
    self.decrease = False
    self.scroll = 255
    self.bsm_left = 0
    self.bsm_right = 0
    self.send_bsm = True
    self.send_buttons = True
    self.send_tracks = angle and long_kit and radar
    # the EPAS follows an angle request the way the real one does: at once in this model
    self.epas_follows = True

    # The panda safety library is one global instance: only the most recently built Truck may be stepped.
    self.safety: Any = None
    if check_safety:
      self.safety = libsafety_py.libsafety
      cfg = self.CP.safetyConfigs[0]
      self.safety.set_safety_hooks(cfg.safetyModel.raw, cfg.safetyParam)
      self.safety.init_tests()

  def _msg(self, packer, name, bus, values):
    for sig in self.counters[name]:
      values[sig] = self.frame % 15
    return self.packers[packer].make_can_msg(name, bus, values)

  def bus_frames(self):
    speed_kph = self.speed * CV.MS_TO_KPH
    vdm_speed_kph = speed_kph if self.speed_vdm is None else self.speed_vdm * CV.MS_TO_KPH
    cluster = self.speed * (CV.MS_TO_KPH if self.metric else CV.MS_TO_MPH)
    msgs = [
      self._msg("pt", "ESP_Status", 0, {"ESP_Vehicle_Speed": speed_kph, "ESP_Vehicle_Speed_Q": 1}),
      self._msg("pt", "VDM_PropStatus", 0, {"VDM_AcceleratorPedalPosition": self.gas, "VDM_VehicleSpeed": vdm_speed_kph, "VDM_VehicleSpeedQ": 1,
                                            "VDM_Prndl_Status": self.gear, "VDM_Prndl_Request": self.gear_request}),
      self._msg("pt", "iBESP2", 0, {"iBESP2_BrakePedalApplied": int(self.brake), "iBESP2_BrakePedalApplied_Q": 1}),
      self._msg("pt", "EPAS_AdasStatus", 0, {"EPAS_InternalSas": self.angle, "EPAS_SteeringAngleSpeed": self.angle_rate,
                                             "EPAS_EacStatus": self.eac_status, "EPAS_EacErrorCode": self.eac_error_code}),
      self._msg("pt", "EPAS_SystemStatus", 0, {"EPAS_TorsionBarTorque": self.driver_torque, "EPAS_HandsOnLevel": self.hands_on_level,
                                               "H_CAN_EPSS_ToiFlt": int(self.toi_fault), "H_CAN_EPSS_ToiActive": int(self.toi_active)}),
      self._msg("pt", "VDM_AdasSts", 0, {"VDM_UserAdasRequest": self.stalk, "VDM_AdasFaultStatus": self.vdm_fault,
                                         "VDM_AdasVehicleHoldStatus": int(self.acc_hold)}),
      self._msg("pt", "RCM_Status", 0, {"RCM_Status_IND_WARN_BELT_DRIVER": int(self.seatbelt_unlatched)}),
      self._msg("pt", "SCCM_WheelTouch", 0, {"SCCM_WheelTouch_Calibration": 100}),
      self._msg("pt", "Cluster", 1, {"Cluster_Unit": 0 if self.metric else 1, "Cluster_VehicleSpeed": cluster}),
      self._msg("pt", "IndicatorLights", 1, {"DriverDoor": 1 if self.door_open else 2, "RearDriverDoor": 2,
                                           "FrontPassengerDoor": 2, "RearPassengerDoor": 2}),
      self._msg("pt", "ACM_Status", 2, {"ACM_FeatureStatus": int(self.acc), "ACM_FaultSupervisorState": self.acm_supervisor}),
      self._msg("pt", "ACM_AebRequest", 2, {}),
      self._msg("pt", "ACM_lkaHbaCmd", 2, {}),
    ]
    if self.send_tracks and self.frame % 5 == 0:
      msgs.extend((addr, bytes(8), 1) for addr in range(0x500, 0x520))
    if Bus.alt in self.CI.can_parsers:
      if self.send_buttons:
        msgs.append(self._msg("alt", "WheelButtons_Fwd", 1, {"RightButton_RightClick": 2 if self.increase else 0,
                                                             "RightButton_LeftClick": 2 if self.decrease else 0,
                                                             "RightButton_Scroll": self.scroll}))
      if self.send_bsm:
        msgs.append(self._msg("alt", "BSM_BlindSpotIndicator_Fwd", 1, {"BSM_BlindSpotIndicator_Left": self.bsm_left,
                                                                       "BSM_BlindSpotIndicator_Right": self.bsm_right}))
    return msgs

  def step(self, lat_active=False, long_active=False, enabled=None, curvature=0.0, torque=0.0, accel=0.0, cancel=False,
           extra_rx=(), allow_refused=False, mads_available=False, now_ns=None, mads_enabled=False, long_state="off", drop_stalk=False):
    """One 100 Hz cycle: the truck talks, CarState reads it, CarController answers, the panda checks the answer."""
    now_ns = self.frame * DT_NS if now_ns is None else now_ns
    # the panda sends a frame it refused back on bus 192
    bus_frames = self.bus_frames()
    if drop_stalk:
      bus_frames = [msg for msg in bus_frames if msg[0] != 0x162]
    msgs = bus_frames + list(extra_rx) + [(addr, dat, 192) for addr, dat, _ in self.echo]
    if self.safety is not None:
      self.safety.set_timer(now_ns // 1000)
      for addr, dat, bus in msgs:
        if bus < 3:
          self.safety.safety_rx_hook(libsafety_py.make_CANPacket(addr, bus, dat))
    self.car_state, self.car_state_sp = self.CI.update([(now_ns, msgs)])

    CC = structs.CarControl()
    CC.enabled = (lat_active or long_active) if enabled is None else enabled
    CC.latActive = lat_active
    CC.longActive = long_active
    CC.actuators.curvature = curvature
    CC.actuators.torque = torque
    CC.actuators.accel = accel
    CC.actuators.longControlState = long_state
    CC.cruiseControl.cancel = cancel
    cc_sp = structs.CarControlSP()
    cc_sp.mads.available = mads_available
    cc_sp.mads.enabled = mads_enabled
    actuators, can_sends = self.CI.apply(CC.as_reader(), cc_sp, now_ns)

    self.tx_queue.append([(addr, bytes(dat), bus) for addr, dat, bus in can_sends])
    self.sent = self.tx_queue.popleft() if len(self.tx_queue) > self.tx_delay else []
    refused = []
    self.echo = []
    if self.safety is not None:
      for addr, dat, bus in self.sent:
        if not self.safety.safety_tx_hook(libsafety_py.make_CANPacket(addr, bus, dat)):
          refused.append((addr, bus))
          self.echo.append((addr, dat, bus))
      if refused and not allow_refused:
        raise AssertionError(f"frame {self.frame}: the panda would refuse {[(hex(a), b) for a, b in refused]}")
    self.refused = refused

    if self.epas_follows:
      cmd = self.sent_values("ACM_SteeringControl")
      if cmd is not None and cmd["ACM_EacEnabled"] and (not self.tx_delay or (0x110, 0) not in refused):
        self.eac_status = 2  # active
        self.angle = cmd["ACM_SteeringAngleRequest"]
      elif self.eac_status == 2:
        self.eac_status = 1

    self.frame += 1
    return actuators

  def run(self, frames, **kwargs):
    for _ in range(frames):
      self.step(**kwargs)

  def sent_values(self, name, bus=None):
    """The decoded last frame of a message sent this cycle, or None."""
    msg = self.packers["pt"].dbc.name_to_msg[name]
    for addr, dat, b in reversed(self.sent):
      if addr == msg.address and (bus is None or b == bus):
        return decode(msg, dat)
    return None

  def sent_addrs(self):
    return sorted({(addr, bus) for addr, _, bus in self.sent})

  def engage_acc(self):
    """The driver pulls the stalk down, the ACM enters ACC, and the panda allows controls on that edge."""
    self.acc = True
    self.step()


def decode(msg, dat):
  out = {}
  for sig in msg.sigs.values():
    raw = sig.get_raw_value(dat)
    if sig.is_signed and raw >= 1 << (sig.size - 1):
      raw -= 1 << sig.size
    out[sig.name] = raw * sig.factor + sig.offset
  return out
