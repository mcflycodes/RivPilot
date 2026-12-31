import unittest

from opendbc.can import CANPacker, CANParser
from opendbc.can.dbc import SignalType
from opendbc.can.parser import MAX_BAD_COUNTER
from opendbc.car import Bus
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.fw_versions import match_fw_to_car
from opendbc.car.rivian.fingerprints import FW_VERSIONS
from opendbc.car.rivian.values import CAR, DBC, WMI, ModelLine, ModelYear, match_fw_to_car_fuzzy
from opendbc.car.structs import CarParams

INDICATOR_LIGHTS = "IndicatorLights"


class TestRivian(unittest.TestCase):
  def test_custom_fuzzy_fingerprinting(self):
    for platform in CAR:
      with self.subTest(platform=platform.name):
        for wmi in WMI:
          for line in ModelLine:
            for year in ModelYear:
              for bad in (True, False):
                vin = ["0"] * 17
                vin[:3] = wmi
                vin[3] = line.value
                vin[9] = year.value
                if bad:
                  vin[3] = "Z"
                vin = "".join(vin)

                matches = match_fw_to_car_fuzzy({}, vin, FW_VERSIONS)
                should_match = year in platform.config.years and not bad
                assert (matches == {platform}) == should_match, "Bad match"

  def test_eps_v4_5_1_exact_match(self):
    # commaai/opendbc#4144
    fw = b'R1TS_v4.5.1(69),4.5.1\x00'
    assert fw in FW_VERSIONS[CAR.RIVIAN_R1][(CarParams.Ecu.eps, 0x733, None)]
    car_fw = [CarParams.CarFw(ecu=CarParams.Ecu.eps, fwVersion=fw, address=0x733, brand="rivian")]
    exact, matches = match_fw_to_car(car_fw, "", allow_fuzzy=False, log=False)
    assert exact and matches == {CAR.RIVIAN_R1}


class TestIndicatorLights(unittest.TestCase):
  """commaai/opendbc#4157: IndicatorLights (doors and blinkers, bus 1) is checksummed and counted like every other
  Rivian message CarState reads."""

  def setUp(self):
    self.dbc = DBC[CAR.RIVIAN_R1][Bus.pt]
    self.packer = CANPacker(self.dbc)
    self.parser = CANParser(self.dbc, [(INDICATOR_LIGHTS, 10)], 1)
    self.t = 0

  def frame(self, counter, left=0):
    return self.packer.make_can_msg(INDICATOR_LIGHTS, 1, {"IndicatorLights_Counter": counter, "TurnLightLeft": left})

  def feed(self, *frames):
    self.t += 100_000_000
    self.parser.update([(self.t, list(frames))])
    return self.parser.vl[INDICATOR_LIGHTS]["TurnLightLeft"]

  def test_signal_types(self):
    sigs = self.packer.dbc.name_to_msg[INDICATOR_LIGHTS].sigs
    assert sigs["IndicatorLights_Checksum"].type == SignalType.RIVIAN_CHECKSUM
    assert sigs["IndicatorLights_Counter"].type == SignalType.COUNTER
    assert sigs["IndicatorLights_Counter"].max_counter == 14

  def test_good_frames_parse_across_the_wrap(self):
    for i in range(40):
      assert self.feed(self.frame(i % 15, left=i % 2)) == i % 2
    assert self.parser.can_valid

  def test_bad_checksum_is_dropped(self):
    for i in range(10):
      self.feed(self.frame(i))
    addr, dat, bus = self.frame(10, left=1)
    bad = bytes([dat[0] ^ 0xFF]) + dat[1:]
    assert self.feed((addr, bad, bus)) == 0
    # the next good frame is accepted
    assert self.feed(self.frame(11, left=1)) == 1

  def test_sustained_bad_checksums_time_out(self):
    for i in range(10):
      self.feed(self.frame(i))
      assert self.parser.can_valid
    # frames keep arriving, but every checksum is wrong: none updates the message, so it times out
    valid = []
    for i in range(10, 40):
      addr, dat, bus = self.frame(i % 15, left=1)
      assert self.feed((addr, bytes([dat[0] ^ 0xFF]) + dat[1:], bus)) == 0
      valid.append(self.parser.can_valid)
    assert valid[0] and not valid[-1]
    # good frames bring it back
    for i in range(40, 45):
      self.feed(self.frame(i % 15, left=1))
    assert self.parser.can_valid
    assert self.parser.vl[INDICATOR_LIGHTS]["TurnLightLeft"] == 1

  def test_stuck_counter_invalidates(self):
    for i in range(10):
      self.feed(self.frame(i))
    assert self.parser.can_valid
    for _ in range(MAX_BAD_COUNTER):
      self.feed(self.frame(9, left=1))
    assert not self.parser.can_valid


class TestStandstill(unittest.TestCase):
  """commaai/opendbc#4111: standstill only when the ESP reports exactly zero, as the panda's vehicle_moving does."""

  def test_standstill_only_at_zero(self):
    from opendbc.car.rivian.tests.harness_sim import Truck
    truck = Truck(check_safety=False)
    # 0.01 km/h is the ESP's smallest non-zero reading; the old 0.01 m/s threshold called up to 0.03 km/h standstill
    for kph, standstill in ((0.0, True), (0.01, False), (0.03, False), (0.04, False), (0.0, True)):
      truck.speed = kph * CV.KPH_TO_MS
      truck.step()
      assert truck.car_state.standstill == standstill, kph
      assert (truck.car_state.vEgoRaw == 0) == standstill, kph
