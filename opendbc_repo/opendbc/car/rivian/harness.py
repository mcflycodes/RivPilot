"""Gen 1 Rivian harness identifiers and vehicle model limits."""
import os
import time

from opendbc.car import ACCELERATION_DUE_TO_GRAVITY, scale_rot_inertia_per_mass, scale_tire_stiffness_per_mass, structs
from opendbc.car.lateral import AngleSteeringLimitsVM, ISO_LATERAL_ACCEL
from opendbc.car.rivian.values import CAR, WMI, CarControllerParams, ModelLine, RivianFlags
from opendbc.car.vin import Vin

ANGLE_HARNESS_ADDR = 0x1310
LONG_HARNESS_ADDR = 0x131a
HARNESS_BUS = 1
RADAR_TRACK_ADDR = 0x500  # the first of the radar interface's track messages


def finish_harness_fingerprint(fingerprint, can_recv, cold=False):
  """Give delayed harness announcements a second window before selecting torque."""
  if ANGLE_HARNESS_ADDR in fingerprint[HARNESS_BUS]:
    return
  # Replay supplies at most 300 packets including the base fingerprint.
  extended = cold and not os.getenv("REPLAY")
  remaining = 200 if extended else 80
  deadline = time.monotonic() + (3. if extended else 2.)
  while remaining > 0 and time.monotonic() < deadline:
    packets = can_recv(wait_for_one=True)
    remaining -= len(packets)
    for packet in packets:
      for addr, data, bus in packet:
        if bus == HARNESS_BUS and addr in (ANGLE_HARNESS_ADDR, LONG_HARNESS_ADDR):
          fingerprint[bus][addr] = len(data)
    if ANGLE_HARNESS_ADDR in fingerprint[HARNESS_BUS]:
      break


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
