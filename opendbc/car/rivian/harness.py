"""RivPilot: the xnor angle harness for the Gen 1 R1T/R1S, and its longitudinal upgrade.

Everything RivPilot adds to the upstream Rivian port hangs off the two harness flags set in
detect(). A truck without the angle harness gets neither flag and runs the upstream port
unchanged: torque steering, upstream limits, upstream safety configuration.

  angle harness (0x1310 on bus 1):  the harness cuts the stock ACM's ACM_Status (0x100) and
    ACM_SteeringControl (0x110) and openpilot sends its own. The EPAS then steers to an
    angle. Torque (0x120) stays the channel for driver override and for recovery.
  longitudinal upgrade (0x131a on bus 1): forwards the front radar, the steering wheel
    buttons (0x131a) and the factory blind spot indicator (0x1350) on bus 1.
"""
from opendbc.car import ACCELERATION_DUE_TO_GRAVITY, scale_rot_inertia_per_mass, scale_tire_stiffness_per_mass, structs
from opendbc.car.lateral import AngleSteeringLimitsVM, ISO_LATERAL_ACCEL
from opendbc.car.rivian.values import CAR, WMI, CarControllerParams, ModelLine, RivianFlags, RivianSafetyFlags
from opendbc.car.vin import Vin

ANGLE_HARNESS_ADDR = 0x1310
LONG_HARNESS_ADDR = 0x131a
HARNESS_BUS = 1
RADAR_TRACK_ADDR = 0x500  # the first of the radar interface's track messages

# The R1T and R1S share one platform. The R1T is the longer of the two: 3.45 m against the R1S's 3.08 m.
# Only the vehicle model controlsd uses changes. The panda and the angle limits stay on the platform's 3.08 m.
R1T_WHEELBASE = 3.45

AVERAGE_ROAD_ROLL = 0.06  # ~3.4 degrees, 6% superelevation. higher actual roll lowers lateral acceleration


class HarnessControllerParams(CarControllerParams):
  # Limits for the angle channel. The panda enforces the same vehicle-model limits (safety/modes/rivian.h).
  ANGLE_LIMITS: AngleSteeringLimitsVM = AngleSteeringLimitsVM(
    500,  # deg, STEER_ANGLE_MAX
    MAX_LATERAL_ACCEL=ISO_LATERAL_ACCEL + (ACCELERATION_DUE_TO_GRAVITY * AVERAGE_ROAD_ROLL),  # ~3.6 m/s^2
    MAX_LATERAL_JERK=3.0 + (ACCELERATION_DUE_TO_GRAVITY * AVERAGE_ROAD_ROLL),  # ~3.6 m/s^3
    MAX_ANGLE_RATE=2.5,  # deg/10ms frame
  )

  # Feedforward that cancels the VDM's uncompensated regen/creep drag: the truck brakes a little harder and
  # accelerates a little weaker than asked, worst at low speed. Speed (m/s) -> added accel (m/s^2). Zero at and
  # near standstill so the brake is still held at a stop, and only applied while longitudinal is active.
  ACCEL_FF_DRAG_BP = [0.8, 3.0, 8.0, 13.0, 20.0, 30.0]
  ACCEL_FF_DRAG_V = [0.0, 0.17, 0.17, 0.12, 0.10, 0.08]


def is_r1t(vin: str) -> bool:
  """Only a VIN that plainly reads as an R1T (truck WMI and line T) counts. Anything else, including an unread
  VIN, keeps the platform's 3.08 m."""
  if len(vin) != 17:
    return False
  vin_obj = Vin(vin)
  return vin_obj.wmi == WMI.RIVIAN_TRUCK and vin_obj.vds[:1] == ModelLine.R1T


def detect(ret: structs.CarParams, fingerprint: dict[int, dict[int, int]]) -> None:
  """Called at the end of the upstream _get_params. Does nothing without the angle harness."""
  if ANGLE_HARNESS_ADDR not in fingerprint.get(HARNESS_BUS, {}):
    return

  ret.flags |= RivianFlags.ANGLE_HARNESS.value
  ret.safetyConfigs[0].safetyParam |= RivianSafetyFlags.ANGLE_CONTROL.value
  # the angle channel can hold the wheel at standstill
  ret.steerAtStandstill = True
  ret.steerLimitTimer = 0.8

  if LONG_HARNESS_ADDR not in fingerprint[HARNESS_BUS]:
    # on the angle harness openpilot longitudinal needs the longitudinal upgrade
    ret.alphaLongitudinalAvailable = False
    ret.openpilotLongitudinalControl = False
    ret.safetyConfigs[0].safetyParam &= ~RivianSafetyFlags.LONG_CONTROL.value
    return

  ret.flags |= RivianFlags.LONG_HARNESS.value
  # The upgrade forwards the front radar's tracks on bus 1, where the upstream RadarInterface reads them. Use
  # them only when they are really there at startup. Without them openpilot finds leads from the camera alone,
  # as the upstream port does, instead of waiting on a radar that never talks.
  ret.radarUnavailable = RADAR_TRACK_ADDR not in fingerprint[HARNESS_BUS]

  # Calibration measured on the angle harness with the longitudinal upgrade. The command to acceleration lag
  # measures closer to 0.3 s than upstream's 0.35 s.
  ret.longitudinalActuatorDelay = 0.3
  ret.stopAccel = -0.2
  # kp stays at the default 0: a proportional term on the noisy low-speed aEgo dithers the command. The drag
  # feedforward in the controller cancels the bias, and a small integral cleans up what is left.
  ret.longitudinalTuning.kiBP = [0.]
  ret.longitudinalTuning.kiV = [0.2]


MADS_REMAIN_ACTIVE, MADS_PAUSE, MADS_DISENGAGE = range(3)  # what the brake pedal does to steering without ACC


def apply_mads(CP: structs.CarParams, enabled: bool, steering_mode: int = MADS_REMAIN_ACTIVE) -> None:
  """Called by the host before it publishes CarParams. MADS exists only on the angle harness; for every other
  car, and when off, nothing is set and both the car port and the panda behave exactly as without it."""
  if not enabled or not (CP.flags & RivianFlags.ANGLE_HARNESS):
    return
  flags = RivianFlags.MADS.value
  # an unknown setting ends steering on the brake: the strictest of the three
  if steering_mode == MADS_PAUSE:
    flags |= RivianFlags.MADS_PAUSE_ON_BRAKE.value
  elif steering_mode != MADS_REMAIN_ACTIVE:
    flags |= RivianFlags.MADS_DISENGAGE_ON_BRAKE.value
  CP.flags |= flags
  # the panda's bits have the same values
  CP.safetyConfigs[0].safetyParam |= flags


def apply_vin(CP: structs.CarParams) -> None:
  """The VIN is only known after get_params. Give an R1T on the angle harness its own wheelbase and everything
  derived from it. The panda never sees a VIN, so it and the angle limits stay on 3.08 m together."""
  if not (CP.flags & RivianFlags.ANGLE_HARNESS) or not is_r1t(CP.carVin):
    return
  # card builds the interface first, on the CarParams it then publishes. Every other process builds its own
  # from that published copy, which is read-only and already carries the R1T's values.
  if not hasattr(CP, "as_reader"):
    return
  CP.wheelbase = R1T_WHEELBASE
  CP.centerToFront = CP.wheelbase * CAR.RIVIAN_R1.config.specs.centerToFrontRatio
  CP.rotationalInertiaPerMass = scale_rot_inertia_per_mass(CP.wheelbase)
  CP.tireStiffnessFrontPerMass, CP.tireStiffnessRearPerMass = scale_tire_stiffness_per_mass(CP.wheelbase, CP.centerToFront, CP.tireStiffnessFactor)
