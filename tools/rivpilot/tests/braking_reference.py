"""Hash-pinned pre-preservation methods; no git dependency in gate copies."""
import hashlib
import inspect
import textwrap
import types

from . import host_env  # noqa: F401
from openpilot.selfdrive.controls.lib import accel_boost
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed  # noqa: F401
from openpilot.selfdrive.controls.lib import longitudinal_planner as planner

CAP = """    # Preserve braking beyond the recovery dither band after all adjustments,
    # before the minimum with cruise/MPC. Keep recovery and easing inside the band.
    raw_model_accel = sm['modelV2'].action.desiredAcceleration
    if raw_model_accel < SPEED_RECOVERY_BRAKE_ACCEL:
      output_a_target_e2e = min(raw_model_accel, output_a_target_e2e)
"""
STOCK_CAP = """  # Combined's continuous OFF ceiling also feeds retained lead braking.
  if sm['modelV2'].action.desiredAcceleration < SPEED_RECOVERY_BRAKE_ACCEL:
    stock_model = min(sm['modelV2'].action.desiredAcceleration, stock_model)

"""


def base_update_source():
  source = textwrap.dedent(inspect.getsource(planner.LongitudinalPlanner.update)).rstrip()
  source = source.replace(CAP, '').replace(STOCK_CAP, '')
  assert hashlib.sha256(source.encode()).hexdigest() == '5e4c785e3e407634db07edbdc481e05edaaa87bd997afc94034a017b665e0981'
  return source


def baseline_update():
  namespace = {}
  exec(compile(base_update_source(), '<cc791d7044-update>', 'exec'), vars(planner), namespace)
  return namespace['update']


def baseline_boost():
  source = textwrap.dedent(inspect.getsource(accel_boost.AccelBoost.update)).rstrip()
  source = source.replace('(self.bias_filter.x if output_a_target_e2e >= 0. else 0.)', 'self.bias_filter.x')
  assert hashlib.sha256(source.encode()).hexdigest() == '8be0600ffa9d0e15b6473e766f07ccda385c5ad92a0e086398ea1390b815e824'
  namespace = {}
  exec(compile(source, '<cc791d7044-boost>', 'exec'), vars(accel_boost), namespace)
  return namespace['update']


def use_baseline_boost(p):
  for boost in (p.accel_boost, p.combined_stock_boost):
    boost.update = types.MethodType(baseline_boost(), boost)


def same_state_planner(p):
  """Fork a deterministic fixture frame, including prior negative-action history.

  The fixture's map has no worker. Give its copied synchronization primitives
  independent state; no sockets, native solvers or live maps are cloned here.
  """
  from copy import deepcopy
  import threading
  m = p.combined_speed.map
  assert m._thread is None
  memo = {id(m._lock): threading.Lock()}
  for event in (m._wake, m._stop):
    replacement = threading.Event()
    if event.is_set():
      replacement.set()
    memo[id(event)] = replacement
  return deepcopy(p, memo)
