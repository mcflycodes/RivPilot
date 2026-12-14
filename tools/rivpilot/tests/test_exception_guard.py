"""Inventory fork-owned broad handlers and exercise their failure paths without IPC."""
import ast
import re
import subprocess
import sys
from collections import Counter
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest

from .host_env import ROOT, MemoryParams
from openpilot.selfdrive.car import card
from openpilot.sunnypilot import exception_guard
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed.controller import CombinedSpeedControl
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import shadow, sign_confirmed_raise

# AdventurePilot merge base. Pin it so the gate needs no network or upcoming/dev remote in CI.
BASE = "9cc2eac2fe0606121834077618ad07de7eb7af32"
UI = "openpilot/selfdrive/ui/sunnypilot/"
CARD = "openpilot/selfdrive/car/card.py"
# Match the function AND fallback, including multiplicity, so a second silent handler there also fails.
SILENT = [
  # A failing logger cannot safely log its own failure.
  (CARD, "_read_rivian_tsr_params", "pass"),
  (CARD, "_update_rivian_tsr", "pass"),
  ("openpilot/selfdrive/car/helpers.py", "_warn_unknown_field", "pass"),
  ("openpilot/sunnypilot/exception_guard.py", "log_exception", "pass"),
  ("openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/shadow.py", "report_fault", "pass"),
  # Optional or unreadable fields on the per-frame HUD path.
  (UI + "mici/onroad/hud_renderer.py", "_update_state", "line = None"),
  (UI + "mici/onroad/hud_renderer.py", "_update_state", "assist_applies = False"),
  (UI + "mici/onroad/hud_renderer.py", "_update_state", "self._sign_state = None"),
  (UI + "mici/onroad/hud_renderer.py", "_render", "self._sign_drawn = False"),
  (UI + "mici/onroad/hud_renderer.py", "_render", "pass"),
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
  for line in git("diff", "--no-color", "--no-ext-diff", "-U0", "-G", "except", BASE):
    if line.startswith("+++ b/"):
      path = line[6:]
      changed[path] = lines = set()
    elif match := re.match(r"^@@ .*? \+(\d+)(?:,(\d+))? @@", line):
      start, size = int(match[1]), int(match[2] or 1)
      lines.update(range(start, start + size))
  for path in git("ls-files", "--others", "--exclude-standard"):
    changed[path] = range(1, sys.maxsize)
  return changed


def reports(path, handler):
  # Only inspect the handler's own statements. A nested except must stand on its own.
  reporters = {"cloudlog.event", "cloudlog.exception", "log_exception", "log_map_error", "report_fault"}
  if path == "tools/rivpilot/detector/on_device_benchmark.py":
    reporters.update({"self._trip", "write"})
  if path == "tools/rivpilot/detector/tinygrad_check.py":
    reporters.add("result.update")
  for stmt in handler.body:
    if isinstance(stmt, ast.Raise):
      return True
    # card guards its logger imports and already has a timed camera fault report.
    statements = stmt.body if path == CARD and isinstance(stmt, (ast.Try, ast.If)) else [stmt]
    for item in statements:
      if isinstance(item, ast.Expr) and isinstance(item.value, ast.Call) and ast.unparse(item.value.func) in reporters:
        return True
  return False


def test_no_unreviewed_silent_handlers():
  silent = []
  for path, added in fork_changes().items():
    tree = ast.parse((ROOT / path).read_bytes(), filename=path)
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for handler in ast.walk(tree):
      if not isinstance(handler, ast.ExceptHandler) or handler.lineno not in added:
        continue
      if handler.type and not any(isinstance(n, ast.Name) and n.id == "Exception" for n in ast.walk(handler.type)):
        continue
      if reports(path, handler):
        continue
      function = next((f.name for f in reversed(functions) if f.lineno < handler.lineno <= (f.end_lineno or 0)), "")
      site = (path, function, "\n".join(map(ast.unparse, handler.body)))
      # These diagnostics are propagated to observe() and the child trip handler respectively.
      if site not in {("tools/rivpilot/osm/attempts.py", "load_session", "self.session_error = exc"),
                      ("tools/rivpilot/detector/on_device_benchmark.py", "failure", "return str(exc)")}:
        silent.append(site)
  assert Counter(silent) == Counter(SILENT)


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
