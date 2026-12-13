"""Self-tests for tools/rivpilot/gates.py: a gate that cannot fail proves nothing.

Each case copies the tree (openpilot/ and tools/rivpilot/ as real copies, everything else linked),
injects one fault, runs the real gate on the copy, and requires it to FAIL with the expected reason.
An unmodified copy must PASS the harness and both test gates, so a case cannot "fail" only because the
copy is broken.
Run by gates.py as the `selftest` gate, or alone:

  uv run --no-sync --with pytest==9.2.0 --with pycryptodome python -m tools.rivpilot.gate_selftest
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools.rivpilot import gates

SLA_TEST = "tools/rivpilot/tests/test_sla.py"
MONITORING_TEST = "openpilot/selfdrive/monitoring/test_monitoring.py"  # stock in this fork: a passing upstream module
UPSTREAM_SLA_TEST = "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/tests/test_speed_limit_assist.py"
SLA_HELPERS = "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/helpers.py"
SLA_MODULE = "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_assist.py"
PLANNER_TEST = "openpilot/sunnypilot/selfdrive/controls/lib/tests/test_longitudinal_planner_sp_targets.py"
SOLUTION_FRESHNESS = "openpilot/sunnypilot/mapd/live_map_data/solution_freshness.py"
LIMIT_FRESHNESS = "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/limit_freshness.py"


SKIP_ALL_CONFTEST = """import pytest


def pytest_collection_modifyitems(items):
  for item in items:
    item.add_marker(pytest.mark.skip(reason="selftest"))
"""


# pytest.exit from the very last test's teardown: the run ends with exit status 1 and only passing
# setup/call reports for that test, which looked like a normal run with expected failures
ABORT_LAST_TEARDOWN_CONFTEST = """import pytest


@pytest.fixture(autouse=True)
def _selftest_abort_in_last_teardown(request):
  yield
  if request.node is request.session.items[-1]:
    pytest.exit("aborted", returncode=1)
"""

# A pytest_sessionfinish hook that runs after the recorder's used to see results already published
# with loop_finished=true and no interruption; a pytest.exit with pytest's own exit status left nothing
# for the gate to notice (reviewer finding N5). The recorder now publishes only after the whole
# sessionfinish chain returned, and records an exit or exception from it as an interruption.
SESSIONFINISH_EXIT_CONFTEST = """import pytest


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
  pytest.exit("aborted during session cleanup", returncode={returncode})
"""

SESSIONFINISH_RAISE_CONFTEST = """import pytest


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
  raise RuntimeError("selftest: session cleanup failed")
"""

# a wrapper registered after the recorder's plugin runs outside its hooks; the recorder watches the
# whole hook call through pluggy's hook-call monitoring instead, whatever the registration order
SESSIONFINISH_OUTER_WRAPPER_EXIT_CONFTEST = """import pytest


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_sessionfinish(session, exitstatus):
  result = yield
  pytest.exit("aborted after session finish", returncode=int(exitstatus))
  return result
"""

# pytest.exit from pytest_unconfigure is not caught by pytest's session wrapper: it escapes as an
# unhandled exception, so the process exits 1 like a run with failing tests
UNCONFIGURE_EXIT_CONFTEST = """import pytest


def pytest_unconfigure(config):
  pytest.exit("aborted during unconfigure", returncode=1)
"""

# the reviewer's round-4 probe: a sessionfinish wrapper registered after the test loop, from a wrapper
# outside the recorder's, in either wrapper style; pytest keeps its exit status after the Exit
LATE_SESSIONFINISH_WRAPPER_EXIT_CONFTEST = """import pytest


class Late:
  @pytest.hookimpl({style}=True, tryfirst=True)
  def pytest_sessionfinish(self, session, exitstatus):
    yield
    pytest.exit("late wrapper aborted", returncode=int(exitstatus))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtestloop(session):
  result = yield
  session.config.pluginmanager.register(Late(), "selftest-late")
  return result
"""

# an unconfigure wrapper registered during sessionfinish, raising after everything inside it ran
LATE_UNCONFIGURE_WRAPPER_RAISE_CONFTEST = """import pytest


class Late:
  @pytest.hookimpl(wrapper=True, tryfirst=True)
  def pytest_unconfigure(self, config):
    yield
    raise RuntimeError("selftest: late unconfigure aborted")


def pytest_sessionfinish(session, exitstatus):
  session.config.pluginmanager.register(Late(), "selftest-late")
"""

# config.add_cleanup callbacks run after pytest_unconfigure, outside every hook: only the runner's
# completion marker, written after pytest.main() returned, can tell that they did not finish
CLEANUP_RAISE_CONFTEST = """def pytest_configure(config):
  def cleanup():
    raise RuntimeError("selftest: cleanup failed")
  config.add_cleanup(cleanup)
"""

CLEANUP_OS_EXIT_CONFTEST = """import os


def pytest_sessionfinish(session, exitstatus):
  session.config.add_cleanup(lambda: os._exit(int(exitstatus)))
"""

EMPTY_CONFTEST = "# selftest: a conftest the harness manifest does not list\n"

# the reviewer's round-5 probe: a reporting plugin adds its own pluggy hook-call monitor after the
# recorder's, so its callbacks run outside the recorder's, and aborts from there with pytest's status
OUTER_MONITOR_EXIT_CONFTEST = """import pytest


def pytest_sessionstart(session):
  def before(name, impls, kwargs):
    pass

  def after(outcome, name, impls, kwargs):
    if name == "pytest_sessionfinish" and {condition}:
      pytest.exit("monitor report failure", returncode=int(kwargs["exitstatus"]))

  session.config.pluginmanager.add_hookcall_monitoring(before, after)
"""

# interpreter shutdown: an atexit callback that raises only prints "Exception ignored in atexit
# callback" and keeps the exit status; one that exits the process skips the runner's marker
ATEXIT_RAISE_CONFTEST = """import atexit


def cleanup():
  raise RuntimeError("selftest: interpreter cleanup failed")


def pytest_configure(config):
  atexit.register(cleanup)
"""

ATEXIT_OS_EXIT_CONFTEST = """import atexit
import os


def pytest_sessionfinish(session, exitstatus):
  atexit.register(lambda: os._exit(int(exitstatus)))
"""

# ordinary work failing where pytest's own error hooks used to turn it into a warning only: a thread
# or a destructor raising during a test phase (an autouse fixture) or in pytest_sessionfinish
THREAD_FAILS = """import threading


def _fail():
  raise RuntimeError("selftest: worker failed")


def _run_failing_thread():
  thread = threading.Thread(target=_fail, name="selftest-worker")
  thread.start()
  thread.join()
"""

DESTRUCTOR_FAILS = """class _Resource:
  def __del__(self):
    raise RuntimeError("selftest: resource cleanup failed")


def _drop_resource():
  resource = _Resource()
  del resource
"""

IN_TEST = """import pytest


@pytest.fixture(autouse=True)
def _selftest_fault():
  yield
  {call}()
"""

IN_SESSIONFINISH = """

def pytest_sessionfinish(session, exitstatus):
  {call}()
"""

# a resource a conftest holds at module level: released only while the interpreter clears its modules,
# after atexit, when builtins are gone and a hook that looked them up would fail
MODULE_GLOBAL_DESTRUCTOR = DESTRUCTOR_FAILS + "\n\n_held = _Resource()\n"
# the same, with a plugin's atexit callback putting the interpreter's default hooks back (it runs
# before the runner's own atexit handler, so nothing reinstalls the runner's hooks after it)
HOOKS_RESTORED_AT_EXIT = MODULE_GLOBAL_DESTRUCTOR + """

import atexit
import sys
import threading


def _restore_hooks():
  sys.unraisablehook = sys.__unraisablehook__
  threading.excepthook = threading.__excepthook__


atexit.register(_restore_hooks)
"""
CONDITIONAL_CONFTEST = 'import sys\n\nif sys.platform == "linux":\n  pytest_plugins = ["selftest_local_plugin"]\n'
AUGMENTED_CONFTEST = 'pytest_plugins = ["selftest_local_plugin"]\npytest_plugins += []\n'
# a plugin whose hook implementation lives in another tree package: the import is followed, so the
# hook is manifested wherever it sits and a later change to it is caught
CROSS_PACKAGE_PLUGIN = "from selftest_support.hooks import pytest_runtest_call  # noqa: F401\n"
CROSS_PACKAGE_HOOK = "def pytest_runtest_call(item):\n  pass\n"
# the same with the hook under the product under test (the review's product_package_probe.py, as found: a
# conftest above the patch tests, a plugin whose own hook fails a patch test, a child plugin importing a
# hook from openpilot.common.tests, and that hook later turned into a wrapper that swallows the failure)
PRODUCT_HOOK_CONFTEST = 'pytest_plugins = ["review_parent"]\n'
PRODUCT_HOOK_PARENT = """pytest_plugins = ["review_child"]


def pytest_runtest_call(item):
  if item.name == "test_active_sla_above_set_speed_wins":
    raise RuntimeError("review ordinary hook failure")
"""
PRODUCT_HOOK_CHILD = "from openpilot.common.tests.review_hooks import pytest_runtest_call  # noqa: F401\n"
PRODUCT_HOOK = "openpilot/common/tests/review_hooks.py"
PRODUCT_HOOK_CHANGED = """import pytest


@pytest.hookimpl(wrapper=True, trylast=True)
def pytest_runtest_call(item):
  try:
    return (yield)
  except RuntimeError:
    return None
"""

PYTEST_TOML = '[pytest]\nconsole_output_style = "count"\n'
HELPER_CONFTEST = 'pytest_plugins = ["selftest_parent"]\n'
PARENT_PLUGIN = 'pytest_plugins = ["selftest_child"]\n'
CHILD_PLUGIN = "def pytest_configure(config):\n  pass\n"
CHILD_PLUGIN_CHANGED = "def pytest_configure(config):\n  config.selftest_changed = True\n"
HELPER_IMPORTER = "from selftest_helper import value\n\n\ndef pytest_configure(config):\n  config.selftest_value = value\n"
HELPER = "value = 1\n"
HELPER_CHANGED = "value = 2\n"
DYNAMIC_CONFTEST = 'pytest_plugins = ["selftest_dynamic"] + []\n'
INTERPRETER_PLUGIN_ENV = "selftest-plugin-env"  # a folder put on PYTHONPATH of a separate gate process
LOCAL_PLUGIN_CONFTEST = 'pytest_plugins = ["selftest_local_plugin"]\n'
LOCAL_PLUGIN = "def pytest_configure(config):\n  pass\n"
LOCAL_PLUGIN_CHANGED = "def pytest_configure(config):\n  config.selftest_changed = True\n"

LAST_UPSTREAM_DIR = "openpilot/sunnypilot/selfdrive/controls/lib/tests"  # holds the last module the upstream gate runs
SESSION_CONFTEST_DIR = {"patches": "tools/rivpilot/tests", "upstream": "openpilot/selfdrive/monitoring"}
# Rivian eligibility remains an intentional upstream assertion failure; Toyota confirmation is restored.
PREACTIVE_ASSERT = "    assert not self.sla.enabled\n\n    # stay disallowed"


class Broken(Exception):
  """The self-test itself no longer applies (the text it edits changed): fix the case."""


def edit(tree, rel, old, new):
  path = tree / rel
  text = path.read_text()
  if text.count(old) != 1:
    raise Broken(f"{rel}: expected exactly one `{old.strip()}`")
  path.write_text(text.replace(old, new))


def first_statement(tree, rel, def_line, statement):
  """Insert a statement at the top of the test method whose `def` line is def_line."""
  edit(tree, rel, def_line, def_line + statement)


def new_file(tree, rel, text):
  path = tree / rel
  if path.exists():
    raise Broken(f"{rel} already exists; the case would overwrite it")
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(text)


def abort_in_last_teardown(tree, folder):
  """The conftest's fixture applies only to tests under folder, so folder must hold the last test run."""
  if folder == LAST_UPSTREAM_DIR:
    last = sorted(gates.load_inventory(tree)["upstream_modules"])[-1]
    if not last.startswith(folder + "/"):
      raise Broken(f"the last upstream module is {last}, not in {folder}")
  new_file(tree, f"{folder}/conftest.py", ABORT_LAST_TEARDOWN_CONFTEST)


def session_conftest(tree, gate, text):
  """A conftest in a folder the gate collects, so pytest loads it during collection: after the
  recorder's plugin was registered, like any plugin a test tree brings along."""
  new_file(tree, f"{SESSION_CONFTEST_DIR[gate]}/conftest.py", text)


def manifested_then_changed(tree, files, change):
  """Add files to the copy, regenerate the copy's manifest so they count as reviewed, then apply
  `change`: the tripwire must still catch the later change."""
  for rel, text in files.items():
    new_file(tree, rel, text)
  gates.write_manifest(tree)
  change(tree)


def installed_plugin(tree, module_text):
  """A pytest11 plugin at the tree root (on sys.path for the runs): distribution metadata and module."""
  new_file(tree, "selftest_plugin-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: selftest-plugin\nVersion: 1.0\n")
  new_file(tree, "selftest_plugin-1.0.dist-info/entry_points.txt", "[pytest11]\nselftest_plugin = selftest_plugin\n")
  new_file(tree, "selftest_plugin.py", module_text)


def interpreter_plugin_env(tree, init_text):
  """A pytest11 plugin package installed outside the tree, in a folder that only a separate gate
  process puts on its path (so it never leaks into the other cases running in this one)."""
  env = tree / INTERPRETER_PLUGIN_ENV
  (env / "selftest_pkg").mkdir(parents=True)
  (env / "selftest_pkg/__init__.py").write_text(init_text)
  (env / "selftest_pkg/plugin.py").write_text("from . import pytest_configure  # noqa: F401\n")
  dist = env / "selftest_plugin-1.0.dist-info"
  dist.mkdir()
  (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: selftest-plugin\nVersion: 1.0\n")
  (dist / "entry_points.txt").write_text("[pytest11]\nselftest = selftest_pkg.plugin\n")
  return env


def harness_in_env(tree, env, write=False):
  """check_harness (or write_manifest) in a child gate process whose PYTHONPATH holds env."""
  code = "import sys, json; sys.path.insert(0, sys.argv[1]); from tools.rivpilot import gates; " \
    + "print(json.dumps(gates.write_manifest(sys.argv[1]) and 'written' if sys.argv[2] == 'write' else gates.check_harness(sys.argv[1])))"
  child_env = {**os.environ, "PYTHONPATH": str(env), "PYTHONDONTWRITEBYTECODE": "1"}
  proc = subprocess.run([sys.executable, "-c", code, str(tree), "write" if write else "check"], cwd=tree, env=child_env,
                        capture_output=True, text=True)
  if proc.returncode != 0:
    raise Broken(f"harness check in a child process failed: {proc.stderr.strip()[-500:]}")
  return json.loads(proc.stdout.strip().splitlines()[-1])


def interpreter_plugin_init_changed(tree):
  env = interpreter_plugin_env(tree, "def pytest_configure(config):\n  pass\n")
  harness_in_env(tree, env, write=True)
  (env / "selftest_pkg/__init__.py").write_text("def pytest_configure(config):\n  config.selftest_changed = True\n")


def installed_plugin_changed(tree):
  installed_plugin(tree, LOCAL_PLUGIN)
  gates.write_manifest(tree)
  (tree / "selftest_plugin.py").write_text(LOCAL_PLUGIN_CHANGED)


def revert_sla_rivian(tree):
  """Put upstream's Rivian block back: an upstream test expects it, so the upstream gate sees the patch is gone."""
  edit(tree, SLA_HELPERS, '  always_disallow = False  # device-patch sla-rivian (was CP.brand == "rivian")\n',
       '  always_disallow = CP.brand == "rivian"\n')


def revert_sla_rearm(tree):
  """A qualified map limit may replace the retained cap, within the selected ceiling."""
  edit(tree, LIMIT_FRESHNESS, "      if self.may_raise:\n", "      if False:  # injected: never release a retained cap\n")


def reintroduce_read_stat_race(tree):
  """Date the solution by the pathname's identity again, after the bytes were read from the descriptor: a
  rename landing in between certifies the old payload with the new file's freshness (Review replacement race).
  No upstream test touches the bridge's freshness, so only the fork's oracle can catch it."""
  read = "    value, generation = read_solution(bridge.mem_params)\n"
  edit(tree, SOLUTION_FRESHNESS, read,
       read + "    st = os.stat(bridge.mem_params.get_param_path(SOLUTION_KEY))  # (fault) the pathname, not the descriptor\n"
       + "    generation = (st.st_dev, st.st_ino, st.st_mtime_ns)\n")


def drop_source_from_debounce(tree):
  """Compare only the number when a candidate limit starts its hold, so a car 75 and a map 75 are one
  candidate: the map's 75 inherits the car's hold and raises the target at once (Review equal-source finding).
  No upstream test knows the hold, so only the fork's oracle can catch it."""
  edit(tree, LIMIT_FRESHNESS, "    if current != self.candidate:\n",
       "    if (None if current is None else current[1]) != (None if self.candidate is None else self.candidate[1]):  # (fault)\n")


PARSE_OUTPUTS = "openpilot/sunnypilot/modeld_v2/parse_model_outputs.py"
MODEL_ADAPTERS = "openpilot/sunnypilot/modeld_v2/model_adapters.py"
LEAD_LAYOUT_PARSE = """      lead_shape = (ModelConstants.LEAD_TRAJ_LEN, ModelConstants.LEAD_WIDTH)
      lead_mhp_size = ModelConstants.LEAD_MHP_N * (2 * int(np.prod(lead_shape)) + ModelConstants.LEAD_MHP_SELECTION)
      if outs['lead'].shape[1] == lead_mhp_size:
        self.parse_mdn('lead', outs, out_shape=lead_shape, in_N=ModelConstants.LEAD_MHP_N, out_N=ModelConstants.LEAD_MHP_SELECTION)
      else:
        self.parse_mdn('lead', outs, out_shape=(ModelConstants.LEAD_MHP_SELECTION, *lead_shape), in_N=1, out_N=0)
"""
NEXT_STATE_OUTPUTS = "    self.outputs = {name: Tensor(np.zeros(shape, dtype=dtype), device=device).realize() for name, (shape, dtype, device) in self.jits['output_specs'].items()}\n"  # noqa: E501


def revert_lead_parse_layout(tree):
  """Infer the lead head's layout from its size again (the parser before sunnypilot #2168): Cheddar's single
  144-float means-then-stds vector reads as three weightless hypotheses, so its stds are exp(means)."""
  edit(tree, PARSE_OUTPUTS, LEAD_LAYOUT_PARSE,
       "      self.parse_mdn('lead', outs, out_shape=(ModelConstants.LEAD_TRAJ_LEN, ModelConstants.LEAD_WIDTH))\n")


LANE_CHANGE_OVERRIDE = "openpilot/selfdrive/controls/lib/lane_change_override.py"


def reintroduce_pause_age_release(tree):
  """Let a pause end on its age again: a stale command, unknown blind spots or an unfinished maneuver may
  outlive any timer, so the fork's tests require a measured release (lane plan or the driver's own path)."""
  edit(tree, LANE_CHANGE_OVERRIDE, "    if self.off_time >= BLINKER_OFF_TIME and not occupied and (measured or driver_agreed):\n",
       "    if self.off_time >= BLINKER_OFF_TIME and not occupied and (measured or driver_agreed or self.pause_samples >= 500):  # (fault)\n")


def realias_next_states(tree):
  """Make every next_* output a view of its state input again (before comma #39534), so the model writes the next
  state over the state the same run is reading."""
  edit(tree, MODEL_ADAPTERS, NEXT_STATE_OUTPUTS,
       NEXT_STATE_OUTPUTS + "    for name, next_name in self.state_pairs.items():  # (fault) alias\n"
       + "      self.outputs[next_name] = self.input_queues[name]\n")


# (name, gate, fault, text the gate's problems must contain)
CASES = [
  ("camera reads an unsubscribed service", "patches",
   lambda t: edit(t, "openpilot/selfdrive/car/card.py",
                  '      camera_limit = self.rivian_tsr.update(can_list, now)',
                  '      self.sm["selfdriveState"]\n      camera_limit = self.rivian_tsr.update(can_list, now)'),
   "required patch test failed"),
  ("offset-only changes trigger data loss", "patches",
   lambda t: edit(t, "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/limit_freshness.py",
                  'current[:2] == self.applied[:2]', 'current == self.applied'),
   "required patch test failed"),
  ("profile offset ignores personality", "patches",
   lambda t: edit(t, "openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_resolver.py",
                  'SPEED_OFFSET_PERCENT.get(personality_index(personality), 0)', '15'),
   "required patch test failed"),
  ("renamed patch test file", "patches",
   lambda t: (t / SLA_TEST).rename(t / "tools/rivpilot/tests/sla_checks.py"),
   "required patch test missing"),
  ("removed patch test file", "patches",
   lambda t: (t / SLA_TEST).unlink(),
   "required patch test missing"),
  ("every patch test skipped", "patches",
   lambda t: (t / "tools/rivpilot/tests/conftest.py").write_text(SKIP_ALL_CONFTEST),
   "required patch test skipped"),
  ("patch test errors instead of failing", "patches",
   lambda t: first_statement(t, SLA_TEST, "  def test_percentage_offset(self):\n", "    raise KeyError('selftest')\n"),
   "required patch test error"),
  ("interrupted run", "patches",
   lambda t: first_statement(t, SLA_TEST, "  def test_allowed_on_rivian(self):\n", "    raise KeyboardInterrupt\n"),
   "did not complete normally"),
  ("runner killed before finishing", "patches",
   lambda t: first_statement(t, SLA_TEST, "  def test_drive_sequence(self):\n", "    import os\n    os._exit(0)\n"),
   "without writing results"),
  ("expected failure raises an error instead", "upstream",
   lambda t: first_statement(t, UPSTREAM_SLA_TEST, "  def test_disallowed_brands(self, car_name):\n", "    raise AttributeError('selftest')\n"),
   "expected failure is error"),
  ("expected failure fails on another line", "upstream",
   lambda t: first_statement(t, UPSTREAM_SLA_TEST, "  def test_disallowed_brands(self, car_name):\n", "    assert False, 'selftest'\n"),
   "failed on another line"),
  ("expected assertion extended, same prefix and location", "upstream",
   lambda t: edit(t, UPSTREAM_SLA_TEST, PREACTIVE_ASSERT, PREACTIVE_ASSERT.replace("enabled\n", "enabled or None\n")),
   "failed on another line"),
  ("expected assertion moved to another line, same text", "upstream",
   lambda t: edit(t, UPSTREAM_SLA_TEST, PREACTIVE_ASSERT, "    pass\n" + PREACTIVE_ASSERT),
   "failed on another line"),
  ("pytest.exit in the last upstream test's teardown", "upstream",
   lambda t: abort_in_last_teardown(t, LAST_UPSTREAM_DIR),
   "interrupted"),
  ("pytest.exit in the last patch test's teardown", "patches",
   lambda t: abort_in_last_teardown(t, "tools/rivpilot/tests"),
   "interrupted"),
  ("raw model brake preservation reverted", "patches",
   lambda t: edit(t, "openpilot/selfdrive/controls/lib/longitudinal_planner.py",
                  "if raw_model_accel < SPEED_RECOVERY_BRAKE_ACCEL:", "if raw_model_accel < -100.:"),
   "required patch test failed"),
  ("recovery clear interval removed", "patches",
   lambda t: edit(t, "openpilot/selfdrive/controls/lib/longitudinal_planner.py",
                  "SPEED_RECOVERY_CLEAR_S = 1.0", "SPEED_RECOVERY_CLEAR_S = 0.0"),
   "required patch test failed"),
  ("recovery maintenance ceiling reverted", "patches",
   lambda t: edit(t, "openpilot/selfdrive/controls/lib/longitudinal_planner.py",
                  "SPEED_RECOVERY_NEAR_ACCEL = 0.4", "SPEED_RECOVERY_NEAR_ACCEL = 1.6"),
   "required patch test failed"),
  ("lost patch (sla-rivian reverted)", "upstream", revert_sla_rivian, "now passes"),
  ("lost patch fails the patch tests too", "patches", revert_sla_rivian, "required patch test failed"),
  # a patch no upstream test contradicts (qualified map replacement): the upstream gate still passes with it gone,
  # so only the fork's own test can catch it
  ("lost patch that no upstream test notices", "patches", revert_sla_rearm, "required patch test failed"),
  ("read/stat race back in the bridge", "patches", reintroduce_read_stat_race, "required patch test failed"),
  ("source identity dropped from the hold", "patches", drop_source_from_debounce, "required patch test failed"),
  ("lane-change pause released on its age (stale command, unknown blind spots)", "patches", reintroduce_pause_age_release,
   "required patch test failed"),
  ("published shaping accepted without a presence check (absent field reads as all zeros)", "patches",
   lambda t: edit(t, LANE_CHANGE_OVERRIDE, "  if not msg._has('laneShaping'):\n    return None\n", "  if False:  # (fault)\n    return None\n"),
   "required patch test failed"),
  ("pause release compares the raw command, not controlsd's shaped first target", "patches",
   lambda t: edit(t, LANE_CHANGE_OVERRIDE,
                  "      shaped, final, limited = self.first_resume_target(command, model, cs, model_valid, roll)\n",
                  "      shaped, final, limited = command, command, False  # (fault)\n"),
   "required patch test failed"),
  ("new assertion failure in a passing upstream test", "upstream",
   lambda t: first_statement(t, MONITORING_TEST, "  def test_fully_aware_driver(self):\n", "    assert False, 'selftest'\n"),
   "NEW FAILURE"),
  ("new error in a passing upstream test", "upstream",
   lambda t: first_statement(t, PLANNER_TEST, "  def test_cap_still_wins_the_speed_contest(self):\n",
                            "    raise AttributeError('selftest')\n"),
   "NEW ERROR"),
  ("modeld v2 curvature floor reverted", "upstream",
   lambda t: edit(t, "openpilot/sunnypilot/modeld_v2/modeld.py", "max(2.5, v_ego)", "max(1.0, v_ego)"),
   "NEW FAILURE: openpilot/sunnypilot/modeld_v2/tests/test_action_curvature_floor.py::test_action_curvature_floor"),
  ("modeld v2 lead parse fix reverted (sunnypilot #2168: Cheddar's means-then-stds vector inferred as hypotheses)", "upstream",
   revert_lead_parse_layout,
   "NEW FAILURE: openpilot/sunnypilot/modeld_v2/tests/test_parse_model_outputs.py::TestParseModelOutputs::test_parse_lead_means_then_stds"),
  ("modeld v2 next-state outputs aliased to the state inputs again (comma #39534)", "upstream",
   realias_next_states,
   "NEW FAILURE: openpilot/sunnypilot/modeld_v2/tests/test_recurrent_state_buffers.py::test_state_buffers_are_separate"),
]
# session-finalization faults (N5), each against both test gates: an abort after the tests ran must
# be rejected whatever exit status it chooses, and however the finalization hook chain is left
for _gate in ("patches", "upstream"):
  CASES += [
    (f"pytest.exit(returncode=0) from a later sessionfinish hook ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, SESSIONFINISH_EXIT_CONFTEST.format(returncode="0")),
     "pytest_sessionfinish aborted"),
    (f"pytest.exit with pytest's own exit status from a later sessionfinish hook ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, SESSIONFINISH_EXIT_CONFTEST.format(returncode="int(exitstatus)")),
     "pytest_sessionfinish aborted"),
    (f"sessionfinish hook raises ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, SESSIONFINISH_RAISE_CONFTEST),
     "pytest_sessionfinish aborted"),
    (f"pytest.exit from a sessionfinish wrapper registered after the recorder ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, SESSIONFINISH_OUTER_WRAPPER_EXIT_CONFTEST),
     "pytest_sessionfinish aborted"),
    (f"pytest.exit from pytest_unconfigure ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, UNCONFIGURE_EXIT_CONFTEST),
     "pytest_unconfigure aborted"),
    (f"pytest.exit from a sessionfinish wrapper registered after the test loop, wrapper=True ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, LATE_SESSIONFINISH_WRAPPER_EXIT_CONFTEST.format(style="wrapper")),
     "pytest_sessionfinish aborted"),
    (f"pytest.exit from a sessionfinish wrapper registered after the test loop, hookwrapper=True ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, LATE_SESSIONFINISH_WRAPPER_EXIT_CONFTEST.format(style="hookwrapper")),
     "pytest_sessionfinish aborted"),
    (f"unconfigure wrapper registered during sessionfinish raises ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, LATE_UNCONFIGURE_WRAPPER_RAISE_CONFTEST),
     "pytest_unconfigure aborted"),
    (f"config cleanup raises after unconfigure ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, CLEANUP_RAISE_CONFTEST),
     "without the runner's completion marker"),
    (f"config cleanup exits the process with pytest's own status ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, CLEANUP_OS_EXIT_CONFTEST),
     "without the runner's completion marker"),
    (f"hook-call monitor added after the recorder's aborts with pytest's own status ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, OUTER_MONITOR_EXIT_CONFTEST.format(condition="True")),
     "hook-call monitor was added"),
    (f"atexit callback raises ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, ATEXIT_RAISE_CONFTEST),
     "escaped to the interpreter"),
    (f"atexit callback exits the process with pytest's own status ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, ATEXIT_OS_EXIT_CONFTEST),
     "without the runner's completion marker"),
    (f"thread raises during a test ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, THREAD_FAILS + IN_TEST.format(call="_run_failing_thread")),
     "escaped to the interpreter"),
    (f"destructor raises during a test ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, DESTRUCTOR_FAILS + IN_TEST.format(call="_drop_resource")),
     "escaped to the interpreter"),
    (f"thread raises in pytest_sessionfinish ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, THREAD_FAILS + IN_SESSIONFINISH.format(call="_run_failing_thread")),
     "escaped to the interpreter"),
    (f"destructor raises in pytest_sessionfinish ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, DESTRUCTOR_FAILS + IN_SESSIONFINISH.format(call="_drop_resource")),
     "escaped to the interpreter"),
    (f"destructor of a module-level resource raises at interpreter teardown ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, MODULE_GLOBAL_DESTRUCTOR),
     "escaped to the interpreter"),
    (f"the same with the runner's hooks replaced by an atexit callback ({_gate})", _gate,
     lambda t, g=_gate: session_conftest(t, g, HOOKS_RESTORED_AT_EXIT),
     "reported an error it ignored"),
  ]
CASES += [
  # the reviewer's exact reproduction: the monitor aborts only after a run with failing tests (status 1)
  ("hook-call monitor added after the recorder's aborts after a status-1 run (upstream)", "upstream",
   lambda t: session_conftest(t, "upstream", OUTER_MONITOR_EXIT_CONFTEST.format(condition='int(kwargs["exitstatus"]) == 1')),
   "hook-call monitor was added"),
]
# the harness tripwire: a conftest pytest would load for a gated run, or a harness file, that the
# checked-in manifest does not describe
CASES += [
  ("conftest added to a gated folder", "harness",
   lambda t: new_file(t, "tools/rivpilot/tests/conftest.py", EMPTY_CONFTEST),
   "not in the harness manifest"),
  ("conftest added above the gated folders", "harness",
   lambda t: new_file(t, "openpilot/conftest.py", EMPTY_CONFTEST),
   "not in the harness manifest"),
  ("guard baseline generator source pins changed", "harness",
   lambda t: edit(t, gates.BASELINE_GENERATOR,
                  "4fb669ca16b2a6ce3473cdd34179d864f0e6afd4ebf0b4982de124c3ad45677b", "0" * 64),
   "differs from the harness manifest"),
  ("harness plugin modified", "harness",
   lambda t: edit(t, "tools/rivpilot/gate_plugin.py", "RESULTS_ENV = \"RIVPILOT_GATE_RESULTS\"\n",
                  "RESULTS_ENV = \"RIVPILOT_GATE_RESULTS\"  # selftest\n"),
   "differs from the harness manifest"),
  ("pytest.toml added at the root", "harness", lambda t: new_file(t, "pytest.toml", PYTEST_TOML), "not in the harness manifest"),
  (".pytest.toml added at the root", "harness", lambda t: new_file(t, ".pytest.toml", PYTEST_TOML), "not in the harness manifest"),
  ("gate package initializer modified", "harness",
   lambda t: (t / "tools/rivpilot/__init__.py").write_text("# selftest: changed harness package initialization\n"),
   "differs from the harness manifest"),
  ("tests package initializer modified", "harness",
   lambda t: (t / "tools/rivpilot/tests/__init__.py").write_text("import atexit\natexit.register(lambda: None)  # selftest\n"),
   "differs from the harness manifest"),
  ("package __init__ added on a plugin's import path", "harness",
   lambda t: new_file(t, "tools/__init__.py", "# selftest\n"),
   "differs from the harness manifest"),
  ("local pytest_plugins module changed after being manifested", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": LOCAL_PLUGIN_CONFTEST, "selftest_local_plugin.py": LOCAL_PLUGIN},
                                     lambda t: (t / "selftest_local_plugin.py").write_text(LOCAL_PLUGIN_CHANGED)),
   "differs from the harness manifest"),
  ("installed pytest11 plugin changed after being manifested", "harness",
   lambda t: installed_plugin_changed(t),
   "differs from the harness manifest"),
  ("grandchild pytest_plugins module changed after being manifested", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": HELPER_CONFTEST, "selftest_parent.py": PARENT_PLUGIN, "selftest_child.py": CHILD_PLUGIN},
                                     lambda t: (t / "selftest_child.py").write_text(CHILD_PLUGIN_CHANGED)),
   "differs from the harness manifest"),
  ("helper module imported by a manifested plugin changed", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": LOCAL_PLUGIN_CONFTEST, "selftest_local_plugin.py": HELPER_IMPORTER,
                                         "selftest_helper.py": HELPER},
                                     lambda t: (t / "selftest_helper.py").write_text(HELPER_CHANGED)),
   "differs from the harness manifest"),
  ("pytest_plugins that is not a literal list", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": DYNAMIC_CONFTEST, "selftest_dynamic.py": LOCAL_PLUGIN}, lambda t: None),
   "cannot be resolved statically"),
  ("pytest_plugins naming a module that does not exist", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": 'pytest_plugins = ["selftest_nowhere"]\n'}, lambda t: None),
   "cannot be resolved without importing it"),
  ("pytest_plugins declared inside an if", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": CONDITIONAL_CONFTEST, "selftest_local_plugin.py": LOCAL_PLUGIN}, lambda t: None),
   "cannot be resolved statically"),
  ("pytest_plugins extended by an augmented assignment", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": AUGMENTED_CONFTEST, "selftest_local_plugin.py": LOCAL_PLUGIN}, lambda t: None),
   "cannot be resolved statically"),
  ("hook imported from another tree package changed after being manifested", "harness",
   lambda t: manifested_then_changed(t, {"conftest.py": LOCAL_PLUGIN_CONFTEST, "selftest_local_plugin.py": CROSS_PACKAGE_PLUGIN,
                                         "selftest_support/__init__.py": "", "selftest_support/hooks.py": CROSS_PACKAGE_HOOK},
                                     lambda t: (t / "selftest_support/hooks.py").write_text(CHILD_PLUGIN_CHANGED)),
   "differs from the harness manifest"),
  ("hook imported from the product package changed after being manifested", "harness",
   lambda t: manifested_then_changed(t, {"tools/conftest.py": PRODUCT_HOOK_CONFTEST, "review_parent.py": PRODUCT_HOOK_PARENT,
                                         "review_child.py": PRODUCT_HOOK_CHILD, PRODUCT_HOOK: CROSS_PACKAGE_HOOK},
                                     lambda t: (t / PRODUCT_HOOK).write_text(PRODUCT_HOOK_CHANGED)),
   "differs from the harness manifest"),
  ("interpreter-installed pytest11 plugin's package initializer changed after being manifested", "harness-env",
   lambda t: interpreter_plugin_init_changed(t),
   "differs from the harness manifest"),
]


def make_tree(root, dest):
  ignore = shutil.ignore_patterns("__pycache__")
  dest.mkdir(parents=True)
  for entry in root.iterdir():
    if entry.name in (".git", ".venv"):
      continue
    if entry.name == "openpilot":
      shutil.copytree(entry, dest / "openpilot", symlinks=True, ignore=ignore)
    elif entry.name == "tools":
      (dest / "tools").mkdir()
      for sub in entry.iterdir():
        if sub.name == "rivpilot":
          shutil.copytree(sub, dest / "tools/rivpilot", symlinks=True, ignore=ignore)
        else:
          (dest / "tools" / sub.name).symlink_to(sub)
    else:
      (dest / entry.name).symlink_to(entry)
  return dest


def run_gate(gate, tree, workdir):
  if gate == "harness":
    return gates.check_harness(tree)
  if gate == "harness-env":
    return harness_in_env(tree, tree / INTERPRETER_PLUGIN_ENV)
  check = gates.check_patches if gate == "patches" else gates.check_upstream
  return check(tree, workdir)


def run_case(root, workdir, index, case):
  name, gate, fault, want = case
  tree = make_tree(root, workdir / f"tree{index}")
  try:
    fault(tree)
  except Broken as e:
    return f"self-test case '{name}' no longer applies: {e}"
  problems, _summary = run_gate(gate, tree, workdir / f"run{index}")
  if not problems:
    return f"injected fault '{name}' did NOT fail the {gate} gate"
  if not any(want in p for p in problems):
    return f"injected fault '{name}' failed the {gate} gate for another reason: {problems[:3]}"
  shutil.rmtree(tree)
  return None


def run_control(root, workdir):
  tree = make_tree(root, workdir / "control")
  out = []
  for gate in ("harness", "patches", "upstream"):
    problems, _ = run_gate(gate, tree, workdir / f"control-{gate}")
    out += [f"unmodified copy fails the {gate} gate: {p}" for p in problems]
  shutil.rmtree(tree)
  return out


def run_selftests(root, workdir, shard=1, shard_count=1, *, result_path=None):
  """Returns (problems, summary) like the gates."""
  workdir = Path(workdir)
  workdir.mkdir(parents=True, exist_ok=True)
  # Preserve global case indices and assign each case to exactly one shard.
  cases = list(enumerate(CASES))[shard - 1::shard_count]

  def run_indexed_case(indexed_case):
    index, case = indexed_case
    return index, run_case(root, workdir, index, case)

  with ThreadPoolExecutor(max_workers=6) as pool:
    control = pool.submit(run_control, root, workdir) if shard == 1 else None
    results = list(pool.map(run_indexed_case, cases))
    control_problems = control.result() if control else []
  if result_path is not None:
    result = {"shard": shard, "shard_count": shard_count,
              "faults": [{"index": index, "passed": problem is None} for index, problem in results]}
    if control:
      result["control_passed"] = not control_problems
    result_path.write_text(json.dumps(result) + "\n")
  problems = control_problems + [problem for _, problem in results if problem]
  caught = sum(problem is None for _, problem in results)
  summary = f"{caught}/{len(cases)} injected faults failed the gates as expected"
  if shard_count > 1:
    summary += f" (shard {shard}/{shard_count}, {len(CASES)} total faults)"
  if control:
    control_state = "FAILS" if control_problems else "passes"
    summary += f"; unmodified copy {control_state}"
  return problems, summary


def verify_shards(directory, shard_count):
  if not 1 <= shard_count <= len(CASES):
    raise ValueError(f"invalid shard count {shard_count}")
  shards = set()
  fault_indices = []
  for artifact in sorted(directory.glob("c8-selftest-*")):
    path = artifact / "result.json"
    result = json.loads(path.read_text())
    shard = result["shard"]
    if type(shard) is not int or not 1 <= shard <= shard_count or shard in shards:
      raise ValueError(f"{path}: invalid or duplicate shard index {shard!r}")
    if type(result["shard_count"]) is not int or result["shard_count"] != shard_count:
      raise ValueError(f"{path}: expected shard count {shard_count}")
    if shard == 1:
      if result.get("control_passed") is not True:
        raise ValueError(f"{path}: missing or failed unmodified-copy control")
    elif "control_passed" in result:
      raise ValueError(f"{path}: unexpected duplicate unmodified-copy control")
    shards.add(shard)
    for fault in result["faults"]:
      index = fault["index"]
      if type(index) is not int or fault["passed"] is not True:
        raise ValueError(f"{path}: invalid or failed fault result {fault!r}")
      fault_indices.append(index)

  missing_shards = set(range(1, shard_count + 1)) - shards
  if missing_shards:
    raise ValueError(f"missing shard results: {sorted(missing_shards)}")
  if sorted(fault_indices) != list(range(len(CASES))):
    raise ValueError(f"expected each fault index 0..{len(CASES) - 1} exactly once, got {sorted(fault_indices)}")
  coverage = f"{len(fault_indices)}/{len(CASES)} fault indices (0..{len(CASES) - 1}) exactly once"
  return f"Verified {shard_count}/{shard_count} shards, {coverage}, and 1/1 passing unmodified-copy control."


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--verify-shards", nargs=2, metavar=("DIRECTORY", "COUNT"),
                      help="verify results downloaded from the self-test shard jobs")
  args = parser.parse_args()
  if args.verify_shards:
    directory, count = args.verify_shards
    try:
      print(verify_shards(Path(directory), int(count)))
    except (KeyError, OSError, TypeError, ValueError) as exc:
      sys.exit(f"C8 shard verification failed: {exc}")
    sys.exit(0)

  with tempfile.TemporaryDirectory(prefix="rivpilot-selftest-") as work:
    problems, summary = run_selftests(gates.ROOT, Path(work))
  for p in problems:
    print(f"FAIL {p}")
  print(summary)
  sys.exit(1 if problems else 0)
