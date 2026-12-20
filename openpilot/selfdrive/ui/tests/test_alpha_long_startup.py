import os
from unittest.mock import patch

from opendbc.car import car_helpers, gen_empty_fingerprint, structs
from opendbc.car.rivian.values import CAR
from opendbc.car.vin import VIN_UNKNOWN

from openpilot.cereal import custom, messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.card import Car
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD

os.environ.setdefault("RAYLIB_BACKEND", "headless")


class TestAlphaLongStartup(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    self.params = Params()
    self.params.put_bool("AlphaLongitudinalEnabled", True, block=True)

  def _start(self, platform, *, gen1=False):
    fingerprint = gen_empty_fingerprint()
    if gen1:
      fingerprint[0][0x321] = 8
    result = (platform, fingerprint, VIN_UNKNOWN, [], structs.CarParams.FingerprintSource.can, True)
    can = messaging.new_message("can", 1)
    with (patch.object(car_helpers, "fingerprint", return_value=result),
          patch.object(messaging, "PubMaster"),
          patch.object(messaging, "recv_one_retry", return_value=can)):
      card = Car()
      SelfdriveD()
    return card.CP

  def _enforce_ui_constraints(self, cp):
    from openpilot.selfdrive.ui.sunnypilot.ui_state import UIStateSP

    ui = UIStateSP.__new__(UIStateSP)
    ui.params = self.params
    ui.CP = cp
    ui.CP_SP = custom.CarParamsSP.new_message() if cp is not None else None
    ui.has_longitudinal_control = cp is not None and cp.openpilotLongitudinalControl
    ui.has_icbm = False
    ui._enforce_constraints()

  def test_unrecognized_start_preserves_preference_for_next_start(self):
    cp = self._start(None)
    self.assertEqual(cp.brand, "mock")
    self.assertFalse(cp.openpilotLongitudinalControl)
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))

    self._enforce_ui_constraints(cp)
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))

    cp = self._start(CAR.RIVIAN_R1, gen1=True)
    self.assertTrue(cp.alphaLongitudinalAvailable)
    self.assertTrue(cp.openpilotLongitudinalControl)
    self._enforce_ui_constraints(cp)
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))

  def test_recognized_unsupported_car_clears_preference(self):
    cp = self._start(CAR.RIVIAN_R1)
    self.assertEqual(cp.brand, "rivian")
    self.assertFalse(cp.alphaLongitudinalAvailable)
    self.assertFalse(cp.openpilotLongitudinalControl)
    self.assertIsNone(self.params.get("AlphaLongitudinalEnabled"))

    self.params.put_bool("AlphaLongitudinalEnabled", True, block=True)
    self._enforce_ui_constraints(cp)
    self.assertIsNone(self.params.get("AlphaLongitudinalEnabled"))

  def test_recognized_supported_car_honors_disabled_preference(self):
    self.params.put_bool("AlphaLongitudinalEnabled", False, block=True)
    cp = self._start(CAR.RIVIAN_R1, gen1=True)
    self.assertTrue(cp.alphaLongitudinalAvailable)
    self.assertFalse(cp.openpilotLongitudinalControl)
    self._enforce_ui_constraints(cp)
    self.assertIs(self.params.get("AlphaLongitudinalEnabled"), False)

  def test_missing_car_params_preserves_preference(self):
    self._enforce_ui_constraints(None)
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))
