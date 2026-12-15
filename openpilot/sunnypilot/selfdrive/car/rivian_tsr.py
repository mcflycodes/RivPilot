"""Read-only Rivian camera sign observer. Never supplies carStateSP.speedLimit.

The shadow cap is an instantaneous hypothetical ceiling, not an authorized or
qualified SLA target. A retained camera value is not evidence of a zone ending.

Three camera states are published: a valid reading (rivianCameraLimitValid, the value in m/s), a natural
lapse to "none" (the ACM reports TSR_Speed_No_Recognition_Default, value 0, about 20 s after a sign;
rivianCameraLimitValid False, rivianCameraFault False) and a fault (rivianCameraFault True: a checksum
or counter failure, ACM_tsrStatus not valid, an unlimited/reserved/invalid code at 253-255, a frame or
cluster-unit timeout, or no frame yet).
"""
import math
import random

from opendbc.can.dbc import DBC
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import target_ceiling
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import LIMIT_MIN_SPEED

TIMEOUT = 2.0
COUNTER_PERIOD = 15  # ACM_tsrCmd_Counter wraps 14 -> 0


class RivianTSR:
  def __init__(self):
    dbc = DBC('rivian_primary_actuator')
    self.message = dbc.name_to_msg['ACM_tsrCmd']
    self.cluster = dbc.name_to_msg['Cluster']
    self.faults = 0  # fault generation: incremented on every fault event, never reset, so a consumer polling slower than
    self.reset()     # the 100 Hz publish (the 20 Hz planner) sees a fault that was over before its next sample
    # Producer session: a random non-zero id drawn once per observer object, published with the generation so a consumer
    # can tell a replacement observer (whose generation restarts) from the one it was following. Never 0: a message
    # without the field reads 0, which the consumer treats as "no producer identity".
    self.session = random.randrange(1, 1 << 32)

  def reset(self):
    self.counter = None
    self.last_frame = -math.inf
    self.last_units = -math.inf
    self.units = None
    self.speed = 0
    self.valid = False
    self.fault = True  # no frame yet
    self.timed_out = True
    self.faults += 1

  def update(self, packets, now):
    for _timestamp, frames in packets:
      for address, data, bus in frames:
        if bus != 1:
          continue
        if address == self.cluster.address:
          if len(data) == self.cluster.size:
            units = self.cluster.sigs['Cluster_Unit'].get_raw_value(data)
            if units != self.units:
              self.valid = False
              if self.units is not None:
                # The same plate is about to be reported as another number (65 mph as 105 km/h). A consumer that
                # dates readings must not take that for a new sign: the fault generation tells it so.
                self.faults += 1
            self.units = units
            self.last_units = now
          else:
            self.last_units = -math.inf
        if address != self.message.address:
          continue
        self.valid = False
        self.fault = True
        if len(data) != self.message.size:
          self.faults += 1
          continue
        signals = self.message.sigs
        checksum = signals['ACM_tsrCmd_Checksum']
        if checksum.calc_checksum is None or checksum.get_raw_value(data) != checksum.calc_checksum(address, checksum, bytearray(data)):
          self.faults += 1
          continue
        counter = int(signals['ACM_tsrCmd_Counter'].get_raw_value(data))
        # The truck's counter runs 0..14 (modulo COUNTER_PERIOD, measured on archived drives: 14 -> 0 every 1.5 s at 10 Hz),
        # not the 4-bit field's full 0..15: a 15 is out of range whatever came before it, including nothing.
        in_range = counter < COUNTER_PERIOD
        continuous = in_range and (self.counter is None or counter == (self.counter + 1) % COUNTER_PERIOD)
        self.counter = counter if in_range else None
        self.last_frame = now
        self.speed = signals['ACM_tsrSpdDisClsMain'].get_raw_value(data)
        sound = continuous and self.speed < 253 and signals['ACM_tsrStatus'].get_raw_value(data) == 0
        self.fault = not sound  # a sound frame reading 0 is the natural lapse to "none", not a fault
        self.faults += int(not sound)
        self.valid = sound and self.speed > 0
    timely = now - self.last_frame <= TIMEOUT and now - self.last_units <= TIMEOUT and self.units in (0, 1)
    if not timely and not self.timed_out:
      self.faults += 1
    self.timed_out = not timely
    self.fault = self.fault or not timely
    valid = self.valid and timely
    return self.speed * (CV.KPH_TO_MS if self.units == 0 else CV.MPH_TO_MS) if valid else 0.0


def publish_shadow(output, speed, selection, map_limit, offset_type, offset_value, is_metric, fault=False, faults=0, session=0):
  """Write dedicated log/display fields only; caller never consumes a target. `faults` is the observer's fault generation
  and `session` its producer session id."""
  output.rivianCameraLimitValid = math.isfinite(speed) and speed > 0
  output.rivianCameraLimit = speed if output.rivianCameraLimitValid else 0.
  output.rivianCameraFault = bool(fault) or not (math.isfinite(speed) and speed >= 0)
  output.rivianCameraFaultCount = int(faults) & 0xFFFFFFFF
  output.rivianCameraSession = int(session) & 0xFFFFFFFF
  output.rivianCameraShadowCap = 0.
  output.rivianCameraMapDisagreement = 0.
  output.rivianCameraMapValid = math.isfinite(map_limit) and map_limit > 0
  if not output.rivianCameraLimitValid:
    return
  offset = float(offset_value or 0)
  offset = max(-30., min(30., offset)) if math.isfinite(offset) else 0.
  if offset_type == 1:
    offset *= CV.KPH_TO_MS if is_metric else CV.MPH_TO_MS
  elif offset_type == 2:
    offset *= speed / 100.
  else:
    offset = 0.
  if math.isfinite(selection) and selection > 0:
    output.rivianCameraShadowCap = min(selection, max(min(speed, LIMIT_MIN_SPEED), speed + offset), target_ceiling())
  if output.rivianCameraMapValid:
    output.rivianCameraMapDisagreement = speed - map_limit
