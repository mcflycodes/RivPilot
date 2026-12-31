import unittest
from types import SimpleNamespace

from opendbc.car import structs
from opendbc.car.rivian.radar_interface import RadarInterface, RADAR_START_ADDR, RADAR_MSG_COUNT


class TestRadarInterface(unittest.TestCase):
  def test_short_range_flag_follows_beam(self):
    radar = RadarInterface(structs.CarParams(radarUnavailable=True), structs.CarParamsSP())
    slots = {f"RADAR_TRACK_{addr:x}": {"STATE": 0} for addr in range(RADAR_START_ADDR, RADAR_START_ADDR + RADAR_MSG_COUNT)}
    parser = SimpleNamespace(can_valid=True, vl=slots)
    for mode in (2, 1, 3, 0):
      slots["RADAR_TRACK_500"] = {"STATE": 3, "MODE": mode, "AZIMUTH": 0, "LONG_DIST": 12, "REL_SPEED": -3}
      data = radar._update(parser, set())
      with structs.RadarData.from_bytes(data.to_bytes()) as decoded:
        self.assertEqual(len(decoded.points), int(mode != 0))
        if mode:
          self.assertEqual(decoded.points[0].trackId, 0)
          self.assertEqual(decoded.points[0].deprecated.measured, mode == 1)
