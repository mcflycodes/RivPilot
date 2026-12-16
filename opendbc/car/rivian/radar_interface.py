import math

from opendbc.can import CANParser
from opendbc.car import Bus, structs
from opendbc.car.interfaces import RadarInterfaceBase
from opendbc.car.rivian.values import DBC
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP

RADAR_START_ADDR = 0x500
RADAR_MSG_COUNT = 32


def get_radar_can_parser(CP):
  messages = [(f"RADAR_TRACK_{addr:x}", 20) for addr in range(RADAR_START_ADDR, RADAR_START_ADDR + RADAR_MSG_COUNT)]
  return CANParser(DBC[CP.carFingerprint][Bus.radar], messages, 1)


class RadarInterface(RadarInterfaceBase):
  def __init__(self, CP, CP_SP):
    super().__init__(CP, CP_SP)
    self.rcp = None if CP.radarUnavailable else get_radar_can_parser(CP)
    self.trigger_msg = RADAR_START_ADDR + RADAR_MSG_COUNT - 1

    self.expect_tracks = bool(CP_SP.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE)
    self.last_frame_ns = None

  def update(self, can_strings):
    ret = super().update(can_strings)
    if self.expect_tracks:
      if self.rcp is None:
        if ret is not None:
          ret.errors.radarFault = True
      else:
        # A missing last track also removes the trigger for the normal can_valid check.
        now = self.rcp._last_update_nanos
        if ret is not None or self.last_frame_ns is None:
          self.last_frame_ns = now
        elif now - self.last_frame_ns >= 500_000_000:
          self.pts.clear()
          self.updated_messages.clear()
          ret = structs.RadarData()
          ret.errors.radarFault = True
          self.last_frame_ns = now
    return ret

  def _update(self, rcp, updated_messages):
    ret = structs.RadarData()
    if not rcp.can_valid:
      ret.errors.canError = True

    for addr in range(RADAR_START_ADDR, RADAR_START_ADDR + RADAR_MSG_COUNT):
      msg = rcp.vl[f"RADAR_TRACK_{addr:x}"]

      # STATE: 1=New, 2=New_updated, 3=Updated, 4=Coasting, 7=New_coasting
      valid = msg['STATE'] in (1, 2, 3, 4, 7)

      # Rivian's Short Range Radar (SSR) detects close stationary objects like guardrails, which cause phantom braking.
      # MODE: 1=SRR, 2=LRR, 3=SRR_and_LRR
      valid = valid and msg['MODE'] in (2, 3)

      if valid:
        if addr not in self.pts or msg['STATE'] in (1, 2, 7):
          self.pts[addr] = structs.RadarData.RadarPoint()
          self.pts[addr].trackId = self.track_id
          self.track_id += 1

        azimuth = math.radians(msg['AZIMUTH'])
        self.pts[addr].dRel = math.cos(azimuth) * msg['LONG_DIST']
        self.pts[addr].yRel = -math.sin(azimuth) * msg['LONG_DIST']
        self.pts[addr].vRel = msg['REL_SPEED']
      elif addr in self.pts:
        del self.pts[addr]

    ret.points = list(self.pts.values())
    return ret
