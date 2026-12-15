"""Set-speed ceiling (RivPilotSetSpeedCeiling): whether the driver's set speed caps Speed Limit Assist.

0 always (default), 1 only at limits of 65 mph and above, 2 never. Synthetic schedules through the real resolver,
FreshLimit, the SLA state machine and the planner (test_sla.MessageRig, as test_sla_camera_priority uses it). Targets
are mph; the vehicle ceiling is 85 mph, so 75 + 15 % (86.25) is applied as 85.
"""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from .test_sla import MPH, STEP, DT_MDL, HOLD_FRAMES
from .test_sla_camera_priority import PROFILE_PERCENT, applied, make_rig, map_limit
from .test_sla_sign_confirmed_raise import camera, store
from .test_sla_settings import ROOT, SCHEMA, load_mici_driving, load_panel, mici_state, sla_items
from openpilot.cereal import log
from openpilot.sunnypilot.selfdrive.controls.lib.personality import Personality
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import assist_safety, set_speed_ceiling
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.set_speed_ceiling import ALWAYS, HIGHWAY, NEVER, PARAM, read_mode
from openpilot.sunnypilot.sunnylink import onroad_lock
from openpilot.sunnypilot.system import rivpilot_defaults
from tools.rivpilot.tests.host_env import MemoryParams, _key_table

MODES = [ALWAYS, HIGHWAY, NEVER]
VEHICLE_CEILING = 85


def ceiling_rig(mode, selection, profile=Personality.aggressive):
  r = make_rig(map_mph=0, selection=selection)
  r.sm['selfdriveState'] = log.SelfdriveState.new_message(personality=profile)
  r.sm.seen = {'selfdriveState': True}
  r.sla.params.put_bool('RivPilotPersonalitySpeedOffset', True)
  r.planner.resolver.frame = 0  # reread the settings on the next frame
  store(r, False)  # sign-confirmed raise stored off, as the manager writes its default on every start
  r.planner.sign_raise.frame = -1
  set_mode(r, mode)
  return r


def set_mode(rig, mode):
  if mode is not None:
    rig.sla.params.put(PARAM, mode)
  rig.planner.set_speed_ceiling.frame = -1  # read on the next frame, as the 3 s cadence would


def offer(rig, source, limit):
  map_limit(rig, limit if source == 'map' else 0)
  camera(rig, limit if source == 'camera' else 0)


def trace(mode, source, limit, selection, profile=Personality.aggressive, frames=HOLD_FRAMES + 40):
  r = ceiling_rig(mode, selection, profile)
  offer(r, source, limit)
  out = [r.drive(DT_MDL, 40)[1] for _ in range(frames)]
  above = r.planner.set_speed_ceiling.above_selection
  r.doCleanups()
  return out, above


def expected(mode, limit, selection, percent=15):
  offset = min(limit * (1 + percent / 100), VEHICLE_CEILING)
  capped = mode == ALWAYS or (mode == HIGHWAY and limit >= 65)
  return min(selection, offset) if capped else offset


@pytest.mark.parametrize('source', ['camera', 'map'])
@pytest.mark.parametrize('limit,selection,targets', [
  (75, 80, (80, 80, 85)),  # never: 86.25 by the formula, applied as the 85 mph vehicle ceiling
  (45, 50, (50, 51.75, 51.75)),
  (65, 60, (60, 60, 74.75)),  # 65 is a highway limit: capped in mode 1
  (60, 60, (60, 69, 69)),  # 60 is not
  (30, 25, (25, 34.5, 34.5)),
])
def test_the_three_modes(limit, selection, targets, source):
  for mode, target in zip(MODES, targets, strict=True):
    out, above = trace(mode, source, limit, selection)
    assert out[-1] == pytest.approx(target) == pytest.approx(expected(mode, limit, selection))
    assert above == (target > selection)
    assert max(out) <= max(target, selection) + 1e-6  # no overshoot on the way through the qualification hold


@pytest.mark.parametrize('mode', MODES)
@pytest.mark.parametrize('profile', list(PROFILE_PERCENT), ids=['relaxed', 'standard', 'aggressive'])
@pytest.mark.parametrize('limit,selection', [(75, 80), (75, 90), (65, 60), (60, 50), (45, 50), (45, 70), (30, 30)])
def test_camera_and_map_give_the_same_target_in_every_mode(limit, selection, profile, mode):
  """Consistency: the same limit, profile, set speed and mode give the same target, frame for frame, whichever source
  supplied the limit."""
  from_camera, from_map = trace(mode, 'camera', limit, selection, profile), trace(mode, 'map', limit, selection, profile)
  assert from_camera == from_map
  assert from_camera[0][-1] == pytest.approx(expected(mode, limit, selection, PROFILE_PERCENT[profile]))


@pytest.mark.parametrize('source', ['camera', 'map'])
@pytest.mark.parametrize('limit,selection', [(45, 70), (65, 80), (25, 60), (75, 87)])
def test_lowering_below_the_set_speed_is_the_same_in_every_mode(limit, selection, source):
  always, highway, never = (trace(mode, source, limit, selection)[0] for mode in MODES)
  assert always == highway == never and always[-1] == pytest.approx(min(limit * 1.15, VEHICLE_CEILING))


def test_default_and_unset_are_always_capped():
  default, _ = trace(None, 'map', 45, 50)
  explicit, _ = trace(ALWAYS, 'map', 45, 50)
  assert default == explicit and default[-1] == pytest.approx(50)
  assert _key_table()[PARAM.encode()] == ('INT', b'0')
  key_line = next(line for line in (ROOT / 'openpilot/common/params_keys.h').read_text().splitlines() if f'"{PARAM}"' in line)
  assert 'PERSISTENT | BACKUP' in key_line


@pytest.mark.parametrize('stored', [-1, 3, 99, None, 'x'])
def test_unreadable_or_out_of_range_mode_is_always(stored):
  params = SimpleNamespace(get=lambda key, return_default=False: stored)
  assert read_mode(params) == ALWAYS
  assert read_mode(SimpleNamespace(get=mock.Mock(side_effect=ValueError))) == ALWAYS
  assert [read_mode(SimpleNamespace(get=lambda key, return_default=False, m=m: m)) for m in MODES] == MODES


@pytest.mark.parametrize('source', ['camera', 'map'])
def test_above_the_set_speed_needs_a_live_qualified_limit(source):
  r = ceiling_rig(NEVER, 50)
  offer(r, source, 45)
  assert r.targets(HOLD_FRAMES - 1, 40) == [50] * (HOLD_FRAMES - 1)  # still qualifying: the set speed
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75) and r.planner.set_speed_ceiling.above_selection
  offer(r, source, 0)  # the limit is lost: back to the set speed at once, through grace and retention
  assert r.targets(400, 40) == [50] * 400 and not r.planner.set_speed_ceiling.above_selection
  offer(r, source, 45)  # and above it again only after a new qualification
  assert r.targets(HOLD_FRAMES - 1, 40) == [50] * (HOLD_FRAMES - 1)
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75)
  r.doCleanups()


def test_disengaged_or_released_never_raises():
  r = ceiling_rig(NEVER, 50)
  map_limit(r, 45)
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75)
  assert r.drive(STEP, 40, engaged=False)[1] == pytest.approx(50)
  fresh = r.planner.fresh_limit
  ceiling = r.planner.set_speed_ceiling
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75)
  assert ceiling.allows(fresh, r.sla, True, 50 * MPH)
  assert not ceiling.allows(fresh, r.sla, False, 50 * MPH) and not ceiling.allows(fresh, r.sla, True, 0.)
  for name, value in (('hold_released', True), ('faulted', True), ('deadline', 1.), ('applied', None), ('last_target', None)):
    with mock.patch.object(fresh, name, value):
      assert not ceiling.allows(fresh, r.sla, True, 50 * MPH), name
  r.doCleanups()


@pytest.mark.parametrize('mode', MODES)
def test_lead_curve_stop_and_accelerator_are_unchanged(mode):
  """The other constraints act on the Assist target exactly as before, raised or not, from either source."""
  def run(source):
    r = ceiling_rig(mode, 50)
    out = []
    for step in range(4):
      offer(r, source, 45)
      r.sm['carControl'].cruiseControl.override = step == 1  # the driver's accelerator
      r.planner.scc.curve = SimpleNamespace(output_v_target=40 * MPH if step == 2 else 255., output_a_target=0.)  # a curve cap
      r.planner.scc.vision = SimpleNamespace(output_v_target=0. if step == 3 else 255., output_a_target=0.)  # a stop
      for _ in range(60):
        r.drive(DT_MDL, 45)
        out.append((r.planner.output_v_target, r.planner.output_a_target, r.planner.source, r.sla.state))
    r.doCleanups()
    return out
  with_camera, with_map = run('camera'), run('map')
  assert with_camera == with_map
  assert with_map[59][0] == pytest.approx((50 if mode == ALWAYS else 51.75) * MPH)
  assert with_map[150][0] == pytest.approx(40 * MPH) and with_map[-1][0] == 0.  # the curve cap and the stop win in every mode
  # the accelerator: the same Assist state on every frame as with the set speed as the ceiling
  assert [frame[3] for frame in with_map[60:120]] == [frame[3] for frame in run_always_override()]


def run_always_override():
  r = ceiling_rig(ALWAYS, 50)
  out = []
  for step in range(2):
    offer(r, 'map', 45)
    r.sm['carControl'].cruiseControl.override = step == 1
    for _ in range(60):
      r.drive(DT_MDL, 45)
      out.append((r.planner.output_v_target, r.planner.output_a_target, r.planner.source, r.sla.state))
  r.doCleanups()
  return out[60:]


@pytest.mark.parametrize('assist_mode', [Mode.off, Mode.information, Mode.warning])
def test_other_speed_limit_modes_are_bit_exact_in_every_ceiling_mode(assist_mode):
  def run(mode):
    r = ceiling_rig(mode, 50)
    r.sla.params.put('SpeedLimitMode', int(assist_mode))
    r.planner.resolver.frame = 0
    r.sla.update_params()
    map_limit(r, 45)
    camera(r, 45)
    out = [(r.drive(DT_MDL, 40), r.planner.output_v_target, r.planner.source, r.sla.state, r.sla.is_active) for _ in range(120)]
    r.doCleanups()
    return out
  always = run(ALWAYS)
  assert run(HIGHWAY) == always == run(NEVER)
  assert not always[-1][4] and always[-1][0][1] == pytest.approx(50)


def test_unsupported_cars_never_reach_the_setting():
  def run(mode):
    r = ceiling_rig(mode, 50)
    r.sla.rivpilot_supported = False
    map_limit(r, 45)
    out = [(r.drive(DT_MDL, 40), r.planner.output_v_target, r.planner.source, r.sla.state) for _ in range(120)]
    untouched = r.planner.set_speed_ceiling.frame == -1 and not r.planner.set_speed_ceiling.above_selection
    r.doCleanups()
    return out, untouched
  always, highway, never = run(ALWAYS), run(HIGHWAY), run(NEVER)
  assert always == highway == never and never[1]


def test_failure_is_contained_and_capped():
  r = ceiling_rig(NEVER, 50)
  map_limit(r, 45)
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75)
  with mock.patch.object(set_speed_ceiling.SetSpeedCeiling, 'allows', side_effect=RuntimeError('ceiling')), \
       mock.patch.object(set_speed_ceiling, 'log_exception') as logged:
    assert r.drive(STEP, 40)[1] == pytest.approx(50)
  assert logged.called and not r.planner.sla_update_faulted and not r.planner.set_speed_ceiling.above_selection
  assert applied(r) is not None and assist_safety.target_ceiling() == pytest.approx(VEHICLE_CEILING * MPH)
  r.doCleanups()


RAISE_CASES = [
  # limit, set speed, then per ceiling mode: (raise off, raise on with one source, raise on with camera and map agreeing)
  (75, 80, ((80, 80, 80), (80, 80, 80), (85, 80, 85))),  # the owner's truck: raise on, mode 0 -> 80
  (45, 50, ((50, 50, 50), (51.75, 50, 51.75), (51.75, 50, 51.75))),
  (65, 60, ((60, 60, 60), (60, 60, 60), (74.75, 60, 74.75))),
]


@pytest.mark.parametrize('limit,selection,by_mode', RAISE_CASES)
def test_ceiling_setting_governs_the_sign_confirmed_raise(limit, selection, by_mode):
  """The ceiling setting decides whether the target may exceed the set speed at all; the sign-confirmed raise setting
  only decides whether that needs the camera and the map to agree."""
  from .test_sla_sign_confirmed_raise import enable

  def final(mode, raise_on, source):
    r = ceiling_rig(mode, selection)
    enable(r, raise_on, ceiling=mode)
    map_limit(r, limit if source in ('map', 'agree') else 0)
    camera(r, limit if source in ('camera', 'agree') else 0)
    out = [r.drive(DT_MDL, 40)[1] for _ in range(HOLD_FRAMES + 40)]
    flags = (r.planner.set_speed_ceiling.above_selection, r.planner.sign_raise.above_selection, r.planner.sign_raise.active)
    r.doCleanups()
    return out, flags

  for mode, (off, one_source, agreeing) in zip(MODES, by_mode, strict=True):
    for source in ('camera', 'map', 'agree'):
      out, flags = final(mode, False, source)
      assert out[-1] == pytest.approx(off), (mode, source)
      assert flags == (off > selection, False, False)
    camera_only, map_only = final(mode, True, 'camera'), final(mode, True, 'map')
    assert camera_only == map_only and camera_only[0][-1] == pytest.approx(one_source), mode
    assert camera_only[1] == (False, False, False)
    out, flags = final(mode, True, 'agree')
    assert out[-1] == pytest.approx(agreeing), mode
    assert flags == (agreeing > selection, agreeing > selection, True)  # an agreement can be held without a raise
    assert max(out) <= max(agreeing, selection) + 1e-6


def test_always_caps_a_raise_already_above_the_set_speed():
  from .test_sla_sign_confirmed_raise import enable
  r = ceiling_rig(NEVER, 80)
  enable(r, True, ceiling=NEVER)
  map_limit(r, 75)
  camera(r, 75)
  assert r.drive(STEP, 70)[1] == pytest.approx(85) and r.planner.sign_raise.above_selection
  set_mode(r, ALWAYS)  # as after an update: the stored raise setting stays on, the ceiling is the default
  assert r.drive(DT_MDL, 70)[1] == pytest.approx(80)
  assert r.targets(200, 70) == [80] * 200 and r.planner.sign_raise.active and not r.planner.sign_raise.above_selection
  r.doCleanups()


# *** the setting: stored default, lock, screens ***

@pytest.mark.parametrize('mode,limit,selection', [(HIGHWAY, 45, 40), (NEVER, 65, 60), (NEVER, 45, 40)])
@pytest.mark.parametrize('clear', ['map-change', 'camera-disagrees', 'camera-fault', 'map-loss', 'disengage'])
def test_held_sign_confirmation_survives_the_camera_blank_and_every_clear_ends_it(mode, limit, selection, clear):
  """Raise on, ceiling 1 or 2: the target is above the set speed while a sign confirmation is in force. The camera
  blanks about 20 s after each sign, so the confirmation is held (existing rules, up to 8 km); each of its clears
  returns the target to the set speed, and only a new agreement goes above it again."""
  from .test_sla_sign_confirmed_raise import enable
  r = ceiling_rig(mode, selection)
  enable(r, True, ceiling=mode)
  sign_raise, raised = r.planner.sign_raise, limit * 1.15
  map_limit(r, limit)
  camera(r, limit)
  assert r.drive(STEP, 40)[1] == pytest.approx(raised) and sign_raise.active
  camera(r, 0)  # the camera shows no sign: held, no bounce to the set speed
  assert r.targets(800, 40) == [round(raised, 2)] * 800 and sign_raise.active and sign_raise.above_selection
  engaged = True
  if clear == 'map-change':
    map_limit(r, limit - 5)
  elif clear == 'camera-disagrees':
    camera(r, limit - 5)
  elif clear == 'camera-fault':
    camera(r, 0, fault=True)
  elif clear == 'map-loss':
    r.freeze()
  else:
    engaged = False
  after = [r.drive(DT_MDL, 40, engaged=engaged)[1] for _ in range(400)]
  assert max(after) <= selection + 1e-6, clear  # from the first frame of the clear
  assert not sign_raise.active and sign_raise.confirmed is None and not r.planner.set_speed_ceiling.above_selection
  if clear == 'map-loss':
    r.mapd_publishing = True
  map_limit(r, limit)  # the same limit again with no new sign: no agreement, so not above the set speed
  camera(r, 0)
  assert max(r.targets(400, 40)) <= selection + 1e-6 and not sign_raise.active
  camera(r, limit)  # a new sign agreeing with the map
  assert r.drive(STEP, 40)[1] == pytest.approx(raised) and sign_raise.active
  r.doCleanups()


UNREADABLE = ['exception', 'empty', 'missing', 'garbage', 'newline', 'word', 'unopenable']


@pytest.mark.parametrize('mode', [HIGHWAY, NEVER])
@pytest.mark.parametrize('stored', [False, True])
@pytest.mark.parametrize('how', UNREADABLE)
def test_unreadable_sign_confirmed_raise_setting_is_capped_until_it_reads(mode, stored, how):
  """A setting that cannot be read is not "off": off would let any qualified limit exceed the set speed. Production
  Params does not raise for an unreadable file: the C++ read returns an empty string, get_bool() turns that into
  False and get() into None. Each case here is what the planner then sees."""
  from .test_sla_sign_confirmed_raise import PARAM as RAISE_PARAM, enable
  r = ceiling_rig(mode, 40)
  enable(r, stored, ceiling=mode)
  map_limit(r, 45)
  camera(r, 45)
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75)  # readable: off needs a live limit, on a confirmation; both hold
  params, sign_raise, cap = r.sla.params, r.planner.sign_raise, r.planner.set_speed_ceiling
  path, real_get = Path(params.get_param_path(RAISE_PARAM)), params.get
  assert path.read_bytes() == (b'1' if stored else b'0')

  def get(key, *args, **kwargs):
    if key != RAISE_PARAM:
      return real_get(key, *args, **kwargs)
    if how == 'exception':
      raise OSError('params')
    if how in ('empty', 'missing', 'unopenable'):
      return None  # Params.get: the read gave an empty string
    return False  # Params.get: bytes that are not "1"

  if how == 'empty':
    path.write_bytes(b'')
  elif how == 'missing':
    path.unlink()
  elif how == 'unopenable':
    path.unlink()
    path.mkdir()  # opening it fails whoever runs the test
  elif how != 'exception':
    path.write_bytes({'garbage': b'\x00\xff', 'newline': b'0\n', 'word': b'false'}[how])
  with mock.patch.object(params, 'get', side_effect=get), mock.patch.object(params, 'get_bool', return_value=False):
    sign_raise.frame = -1  # the next periodic read tells nothing
    out = r.targets(200, 40)
    assert out == [40] * 200 and not sign_raise.setting_known and not sign_raise.enabled
    assert not cap.above_selection and not sign_raise.above_selection and cap.mode == mode
  assert not sign_raise.setting_known and r.drive(DT_MDL, 40)[1] == pytest.approx(40)  # until a read succeeds
  if how == 'unopenable':
    path.rmdir()
  enable(r, stored, ceiling=mode)  # stored again, readable
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75) and sign_raise.setting_known and sign_raise.enabled == stored
  r.doCleanups()


class FileParams:
  """The production read path, line for line, over a real folder (the compiled store is not built on a development
  host). util.cc read_file: a file that cannot be opened gives an empty string. params.cc get: that string, passed
  through. params.h getBool: it compared with "1". params.py get: an empty value is None, a BOOL is value == b"1"."""

  def __init__(self, folder):
    self.folder = Path(folder)

  def get_param_path(self, key=''):
    return str(self.folder / key)

  def read_file(self, key):
    try:
      return Path(self.get_param_path(key)).read_bytes()
    except OSError:
      return b''

  def get_bool(self, key, block=False):
    return self.read_file(key) == b'1'

  def get(self, key, block=False, return_default=False):
    value = self.read_file(key)
    return None if value == b'' else value == b'1'


@pytest.mark.parametrize('content,expected', [(b'1', True), (b'0', False), (b'', None), (None, None), ('unopenable', None),
                                              (b'0\n', None), (b'1\n', None), (b'false', None), (b'true', None), (b'\x00', None),
                                              (b' ', None), (b'00', None), (b'10', None)])
def test_stored_setting_on_the_production_read_path(content, expected, tmp_path):
  """Only the exact stored bytes "1" and "0" are a setting. get_bool() calls every other case off, which is the trap
  stored_setting exists for: empty, missing and unopenable files read as "" in production, not as an exception."""
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import PARAM as RAISE_PARAM, SignConfirmedRaise, stored_setting
  params = FileParams(tmp_path)
  path = Path(params.get_param_path(RAISE_PARAM))
  if content == 'unopenable':
    path.mkdir()
  elif content is not None:
    path.write_bytes(content)
  assert stored_setting(params) is expected
  assert params.get_bool(RAISE_PARAM) is (expected is True)  # what the old read saw
  state = SignConfirmedRaise()
  state.enabled = state.setting_known = True  # a value read earlier does not outlive a read that tells nothing
  state.frame = -1
  state.read_params(params)
  assert (state.setting_known, state.enabled) == (expected is not None, expected is True)


def test_an_off_that_cannot_be_confirmed_from_the_stored_bytes_is_unknown(tmp_path):
  """The value read as not-on and then the file cannot be opened (it went between the two reads): not an off."""
  from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.sign_confirmed_raise import PARAM as RAISE_PARAM, stored_setting
  params = FileParams(tmp_path)
  Path(params.get_param_path(RAISE_PARAM)).write_bytes(b'0')
  assert stored_setting(params) is False
  with mock.patch.object(params, 'get', return_value=False):  # the first read saw bytes that are not "1"
    with mock.patch.object(params, 'get_param_path', return_value=str(tmp_path / 'gone')):
      assert stored_setting(params) is None
    with mock.patch.object(params, 'get_param_path', side_effect=OSError('params')):
      assert stored_setting(params) is None


def test_missing_sign_confirmed_raise_setting_is_capped():
  """Missing and unreadable cannot be told apart, so a missing key is capped too. The manager writes every key's
  default at start, so this is not a state a running system is in."""
  r = make_rig(map_mph=0, selection=40)
  r.sla.params.put(PARAM, NEVER)
  r.planner.set_speed_ceiling.frame = r.planner.sign_raise.frame = -1
  map_limit(r, 45)
  assert r.sla.params.get('SpeedLimitSignConfirmedRaise') is None
  assert r.targets(200, 40)[-1] == 40 and not r.planner.sign_raise.setting_known
  store(r, False)
  r.planner.sign_raise.frame = -1
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75)
  r.doCleanups()


def test_setting_unread_at_start_is_capped():
  cap, sign_raise = set_speed_ceiling.SetSpeedCeiling(), SimpleNamespace(setting_known=False, enabled=False, above_selection=True)
  cap.mode, cap.frame = NEVER, 0  # no periodic read on this call
  fresh = SimpleNamespace(faulted=False, applied=(2, 45 * MPH), deadline=None, last_target=51.75 * MPH, hold_released=False)
  sla = SimpleNamespace(is_active=True, params=MemoryParams({}))
  assert cap.apply(None, fresh, sla, True, 40 * MPH, 40 * MPH, 40 * MPH, sign_raise) == pytest.approx(40 * MPH)
  assert not cap.above_selection and not sign_raise.above_selection
  sign_raise.setting_known = True
  assert cap.apply(None, fresh, sla, True, 40 * MPH, 40 * MPH, 40 * MPH, sign_raise) == pytest.approx(51.75 * MPH)


def test_unreadable_ceiling_setting_is_always_until_it_reads():
  r = ceiling_rig(NEVER, 40)
  map_limit(r, 45)
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75)
  cap = r.planner.set_speed_ceiling
  with mock.patch.object(set_speed_ceiling, 'read_mode', side_effect=OSError('params')), mock.patch.object(set_speed_ceiling, 'log_exception'):
    cap.frame = -1
    assert r.targets(200, 40) == [40] * 200 and cap.mode == ALWAYS  # not the stale Never between failed reads
  assert r.drive(DT_MDL, 40)[1] == pytest.approx(40)
  cap.frame = -1
  assert r.drive(STEP, 40)[1] == pytest.approx(51.75) and cap.mode == NEVER
  r.doCleanups()


KPH = 1 / 3.6


@pytest.mark.parametrize('limit,highway', [
  (100 * KPH, False), (104 * KPH, False), (105 * KPH, True), (110 * KPH, True),  # whole km/h limits around 65 mph (104.6 km/h)
  (64 * MPH, False), (65 * MPH, True), (66 * MPH, True),
  (65 * MPH - 0.04, True), (65 * MPH - 0.06, False),  # the 0.05 m/s unit-rounding tolerance under the threshold
])
@pytest.mark.parametrize('source', ['camera', 'map'])
def test_highway_threshold_in_both_units(limit, highway, source):
  r = ceiling_rig(HIGHWAY, 50)
  map_limit(r, 1)
  camera(r, 1)
  if source == 'map':
    r.sm['liveMapDataSP'].speedLimit = limit
    camera(r, 0)
  else:
    r.sm['carStateSP'].rivianCameraLimit = limit
    map_limit(r, 0)
  target = r.drive(STEP, 40)[1] * MPH
  assert r.planner.fresh_limit.applied[1] == pytest.approx(limit, abs=1e-4)
  assert target == pytest.approx(50 * MPH if highway else limit * 1.15, abs=1e-3)
  assert r.planner.set_speed_ceiling.above_selection == (not highway)
  assert set_speed_ceiling.TOLERANCE == 0.05 and set_speed_ceiling.HIGHWAY_LIMIT == pytest.approx(65 * MPH)
  r.doCleanups()


def real_mici_selector(stored, options):
  """The real BigMultiParamToggle constructor and value loader over a recording base widget."""
  import ast
  from collections.abc import Callable
  from typing import Union
  tree = ast.parse((ROOT / 'openpilot/selfdrive/ui/mici/widgets/button.py').read_text())
  node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'BigMultiParamToggle')

  class BigMultiToggle:
    def __init__(self, text, options, toggle_callback=None, select_callback=None, *, description='', description_icon=None):
      self._options, self.value = options, None

    def set_value(self, value):
      assert value in self._options
      self.value = value

  namespace = {'BigMultiToggle': BigMultiToggle, 'Params': lambda: SimpleNamespace(get=lambda key: stored), 'Callable': Callable,
               'Union': Union, 'rl': SimpleNamespace(Texture=object), 'MousePos': object}
  exec(compile(ast.Module(body=[node], type_ignores=[]), 'button.py', 'exec'), namespace)
  return namespace['BigMultiParamToggle']('set speed ceiling', PARAM, options)


@pytest.mark.parametrize('stored,shown', [(0, 'always'), (1, 'highways'), (2, 'never'), (None, 'always'), (3, 'always'), (99, 'always'),
                                          (-1, 'always'), (True, 'always'), ('2', 'always'), (1.5, 'always')])
def test_mici_selector_is_built_with_an_invalid_stored_value(stored, shown):
  assert real_mici_selector(stored, ['always', 'highways', 'never']).value == shown
  # the layout builds the selector with exactly these options, and mirrors the stored value the same way afterwards
  layout = load_mici_driving(mici_state(MemoryParams({'SpeedLimitMode': 3})))
  assert layout._set_speed_ceiling.args[1:3] == (PARAM, ['always', 'highways', 'never'])


def test_setting_is_new_so_every_install_starts_on_always():
  # No build before this one stored the key, so an existing device reads the params default (0, Always) like a new one.
  # The one-time Rivian initialization does not write it and is not re-run for it.
  cp = SimpleNamespace(brand='rivian', openpilotLongitudinalControl=True, pcmCruise=True)
  sp = SimpleNamespace(pcmCruiseSpeed=True)
  assert PARAM not in rivpilot_defaults.migration_values({}, cp, sp)
  assert rivpilot_defaults.migration_values({'RivPilotDefaultsVersion': b'4'}, cp, sp) == {}
  assert rivpilot_defaults.VERSION == 4
  assert _key_table()[PARAM.encode()] == ('INT', b'0')


def test_setting_is_locked_while_driving_and_on_every_settings_surface():
  assert PARAM in onroad_lock.ONROAD_LOCKED_PARAMS
  item = next(i for i in sla_items() if i['key'] == PARAM)
  assert item['widget'] == 'multiple_button' and item['enablement'] == [{'type': 'offroad_only'}]
  assert [(o['value'], o['label']) for o in item['options']] == [(0, 'Always'), (1, 'Highways'), (2, 'Never')]
  assert PARAM in json.dumps(json.loads(SCHEMA.read_text()))
  # comma four
  layout = load_mici_driving(mici_state(MemoryParams({'SpeedLimitMode': 3, PARAM: 2})))
  selector = layout._set_speed_ceiling
  assert selector.args[:3] == ('set speed ceiling', PARAM, ['always', 'highways', 'never'])
  assert layout.widgets.index(selector) == layout.widgets.index(layout._sign_confirmed_raise_toggle) + 1
  # comma 3X
  panel = load_panel(SimpleNamespace(params=MemoryParams({'SpeedLimitMode': 3, 'SpeedLimitOffsetType': 0}), CP=None, CP_SP=None,
                                     is_offroad=lambda: False))
  panel._update_state()
  panel._set_speed_ceiling.action_item.set_enabled.assert_called_once_with(False)
