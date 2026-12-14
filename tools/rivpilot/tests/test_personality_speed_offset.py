"""Profile targets use the live MPC personality and retain the existing safety paths."""
import hashlib
from pathlib import Path
from types import MethodType, SimpleNamespace

import numpy as np
import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, HOLD_FRAMES
from .test_sla_sign_confirmed_raise import camera, enable, LAPSE
from .test_speed_recovery import setup, set_speed, step, Source
from .test_force_decel import bits
from openpilot.sunnypilot.selfdrive.controls.lib.personality import Personality
from openpilot.cereal import log, custom
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import speed_limit_resolver as resolver
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner


@pytest.fixture
def rig():
  r = MessageRig('setUp')
  r.setUp()
  r.sm['selfdriveState'] = log.SelfdriveState.new_message(personality=Personality.aggressive)
  r.sm.seen = {'selfdriveState': True}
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


def hud_frame(rig, update):
  """One planner frame and the comma four line over it: (line, published target m/s, published applied limit m/s, selection m/s)."""
  rig.drive(DT_MDL, 70)
  assist = rig_published(rig)
  line = update(rig, assist).set_speed_target
  return line, float(rig.planner.output_v_target), float(assist.appliedLimit), rig.set_speed * MPH


def rig_published(rig):
  from .test_sla_sign_confirmed_raise import published
  return published(rig)


def check_facts(line, target, limit, selection, where):
  """Any number on the line is the planner's own published limit or target at display rounding, and it is yellow exactly when that
  target lowers (or raises) the speed. A fresh, active limit is always shown, in every profile."""
  from openpilot.selfdrive.ui.sunnypilot.onroad.set_speed_target import AT_SELECTION, PLANNER_CEILING, speed_value
  assert line is not None and line.kind == 'LIMIT', where
  assert line.limit == speed_value(limit, False) and line.value == speed_value(target, False), where
  numbers = [int(n) for n in line.text.replace('(', ' ').replace(')', ' ').split() if n.isdigit()]
  assert set(numbers) <= {speed_value(limit, False), speed_value(target, False)} and numbers[0] == line.limit, where
  aim = min(selection, PLANNER_CEILING)  # the planner's own ceiling on a selection above it
  assert line.applies == (abs(target - aim) > AT_SELECTION), where
  assert line.applies == (target < aim - AT_SELECTION), where  # an Assist cap never raises without a sign


def stored(mph):
  """A selection as the cruise stores it, km/h rounded to 0.1 (81 mph is 130.4 km/h, 81.03 mph), back in mph."""
  return round(mph * 1.609344, 1) / 1.609344


@pytest.mark.parametrize('set_mph', [85, 81, 80])
@pytest.mark.parametrize('toggle', [True, False], ids=['profile-offset', 'configured-offset'])
def test_hud_shows_only_published_facts_through_profile_switches(rig, set_mph, toggle):
  """The real planner and the production HUD update at a 75 mph limit, every frame through Standard, Aggressive, Relaxed and
  back (the 2 s qualification hold included), with the profile offset on and off: the line names the published limit and,
  when it rounds differently, the published target; yellow exactly when that target is below the selection."""
  from .test_sla_sign_confirmed_raise import mici_update_state
  rig.sla.params.put_bool('RivPilotPersonalitySpeedOffset', toggle)
  rig.set_speed = stored(set_mph)
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH
  rig.sm['selfdriveState'].personality = Personality.standard
  rig.drive(STEP, 70)  # params read and the limit qualified
  frames = 0
  for profile in (Personality.standard, Personality.aggressive, Personality.relaxed, Personality.aggressive, Personality.standard,
                  Personality.relaxed, Personality.standard):
    rig.sm['selfdriveState'].personality = profile
    for frame in range(HOLD_FRAMES + 20):
      check_facts(*hud_frame(rig, mici_update_state), where=(set_mph, toggle, int(profile), frame))
      frames += 1
  assert frames == 7 * (HOLD_FRAMES + 20)


@pytest.mark.parametrize('set_mph, profile, held, after', [
  # 85: Standard caps at 81; Aggressive's 86.25 is above, so the planner aims for 85
  (85, Personality.aggressive, ('LIMIT 75 (81)', True), ('LIMIT 75', False)),
  (85, Personality.relaxed, ('LIMIT 75 (81)', True), ('LIMIT 75', True)),
  # 81 (130.4 km/h, 81.03 mph): Standard's 81.0 still caps it, through the hold after switching to Aggressive
  (81, Personality.aggressive, ('LIMIT 75 (81)', True), ('LIMIT 75', False)),
  (80, Personality.aggressive, ('LIMIT 75', False), ('LIMIT 75', False)),  # 81 and 86.25 are both above an 80 selection
  (80, Personality.relaxed, ('LIMIT 75', False), ('LIMIT 75', True)),
], ids=['85-aggr', '85-relaxed', '81-aggr', '80-aggr', '80-relaxed'])
def test_hud_line_from_standard_through_the_hold(rig, set_mph, profile, held, after):
  from .test_sla_sign_confirmed_raise import mici_update_state
  rig.set_speed = stored(set_mph)
  rig.sm['liveMapDataSP'].speedLimit = 75 * MPH
  rig.sm['selfdriveState'].personality = Personality.standard
  rig.drive(STEP, 70)
  rig.sm['selfdriveState'].personality = profile
  seen = []
  for frame in range(HOLD_FRAMES + 10):
    line, target, limit, selection = hud_frame(rig, mici_update_state)
    check_facts(line, target, limit, selection, frame)
    seen.append((line.text, line.applies))
  assert seen[:HOLD_FRAMES - 1] == [held] * (HOLD_FRAMES - 1) and seen[-5:] == [after] * 5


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
  p.params.personality_speed_offset = True
  sm['selfdriveState'].personality = profile
  set_speed(sm, 70 - deficit)
  for _ in range(200):
    sm['carState'].aEgo = step(p, sm)
  blend = np.clip((deficit - 4) / 4, 0, 1)
  blend = blend * blend * (3 - 2 * blend)
  expected = .4 + blend * scale * (planner.get_max_accel(sm['carState'].vEgo) - .4)
  assert p.output_a_target == pytest.approx(expected, abs=1e-6)
  sm['modelV2'].action.desiredAcceleration = -.2
  assert step(p, sm) <= -.2 + 1e-8  # every personality retains the braking veto


@pytest.mark.parametrize('profile,enabled', [(Personality.aggressive, True), (Personality.aggressive, False),
                                              (Personality.standard, False), (Personality.relaxed, False)])
def test_recovery_bit_exact_randomized_frames(monkeypatch, profile, enabled):
  old = baseline('recovery', '073c6dda1a2f58b97937fe60d921564f33b470a0a6b9f4621450dade5def218a', planner)['_recover_model_speed']
  current, sm = setup(monkeypatch)
  previous, old_sm = setup(monkeypatch)
  previous._recover_model_speed = MethodType(old, previous)
  current.params.personality_speed_offset = enabled
  for messages in (sm, old_sm):
    messages["selfdriveState"].personality = profile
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


@pytest.mark.parametrize('start', [0, 2, 1])
@pytest.mark.parametrize('presses', [2, 3])
def test_rapid_cycle_never_reports_data_loss(rig, start, presses):
  cycle = {0: 2, 2: 1, 1: 0}
  targets = {0: 63.25, 1: 59.4, 2: 55.}
  rig.sm['selfdriveState'].personality = start
  assert rig.drive(STEP, 60)[1] == pytest.approx(targets[start])
  profile = start
  for _ in range(presses):
    profile = cycle[profile]
    rig.sm['selfdriveState'].personality = profile
    for _ in range(10):
      assert no_loss_step(rig) == pytest.approx(targets[start])
  # Ten frames already elapsed since the final press; finish its own full hold.
  for _ in range(HOLD_FRAMES - 10):
    assert no_loss_step(rig) == pytest.approx(targets[start])
  for _ in range(100):
    assert no_loss_step(rig) == pytest.approx(targets[profile])


def no_loss_step(rig):
  rig.planner.events_sp.clear()
  target = rig.drive(DT_MDL, 60)[1]
  fresh = rig.planner.fresh_limit
  assert fresh.deadline is None and not fresh.loss_pending
  assert custom.OnroadEventSP.EventName.speedLimitDataLost not in rig.planner.events_sp.names
  return target


@pytest.mark.parametrize('loss', ['missing', 'changed_limit', 'changed_source'])
def test_real_loss_during_offset_hold_retains_grace(rig, loss):
  assert rig.drive(STEP, 60)[1] == pytest.approx(63.25)
  rig.sm['selfdriveState'].personality = Personality.relaxed
  for _ in range(20):
    no_loss_step(rig)
  if loss == 'missing':
    rig.sm['liveMapDataSP'].speedLimitValid = False
  elif loss == 'changed_limit':
    rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  else:
    rig.sla.params.put('SpeedLimitPolicy', 0)
    rig.planner.resolver.frame = 0
    rig.sm['carStateSP'].speedLimit = 55 * MPH
  rig.drive(DT_MDL, 60)
  fresh = rig.planner.fresh_limit
  deadline = fresh.deadline
  assert deadline == pytest.approx(rig.now + 2 - (DT_MDL if loss == 'missing' else 0.))
  # A second real interruption prevents the replacement earning qualification.
  rig.sm['liveMapDataSP'].speedLimitValid = False
  rig.sm['carStateSP'].speedLimit = 0.
  notifications = 0
  for _ in range(250):
    rig.planner.events_sp.clear()
    assert rig.drive(DT_MDL, 60)[1] == pytest.approx(63.25)
    event = custom.OnroadEventSP.EventName.speedLimitDataLost in rig.planner.events_sp.names
    if rig.now <= deadline:
      assert not event and fresh.applied is not None
      assert fresh.deadline == deadline
    else:
      assert fresh.loss_pending and fresh.applied is None
    notifications += event
  assert notifications == 1


@pytest.mark.parametrize('profile', [Personality.aggressive, Personality.standard, Personality.relaxed, 3])
def test_recovery_ceiling_nondecreasing_numerically(monkeypatch, profile):
  p, sm = setup(monkeypatch)
  p.params.personality_speed_offset = True
  step(p, sm)  # load the real parameter polling path
  sm['selfdriveState'].personality = profile
  for mph in range(20, 91):
    set_speed(sm, mph)
    ceilings = []
    for deficit in np.linspace(4., 16., 49):
      p.speed_recovering = False
      p.speed_recovery_clear_s = 1.
      p.speed_recovery_saturated = False
      p.a_cruise = 3.
      ceilings.append(p._recover_model_speed(sm, False, (mph + deficit) * MPH, .05, 0., Source.cruise, 3.))
    assert np.all(np.diff(ceilings) >= -1e-12), (profile, mph, ceilings)
    if mph == 70:
      assert ceilings[0] == pytest.approx(.4)
      assert ceilings[-1] == pytest.approx({0: .716096, 1: .637072,
                                          2: .558048, 3: .558048}[int(profile)])


def test_invalid_personality_has_no_overage_or_fault(rig):
  rig.sm['selfdriveState'].personality = 3
  assert rig.drive(STEP, 60)[1] == pytest.approx(55.)
  assert not rig.planner.sla_update_faulted
  assert rig.planner.resolver.speed_limit_offset == 0.
  no_loss_step(rig)


@pytest.mark.parametrize('stored,percent', [(0, 15), (1, 8), (2, 0), (3, 0)])
def test_settings_before_first_message_uses_stored_profile(rig, stored, percent):
  from .test_sla_settings import load_panel
  from openpilot.sunnypilot.selfdrive.controls.lib.personality import SPEED_OFFSET_PERCENT, personality_index
  rig.sm.seen['selfdriveState'] = False
  rig.sla.params.put('LongitudinalPersonality', stored)
  panel = load_panel(SimpleNamespace(params=rig.sla.params, sm=rig.sm))
  panel._get_offset_description.__globals__.update(
    SPEED_OFFSET_PERCENT=SPEED_OFFSET_PERCENT, personality_index=personality_index,
    tr=lambda value: value, SPEED_LIMIT_OFFSET_DESCRIPTIONS=[], get_highlighted_description=lambda *args: 'Percent')
  assert panel._get_offset_description() == f'Percent Active profile offset: +{percent}%'


def test_recovery_scale_updates_with_polled_toggle(monkeypatch):
  p, sm = setup(monkeypatch)
  sm['selfdriveState'].personality = Personality.relaxed
  for enabled in (True, False, True):
    p.params.personality_speed_offset = enabled
    for _ in range(planner.MODEL_SWITCH_REFRESH_FRAMES):
      step(p, sm)
    assert p.personality_speed_offset == enabled


@pytest.mark.parametrize('start', [0, 2, 1])
def test_full_cycle_does_not_requalify_sign_raise_early(rig, start):
  rig.set_speed = 50
  rig.sm['selfdriveState'].personality = start
  enable(rig)
  camera(rig, 0)
  rig.drive(LAPSE, 50)
  camera(rig, 55)
  target = {0: 63.25, 1: 59.4, 2: 55.}[start]
  assert rig.drive(STEP, 50)[1] == pytest.approx(target)
  profile = start
  for _ in range(3):
    profile = {0: 2, 2: 1, 1: 0}[profile]
    rig.sm['selfdriveState'].personality = profile
    for _ in range(10):
      assert no_loss_step(rig) == 50.
  for _ in range(HOLD_FRAMES - 10):
    assert no_loss_step(rig) == 50.
  for _ in range(100):
    assert no_loss_step(rig) == pytest.approx(target)



@pytest.mark.parametrize('press_first', [False, True])
@pytest.mark.parametrize('jitter', [0., .001, .02])
@pytest.mark.parametrize('replacement', ['limit', 'source'])
def test_live_replacement_grace_covers_jittered_hold(rig, press_first, jitter, replacement):
  assert rig.drive(STEP, 60)[1] == pytest.approx(63.25)
  if press_first:
    rig.sm['selfdriveState'].personality = Personality.relaxed
    for _ in range(20):
      no_loss_step(rig)
  if replacement == 'limit':
    rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
  else:
    rig.sla.params.put('SpeedLimitPolicy', 0)
    rig.planner.resolver.frame = 0
    rig.sm['carStateSP'].speedLimit = 45 * MPH
  tick = rig.tick
  for frame in range(HOLD_FRAMES + 5):
    if frame == HOLD_FRAMES - 1:
      def late_tick():
        tick()
        rig.now += jitter
      rig.tick = late_tick
    else:
      rig.tick = tick
    rig.planner.events_sp.clear()
    target = rig.drive(DT_MDL, 60)[1]
    fresh = rig.planner.fresh_limit
    assert fresh.applied is not None and not fresh.loss_pending
    assert custom.OnroadEventSP.EventName.speedLimitDataLost not in rig.planner.events_sp.names
    if frame == 0:
      assert fresh.deadline == pytest.approx(rig.now + 2.)
    if frame < HOLD_FRAMES:
      assert target == pytest.approx(63.25)
    else:
      assert target == pytest.approx(45. if press_first else 51.75)
