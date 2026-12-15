"""Settings locked while driving: sunnylink's remote settings interface and the comma 3X steering screen.

Pins that `sunnylinkd.saveParams` refuses a remote write of every param in
`onroad_lock.ONROAD_LOCKED_PARAMS` while driving and accepts it while parked, that other params are
unaffected, and that the comma 3X "Rivian: Always-Torque Below Speed" control is disabled while driving.
sunnylinkd and the UI modules need native libraries the host cannot load, so the production
functions and classes are executed from their source with the device-only names replaced.
"""
import ast
import base64
import json
import re
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest

from opendbc.car.rivian.values import RivianFlags
from openpilot.sunnypilot.sunnylink import onroad_lock
from openpilot.sunnypilot.sunnylink import utils as sunnylink_utils
from openpilot.system.athena import rpc
from tools.rivpilot.tests import host_env
from tools.rivpilot.tests.host_env import MemoryParams

ROOT = Path(__file__).resolve().parents[3]
SUNNYLINKD = ROOT / "openpilot/sunnypilot/sunnylink/athena/sunnylinkd.py"
STEERING = ROOT / "openpilot/selfdrive/ui/sunnypilot/layouts/settings/steering.py"

LOCKED = ("RivPilotCombinedSpeed", "LegacySpeedControl", "RivPilotPersonalitySpeedOffset", "RivPilotSpeedRecovery",
          "SpeedLimitSignConfirmedRaise", "RivPilotSetSpeedCeiling", "RivianEnableAngleSteering", "RivianAngleSteerMinSpeed",
          "RivianOfftrackCompensationEnabled", "RivianOfftrackCompensationGain")
NO_SETTINGS_CONTROL = ("RivPilotSpeedRecovery",)  # on no settings screen and not on the sunnylink page
# read once when a drive starts (the Rivian car state and the car interface), so a remote write cannot change the
# current drive: deliberately not locked
START_ONLY = ("RivianResumeEnabled", "RivianEnhancedMads")
# upstream sunnypilot settings: remote writes while driving behave as upstream
UNLOCKED = ("SpeedLimitMode", "SpeedLimitOffsetType", "Mads", "CurveSpeedControl", "LongitudinalPersonality")
# never remotely writable, in any state: device-managed state the lock or the car controller trusts
BLOCKED_STATE = ("IsOffroad", "RivianForceTorqueSteerReq", "RivianForceTorqueSteer", "RivianAngleSteerPhase", "RivianAngleSaturated")
OFFROAD, ONROAD, UNKNOWN = {"IsOffroad": True}, {"IsOffroad": False}, {}
STORES = count()
# The production Params class (key table from params_keys.h, type checks on every write) on host_env's in-memory
# store. Built here and not taken from openpilot.common.params: that module is this class only on a host without
# the native libparams_c, and the native class would write real param directories.
HOST_PARAMS = host_env._params_with_memory_store()


def b64(value: str) -> str:
  return base64.b64encode(value.encode()).decode()


def typed(params, key, text):
  """What production stores for a value sent as text: sunnylink's own conversion by the key's registered type."""
  # by name: HOST_PARAMS is its own load of params.py, so its ParamKeyType is not the class sunnylink.utils imported
  return sunnylink_utils._convert_param_to_type(text.encode(), sunnylink_utils.ParamKeyType[params.get_type(key).name])


def store(state):
  """The real Params class with its real key table and type checks, on its own in-memory store (host_env)."""
  params = HOST_PARAMS.Params(f"settings-lock-{next(STORES)}")
  assert params.store == {}  # a new name each time: nothing shared between tests or with other modules
  for key, value in state.items():
    params.put(key, typed(params, key, value) if isinstance(value, str) else value)
  return params


def load_save_params(state):
  """The production saveParams with its own import of the lock and its own BLOCKED_PARAMS, on a host store."""
  tree = ast.parse(SUNNYLINKD.read_text())
  lock_import = next(n for n in tree.body if isinstance(n, ast.ImportFrom) and n.module == "openpilot.sunnypilot.sunnylink.onroad_lock")
  blocked = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "BLOCKED_PARAMS")
  function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "saveParams")
  # still the registered remote method, with every argument validated
  assert [ast.unparse(d) for d in function.decorator_list] == ["dispatcher.add_method(params_to_update=dict_of(PARAM_KEY, BASE64), compression=boolean)"]
  function.decorator_list = []
  params = store(state)
  saved: list[str] = []

  def save(key, value, compression=False):
    # as sunnylink.utils.save_param_from_base64_encoded_string, on this test's store
    saved.append(key)
    params.put(key, typed(params, key, base64.b64decode(value).decode()), block=True)

  namespace: dict[str, Any] = {"params": params, "cloudlog": Mock(), "save_param_from_base64_encoded_string": save}
  exec(compile(ast.Module(body=[lock_import, blocked, function], type_ignores=[]), str(SUNNYLINKD), "exec"), namespace)
  return namespace["saveParams"], params, saved, namespace["cloudlog"]


def blocked_params():
  tree = ast.parse(SUNNYLINKD.read_text())
  return ast.literal_eval(next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "BLOCKED_PARAMS").value)


def test_locked_list_is_exactly_the_reviewed_one():
  assert onroad_lock.ONROAD_LOCKED_PARAMS == frozenset(LOCKED)
  assert not set(LOCKED) & set(UNLOCKED) and not set(LOCKED) & set(START_ONLY)


@pytest.mark.parametrize("key", LOCKED)
def test_locked_params_are_registered_and_offroad_only_on_the_sunnylink_page(key):
  # the device enforces what the sunnylink settings page already declares for each of them
  assert re.search(rf'\{{"{key}",\s+\{{PERSISTENT \| BACKUP, ', (ROOT / "openpilot/common/params_keys.h").read_text())
  schema = json.loads((ROOT / "openpilot/sunnypilot/sunnylink/settings_ui.json").read_text())

  def items(node):
    if isinstance(node, dict):
      if node.get("key") == key and "widget" in node:
        yield node
      for value in node.values():
        yield from items(value)
    elif isinstance(node, list):
      for value in node:
        yield from items(value)

  found = list(items(schema))
  if key in NO_SETTINGS_CONTROL:
    assert not found
    return
  assert found and all({"type": "offroad_only"} in item["enablement"] for item in found)


def test_locked_params_are_the_ones_reread_during_a_drive():
  # the readers that decide the list: a periodic reread is locked, a read at construction is not
  read = lambda path: (ROOT / path).read_text()  # noqa: E731
  planner = read("openpilot/selfdrive/controls/lib/longitudinal_planner.py")
  refresh = planner[planner.index("    if refresh:\n      self.legacy_off"):planner.index("    self.model_switch_frame += 1")]
  assert 'self.params.get("RivPilotSpeedRecovery", return_default=True)' in refresh
  offtrack = read("openpilot/sunnypilot/selfdrive/controls/lib/rivian_offtrack.py")
  get_params = offtrack[offtrack.index("  def get_params(self)"):offtrack.index("  def update(self")]
  assert '"RivianOfftrackCompensationEnabled"' in get_params and '"RivianOfftrackCompensationGain"' in get_params
  controlsd = read("openpilot/sunnypilot/selfdrive/controls/controlsd_ext.py")
  periodic = controlsd[controlsd.index("  def get_params_sp(self"):]
  assert periodic.index("> PARAMS_UPDATE_PERIOD:") < periodic.index("self.rivian_offtrack.get_params()")
  carstate = read("opendbc_repo/opendbc/sunnypilot/car/rivian/carstate_ext.py")
  assert carstate.count("RivianResumeEnabled") == 1
  assert 'self._resume_enabled: bool = Params().get_bool("RivianResumeEnabled")' in carstate.split("  def __init__(")[1].split("\n  def ")[0]
  interfaces = read("opendbc_repo/opendbc/sunnypilot/car/interfaces.py")
  assert interfaces.count('"RivianEnhancedMads"') == 1 and 'params_dict.get("RivianEnhancedMads", False)' in interfaces


@pytest.mark.parametrize("state", [ONROAD, UNKNOWN, OFFROAD], ids=["onroad", "offroad state unknown", "offroad"])
@pytest.mark.parametrize("key", START_ONLY)
def test_remote_write_of_a_start_only_param_is_unaffected(key, state):
  save_params, params, saved, cloudlog = load_save_params(state)
  assert save_params({key: b64("1")}) is None
  assert saved == [key] and params.get(key) == 1
  cloudlog.warning.assert_not_called()


@pytest.mark.parametrize("state", [ONROAD, UNKNOWN], ids=["onroad", "offroad state unknown"])
@pytest.mark.parametrize("key", LOCKED)
def test_remote_write_of_a_locked_param_is_refused_while_driving(key, state):
  for stored, sent in (("0", "1"), ("1", "0"), (None, "1")):
    save_params, params, saved, cloudlog = load_save_params(dict(state) if stored is None else {**state, key: stored})
    before = dict(params.store)
    with pytest.raises(RuntimeError, match=f"Refused while driving, change while parked: {key}$"):
      save_params({key: b64(sent)})
    assert saved == []
    # not written, and nothing is kept to apply later: only the version counter moved
    assert params.store == {**before, b"ParamsVersion": b"1"}
    cloudlog.warning.assert_called_once()
    assert key in cloudlog.warning.call_args.args[0]


@pytest.mark.parametrize("key", LOCKED)
def test_remote_write_of_a_locked_param_is_accepted_while_parked(key):
  for sent in ("0", "1"):
    save_params, params, saved, cloudlog = load_save_params(OFFROAD)
    assert save_params({key: b64(sent)}) is None
    assert saved == [key] and params.get(key) == int(sent)
    cloudlog.warning.assert_not_called()


@pytest.mark.parametrize("state", [ONROAD, UNKNOWN, OFFROAD], ids=["onroad", "offroad state unknown", "offroad"])
@pytest.mark.parametrize("key", UNLOCKED)
def test_remote_write_of_an_unlocked_param_is_unaffected(key, state):
  save_params, params, saved, cloudlog = load_save_params(state)
  assert save_params({key: b64("1")}) is None
  assert saved == [key] and params.get(key) == 1
  cloudlog.warning.assert_not_called()


def test_mixed_request_while_driving_saves_the_rest_and_names_only_the_refused():
  save_params, params, saved, _ = load_save_params({**ONROAD, "RivPilotCombinedSpeed": "0", "ParamsVersion": 7})
  request = {"SpeedLimitMode": b64("2"), "RivPilotCombinedSpeed": b64("1"), "GithubUsername": b64("someone"),
             "RivianAngleSteerMinSpeed": b64("25"), "Mads": b64("0")}
  with pytest.raises(RuntimeError) as error:
    save_params(request)
  assert str(error.value) == "Refused while driving, change while parked: RivPilotCombinedSpeed, RivianAngleSteerMinSpeed"
  assert saved == ["SpeedLimitMode", "Mads"]
  assert params.get("RivPilotCombinedSpeed") is False and params.get("RivianAngleSteerMinSpeed") is None
  assert params.get("GithubUsername") is None  # blocked params stay blocked, silently as before
  assert params.get("ParamsVersion") == 8  # the page is still told to reread


def test_same_mixed_request_while_parked_saves_all_but_the_blocked():
  save_params, params, saved, _ = load_save_params({**OFFROAD, "ParamsVersion": 7})
  save_params({"SpeedLimitMode": b64("2"), "RivPilotCombinedSpeed": b64("1"), "GithubUsername": b64("someone"),
               "RivianAngleSteerMinSpeed": b64("25")})
  assert saved == ["SpeedLimitMode", "RivPilotCombinedSpeed", "RivianAngleSteerMinSpeed"]
  assert params.get("ParamsVersion") == 8


def test_refusal_reaches_the_remote_caller_as_a_json_rpc_error():
  dispatcher = rpc.Dispatcher()
  key_validator, value_validator = rpc.regex(r"[A-Za-z0-9_]+"), rpc.regex(r"[A-Za-z0-9+/]*={0,2}")

  def call(state, request):
    save_params, params, _, _ = load_save_params(state)
    dispatcher.clear()
    dispatcher.add_method(save_params, name="saveParams", params_to_update=rpc.dict_of(key_validator, value_validator), compression=rpc.boolean)
    message = {"jsonrpc": "2.0", "id": 1, "method": "saveParams", "params": {"params_to_update": request}}
    return json.loads(rpc.handle(json.dumps(message), dispatcher)), params

  response, params = call(ONROAD, {"RivPilotCombinedSpeed": b64("1")})
  assert response["error"] == {"code": rpc.SERVER_ERROR, "message": "Refused while driving, change while parked: RivPilotCombinedSpeed"}
  assert "result" not in response and params.get("RivPilotCombinedSpeed") is None
  response, params = call(OFFROAD, {"RivPilotCombinedSpeed": b64("1")})
  assert response == {"jsonrpc": "2.0", "id": 1, "result": None} and params.get("RivPilotCombinedSpeed") is True
  response, params = call(ONROAD, {"SpeedLimitMode": b64("2")})
  assert response == {"jsonrpc": "2.0", "id": 1, "result": None} and params.get("SpeedLimitMode") == 2


# *** the state the lock trusts ***

def test_device_state_keys_are_blocked_apart_from_the_locked_settings():
  blocked = blocked_params()
  assert set(BLOCKED_STATE) <= blocked
  assert not blocked & onroad_lock.ONROAD_LOCKED_PARAMS  # two inventories: never writable, and writable only while parked
  keys = (ROOT / "openpilot/common/params_keys.h").read_text()
  for key in BLOCKED_STATE:
    assert re.search(rf'\{{"{key}",\s+\{{CLEAR_ON_MANAGER_START', keys), key  # runtime state, not a stored setting
  # none of them is a setting on the sunnylink page
  page = (ROOT / "openpilot/sunnypilot/sunnylink/settings_ui.json").read_text()
  assert not [key for key in BLOCKED_STATE if f'"{key}"' in page]


@pytest.mark.parametrize("state", [ONROAD, UNKNOWN, OFFROAD], ids=["onroad", "offroad state unknown", "offroad"])
@pytest.mark.parametrize("key", BLOCKED_STATE)
def test_remote_write_of_device_state_is_never_stored(key, state):
  for sent in ("0", "1"):
    save_params, params, saved, cloudlog = load_save_params(state)
    before = dict(params.store)
    assert save_params({key: b64(sent)}) is None  # silently, like the other blocked params
    assert saved == [] and params.store == {**before, b"ParamsVersion": b"1"}
    cloudlog.warning.assert_called_once()


@pytest.mark.parametrize("state", [ONROAD, UNKNOWN], ids=["onroad", "offroad state unknown"])
@pytest.mark.parametrize("offroad_first", [True, False], ids=["IsOffroad first", "IsOffroad last"])
@pytest.mark.parametrize("key", LOCKED)
def test_offroad_state_cannot_be_forged_in_the_same_request(key, offroad_first, state):
  save_params, params, saved, _ = load_save_params(state)
  before = dict(params.store)
  pair = [("IsOffroad", b64("1")), (key, b64("1"))]
  with pytest.raises(RuntimeError, match=f"Refused while driving, change while parked: {key}$"):
    save_params(dict(pair if offroad_first else reversed(pair)))
  assert saved == [] and params.store == {**before, b"ParamsVersion": b"1"}
  assert params.get_bool("IsOffroad") is False


@pytest.mark.parametrize("state", [ONROAD, UNKNOWN], ids=["onroad", "offroad state unknown"])
@pytest.mark.parametrize("key", LOCKED)
def test_offroad_state_cannot_be_forged_by_an_earlier_request(key, state):
  save_params, params, saved, _ = load_save_params(state)
  before = dict(params.store)
  assert save_params({"IsOffroad": b64("1")}) is None
  assert params.get_bool("IsOffroad") is False
  with pytest.raises(RuntimeError, match=f"Refused while driving, change while parked: {key}$"):
    save_params({key: b64("1")})
  assert saved == [] and params.store == {**before, b"ParamsVersion": b"2"}


def test_unreadable_offroad_state_locks_without_aborting_the_request():
  save_params, params, saved, _ = load_save_params({**OFFROAD, "RivPilotCombinedSpeed": "0"})
  read = params.get_bool

  def failing(key, block=False):
    if key == "IsOffroad":
      raise RuntimeError("params: read failed")  # what the native binding raises (common/params.py)
    return read(key, block)

  params.get_bool = failing
  with pytest.raises(RuntimeError) as error:
    save_params({"SpeedLimitMode": b64("2"), "RivPilotCombinedSpeed": b64("1"), "Mads": b64("1"), "RivPilotSpeedRecovery": b64("0")})
  assert str(error.value) == "Refused while driving, change while parked: RivPilotCombinedSpeed, RivPilotSpeedRecovery"
  assert saved == ["SpeedLimitMode", "Mads"]
  assert params.get("SpeedLimitMode") == 2 and params.get("Mads") is True
  assert params.get("RivPilotCombinedSpeed") is False and params.get("RivPilotSpeedRecovery") is None
  assert params.get("ParamsVersion") == 1


def test_onroad_state_fails_closed():
  assert onroad_lock.is_onroad(store({})) and onroad_lock.is_onroad(store({"IsOffroad": False}))
  assert not onroad_lock.is_onroad(store({"IsOffroad": True}))
  with patch.object(onroad_lock, "cloudlog") as cloudlog:
    assert onroad_lock.is_onroad(SimpleNamespace(get_bool=Mock(side_effect=RuntimeError("params: read failed"))))
    assert onroad_lock.is_onroad(SimpleNamespace(get_bool=Mock(side_effect=OSError("disk"))))
  assert cloudlog.exception.call_count == 2  # the failed read is reported, not swallowed
  assert not onroad_lock.refused_onroad("SpeedLimitMode", store({}))
  assert not onroad_lock.refused_onroad("rivpilotcombinedspeed", store({}))  # Params rejects a key in the wrong case itself


# *** the store these tests run on ***

def test_store_is_in_memory_and_enforces_production_types_whatever_params_library_is_installed():
  import openpilot.common.params as installed
  params = store({})
  assert type(params) is HOST_PARAMS.Params and type(params) is not installed.Params
  assert isinstance(params.store, dict) and params.get_param_path("IsOffroad").startswith("/rivpilot-host-params/settings-lock-")
  assert store({}).store is not params.store
  assert params.get_type("ParamsVersion").name == "INT" and params.get_type("RivianOfftrackCompensationGain").name == "FLOAT"
  with pytest.raises(TypeError, match="Type mismatch while writing param"):
    params.put("ParamsVersion", "1")
  with pytest.raises(HOST_PARAMS.UnknownKeyName):
    params.put("NotARegisteredParam", 1)
  assert (typed(params, "ParamsVersion", "7"), typed(params, "Mads", "1"), typed(params, "RivianOfftrackCompensationGain", "1")) == (7, True, 1.0)
  assert type(typed(params, "ParamsVersion", "7")) is int and type(typed(params, "RivianOfftrackCompensationGain", "1")) is float


# *** the version counter ***

def test_version_counter_is_written_as_the_int_production_params_requires():
  params = store({})
  with pytest.raises(TypeError, match="Type mismatch while writing param"):
    params.put("ParamsVersion", "1")  # what saveParams wrote before: rejected, and the exception was swallowed
  for start, expected in ((None, 1), (7, 8)):
    save_params, params, _, _ = load_save_params({} if start is None else {"ParamsVersion": start})
    save_params({"SpeedLimitMode": b64("2")})
    assert params.get("ParamsVersion") == expected and type(params.get("ParamsVersion")) is int
    save_params({})
    assert params.get("ParamsVersion") == expected + 1


# *** comma 3X steering screen ***

class FakeAction:
  def __init__(self, state=False):
    self.enabled, self.state = True, state

  def set_enabled(self, enabled):
    self.enabled = enabled

  def get_state(self):
    return self.state

  def set_state(self, state):
    self.state = state


class FakeItem:
  def __init__(self, params, param=None, **kwargs):
    self.param, self.kwargs = param, kwargs
    self.visible, self.description = True, kwargs.get("description")
    self.action_item = FakeAction(bool(params.get(param)) if param else False)

  def set_visible(self, visible):
    self.visible = visible

  def set_description(self, description):
    self.description = description


def load_steering_layout(state):
  """Build the real comma 3X SteeringLayout class with its widgets replaced by recorders."""
  tree = ast.parse(STEERING.read_text())
  body: list[ast.stmt] = [node for node in tree.body if isinstance(node, (ast.Assign, ast.ClassDef))]
  widget = type("Widget", (), {"__init__": lambda self: None, "_update_state": lambda self: None})
  item = lambda *args, **kwargs: FakeItem(state.params, *args, **kwargs)  # noqa: E731
  namespace: dict[str, Any] = {
    "Widget": widget, "IntEnum": __import__("enum").IntEnum, "ui_state": state, "tr": lambda text: text, "RivianFlags": RivianFlags,
    "car": SimpleNamespace(CarParams=SimpleNamespace(SteerControlType=SimpleNamespace(angle="angle"))),
    "toggle_item_sp": item, "simple_button_item_sp": item, "option_item_sp": item, "LineSeparatorSP": Mock(),
    "Scroller": Mock(), "LaneCenteringSettingsLayout": Mock(), "LaneChangeSettingsLayout": Mock(), "MadsSettingsLayout": Mock(),
    "TorqueSettingsLayout": Mock(),
  }
  exec(compile(ast.Module(body=body, type_ignores=[]), str(STEERING), "exec"), namespace)
  return namespace["SteeringLayout"]()


def steering_state(offroad, brand="rivian", angle_harness=True, angle_steering=True):
  cp = None if brand is None else SimpleNamespace(brand=brand, flags=int(RivianFlags.ANGLE_HARNESS) if angle_harness else 0, steerControlType="torque")
  return SimpleNamespace(params=MemoryParams({"RivianEnableAngleSteering": angle_steering, "RivianAngleSteerMinSpeed": 20}), CP=cp,
                         is_offroad=lambda: offroad, is_metric=False)


def test_tici_always_torque_below_speed_is_the_expected_control():
  layout = load_steering_layout(steering_state(offroad=True))
  option = layout._angle_min_speed
  assert option.param == "RivianAngleSteerMinSpeed" and option.kwargs["title"]() == "Rivian: Always-Torque Below Speed"
  assert (option.kwargs["min_value"], option.kwargs["max_value"], option.kwargs["value_change_step"]) == (0, 40, 1)


@pytest.mark.parametrize("offroad", [True, False], ids=["offroad", "onroad"])
def test_tici_always_torque_below_speed_only_changes_offroad(offroad):
  layout = load_steering_layout(steering_state(offroad))
  layout._update_state()
  assert layout._angle_min_speed.visible is True
  assert layout._angle_min_speed.action_item.enabled is offroad
  # the same rule as the angle-steering switch above it
  assert layout._enable_angle_steering.action_item.enabled is offroad


def test_tici_always_torque_below_speed_follows_the_drive_state():
  drive = {"offroad": True}
  state = steering_state(offroad=True)
  state.is_offroad = lambda: drive["offroad"]
  layout = load_steering_layout(state)
  for offroad in (True, False, True, False):
    drive["offroad"] = offroad
    layout._update_state()
    assert layout._angle_min_speed.action_item.enabled is offroad


@pytest.mark.parametrize("brand,angle_harness,angle_steering", [("rivian", True, False), ("rivian", False, True), ("toyota", False, True),
                                                                (None, False, True)])
def test_tici_always_torque_below_speed_is_never_enabled_while_driving_when_hidden(brand, angle_harness, angle_steering):
  for offroad in (True, False):
    layout = load_steering_layout(steering_state(offroad, brand, angle_harness, angle_steering))
    layout._update_state()
    assert layout._angle_min_speed.visible is False
    assert layout._angle_min_speed.action_item.enabled is offroad


def test_tici_option_control_honors_the_disabled_state():
  # the widget needs raylib, so the rule is read from its source: a disabled control enables neither button, and a
  # click is only taken by an enabled button
  text = (ROOT / "openpilot/system/ui/sunnypilot/widgets/option_control.py").read_text()
  assert "self._minus_enabled = self.enabled and self.current_value > self.min_value" in text
  assert "self._plus_enabled = self.enabled and self.current_value < self.max_value" in text
  assert "if self._minus_enabled and rl.check_collision_point_rec(" in text
  assert "elif self._plus_enabled and rl.check_collision_point_rec(" in text
