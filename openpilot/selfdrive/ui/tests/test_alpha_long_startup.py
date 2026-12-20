import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from opendbc.car import car_helpers, gen_empty_fingerprint, structs
from opendbc.car.structs import car
from opendbc.car.rivian.values import CAR
from opendbc.car.vin import VIN_UNKNOWN

from openpilot.cereal import custom, log, messaging
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.car.card import Car
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode as SpeedLimitMode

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
    self.params.put("SpeedLimitMode", int(SpeedLimitMode.assist), block=True)
    cp = self._start(None)
    self.assertEqual(cp.brand, "mock")
    self.assertEqual(self.params.get("SpeedLimitMode"), SpeedLimitMode.assist)
    self.assertFalse(cp.openpilotLongitudinalControl)
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))

    self._enforce_ui_constraints(cp)
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))

    cp = self._start(CAR.RIVIAN_R1, gen1=True)
    self.assertEqual(self.params.get("SpeedLimitMode"), SpeedLimitMode.assist)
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

  def test_empty_brand_reports_unrecognized_car(self):
    self.params.put_bool("OpenpilotEnabledToggle", True, block=True)
    with patch.object(messaging, "PubMaster"):
      selfdrive = SelfdriveD(car.CarParams.new_message(), custom.CarParamsSP.new_message())

    self.assertEqual(selfdrive.startup_event, log.OnroadEvent.EventName.startupNoCar)
    assert log.OnroadEvent.EventName.carUnrecognized in selfdrive.events.names
    self.assertIsNotNone(self.params.get("Offroad_CarUnrecognized"))
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))

  def test_missing_car_params_preserves_preference(self):
    self._enforce_ui_constraints(None)
    self.assertTrue(self.params.get_bool("AlphaLongitudinalEnabled"))


class TestDeveloperAlphaLong(OpenpilotTestCase):
  def test_alpha_long_visibility_and_preference(self):
    from openpilot.selfdrive.ui.layouts.settings import developer
    from openpilot.selfdrive.ui.mici.layouts.settings import developer as mici_developer

    params = Params()
    for module, layout_type in ((developer, developer.DeveloperLayout), (mici_developer, mici_developer.DeveloperLayoutMici)):
      for brand, available, release, visible, saved in (
        ("mock", False, False, False, True),
        ("", False, False, False, True),
        ("rivian", False, False, False, None),
        ("rivian", True, False, True, True),
        ("mock", False, True, False, None),
      ):
        with self.subTest(menu=layout_type.__name__, brand=brand, available=available, release=release):
          params.put_bool("AlphaLongitudinalEnabled", True, block=True)
          state = SimpleNamespace(CP=car.CarParams.new_message(brand=brand, alphaLongitudinalAvailable=available),
                                  params=params, is_release=release, has_longitudinal_control=False,
                                  is_offroad=lambda: True, update_params=lambda: None)
          layout = MagicMock(_params=params, _is_release=release, _refresh_toggles=())
          with patch.object(module, "ui_state", state):
            layout_type._update_toggles(layout)
          layout._alpha_long_toggle.set_visible.assert_called_with(visible)
          self.assertIs(params.get("AlphaLongitudinalEnabled"), saved)


CRUISE_KEYS = ("IntelligentCruiseButtonManagement", "CustomAccIncrementsEnabled", "SmartCruiseControlVision", "SmartCruiseControlMap")


class TestCruisePreferences(OpenpilotTestCase):
  def _seed_preferences(self):
    params = Params()
    for key in CRUISE_KEYS:
      params.put_bool(key, True, block=True)
    return params

  def _assert_preferences(self, params, saved):
    for key in CRUISE_KEYS:
      self.assertIs(params.get(key), saved, key)

  def test_card_cleanup(self):
    from openpilot.sunnypilot.selfdrive.car.interfaces import _cleanup_unsupported_params

    for brand, icbm_available, saved in (("mock", False, True), ("", False, True), ("toyota", False, None), ("toyota", True, True)):
      with self.subTest(brand=brand, icbm_available=icbm_available):
        params = self._seed_preferences()
        cp = structs.CarParams(brand=brand)
        cp_sp = structs.CarParamsSP(intelligentCruiseButtonManagementAvailable=icbm_available, pcmCruiseSpeed=not icbm_available)
        _cleanup_unsupported_params(cp, cp_sp, params)
        self._assert_preferences(params, saved)

  def test_ui_constraints(self):
    from openpilot.selfdrive.ui.sunnypilot.ui_state import UIStateSP

    for brand, icbm_available, active, saved in (
      (None, False, False, True),
      ("mock", False, False, True),
      ("", True, False, True),
      ("toyota", False, False, None),
      ("toyota", True, True, True),
    ):
      with self.subTest(brand=brand, icbm_available=icbm_available):
        ui = UIStateSP.__new__(UIStateSP)
        ui.params = self._seed_preferences()
        ui.CP = car.CarParams.new_message(brand=brand) if brand is not None else None
        ui.CP_SP = custom.CarParamsSP.new_message(intelligentCruiseButtonManagementAvailable=icbm_available)
        ui.has_longitudinal_control = False
        ui.has_icbm = True
        ui._enforce_constraints()
        self.assertIs(ui.has_icbm, active)
        self._assert_preferences(ui.params, saved)

  def test_cruise_screen(self):
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings import cruise

    for brand, icbm_available, enabled, saved in (
      ("mock", False, False, True), ("", True, False, True), ("toyota", False, False, None), ("toyota", True, True, True),
    ):
      with self.subTest(brand=brand, icbm_available=icbm_available):
        params = self._seed_preferences()
        state = SimpleNamespace(CP=car.CarParams.new_message(brand=brand),
                                CP_SP=custom.CarParamsSP.new_message(intelligentCruiseButtonManagementAvailable=icbm_available),
                                params=params, has_icbm=icbm_available, has_longitudinal_control=False, is_offroad=lambda enabled=enabled: enabled)
        layout = cruise.CruiseLayout.__new__(cruise.CruiseLayout)
        layout._gap_items = []
        for name in ("icbm_toggle", "custom_acc_toggle", "scc_v_toggle", "scc_m_toggle",
                     "custom_acc_short_increment", "custom_acc_long_increment"):
          setattr(layout, name, MagicMock())
        with patch.object(cruise, "ui_state", state), patch.object(cruise.rivian_camera, "is_rivian", return_value=False):
          layout._update_state()
        for toggle in (layout.icbm_toggle, layout.custom_acc_toggle, layout.scc_v_toggle, layout.scc_m_toggle):
          toggle.action_item.set_enabled.assert_called_once_with(enabled)
        if not enabled:
          layout.custom_acc_toggle.action_item.set_state.assert_called_once_with(saved is True)
        self._assert_preferences(params, saved)


class TestSpeedLimitMode(OpenpilotTestCase):
  def test_card_cleanup(self):
    from openpilot.sunnypilot.selfdrive.car.interfaces import _cleanup_unsupported_params

    params = Params()
    cp_sp = structs.CarParamsSP(pcmCruiseSpeed=True)
    for brand, expected in (("mock", SpeedLimitMode.assist), ("", SpeedLimitMode.assist),
                            ("toyota", SpeedLimitMode.warning), ("rivian", SpeedLimitMode.assist)):
      with self.subTest(brand=brand):
        params.put("SpeedLimitMode", int(SpeedLimitMode.assist), block=True)
        _cleanup_unsupported_params(structs.CarParams(brand=brand), cp_sp, params)
        self.assertEqual(params.get("SpeedLimitMode"), expected)

  def test_speed_limit_screen(self):
    from openpilot.selfdrive.ui.sunnypilot.layouts.settings.cruise_sub_layouts import speed_limit_settings as settings

    params = Params()
    for brand in (None, "mock", "", "toyota", "rivian"):
      with self.subTest(brand=brand):
        params.put("SpeedLimitMode", int(SpeedLimitMode.assist), block=True)
        state = SimpleNamespace(CP=car.CarParams.new_message(brand=brand) if brand is not None else None,
                                CP_SP=custom.CarParamsSP.new_message(), has_longitudinal_control=False, has_icbm=False,
                                is_sp_release=False, params=MagicMock(wraps=params))
        layout = settings.SpeedLimitSettingsLayout.__new__(settings.SpeedLimitSettingsLayout)
        layout._generic_items = []
        layout._camera_items = []
        layout._speed_limit_mode = MagicMock()
        layout._speed_limit_value_offset = MagicMock()
        with patch.object(settings, "ui_state", state), patch.object(settings.rivian_camera, "ui_state", state):
          state.params.put.side_effect = lambda key, value: params.put(key, value, block=True)
          layout._update_state()
        if brand == "toyota":
          self.assertEqual(params.get("SpeedLimitMode"), SpeedLimitMode.warning)
        else:
          self.assertEqual(params.get("SpeedLimitMode"), SpeedLimitMode.assist)
          state.params.put.assert_not_called()
        if brand != "rivian":
          layout._speed_limit_mode.action_item.set_enabled_buttons.assert_called_once_with(
            {int(SpeedLimitMode.off), int(SpeedLimitMode.information), int(SpeedLimitMode.warning)})
