"""Profile targets use the live MPC personality and retain the existing safety paths."""
import hashlib
from pathlib import Path
from types import MethodType, SimpleNamespace

import numpy as np
import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, HOLD_FRAMES
from .test_sla_sign_confirmed_raise import camera, enable, LAPSE
from .test_speed_recovery import setup, set_speed, step
from .test_force_decel import bits
from openpilot.sunnypilot.selfdrive.controls.lib.personality import Personality
from openpilot.cereal import log
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import speed_limit_resolver as resolver
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner


@pytest.fixture
def rig():
  r = MessageRig('setUp')
  r.setUp()
  r.sm['selfdriveState'] = log.SelfdriveState.new_message(personality=Personality.aggressive)
  r.sla.params.put_bool('RivPilotPersonalitySpeedOffset', True)
  r.planner.resolver.frame = 0
  r.set_speed = 80
  r.sm['liveMapDataSP'].speedLimit = 55 * MPH
  r.sm['liveMapDataSP'].roadName = 'Test road'
  yield r
  r.doCleanups()


def baseline(name, digest, module):
  code = Path(__file__).with_name('fixtures').joinpath(name + '_732d9fbd.txt').read_text().rstrip()
  assert hashlib.sha256(code.encode()).hexdigest() == digest
  namespace = {}
  exec(compile(code, '<732d9fbd-baseline>', 'exec'), vars(module), namespace)
  return namespace


@pytest.mark.parametrize('profile,percent', [(Personality.aggressive, 15), (Personality.standard, 8), (Personality.relaxed, 0)])
def test_live_offset(rig, profile, percent):
  rig.sm['selfdriveState'].personality = profile
  assert rig.drive(STEP, 50)[1] == pytest.approx(55 * (1 + percent / 100))
  assert rig.planner.resolver.offset_value == 15  # preserve the owner's configured value


@pytest.mark.parametrize('offset_type', [0, 1, 2])
def test_off_and_nonpercent_bit_exact_randomized_frames(rig, offset_type):
  rig.drive(STEP, 50)  # live map/GPS envelopes, including ahead-limit anticipation
  old_class = baseline('resolver', 'b6280b595f056ddc4213c5ea9b0df56616ed6bd7db7bd97664804558a2daac9c', resolver)['SpeedLimitResolver']
  current = rig.planner.resolver
  old = old_class(rivian_map_only=current.rivian_map_only)
  old.params = current.params
  rng = np.random.default_rng(732)
  for _ in range(1000):
    current.params.put_bool('RivPilotPersonalitySpeedOffset', offset_type != 2)
    current.params.put('SpeedLimitOffsetType', offset_type)
    current.params.put('SpeedLimitValueOffset', int(rng.integers(-30, 31)))
    current.params.put_bool('IsMetric', bool(rng.integers(2)))
    current.params.put('SpeedLimitPolicy', int(rng.integers(5)))
    rig.sm['selfdriveState'].personality = int(rng.integers(3))
    rig.sm['liveMapDataSP'].speedLimit = float(rng.uniform(0, 60))
    rig.sm['liveMapDataSP'].speedLimitAhead = float(rng.uniform(0, 60))
    rig.sm['liveMapDataSP'].speedLimitAheadValid = bool(rng.integers(2))
    rig.sm['liveMapDataSP'].speedLimitAheadDistance = float(rng.uniform(0, 200))
    rig.sm['carStateSP'].speedLimit = float(rng.uniform(0, 60))
    speed = float(rng.uniform(0, 40))
    for r in (current, old):
      r.frame = 0
      r.update(speed, rig.sm)
    for field in ('speed_limit', 'distance', 'source', 'speed_limit_offset', 'speed_limit_final', 'speed_limit_final_last'):
      assert getattr(current, field) == getattr(old, field), field


def test_mid_drive_switch_qualification_and_no_flapping(rig):
  assert rig.drive(STEP, 60)[1] == pytest.approx(63.25)
  for profile, before, after in [(Personality.relaxed, 63.25, 55.), (Personality.standard, 55., 59.4),
                                 (Personality.aggressive, 59.4, 63.25)]:
    rig.sm['selfdriveState'].personality = profile
    assert rig.targets(HOLD_FRAMES) == [before] * HOLD_FRAMES
    assert rig.targets(100) == [after] * 100
    assert rig.planner.output_a_target <= 0.  # same reduction path, no new acceleration command
  # Repeated switches never earn the continuous hold required to raise a target.
  rig.sm['selfdriveState'].personality = Personality.relaxed
  rig.drive(STEP, 60)
  for i in range(100):
    rig.sm['selfdriveState'].personality = Personality.aggressive if i % 2 else Personality.standard
    assert rig.drive(DT_MDL, 60)[1] == pytest.approx(55.)
  rig.sm['selfdriveState'].personality = Personality.aggressive
  assert rig.drive(STEP, 60)[1] == pytest.approx(63.25)


def test_profile_cannot_bypass_sign_raise(rig):
  rig.set_speed = 50
  enable(rig)
  camera(rig, 0)
  rig.drive(LAPSE, 50)
  for profile in (Personality.relaxed, Personality.standard, Personality.aggressive):
    rig.sm['selfdriveState'].personality = profile
    assert rig.drive(STEP, 50)[1] == 50.
  camera(rig, 55)
  assert rig.drive(STEP, 50)[1] == pytest.approx(63.25)
  rig.sm['selfdriveState'].personality = Personality.relaxed
  assert rig.targets(HOLD_FRAMES) == [50.] * HOLD_FRAMES  # transition revokes the old sign raise
  assert rig.targets(100) == [55.] * 100
  camera(rig, 45)  # disagreement must not be overcome by changing profiles
  rig.sm['selfdriveState'].personality = Personality.aggressive
  assert rig.targets(100) == [50.] * 100
  camera(rig, 55)
  assert rig.targets(100) == [63.25] * 100


@pytest.mark.parametrize('profile,scale', [(Personality.aggressive, 1.), (Personality.standard, .75), (Personality.relaxed, .5)])
@pytest.mark.parametrize('deficit', [4., 6., 12.])
def test_recovery_authority(monkeypatch, profile, scale, deficit):
  p, sm = setup(monkeypatch)
  sm['selfdriveState'].personality = profile
  set_speed(sm, 70 - deficit)
  for _ in range(200):
    sm['carState'].aEgo = step(p, sm)
  blend = np.clip((deficit - 4) / 4, 0, 1)
  blend = blend * blend * (3 - 2 * blend)
  expected = .4 + blend * (planner.get_max_accel(sm['carState'].vEgo) * scale - .4)
  assert p.output_a_target == pytest.approx(expected, abs=1e-6)
  sm['modelV2'].action.desiredAcceleration = -.2
  assert step(p, sm) <= -.2 + 1e-8  # every personality retains the braking veto


def test_aggressive_recovery_bit_exact_randomized_frames(monkeypatch):
  old = baseline('recovery', '073c6dda1a2f58b97937fe60d921564f33b470a0a6b9f4621450dade5def218a', planner)['_recover_model_speed']
  current, sm = setup(monkeypatch)
  previous, old_sm = setup(monkeypatch)
  previous._recover_model_speed = MethodType(old, previous)
  rng = np.random.default_rng(75)
  recovering_frames = 0
  for _ in range(1000):
    speed, accel = rng.uniform(30, 69), rng.uniform(-.025, .15)
    brake, gas = rng.random(2) < .005
    for messages in (sm, old_sm):
      set_speed(messages, speed)
      messages['modelV2'].action.desiredAcceleration = accel
      messages['carState'].brakePressed = bool(brake)
      messages['carState'].gasPressed = bool(gas)
    assert step(current, sm) == step(previous, old_sm)
    assert bits(current) == bits(previous)
    assert current.speed_recovering == previous.speed_recovering
    recovering_frames += current.speed_recovering
  assert recovering_frames > 10


def test_default_and_saved_off():
  from .host_env import _key_table
  from .test_sla import truck_car_params
  from openpilot.sunnypilot.system import rivpilot_defaults
  assert _key_table()[b'RivPilotPersonalitySpeedOffset'] == ('BOOL', b'1')
  cp, sp = truck_car_params()
  assert rivpilot_defaults.migration_values({}, cp, sp)['RivPilotPersonalitySpeedOffset'] == b'1'
  assert rivpilot_defaults.migration_values({'RivPilotDefaultsVersion': b'4', 'RivPilotPersonalitySpeedOffset': b'0'}, cp, sp) == {}


def test_settings_description_shows_live_profile(rig):
  from .test_sla_settings import load_panel
  from openpilot.sunnypilot.selfdrive.controls.lib.personality import SPEED_OFFSET_PERCENT, personality_index
  panel = load_panel(SimpleNamespace(params=rig.sla.params, sm=rig.sm))
  panel._get_offset_description.__globals__.update(
    SPEED_OFFSET_PERCENT=SPEED_OFFSET_PERCENT, personality_index=personality_index,
    tr=lambda value: value, SPEED_LIMIT_OFFSET_DESCRIPTIONS=[], get_highlighted_description=lambda *args: 'Percent')
  for profile, percent in ((Personality.aggressive, 15), (Personality.standard, 8), (Personality.relaxed, 0)):
    rig.sm['selfdriveState'].personality = profile
    assert panel._get_offset_description() == f'Percent Active profile offset: +{percent}%'
  rig.sla.params.put_bool('RivPilotPersonalitySpeedOffset', False)
  assert panel._get_offset_description() == 'Percent'
