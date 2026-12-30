import ast
import math
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import asdict
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from openpilot import jetlink_adapter
from openpilot.cereal import custom, log
from openpilot.common.params import Params, ParamKeyType
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.common.realtime import DT_MDL

ROOT = Path(__file__).resolve().parents[4]
MODELDS = (ROOT / 'openpilot/selfdrive/modeld/modeld.py', ROOT / 'openpilot/sunnypilot/modeld_v2/modeld.py')
HOOKS = ('should_run', 'status', 'reason', 'prepare', 'attach', 'handed_over', 'state', 'shutdown_step', 'runtime', 'swap_events')


class TestJetlink(unittest.TestCase):
  def setUp(self):
    # Mirror launch_chffrplus.sh without requiring a machine-wide install or touching the device's params.
    self.enterContext(patch.object(sys, 'path', [str(ROOT / 'jetlink_repo'), *sys.path]))
    root = self.enterContext(tempfile.TemporaryDirectory())
    self.enterContext(patch.dict(os.environ, PARAMS_ROOT=root))
    prefix = self.enterContext(OpenpilotPrefix())
    self.params = Params()
    self.setting = Path(root) / prefix.prefix / 'JetlinkLink'
    jetlink_adapter.hooks.cache_clear()
    self.addCleanup(jetlink_adapter.hooks.cache_clear)
    self.testing = import_module('jetlink.openpilot.testing')
    self.stock = import_module('jetlink.openpilot.stock').Stock

  def test_adapter(self):
    heavy = ('openpilot.common.params', 'openpilot.common.swaglog', 'openpilot.cereal')
    self.assertEqual(self.testing.check_adapter(jetlink_adapter, heavy=heavy), [])
    config = jetlink_adapter.owner_config()
    self.assertEqual(config.adapter, jetlink_adapter.__name__)
    self.assertEqual(config.params_dir, self.setting.parent)
    assert str(ROOT / 'jetlink_repo') in config.env['PYTHONPATH'].split(os.pathsep)
    subprocess.run([sys.executable, '-m', config.adapter], cwd=config.cwd, env={**os.environ, **config.env}, check=True, timeout=10)

  def test_params(self):
    types = {'JetlinkLink': 'INT', 'IsOffroad': 'BOOL', 'JetlinkProgress': 'JSON', 'JetlinkSpec': 'JSON',
             'JetlinkChargePhone': 'BOOL', 'JetlinkFetch': 'JSON'}
    self.assertEqual({key for key in asdict(self.stock.KEYS).values() if key}, set(types))
    header = (ROOT / 'openpilot/common/params_keys.h').read_text()
    assert '{"JetlinkLink", {PERSISTENT | BACKUP, INT, "0"}}' in header
    assert '{"JetlinkFetch", {CLEAR_ON_MANAGER_START, JSON}}' in header
    self.assertEqual(self.params.get_default_value('JetlinkLink'), 0)
    for key, kind in (types | {'Offroad_JetlinkUnavailable': 'JSON'}).items():
      self.assertEqual(self.params.get_type(key), ParamKeyType[kind], key)

  def test_link_and_manager(self):
    from openpilot.system.manager.process_config import managed_processes
    process = managed_processes[jetlink_adapter.OWNER]
    self.assertFalse(jetlink_adapter.link_on())
    self.assertFalse(process.should_run(False, self.params, None))
    with patch.object(self.stock, 'chestnut_present', return_value=False):
      for value, on in (('0', False), ('1', True), ('2', True), ('invalid', False)):
        self.setting.write_text(value)
        self.assertEqual(jetlink_adapter.link_on(), on)
        for started in (True, False):
          self.assertEqual(process.should_run(started, self.params, None), on)

  def test_owner_starts_only_when_enabled(self):
    with patch('jetlink.openpilot.owner.main') as run:
      jetlink_adapter.main()
      run.assert_not_called()
      self.setting.write_text('1')
      jetlink_adapter.main()
      run.assert_called_once_with(jetlink_adapter.owner_config())

  def test_offroad_only(self):
    from openpilot.sunnypilot.sunnylink.parked_only import schema_rules
    rules = schema_rules()
    assert rules is not None
    assert 'JetlinkLink' in rules

  def test_missing_package(self):
    with patch.dict(sys.modules, {'jetlink.openpilot.hooks': None}):
      fallback = jetlink_adapter.hooks()
    self.assertIsInstance(fallback, jetlink_adapter._NoJetlink)
    self.assertEqual(self.testing.check_fallback(fallback, HOOKS, link_on=jetlink_adapter.link_on), [])
    self.setting.write_text('1')
    assert 'missing' in fallback.reason()
    self.assertFalse(jetlink_adapter.should_run(True, None, None))

  def test_incompatible_api(self):
    with patch.object(jetlink_adapter, 'API', -1):
      fallback = jetlink_adapter.hooks()
    self.assertIsInstance(fallback, import_module('jetlink.openpilot.hooks').Off)
    self.assertEqual(self.testing.check_fallback(fallback, HOOKS, link_on=jetlink_adapter.link_on), [])

  def test_runtime_failure(self):
    self.setting.write_text('1')
    with patch.object(jetlink_adapter, 'adapter', side_effect=RuntimeError('bind failed')):
      hooks = jetlink_adapter.hooks()
      # selfdrived passes no explicit state. Without runtime data it must see no swap.
      tracker = hooks.swap_events(0.01)
      self.assertFalse(any(tracker.update(True, True, True)))
      self.assertFalse(tracker.settling)
      with patch('jetlink.openpilot.hooks.SwapEvents', side_effect=RuntimeError('tracker failed')):
        self.assertEqual(self.testing.check_fallback(hooks, HOOKS, link_on=jetlink_adapter.link_on), [])
      assert 'bind failed' in hooks.reason()

  def test_attach_failure_keeps_local_model(self):
    self.setting.write_text('1')
    link = Mock()
    link.prepare.return_value = True
    link.attach.side_effect = RuntimeError('attach failed')
    with patch('jetlink.openpilot.hooks.bind', return_value=link):
      hooks = jetlink_adapter.hooks()
      self.assertFalse(hooks.prepare(True))  # A real Chestnut takes precedence.
      self.assertTrue(hooks.prepare(False))
      local = object()
      self.assertIs(hooks.attach(local, local, 1344, 760), local)
      link.attach.assert_called_once_with(local, 1344, 760)

  def test_modeld_seams_and_action_t(self):
    for path in MODELDS:
      self.assertEqual(self.testing.check_seam(path), [])
      main = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'main')
      inputs = [n.value for n in ast.walk(main) if isinstance(n, ast.AnnAssign | ast.Assign) and isinstance(n.value, ast.Dict)
                and any(isinstance(t, ast.Name) and t.id == 'inputs' for t in ([n.target] if isinstance(n, ast.AnnAssign) else n.targets))]
      self.assertEqual(len(inputs), 1)
      assert 'action_t' in [k.value for k in inputs[0].keys if isinstance(k, ast.Constant)], path

  def test_long_delay_follows_active_model_each_frame(self):
    tree = ast.parse(MODELDS[1].read_text())
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
    frame_loop = next(n for n in reversed(main.body) if isinstance(n, ast.While))
    assignments = {ast.unparse(n.targets[0]): n for n in frame_loop.body if isinstance(n, ast.Assign)}
    assert 'long_delay' in assignments
    delay = assignments['long_delay']
    assert ast.unparse(delay.value) == 'CP.longitudinalActuatorDelay + model.LONG_SMOOTH_SECONDS'
    assert delay.lineno < assignments['long_action_t'].lineno

  def test_cable_is_not_a_chestnut(self):
    for path in MODELDS:
      guard = path.read_text().split('CHESTNUT = ', 1)[1].split('if CHESTNUT:', 1)[0]
      assert 'chestnut_present() or (cable_connected()' in guard
      assert 'and not jetlink_adapter.link_on()' in guard
    src = (ROOT / 'openpilot/selfdrive/ui/ui_state.py').read_text()
    guard = src.split('self.chestnut_present = self.sm["deviceState"].chestnutPresent', 1)[1].split('\n\n', 1)[0]
    assert 'and not jetlink_adapter.link_on()' in guard

  def test_mads_counts_as_in_control(self):
    adapter = jetlink_adapter.adapter()
    sm = {'carControl': SimpleNamespace(enabled=False, latActive=False, longActive=False),
          'selfdriveState': SimpleNamespace(enabled=False, active=False),
          'selfdriveStateSP': SimpleNamespace(mads=SimpleNamespace(enabled=False))}
    assert 'selfdriveStateSP' in adapter.IN_CONTROL_SERVICES
    self.assertFalse(adapter.engaged(sm))
    sm['selfdriveStateSP'].mads.enabled = True
    self.assertTrue(adapter.engaged(sm))
    sm['selfdriveStateSP'].mads.enabled = False
    sm['carControl'].latActive = True
    self.assertTrue(adapter.engaged(sm))

  def test_swap_warning(self):
    from openpilot.sunnypilot.selfdrive.selfdrived.events import EVENTS_SP, ET
    names = custom.OnroadEventSP.EventName.schema.enumerants
    self.assertEqual(names['jetlinkLost'], 26)
    self.assertEqual(len(set(names.values())), len(names))
    self.assertEqual(set(EVENTS_SP[names['jetlinkLost']]), {ET.WARNING})
    tracker = jetlink_adapter.hooks().swap_events(0.01)
    self.assertTrue(tracker.update(True, True, False, state='running').no_entry)
    self.assertTrue(tracker.update(True, False, True, state='retrying').link_lost)

  def test_blendful_before_smoothing(self):
    action = jetlink_adapter.adapter().model_face().get_action_from_model
    prev = log.ModelDataV2.Action(desiredCurvature=0.001, desiredAcceleration=0.2)
    args = ({'action': np.array([[0.2, 0.5]], dtype=np.float32)}, prev, 0.2, 0.3, 10.)
    expected = self.stock().action_function()(*args, 0.)
    plain = action(*args, 0., None)
    self.assertEqual(plain.desiredCurvature, expected.desiredCurvature)
    self.assertEqual(plain.desiredAcceleration, expected.desiredAcceleration)

    def blendful(raw):
      self.assertAlmostEqual(raw, 0.002)
      return 0.0005

    nudged = action(*args, 0., blendful)
    self.assertAlmostEqual(nudged.desiredCurvature, 0.0025)
    self.assertEqual(nudged.desiredAcceleration, expected.desiredAcceleration)
    smoothed = action(*args, 0.5, blendful)
    self.assertAlmostEqual(smoothed.desiredCurvature, 0.0025 - 0.0015 * math.exp(-DT_MDL / 0.5))

  def test_blendful_updates_at_standstill_before_curvature_hold(self):
    action = jetlink_adapter.adapter().action_function()
    prev = log.ModelDataV2.Action(desiredCurvature=0.001)
    blendful = Mock(return_value=0.0005)
    held = action({'action': np.array([[0.125, 0.]])}, prev, 0.2, 0.3, 0., 0.4, blendful)
    blendful.assert_called_once_with(0.02)
    self.assertEqual(held.desiredCurvature, prev.desiredCurvature)
