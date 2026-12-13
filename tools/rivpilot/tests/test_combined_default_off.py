"""Explicit opt-in and exact planner-output parity for a fresh parameter store."""
import struct
from pathlib import Path

import pytest

from . import host_env  # noqa: F401
from openpilot.common.params import Params
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import PARAM, CombinedSpeedControl
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.map_corroboration import MapCorroboration
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture
from .test_combined_r12 import preferred_speed_run


def output_bits(planner):
  return struct.pack('<??d?i', bool(planner.model_controls_speed), bool(planner.model_switch_blending),
                     float(planner.output_a_target), bool(planner.output_should_stop), int(planner.mpc.source))


def use_params(planner, params):
  planner.params = params
  planner.combined_speed.params = params
  planner.combined_speed.read_params()


def test_fresh_store_is_bit_identical_to_main_off_reference(monkeypatch, tmp_path):
  params = Params(str(tmp_path))
  assert params.get(PARAM) is None
  assert params.get(PARAM, return_default=True) is False
  planner, sm = fixture._setup(monkeypatch, True, raw=-1.)
  use_params(planner, params)
  reference, old_sm = fixture._setup(monkeypatch, True, raw=-1.)
  reference.params.combined = False
  for on, speed, engaged, accel in fixture._scenario():
    params.put_bool('LegacySpeedControl', not on)
    sm['carState'].vEgo = speed
    sm['controlsState'].longControlState = 'pid' if engaged else 'off'
    sm['modelV2'].action.desiredAcceleration = accel
    planner.update(sm)
    reference.params.model_controls_speed = on
    old_sm['carState'].vEgo = speed
    old_sm['controlsState'].longControlState = 'pid' if engaged else 'off'
    old_sm['modelV2'].action.desiredAcceleration = accel
    reference.update(old_sm)
    assert output_bits(planner) == output_bits(reference)
    assert not planner.combined_active and not planner.hold_stop
  assert params.get(PARAM) is None  # merely reading never opts the user in


def test_explicit_one_enables_combined_planner(monkeypatch, tmp_path):
  params = Params(str(tmp_path))
  params.put_bool(PARAM, True)
  planner, sm = fixture._setup_combined(monkeypatch, raw=-1., v_ego=20.)
  use_params(planner, params)
  for _ in range(6):
    planner.update(sm)
    assert planner.combined_active and planner.combined_speed.enabled
    assert planner.model_controls_speed


@pytest.mark.parametrize('raw', [b'', b'0', b'2', b'-1', b'true', b'1\n', b'\xff'])
def test_corrupt_or_off_boolean_never_enables(raw, tmp_path):
  params = Params(str(tmp_path))
  if hasattr(params, 'store'):  # host backing store, with the production bool conversion
    params.store[PARAM.encode()] = raw
  else:
    Path(params.get_param_path(PARAM)).write_bytes(raw)
  controller = CombinedSpeedControl(params, MapCorroboration(start_thread=False))
  assert not controller.enabled
  controller.read_params()
  assert not controller.enabled


@pytest.mark.parametrize('error', [OSError, RuntimeError, ValueError])
def test_unreadable_combined_parameter_takes_off_path(monkeypatch, tmp_path, error):
  class Unreadable(Params):
    failed = True

    def get_bool(self, key, block=False):
      if key == PARAM and self.failed:
        raise error('unreadable parameter')
      return super().get_bool(key, block)
  params = Unreadable(str(tmp_path))
  planner, sm = fixture._setup(monkeypatch, True, raw=-1.)
  use_params(planner, params)
  for _ in range(60):
    planner.update(sm)
    assert not planner.combined_active and not planner.hold_stop
    assert planner.model_controls_speed and planner.output_a_target == -1.
  params.failed = False
  params.put_bool(PARAM, True)
  planner.combined_speed.read_params()
  assert planner.combined_speed.enabled
  params.failed = True
  planner.combined_speed.read_params()
  assert not planner.combined_speed.enabled  # an unreadable refresh cannot retain the previous ON value


@pytest.mark.parametrize('preferred,cruise', [(30., 40.), (25., 35.)])
def test_explicit_on_surface_preference_returns_to_cruise(monkeypatch, preferred, cruise):
  # The shared rig explicitly opts in; road class is unrestricted surface/CLEAR.
  rows = preferred_speed_run(monkeypatch, preferred, cruise, gentle=.1, seconds=60.)
  assert sum(r[1] for r in rows[-200:]) / 200 >= cruise - .5
  assert not any(r[3] for r in rows[-200:])
