"""Exercise the real controlsd publisher and card's first Rivian control update without IPC."""
from dataclasses import fields
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from .host_env import MemoryParams
from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.rivian.carcontroller import CarController
from opendbc.car.rivian.interface import CarInterface
from opendbc.car.rivian.values import CAR

from openpilot.cereal import custom, log
from openpilot.selfdrive.car import helpers
from openpilot.selfdrive.car.card import Car
from openpilot.selfdrive.car.helpers import convert_carControlSP
from openpilot.sunnypilot.selfdrive.controls.controlsd_ext import ControlsExt


def published_control():
  controls: Any = ControlsExt.__new__(ControlsExt)
  controls.lane_centering = SimpleNamespace(active=True, holding=False, correction=0.001, center_error=0.125,
                                          clipped=False, single_line=True, line_side=-1, enabled=True, offset=0.25,
                                          e2e_authority=0.5, gain=0.75, deadband=0.02, single_line_enabled=True,
                                          edge_line_distance=1.5, lane_line_distance=1.25)
  controls.rivian_offtrack = SimpleNamespace(gain=0.5)
  lead = {"dRel": 30.0, "yRel": 0.25, "vRel": -1.0, "vLead": 10.0, "vLeadK": 10.5, "aLeadK": 0.5, "present": True,
          "aLeadTau": 1.5, "modelProb": 0.75, "radar": True, "deprecated": {"aRel": 0.5, "dPath": 0.25, "vLat": 0.125, "fcw": False}}
  radar = log.RadarState.new_message(leadOne=dict(lead, radarTrackId=1), leadTwo=dict(lead, radarTrackId=2))
  state = custom.SelfdriveStateSP.new_message(mads={"state": "enabled", "enabled": True, "available": True, "active": True},
                                              intelligentCruiseButtonManagement={"state": "increasing", "sendButton": "increase", "vTarget": 20.0})
  return controls.state_control_ext({"radarState": radar, "selfdriveStateSP": state})


def test_published_control():
  msg = published_control()
  assert msg.laneShaping.centeringEnabled
  cc = convert_carControlSP(msg.as_reader())
  assert cc.mads.active
  assert (cc.leadOne.radarTrackId, cc.leadTwo.radarTrackId) == (1, 2)
  assert cc.intelligentCruiseButtonManagement.vTarget == 20.0
  assert cc.laneCentering.lineSide == -1


def test_unknown_fields_warn_once():
  helpers._warn_unknown_field.cache_clear()
  # Exercise future scalar and nested fields that the current schema cannot encode.
  data = {"futureFlag": True, "mads": {"enabled": True, "futureState": {}},
          "params": [{"key": "example", "value": b"test", "futureValue": 1, "valueDEPRECATED": "old"}]}
  with patch("openpilot.selfdrive.car.helpers.cloudlog.warning", side_effect=RuntimeError("logger unavailable")) as warning:
    for _ in range(2):
      cc = convert_carControlSP(SimpleNamespace(to_dict=lambda: data))
      assert cc.mads.enabled and cc.params[0].value == b"test"
  assert sorted(call.args[0].split()[-1] for call in warning.call_args_list) == [
    "CarControlSP.Param.futureValue", "CarControlSP.futureFlag", "ModularAssistiveDrivingSystem.futureState",
  ]


def test_rivian_first_control_cycle():
  # Wire each new opendbc field into convert_carControlSP so it cannot silently take its default.
  assert {f.name for f in fields(structs.CarControlSP)} == {
    "mads", "params", "leadOne", "leadTwo", "intelligentCruiseButtonManagement", "laneCentering",
  }
  msg = published_control()
  msg.params = [{"key": "example", "type": "bytes", "value": b"test"}]
  cc_sp = msg.as_reader()
  assert set(cc_sp.to_dict()) == set(custom.CarControlSP.schema.fields)
  converted = convert_carControlSP(cc_sp)
  # Param.type stays a string like the other CarControlSP enums. StrEnum members compare equal to their strings.
  assert converted.params == [structs.CarControlSP.Param(key="example", type=structs.CarControlSP.ParamType.bytes, value=b"test")]

  # Gen 1 with angle and longitudinal harnesses. Use the real interface, parser and controller.
  fingerprint = gen_empty_fingerprint()
  fingerprint[0][0x321] = 7
  fingerprint[1].update({0x1310: 8, 0x131A: 8})
  cp = CarInterface.get_params(CAR.RIVIAN_R1, fingerprint, [], alpha_long=True, is_release=False, docs=False)
  sp = CarInterface.get_params_sp(cp, CAR.RIVIAN_R1, fingerprint, [], alpha_long=True, is_release_sp=False, docs=False)
  params = MemoryParams({"RivianAngleSteerMinSpeed": 0})
  with patch("openpilot.common.params.Params", return_value=params):
    ci = CarInterface(cp, sp)
  ci.update([])  # subscribe the lazy CAN parsers before feeding a stock status frame
  assert isinstance(ci.CC, CarController)
  status = ci.CC.packer.make_can_msg("VDM_AdasSts", 0, {})
  cs, _ = ci.update([(10_000_000, [status])])

  cs.canValid = True  # simulate healthy bus timing with only the status frame supplied
  card: Any = Car.__new__(Car)
  card.CI, card.CP, card.CP_SP = ci, cp, sp
  card.initialized_prev = False
  card.params, card.can_callbacks = params, (MagicMock(), MagicMock())
  card.sm, card.pm = MagicMock(), MagicMock()
  card.sm.all_alive.return_value = True
  card.sm.all_checks.return_value = False
  card.sm.__getitem__.return_value = []
  card.can_log_mono_time = 10_000_000
  card.controls_update(cs, structs.CarControl.new_message().as_reader(), cc_sp)

  assert params.get_bool("ControlsReady")
  card.pm.send.assert_called_once()
  topic, payload = card.pm.send.call_args.args
  assert topic == "sendcan"
  with log.Event.from_bytes(payload) as event:
    assert event.valid
    assert {(m.address, m.src) for m in event.sendcan} == {
      (0x100, 0), (0x110, 0), (0x120, 0), (0x160, 0), (0x162, 2), (0x321, 2),
    }
