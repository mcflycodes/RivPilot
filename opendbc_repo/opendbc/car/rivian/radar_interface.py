import math

from opendbc.can import CANParser
from opendbc.car import Bus, structs
from opendbc.car.interfaces import RadarInterfaceBase
from opendbc.car.rivian.values import DBC, RivianFlags
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP

RADAR_START_ADDR = 0x500
RADAR_MSG_COUNT = 32


TRACK_TIMEOUT_NS = 500_000_000


class TrackFreshness:
  """Track reception independently of the fingerprint window and the last-track trigger."""
  def __init__(self):
    self.seen: dict[int, int] = {}
    self.now = 0

  def update(self, packets) -> bool:
    for timestamp, messages in packets:
      self.now = timestamp
      for addr, data, bus in messages:
        if bus == 1 and RADAR_START_ADDR <= addr < RADAR_START_ADDR + RADAR_MSG_COUNT and len(data) == 8:
          self.seen[addr] = timestamp
    return len(self.seen) == RADAR_MSG_COUNT and self.now - min(self.seen.values()) < TRACK_TIMEOUT_NS


def get_radar_can_parser(CP):
  messages = [(f"RADAR_TRACK_{addr:x}", 20) for addr in range(RADAR_START_ADDR, RADAR_START_ADDR + RADAR_MSG_COUNT)]
  return CANParser(DBC[CP.carFingerprint][Bus.radar], messages, 1)


class RadarInterface(RadarInterfaceBase):
  def __init__(self, CP, CP_SP):
    super().__init__(CP, CP_SP)
    self.rcp = None if CP.radarUnavailable else get_radar_can_parser(CP)
    self.trigger_msg = RADAR_START_ADDR + RADAR_MSG_COUNT - 1

    self.expect_tracks = bool(CP_SP.flags & RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE)
    self.tracks = TrackFreshness()
    self.angle = bool(CP.flags & RivianFlags.ANGLE_HARNESS)
    self.started = None
    self.last_report = None

  def update(self, can_strings):
    ret = super().update(can_strings)
    if self.expect_tracks:
      ready = self.tracks.update(can_strings)
      now = self.tracks.now
      if self.started is None:
        self.started = now
      if not ready and (self.angle or now - self.started >= TRACK_TIMEOUT_NS):
        # Keep radard informed even when the last track never arrives.
        self.pts.clear()
        self.updated_messages.clear()
        if self.last_report is None or now - self.last_report >= 50_000_000:
          ret = structs.RadarData()
          ret.errors.radarUnavailableTemporary = True
        else:
          ret = None
      if ret is not None:
        self.last_report = now
    return ret

  def _update(self, rcp, updated_messages):
    ret = structs.RadarData()
    if not rcp.can_valid:
      ret.errors.canError = True

    for addr in range(RADAR_START_ADDR, RADAR_START_ADDR + RADAR_MSG_COUNT):
      msg = rcp.vl[f"RADAR_TRACK_{addr:x}"]

      # STATE: 1=New, 2=New_updated, 3=Updated, 4=Coasting, 7=New_coasting
      valid = msg['STATE'] in (1, 2, 3, 4, 7)

      # MODE: 1=SRR, 2=LRR, 3=SRR_and_LRR
      valid = valid and msg['MODE'] in (1, 2, 3)

      if valid:
        if addr not in self.pts or msg['STATE'] in (1, 2, 7):
          self.pts[addr] = structs.RadarData.RadarPoint()
          self.pts[addr].trackId = self.track_id
          self.track_id += 1

        # Short-range radar picks up stationary objects like guardrails, which can cause phantom braking.
        # Flag short-range-only returns so radard excludes them from radar-only acquisition.
        # Refresh on every update because a slot can switch beams without a new track ID.
        self.pts[addr].deprecated.measured = msg['MODE'] == 1
        azimuth = math.radians(msg['AZIMUTH'])
        self.pts[addr].dRel = math.cos(azimuth) * msg['LONG_DIST']
        self.pts[addr].yRel = -math.sin(azimuth) * msg['LONG_DIST']
        self.pts[addr].vRel = msg['REL_SPEED']
      elif addr in self.pts:
        del self.pts[addr]

    ret.points = list(self.pts.values())
    return ret
