"""Read-only Rivian camera sign observer. Never supplies carStateSP.speedLimit.

The shadow cap is an instantaneous hypothetical ceiling, not an authorized or
qualified SLA target. A retained camera value is not evidence of a zone ending.
"""
import math

from opendbc.can.dbc import DBC
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.assist_safety import target_ceiling
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist import LIMIT_MIN_SPEED

TIMEOUT = 2.0


class RivianTSR:
  def __init__(self):
    dbc = DBC('rivian_primary_actuator')
    self.message = dbc.name_to_msg['ACM_tsrCmd']
    self.cluster = dbc.name_to_msg['Cluster']
    self.counter = None
    self.last_frame = -math.inf
    self.last_units = -math.inf
    self.units = None
    self.speed = 0
    self.valid = False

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
            self.units = units
            self.last_units = now
          else:
            self.last_units = -math.inf
        if address != self.message.address:
          continue
        self.valid = False
        if len(data) != self.message.size:
          continue
        signals = self.message.sigs
        checksum = signals['ACM_tsrCmd_Checksum']
        if checksum.calc_checksum is None or checksum.get_raw_value(data) != checksum.calc_checksum(address, checksum, bytearray(data)):
          continue
        counter = int(signals['ACM_tsrCmd_Counter'].get_raw_value(data))
        continuous = self.counter is None or counter == (self.counter + 1) % 16
        self.counter = counter
        self.last_frame = now
        self.speed = signals['ACM_tsrSpdDisClsMain'].get_raw_value(data)
        self.valid = continuous and 0 < self.speed < 253 and signals['ACM_tsrStatus'].get_raw_value(data) == 0
    valid = self.valid and now - self.last_frame <= TIMEOUT and now - self.last_units <= TIMEOUT and self.units in (0, 1)
    return self.speed * (CV.KPH_TO_MS if self.units == 0 else CV.MPH_TO_MS) if valid else 0.0


def publish_shadow(output, speed, selection, map_limit, params):
  """Write dedicated log/display fields only; caller never consumes a target."""
  output.rivianCameraLimitValid = math.isfinite(speed) and speed > 0
  output.rivianCameraLimit = speed if output.rivianCameraLimitValid else 0.
  output.rivianCameraShadowCap = 0.
  output.rivianCameraMapDisagreement = 0.
  output.rivianCameraMapValid = math.isfinite(map_limit) and map_limit > 0
  if not output.rivianCameraLimitValid:
    return
  offset = float(params.get('SpeedLimitValueOffset', return_default=True) or 0)
  offset = max(-30., min(30., offset)) if math.isfinite(offset) else 0.
  offset_type = params.get('SpeedLimitOffsetType', return_default=True)
  if offset_type == 1:
    offset *= CV.KPH_TO_MS if params.get_bool('IsMetric') else CV.MPH_TO_MS
  elif offset_type == 2:
    offset *= speed / 100.
  else:
    offset = 0.
  if math.isfinite(selection) and selection > 0:
    output.rivianCameraShadowCap = min(selection, max(min(speed, LIMIT_MIN_SPEED), speed + offset), target_ceiling())
  if output.rivianCameraMapValid:
    output.rivianCameraMapDisagreement = speed - map_limit
