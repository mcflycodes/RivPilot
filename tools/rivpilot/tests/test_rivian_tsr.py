"""Strict camera decode, display/shadow publication and control isolation."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from opendbc.can.packer import CANPacker
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.car.rivian_tsr import RivianTSR, publish_shadow
from openpilot.selfdrive.ui.sunnypilot.onroad.camera_limit import camera_limit_label, draw_camera_limit


def frames(speed=65, counter=0, units=1, bus=1):
  packer = CANPacker('rivian_primary_actuator')
  return [(0, [packer.make_can_msg('Cluster', bus, {'Cluster_Unit': units}),
               packer.make_can_msg('ACM_tsrCmd', bus, {'ACM_tsrSpdDisClsMain': speed, 'ACM_tsrCmd_Counter': counter})])]


@pytest.mark.parametrize('units,conversion', [(0, CV.KPH_TO_MS), (1, CV.MPH_TO_MS)])
def test_decode_and_timeout(units, conversion):
  observer = RivianTSR()
  assert observer.update(frames(units=units), 10.) == pytest.approx(65 * conversion)
  assert observer.update([], 12.) > 0
  assert observer.update([], 12.001) == 0


@pytest.mark.parametrize('speed', [0, 253, 254, 255])
def test_unknown_invalidates_immediately(speed):
  observer = RivianTSR()
  observer.update(frames(), 10.)
  assert observer.update(frames(speed, 1), 10.1) == 0


def test_corruption_counter_jump_and_recovery():
  observer = RivianTSR()
  assert observer.update(frames(counter=14), 10.) > 0
  assert observer.update(frames(counter=0), 10.1) > 0  # the truck's counter wraps 14 -> 0 (archived CAN), never through 15
  assert observer.update(frames(counter=3), 10.2) == 0
  assert observer.update(frames(counter=4), 10.3) > 0
  assert observer.update(frames(counter=15), 10.35) == 0 and observer.fault  # 15 is not part of the sequence
  observer.counter = 4
  corrupt = frames(counter=5)
  address, data, bus = corrupt[0][1][1]
  corrupt[0][1][1] = (address, bytes([data[0] ^ 1]) + data[1:], bus)
  assert observer.update(corrupt, 10.4) == 0
  assert observer.update([], 10.5) == 0


def test_wrong_bus_missing_units_and_short_frame():
  observer = RivianTSR()
  assert observer.update(frames(bus=2), 10.) == 0
  only_sign = frames()
  only_sign[0][1].pop(0)
  assert observer.update(only_sign, 10.1) == 0
  assert observer.update(frames(counter=1), 10.2) > 0
  assert observer.update([(0, [(0x370, b'\x00', 1)])], 10.3) == 0


@pytest.mark.parametrize('offset_type,value,expected', [(0, 0, 45), (1, 8, 53), (2, 15, 51.75)])
def test_shadow_cap_and_disagreement(offset_type, value, expected):
  output = custom.CarStateSP.new_message()
  publish_shadow(output, 45 * CV.MPH_TO_MS, 80 * CV.MPH_TO_MS, 65 * CV.MPH_TO_MS, offset_type, value, False)
  assert output.rivianCameraShadowCap == pytest.approx(expected * CV.MPH_TO_MS)
  assert output.rivianCameraMapDisagreement == pytest.approx(-20 * CV.MPH_TO_MS)
  assert output.speedLimit == 0  # The car-source resolver input is never written.
  publish_shadow(output, 0, 30, 0, offset_type, value, False)
  assert not output.rivianCameraLimitValid
  assert output.rivianCameraShadowCap == 0


class SM(dict):
  alive = {'carStateSP': True}
  valid = {'carStateSP': True}


def test_ui_draws_and_hides_missing_or_invalid_data():
  state = custom.CarStateSP.new_message(rivianCameraLimit=65 * CV.MPH_TO_MS, rivianCameraLimitValid=True)
  sm = SM(carStateSP=state)
  assert camera_limit_label(sm, True, False) == 'camera 65'
  assert camera_limit_label(sm, True, True) == 'camera 105'
  renderer = Mock()
  with patch.dict('sys.modules', {'raylib_nb': renderer}):
    draw_camera_limit(sm, True, False, None, 0, 0)
    renderer.draw_text_ex.assert_called_once()
    state.rivianCameraLimitValid = False
    draw_camera_limit(sm, True, False, None, 0, 0)
    renderer.draw_text_ex.assert_called_once()
    draw_camera_limit(SM(), True, False, None, 0, 0)
    draw_camera_limit(SM(carStateSP=SimpleNamespace()), True, False, None, 0, 0)
  assert camera_limit_label(sm, False, False) is None


def test_only_the_opt_in_raise_module_reads_camera_fields():
  # Build 6: the sign-confirmed raise (off by default) is the one module that reads the camera fields. Camera priority
  # (Assist mode) is the only other control user, through that module's validated camera_state; the rest is display-only.
  root = Path(__file__).resolve().parents[3]
  limits = root / 'openpilot/sunnypilot/selfdrive/controls/lib/speed_limit'
  reader, arbiter = limits / 'sign_confirmed_raise.py', limits / 'camera_priority.py'
  assert 'rivianCameraLimit' in reader.read_text() and 'rivian_tsr' not in reader.read_text()
  assert 'camera_state(sm, now)' in arbiter.read_text() and 'rivian_tsr' not in arbiter.read_text()
  assert 'sm[' not in arbiter.read_text() and 'rivianCamera' not in arbiter.read_text().split('"""', 2)[2]  # docstring only
  for folder in ['openpilot/selfdrive/controls', 'openpilot/sunnypilot/selfdrive/controls']:
    for path in (root / folder).rglob('*.py'):
      if path in (reader, arbiter):
        continue
      text = path.read_text()
      assert 'rivianCamera' not in text, path
      assert 'rivian_tsr' not in text, path


def test_camera_values_do_not_change_resolver_or_sla_targets():
  from .test_sla import MessageRig, STEP, MPH
  samples = []
  for camera in [0., 5 * CV.MPH_TO_MS, 120 * CV.MPH_TO_MS, float('nan')]:
    rig = MessageRig('setUp')
    rig.setUp()
    try:
      rig.set_speed = 80
      rig.sm['liveMapDataSP'].speedLimit = 45 * MPH
      state = rig.sm['carStateSP']
      state.rivianCameraLimitValid = True
      state.rivianCameraLimit = camera
      state.rivianCameraShadowCap = camera
      state.rivianCameraMapDisagreement = camera
      target = rig.drive(STEP, 50)[1]
      samples.append((target, rig.planner.resolver.speed_limit, rig.planner.output_a_target, rig.planner.source))
    finally:
      rig.doCleanups()
  assert samples == [samples[0]] * len(samples)


def test_camera_values_do_not_change_full_planner_arbiter_or_guard(monkeypatch):
  from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture
  from .test_combined_default_off import output_bits
  samples = []
  for camera in [0., 2., 60., float('nan')]:
    with monkeypatch.context() as patcher:
      planner, sm = fixture._setup_combined(patcher, raw=-1., v_ego=20.)
      sm['carStateSP'] = SimpleNamespace(rivianCameraLimitValid=True, rivianCameraLimit=camera,
                                       rivianCameraShadowCap=camera, rivianCameraMapDisagreement=camera)
      trace = []
      for _ in range(120):
        planner.update(sm)
        trace.append((output_bits(planner), planner.guard, planner.final_limiter, planner.combined_speed.output))
      samples.append(trace)
  assert samples == [samples[0]] * len(samples)


# Build 6: a fault is distinct from the natural lapse to "none", for the sign-confirmed raise's hold rules.

def test_lapse_to_none_is_not_a_fault_but_corruption_timeout_and_codes_are():
  observer = RivianTSR()
  assert observer.fault  # no frame yet
  assert observer.update(frames(), 10.) > 0 and not observer.fault
  assert observer.update(frames(0, 1), 10.1) == 0 and not observer.fault  # TSR_Speed_No_Recognition_Default: the lapse
  assert observer.update([], 11.) == 0 and not observer.fault  # still within the 2 s frame timeout
  assert observer.update([], 12.2) == 0 and observer.fault  # frame timeout
  assert observer.update(frames(65, 2), 12.3) > 0 and not observer.fault
  for code in (253, 254, 255):
    observer.update(frames(65, 3), 12.4)
    assert observer.update(frames(code, 4), 12.5) == 0 and observer.fault
    observer.counter = 3
  observer.update(frames(65, 4), 12.6)
  assert observer.update(frames(65, 9), 12.7) == 0 and observer.fault  # counter jump
  corrupt = frames(65, 10)
  address, data, bus = corrupt[0][1][1]
  corrupt[0][1][1] = (address, bytes([data[0] ^ 1]) + data[1:], bus)
  assert observer.update(corrupt, 12.8) == 0 and observer.fault
  packer = CANPacker('rivian_primary_actuator')
  status = [(0, [packer.make_can_msg('Cluster', 1, {'Cluster_Unit': 1}),
                 packer.make_can_msg('ACM_tsrCmd', 1, {'ACM_tsrSpdDisClsMain': 65, 'ACM_tsrCmd_Counter': 11, 'ACM_tsrStatus': 2})])]
  observer.counter = 10
  assert observer.update(status, 12.9) == 0 and observer.fault  # TSR information temporarily unavailable


def test_publish_shadow_carries_the_fault():
  output = custom.CarStateSP.new_message()
  publish_shadow(output, 0., 30., 0., 0, 0, False, fault=False)
  assert not output.rivianCameraLimitValid and not output.rivianCameraFault  # a lapse: none
  publish_shadow(output, 0., 30., 0., 0, 0, False, fault=True)
  assert not output.rivianCameraLimitValid and output.rivianCameraFault
  publish_shadow(output, 65 * CV.MPH_TO_MS, 30., 0., 0, 0, False)
  assert output.rivianCameraLimitValid and not output.rivianCameraFault
  publish_shadow(output, float('nan'), 30., 0., 0, 0, False)
  assert not output.rivianCameraLimitValid and output.rivianCameraFault


def test_card_failed_closed_path_publishes_a_fault():
  from .test_pr50_review_r1 import method, CARD
  update = method(CARD, 'Car', '_update_rivian_tsr', {'time': SimpleNamespace(monotonic=lambda: 100.), 'cloudlog': Mock()})
  owner = SimpleNamespace(rivian_tsr=Mock(update=Mock(side_effect=RuntimeError('boom')), fault=False, faults=3, session=99), sm=Mock(),
                          rivian_tsr_offset=(0, 0, None), is_metric=False, last_rivian_tsr_error=-float('inf'))
  out = custom.CarStateSP.new_message()
  update(owner, SimpleNamespace(vCruiseCluster=100.), out, [])
  assert out.rivianCameraFault and not out.rivianCameraLimitValid and out.rivianCameraFaultCount == 3 and out.rivianCameraSession == 99
  owner.rivian_tsr.reset.assert_called_once()


# Round 2: the fault generation (R2). A fault inside one drained batch, or between two planner samples, is never lost.

def test_counter_15_is_a_fault_at_startup_after_reset_and_mid_sequence():
  observer = RivianTSR()
  assert observer.update(frames(counter=15), 10.) == 0 and observer.fault  # the first frame ever
  assert observer.update(frames(counter=0), 10.1) > 0 and not observer.fault  # 0 after an out-of-range value starts the sequence
  observer.reset()
  assert observer.update(frames(counter=15), 10.2) == 0 and observer.fault  # the first frame after a reset
  observer.reset()
  observer.update(frames(counter=14), 10.3)
  assert observer.update(frames(counter=15), 10.4) == 0 and observer.fault  # 14 -> 15 mid-sequence
  assert observer.update(frames(counter=0), 10.5) > 0 and not observer.fault


def test_fault_generation_survives_a_batch_a_timeout_and_a_reset():
  observer = RivianTSR()
  assert observer.update(frames(counter=0), 10.) > 0 and not observer.fault
  base = observer.faults
  batch = frames(65, 3) + frames(65, 4)  # one drained batch: a counter jump, then a sound frame
  assert observer.update(batch, 10.2) > 0 and not observer.fault  # the batch ends sound
  assert observer.faults == base + 1  # but the jump happened
  assert observer.update(frames(65, 5), 10.3) > 0 and observer.faults == base + 1  # sound frames add nothing
  assert observer.update(frames(255, 6), 10.4) == 0 and observer.faults == base + 2  # an invalid code
  observer.counter = 6
  corrupt = frames(65, 7)
  address, data, bus = corrupt[0][1][1]
  corrupt[0][1][1] = (address, bytes([data[0] ^ 1]) + data[1:], bus)
  assert observer.update(corrupt, 10.5) == 0 and observer.faults == base + 3  # a bad checksum
  assert observer.update(frames(65, 7), 10.6) > 0 and observer.faults == base + 3
  assert observer.update([], 12.7) == 0 and observer.faults == base + 4  # the frame timeout, counted once
  assert observer.update([], 13.0) == 0 and observer.faults == base + 4
  observer.reset()
  assert observer.faults == base + 5
  output = custom.CarStateSP.new_message()
  publish_shadow(output, 65 * CV.MPH_TO_MS, 30., 0., 0, 0, False, fault=False, faults=observer.faults, session=observer.session)
  assert output.rivianCameraFaultCount == base + 5 and not output.rivianCameraFault and output.rivianCameraSession == observer.session


def test_the_producer_session_identifies_the_observer_object(monkeypatch):
  """Round 3 (F1): a non-zero session drawn once per observer, kept across resets, different for a replacement."""
  from openpilot.sunnypilot.selfdrive.car import rivian_tsr
  draws = iter([7, 0xFFFFFFFF])
  monkeypatch.setattr(rivian_tsr.random, 'randrange', lambda low, high: (lambda value: value if low <= value < high else 1 / 0)(next(draws)))
  first, second = RivianTSR(), RivianTSR()
  assert (first.session, second.session) == (7, 0xFFFFFFFF)  # drawn in [1, 2^32): never 0
  session = first.session
  first.reset()
  first.update(frames(counter=15), 1.)
  assert first.session == session
  output = custom.CarStateSP.new_message()
  publish_shadow(output, 0., 30., 0., 0, 0, False, session=first.session)
  assert output.rivianCameraSession == session
  publish_shadow(output, 0., 30., 0., 0, 0, False)
  assert output.rivianCameraSession == 0  # no producer identity unless the caller gives one


@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('offset_type', [0, 1, 2])
@pytest.mark.parametrize('metric', [False, True])
def test_card_shadow_uses_live_effective_offset(enabled, offset_type, metric):
  from .test_pr50_review_r1 import method, CARD
  from .host_env import MemoryParams
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import SpeedLimitResolver, effective_offset_value
  read = method(CARD, 'Car', '_read_rivian_tsr_params', {})
  update = method(CARD, 'Car', '_update_rivian_tsr', {
    'time': SimpleNamespace(monotonic=lambda: 100.), 'cloudlog': Mock(),
    'publish_shadow': publish_shadow, 'effective_offset_value': effective_offset_value})
  params = MemoryParams({'SpeedLimitOffsetType': offset_type, 'SpeedLimitValueOffset': -5,
                         'RivPilotPersonalitySpeedOffset': enabled, 'IsMetric': metric})
  sm = card_submaster()
  owner = SimpleNamespace(params=params, sm=sm, is_metric=metric, last_rivian_tsr_error=-float('inf'),
                          rivian_tsr=SimpleNamespace(update=lambda *args: 55 * CV.MPH_TO_MS, fault=False, faults=0, session=1))
  read(owner)
  live = SpeedLimitResolver()
  live.offset_type, live.offset_value, live.is_metric, live.personality_offset = offset_type, -5, metric, enabled
  # Distance-button changes persist to params and are picked up by the existing poll.
  for profile in (0, 2, 1, 3):
    live.personality = profile
    params.put('LongitudinalPersonality', profile)
    read(owner)
    output = custom.CarStateSP.new_message()
    update(owner, SimpleNamespace(vCruiseCluster=80 * CV.MPH_TO_KPH), output, [])
    assert not output.rivianCameraFault
    assert output.rivianCameraShadowCap == pytest.approx(live._offset_target(55 * CV.MPH_TO_MS))
    assert output.speedLimit == 0  # remains log-only, never the car-source control input
    assert params.get('SpeedLimitValueOffset') == -5



def card_submaster():
  """Execute the real constructor's subscription expression; only sockets are stubbed."""
  import ast
  from openpilot.cereal import messaging
  from .test_pr50_review_r1 import ROOT, CARD
  tree = ast.parse((ROOT / CARD).read_text())
  car = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Car')
  init = next(n for n in car.body if isinstance(n, ast.FunctionDef) and n.name == '__init__')
  assignment = next(n for n in init.body if isinstance(n, ast.Assign) and any(
    isinstance(t, ast.Attribute) and t.attr == 'sm' for t in n.targets))
  with patch.object(messaging, 'sub_sock', lambda *args, **kwargs: object()), patch.object(messaging, 'Poller', lambda: object()):
    sm = eval(compile(ast.Expression(assignment.value), CARD, 'eval'), {'messaging': messaging})
  assert set(sm.data) == {'pandaStates', 'carControl', 'onroadEvents', 'vehicleParameters', 'carControlSP', 'longitudinalPlanSP'}
  assert 'selfdriveState' not in sm.data
  return sm


def card_camera_rig(enabled=True):
  from .test_pr50_review_r1 import method, CARD
  from .host_env import MemoryParams
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_resolver import effective_offset_value
  clock = SimpleNamespace(now=100.)
  namespace = {'time': SimpleNamespace(monotonic=lambda: clock.now), 'cloudlog': Mock(),
               'publish_shadow': publish_shadow, 'effective_offset_value': effective_offset_value}
  read = method(CARD, 'Car', '_read_rivian_tsr_params', namespace)
  update = method(CARD, 'Car', '_update_rivian_tsr', namespace)
  params = MemoryParams({'SpeedLimitOffsetType': 2, 'SpeedLimitValueOffset': -5,
                         'RivPilotPersonalitySpeedOffset': enabled, 'LongitudinalPersonality': 1})
  observer = RivianTSR()
  # Construction establishes a fault generation; valid frames must never add to it.
  observer.reset = Mock(wraps=observer.reset)
  owner = SimpleNamespace(params=params, sm=card_submaster(), is_metric=False, rivian_tsr=observer,
                          last_rivian_tsr_error=-float('inf'), initial_faults=observer.faults)
  return owner, read, update, clock, namespace


@pytest.mark.parametrize('enabled', [False, True])
def test_card_real_submaster_keeps_camera_healthy(enabled):
  owner, read, update, clock, namespace = card_camera_rig(enabled)
  read(owner)
  for frame in range(60):
    clock.now += .01
    out = custom.CarStateSP.new_message()
    update(owner, SimpleNamespace(vCruiseCluster=80 * CV.MPH_TO_KPH), out, frames(55, frame % 15))
    assert out.rivianCameraLimitValid and not out.rivianCameraFault
    assert out.rivianCameraFaultCount == owner.initial_faults
    assert out.rivianCameraShadowCap == pytest.approx((59.4 if enabled else 52.25) * CV.MPH_TO_MS)
  owner.rivian_tsr.reset.assert_not_called()
  namespace['cloudlog'].exception.assert_not_called()


@pytest.mark.parametrize('failure', ['offset_function', 'offset_conversion', 'personality_param', 'toggle_param'])
def test_card_offset_failure_preserves_camera_and_stored_offset(monkeypatch, failure):
  owner, read, update, clock, namespace = card_camera_rig()
  read(owner)
  if failure in ('offset_function', 'offset_conversion'):
    namespace['effective_offset_value'] = (Mock(side_effect=KeyError('offset lookup')) if failure == 'offset_function'
                                           else Mock(return_value=object()))
  else:
    method_name = 'get' if failure == 'personality_param' else 'get_bool'
    key = 'LongitudinalPersonality' if failure == 'personality_param' else 'RivPilotPersonalitySpeedOffset'
    original = getattr(owner.params, method_name)
    def failed_lookup(name, *args, **kwargs):
      if name == key:
        raise RuntimeError('param lookup')
      return original(name, *args, **kwargs)
    monkeypatch.setattr(owner.params, method_name, failed_lookup)
    read(owner)
  for frame in range(60):
    clock.now += .01
    out = custom.CarStateSP.new_message()
    update(owner, SimpleNamespace(vCruiseCluster=80 * CV.MPH_TO_KPH), out, frames(55, frame % 15))
    assert out.rivianCameraLimitValid and not out.rivianCameraFault and out.rivianCameraFaultCount == owner.initial_faults
    assert out.rivianCameraShadowCap == pytest.approx(52.25 * CV.MPH_TO_MS)
  owner.rivian_tsr.reset.assert_not_called()
  namespace['cloudlog'].exception.assert_not_called()


def test_card_shadow_follows_polled_personality():
  owner, read, update, clock, _ = card_camera_rig()
  for frame, (profile, target) in enumerate([(0, 63.25), (2, 55.), (1, 59.4), (3, 55.)]):
    owner.params.put('LongitudinalPersonality', profile)
    read(owner)
    clock.now += .01
    out = custom.CarStateSP.new_message()
    update(owner, SimpleNamespace(vCruiseCluster=80 * CV.MPH_TO_KPH), out, frames(55, frame))
    assert out.rivianCameraShadowCap == pytest.approx(target * CV.MPH_TO_MS)
    assert not out.rivianCameraFault and out.rivianCameraFaultCount == owner.initial_faults
  owner.rivian_tsr.reset.assert_not_called()


@pytest.mark.parametrize('first,second', [(1, 0), (0, 1)])
def test_a_cluster_unit_change_mid_session_moves_the_fault_generation(first, second):
  """The same plate is reported as another number after the cluster's unit changes (65 mph as 105 km/h). The fault
  generation moves once, so a consumer that dates readings does not take the new number for a new sign."""
  observer = RivianTSR()
  assert observer.update(frames(65, 0, units=first), 10.) > 0  # the first unit seen is not a change
  base = observer.faults
  assert observer.update(frames(65, 1, units=first), 10.1) > 0 and observer.faults == base
  observer.update(frames(105, 2, units=second), 10.2)
  assert observer.faults == base + 1
  conversion = CV.KPH_TO_MS if second == 0 else CV.MPH_TO_MS
  assert observer.update(frames(105, 3, units=second), 10.3) == pytest.approx(105 * conversion) and observer.faults == base + 1
  assert not observer.fault  # the camera itself is sound: only the generation moved
  observer.update(frames(65, 4, units=first), 10.4)  # and back
  assert observer.faults == base + 2
  observer.reset()  # after a reset the first unit seen is again not a change (the reset itself is counted)
  after = observer.faults
  observer.update(frames(65, 0, units=second), 10.5)
  assert observer.faults == after
