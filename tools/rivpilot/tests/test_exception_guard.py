"""Inventory fork-owned broad handlers and exercise their failure paths without IPC."""
import ast
import builtins
import re
import runpy
import subprocess
import sys
from collections import Counter
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest

from .host_env import ROOT, MemoryParams
from openpilot.common import rivpilot_build, version
from openpilot.selfdrive.car import card
from openpilot.sunnypilot import exception_guard
from openpilot.sunnypilot.mapd import control_map_manager as maps
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import CombinedSpeedControl
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import shadow, sign_confirmed_raise

# AdventurePilot merge base. Pin it so the gate needs no network or upcoming/dev remote in CI.
BASE = "9cc2eac2fe0606121834077618ad07de7eb7af32"
UI = "openpilot/selfdrive/ui/sunnypilot/"
CARD = "openpilot/selfdrive/car/card.py"
MAP = "openpilot/sunnypilot/mapd/control_map_manager.py"
HUD = UI + "mici/onroad/hud_renderer.py"
GUARD = "openpilot.sunnypilot.exception_guard"
# Match the function AND fallback, including multiplicity, so a second silent handler there also fails.
SILENT = [
  # A failing logger cannot safely log its own failure.
  ("openpilot/common/version.py", "is_rivpilot_prebuilt", "pass"),
  ("openpilot/common/rivpilot_build.py", "get_build_number", "pass"),
  (HUD, "_log_hud_exception", "pass"),
  (CARD, "_read_rivian_tsr_params", "pass"),
  (CARD, "_update_rivian_tsr", "pass"),
  ("openpilot/selfdrive/car/helpers.py", "_warn_unknown_field", "pass"),
  ("openpilot/sunnypilot/exception_guard.py", "log_exception", "pass"),
  ("openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/shadow.py", "report_fault", "pass"),
  # A logger cannot report its own failure. After reporting a tick failure, repair and status are independent best efforts.
  (MAP, "log_map_error", "contextlib.suppress(Exception)", ("cloudlog.event", "log_exception", "type")),
  (MAP, "tick", "contextlib.suppress(Exception)", ("self.attempts.block_unreadable",)),
  (MAP, "tick", "contextlib.suppress(Exception)", ("self.publish_status",)),
  # Older planner messages routinely lack these optional fields.
  (UI + "onroad/set_speed_target.py", "_field", "return default"),
  *((UI + "onroad/model_speed_button.py", name, "return False")
    for name in ("model_has_speed", "model_refused", "model_map_warning", "model_map_unknown")),
  # The independent watchdog must kill before doing diagnostic I/O.
  ("tools/rivpilot/detector/parked_watchdog.py", "_offroad_ok", "return False"),
]


def fork_changes():
  # The gate's self-test copies omit .git and symlink pyproject.toml back to the checkout.
  checkout = (ROOT / "pyproject.toml").resolve().parent

  def git(*args):
    return subprocess.check_output(["git", *args, "--", "*.py"], cwd=checkout, text=True).splitlines()

  changed: dict[str, set[int] | range] = {}
  for line in git("diff", "--no-color", "--no-ext-diff", "-U0", "-G", "except|suppress", BASE):
    if line.startswith("+++ b/"):
      path = line[6:]
      changed[path] = lines = set()
    elif match := re.match(r"^@@ .*? \+(\d+)(?:,(\d+))? @@", line):
      start, size = int(match[1]), int(match[2] or 1)
      lines.update(range(start, start + size))
  for path in git("ls-files", "--others", "--exclude-standard"):
    changed[path] = range(1, sys.maxsize)
  return changed


# Only literal, known specific exception classes are narrow. Aliases, calls, subscripts and
# unrecognized names need review, even when the spelling does not contain "Exception".
NARROW = {name for name, obj in vars(builtins).items()
          if isinstance(obj, type) and issubclass(obj, BaseException) and obj not in (Exception, BaseException)}
NARROW.update({"capnp.KjException", "configparser.Error", "json.JSONDecodeError", "sqlite3.Error", "subprocess.CalledProcessError",
               "subprocess.TimeoutExpired", "zstandard.ZstdError", "ZoneInfoNotFoundError"})


def broad(target, narrow):
  if isinstance(target, ast.Tuple):
    return any(broad(item, narrow) for item in target.elts)
  return target is None or ast.unparse(target) not in narrow


def guarded_log(path, stmt):
  # Match only the lazy import, direct call and containment used by card and the metadata readers.
  if path not in (CARD, "openpilot/common/version.py", "openpilot/common/rivpilot_build.py"):
    return False
  if not isinstance(stmt, ast.Try) or len(stmt.body) != 2 or stmt.orelse or stmt.finalbody or len(stmt.handlers) != 1:
    return False
  load, call = stmt.body
  return (ast.unparse(load) == f"from {GUARD} import log_exception" and
          isinstance(call, ast.Expr) and isinstance(call.value, ast.Call) and ast.unparse(call.value.func) == "log_exception" and
          len(call.value.args) == 2 and not call.value.keywords and isinstance(call.value.args[0], ast.Name) and
          isinstance(call.value.args[1], ast.Constant) and isinstance(call.value.args[1].value, str) and
          ast.unparse(stmt.handlers[0]) == "except Exception:\n    pass")


def reports(path, function, handler):
  reporters = {"cloudlog.event", "cloudlog.exception", "log_exception", "log_map_error", "report_fault"}
  if path == HUD:
    reporters.add("self._log_hud_exception")
  if path == "tools/rivpilot/detector/on_device_benchmark.py":
    reporters.update({"self._trip", "write"})
  if path == "tools/rivpilot/detector/tinygrad_check.py":
    reporters.add("result.update")
  for stmt in handler.body:
    if isinstance(stmt, ast.Raise) or guarded_log(path, stmt):
      return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call) and ast.unparse(stmt.value.func) in reporters:
      return True
    # Only this pre-existing conditional diagnostic counts. Do not descend into arbitrary branches.
    if path == CARD and function == "_update_rivian_tsr" and ast.unparse(stmt) == (
        "if now - self.last_rivian_tsr_error >= 10.0:\n    self.last_rivian_tsr_error = now\n"
        + "    cloudlog.exception('Rivian camera display observer failed closed')"):
      return True
  return False


def silent_sites(path, source, added):
  tree = ast.parse(source, filename=path)
  functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
  declared = {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
  rebound = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
  narrow = (NARROW | declared) - rebound - {"Exception", "BaseException"}
  for node in ast.walk(tree):
    if not isinstance(node, (ast.ExceptHandler, ast.With, ast.AsyncWith)):
      continue
    function = next((f.name for f in reversed(functions) if f.lineno < node.lineno <= (f.end_lineno or 0)), "")
    if isinstance(node, (ast.With, ast.AsyncWith)):
      for item in node.items:
        expr = item.context_expr
        if isinstance(expr, ast.Call) and expr.lineno in added and ast.unparse(expr.func) in ("contextlib.suppress", "suppress") and \
           any(broad(arg, narrow) for arg in expr.args):
          calls = tuple(sorted(ast.unparse(n.func) for stmt in node.body for n in ast.walk(stmt) if isinstance(n, ast.Call)))
          yield path, function, ast.unparse(expr), calls
      continue
    if node.lineno not in added or not broad(node.type, narrow) or reports(path, function, node):
      continue
    body = "\n".join(map(ast.unparse, node.body))
    # Propagated to observe(), the child trip handler, or the teardown recorder's unconditional write.
    if (path, function, body) in {("tools/rivpilot/osm/attempts.py", "load_session", "self.session_error = exc"),
                                  ("tools/rivpilot/detector/on_device_benchmark.py", "failure", "return str(exc)")}:
      continue
    if path == "tools/rivpilot/gate_runner.py" and function == "record" and body.startswith("line = ") and "interpreter teardown" in body:
      continue
    # A bare catch, alias or BaseException must not inherit a reviewed Exception-only exemption.
    if not isinstance(node.type, ast.Name) or node.type.id != "Exception":
      body = ast.unparse(node)
    yield path, function, body


def test_no_unreviewed_silent_handlers():
  silent = Counter(site for path, added in fork_changes().items() for site in silent_sites(path, (ROOT / path).read_bytes(), added))
  assert silent == Counter(SILENT)


@pytest.mark.parametrize("clause", [
  "except: pass",
  "except BaseException: pass",
  "except E: pass",
  "except resolve(): pass",
  "except Exception:\n    if False: cloudlog.exception('dead')",
  "except Exception:\n    try: log_exception(self, 'unguarded import')\n    except OSError: pass",
], ids=["bare", "base", "alias", "dynamic", "dead-log", "wrong-try"])
def test_silent_handler_mutations(clause):
  source = f"E = Exception\ndef _update_rivian_tsr(self):\n  try: read()\n  {clause}\n"
  assert list(silent_sites(CARD, source, range(1, 10)))


@pytest.mark.parametrize("target", ["Exception", "BaseException"])
def test_suppression_mutations(target):
  source = f"with contextlib.suppress({target}):\n  read()"
  assert list(silent_sites(MAP, source, {1}))


def failing_card():
  owner: Any = card.Car.__new__(card.Car)
  owner.params = MemoryParams({"SpeedLimitOffsetType": 2, "SpeedLimitValueOffset": -5})
  owner.params.get_bool = Mock(side_effect=RuntimeError("personality"))
  owner.rivian_tsr = Mock()
  owner.sm = Mock(alive={"longitudinalPlanSP": False})
  owner.sm.__getitem__ = Mock(return_value=Mock())
  owner.is_metric = False
  return owner


@pytest.mark.parametrize("failure", ["none", "sink", "guard", "import"])
def test_card_keeps_stored_offset(failure):
  owner = failing_card()
  with patch.object(exception_guard, "time") as clock, patch.object(exception_guard.cloudlog, "exception") as sink, \
       patch.object(exception_guard, "log_exception", wraps=exception_guard.log_exception) as guard, \
       patch.object(card, "effective_offset_value", side_effect=RuntimeError("offset")), patch.object(card, "publish_shadow") as publish, \
       patch.dict(sys.modules, {"openpilot.sunnypilot.exception_guard": None} if failure == "import" else {}):
    if failure == "sink":
      sink.side_effect = RuntimeError("unavailable")
    if failure == "guard":
      guard.side_effect = RuntimeError("broken guard")
    for index, now in enumerate((10., 10.01, 39.99, 40.), 1):
      clock.monotonic.return_value = now
      owner._read_rivian_tsr_params()
      assert owner.rivian_tsr_offset == (2, -5, None)
      owner._update_rivian_tsr(SimpleNamespace(vCruiseCluster=72.), SimpleNamespace(), [])
      assert publish.call_count == index and publish.call_args.args[5] == -5
      owner.rivian_tsr.reset.assert_not_called()
      assert guard.call_count == (0 if failure == "import" else 2 * index)
      assert sink.call_count == (0 if failure in ("guard", "import") else 2 if now < 40. else 4)


def test_controls_logger_failure_and_rate_limit():
  control = CombinedSpeedControl.__new__(CombinedSpeedControl)
  control.params = Mock()
  control.params.get_bool.side_effect = ValueError("unreadable")
  with patch.object(exception_guard, "time") as clock, patch.object(exception_guard.cloudlog, "exception", side_effect=OSError) as sink:
    for now, count in ((10., 1), (39.99, 1), (40., 2)):
      clock.monotonic.return_value = now
      assert control._read() is False
      assert sink.call_count == count
    control.params.get_bool.side_effect = RuntimeError("different type")
    assert control._read() is False
    assert sink.call_count == 3
    clock.monotonic.side_effect = RuntimeError("clock")
    assert control._read() is False


def test_camera_inhibition_survives_logging_failure():
  sign = sign_confirmed_raise.SignConfirmedRaise()
  sign.active = True
  with patch.object(sign_confirmed_raise, "camera_reading", side_effect=RuntimeError), \
       patch.object(exception_guard.cloudlog, "exception", side_effect=OSError) as sink:
    sign._fail_closed({}, 1.)
    assert sign.inhibit == 0. and not sign.active
    sink.assert_called_once()


def test_shadow_reports_both_failures_independently():
  planner = SimpleNamespace()
  with patch.object(exception_guard.cloudlog, "exception", side_effect=OSError) as sink:
    for _ in range(2):
      shadow.publish(planner, object())  # rejects both the sample and its fault marker
    assert [call.args[0] for call in sink.call_args_list] == ["SLA shadow fault marker publication failed", "SLA shadow publication failed"]


def test_prebuilt_protections_survive_missing_logger():
  with patch.dict(sys.modules, {GUARD: None}), patch.object(version, "_rivpilot_channel_retry_at", 0.), \
       patch.object(version, "_rivpilot_prebuilt_status", side_effect=OSError) as lookup, patch.object(version, "time") as clock:
    for now, attempts in ((10., 1), (14.99, 1), (15., 2)):
      clock.monotonic.return_value = now
      assert version.is_rivpilot_prebuilt() is True
      assert lookup.call_count == attempts


def test_unstamped_build_is_normal(tmp_path):
  with patch.dict(sys.modules, {GUARD: None}):
    module = runpy.run_path(rivpilot_build.__file__)
    assert module["get_build_number"](str(tmp_path)) is None
  with patch.object(exception_guard, "log_exception") as report:
    assert rivpilot_build.get_build_number(str(tmp_path)) is None
    report.assert_not_called()


def test_build_read_error_is_guarded():
  with patch.object(rivpilot_build.os, "open", side_effect=PermissionError), \
       patch.object(rivpilot_build.get_build_number, "_rivpilot_fault_logs", {}, create=True), \
       patch.object(exception_guard.cloudlog, "exception", side_effect=OSError) as sink:
    for _ in range(2):
      assert rivpilot_build.get_build_number() is None
    sink.assert_called_once_with("RivPilot build stamp read failed")
    with patch.dict(sys.modules, {GUARD: None}):
      assert rivpilot_build.get_build_number() is None


def test_map_status_storage_fault_still_publishes_alert(tmp_path):
  from openpilot.selfdrive.selfdrived import alertmanager
  supervisor = maps.Supervisor(tmp_path, version="test")
  with patch.object(maps, "atomic_json", side_effect=OSError("private detail")), patch.object(alertmanager, "set_offroad_alert") as alert, \
       patch.object(maps.log_map_error, "_rivpilot_fault_logs", {}, create=True), patch.object(exception_guard.cloudlog, "event", side_effect=OSError) as sink:
    supervisor.publish_status("pending")
    supervisor.publish_status("ready")
    assert supervisor.last_status == "ready"
    assert alert.call_count == 2
    alert.assert_called_with("Offroad_ControlMapUnknown", False, "ready")
    sink.assert_called_once_with("control_map_status_write_failed", reason="OSError", error=True)


def test_map_position_read_error_keeps_empty_seed(tmp_path):
  from openpilot.cereal import messaging
  from openpilot.common import params
  sm = Mock()
  sm.update.side_effect = [None, SystemExit]
  sm.updated = {"gpsLocationSP": False}
  sm.__getitem__ = Mock(return_value=Mock())
  sm.all_checks.return_value = False
  with patch.object(maps, "ROOT", tmp_path), patch.object(maps, "Supervisor") as supervisor, patch.object(params, "Params"), \
       patch.object(messaging, "SubMaster", return_value=sm), patch.object(maps, "read_json", side_effect=RuntimeError("private detail")), \
       patch.object(maps.log_map_error, "_rivpilot_fault_logs", {}, create=True), patch.object(exception_guard.cloudlog, "event", side_effect=OSError) as sink:
    with pytest.raises(SystemExit):
      maps.main()
    assert supervisor.return_value.tick.call_args.args[2] == {}
    sink.assert_called_once_with("control_map_position_read_failed", reason="RuntimeError", error=True)


def test_hud_state_faults_are_independent_and_rate_limited():
  from .test_hud_set_speed_target import Clock, sp_hud

  class Unreadable:
    @property
    def alive(self):
      raise RuntimeError

    @property
    def logMonoTime(self):
      raise RuntimeError

  hud = sp_hud(Unreadable(), Clock())
  hud.model_speed_button.visible = lambda: False
  with patch.object(exception_guard.cloudlog, "exception", side_effect=OSError) as sink:
    for _ in range(3):
      hud._update_state()
      assert hud.set_speed_target is None and hud._sign_state is None and hud._set_speed_held_time == -float("inf")
    assert [call.args[0] for call in sink.call_args_list] == ["HUD target line failed", "HUD speed sign state failed", "HUD Assist display failed"]


def test_hud_faults_keep_rendering_with_a_broken_sink():
  from .test_hud_speed_limit_sign import CAP, lines, sp_render
  with patch.object(exception_guard.cloudlog, "exception", side_effect=OSError) as sink:
    hud, rl = sp_render(SimpleNamespace(metric=False), CAP)
    assert not hud._sign_drawn and lines(rl) == ["LIMIT 75 (81)"]
    assert [call.args[0] for call in sink.call_args_list] == ["HUD speed sign drawing failed", "HUD camera text drawing failed"]
    with patch.dict(sys.modules, {GUARD: None}):
      hud, rl = sp_render(SimpleNamespace(metric=False), CAP)
      assert not hud._sign_drawn and lines(rl) == ["LIMIT 75 (81)"]
