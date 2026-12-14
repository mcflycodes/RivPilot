"""RivPilot's host contract before the upstream ef5d0c131a harness unification."""
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from .host_env import ROOT
from opendbc.car import car_helpers, gen_empty_fingerprint, structs
from opendbc.car.rivian.values import CAR
from openpilot.cereal import custom, log, messaging
from openpilot.common.params import Params
from openpilot.selfdrive.car.card import Car
from openpilot.selfdrive.controls.lib import drive_helpers
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.sunnypilot.selfdrive.car.interfaces import STATSLOGSP


@pytest.fixture(scope="module")
def panda_probe(tmp_path_factory):
  build = tmp_path_factory.mktemp("pandad")
  # The probe supplies the interfaces for the native dependencies of panda_safety.cc and pandad.h.
  for header in ("common/params.h", "selfdrive/pandad/panda.h", "openpilot/cereal/messaging/messaging.h", "common/swaglog.h"):
    path = build / header
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
  binary = build / "panda_probe"
  subprocess.run(["c++", "-std=c++17", "-I", build, "-I", ROOT / "openpilot", Path(__file__).with_name("panda_safety_probe.cc"),
                  "-o", binary], check=True)
  return binary


def start_card(monkeypatch, tmp_path, *, angle, kit, alpha, enhanced, gen2=False):
  # Keep every Params() user (including lazy imports in opendbc) in the same isolated store.
  init = Params.__init__
  monkeypatch.setattr(Params, "__init__", lambda self: init(self, str(tmp_path)))
  params = Params()
  for key, enabled in {"OpenpilotEnabledToggle": True, "Mads": True, "RivianEnhancedMads": enhanced,
                       "AlphaLongitudinalEnabled": alpha, "RivianEnableAngleSteering": True}.items():
    params.put_bool(key, enabled, block=True)
  params.put("MadsSteeringMode", 1, block=True)  # pause requested, forced to disengage for standard MADS

  fp = gen_empty_fingerprint()
  if not gen2:
    fp[0][0x321] = 7
  else:
    # Repeat the matrix with both markers also on the wrong bus.
    fp[2].update({0x1310: 8, 0x131A: 8})
  if angle:
    fp[1][0x1310] = 8
  if kit:
    fp[1][0x131A] = 8

  # Replace only discovery and I/O. Run get_car, both interface setup stages and card's passive override.
  result = (CAR.RIVIAN_R1, fp, car_helpers.VIN_UNKNOWN, [], structs.CarParams.FingerprintSource.can, True)
  monkeypatch.setattr(car_helpers, "fingerprint", Mock(return_value=result))
  monkeypatch.setattr(STATSLOGSP, "raw", Mock())
  monkeypatch.setattr(messaging, "Poller", Mock)
  monkeypatch.setattr(messaging, "sub_sock", lambda *args, **kwargs: Mock())
  monkeypatch.setattr(messaging, "pub_sock", lambda service: Mock())
  monkeypatch.setattr(messaging, "recv_one_retry", lambda sock: messaging.new_message("can", 1))
  card = Car()
  monkeypatch.setattr(card.sm, "update", lambda timeout: None)
  card.sm.update_msgs(1., [messaging.new_message("onroadEvents", 0, valid=True).as_reader()])
  return card


@pytest.mark.parametrize("gen2", [False, True], ids=["gen1", "gen2"])
@pytest.mark.parametrize("angle,kit", [(False, False), (False, True), (True, False), (True, True)],
                         ids=["neither", "kit-only", "angle-only", "angle-kit"])
@pytest.mark.parametrize("alpha", [False, True], ids=["alpha-off", "alpha-on"])
@pytest.mark.parametrize("enhanced", [False, True], ids=["standard", "enhanced"])
def test_rivpilot_no_torque_fallback_no_kitless_long_or_angle_safety_bit(monkeypatch, tmp_path, panda_probe, gen2, angle, kit, alpha, enhanced):
  card = start_card(monkeypatch, tmp_path, angle=angle, kit=kit, alpha=alpha, enhanced=enhanced, gen2=gen2)
  assert card.params.get_bool("FirmwareQueryDone")
  if not angle:
    # Even with a live control publisher and initialization complete, passive card must never actuate.
    card.sm.update_msgs(1., [messaging.new_message("carControl", valid=True).as_reader()])
    monkeypatch.setattr(messaging, "drain_sock_raw", lambda *args, **kwargs: [messaging.new_message("can", 0).to_bytes()])
    card.step()
    assert card.initialized_prev and not card.params.get_bool("ControlsReady")
    card.pm.sock["sendcan"].send.assert_not_called()
  # Read the exact serialized inputs to PandaSafety::setSafetyMode. The SP word is independent of the primary word.
  with structs.CarParams.from_bytes(card.params.get("CarParams")) as cp, custom.CarParamsSP.from_bytes(card.params.get("CarParamsSP")) as sp:
    assert cp.flags == (2 if angle else 0) | int(gen2)
    assert cp.steerControlType == "torque"
    assert cp.dashcamOnly == cp.passive == (not angle)
    assert sp.flags == (2 if enhanced else 0) | int(kit)
    assert (card.RI.rcp is not None) == kit
    assert cp.radarUnavailable == (not kit)
    assert cp.alphaLongitudinalAvailable == kit
    # A kit alone still advertises long, but passive card replaces its entire safety config with noOutput.
    assert cp.openpilotLongitudinalControl == (kit and alpha)
    assert len(cp.safetyConfigs) == 1
    config = cp.safetyConfigs[0]
    assert config.safetyModel == ("rivian" if angle else "noOutput")
    assert config.safetyParam == (1 if angle and kit and alpha else 0)
    assert sp.safetyParam == (1 if enhanced else 0)
    assert cp.alternativeExperience == (0x1400 if enhanced else 0xC00)

    # Before ControlsReady only fingerprinting mode may be sent. Exercise the ready transition even
    # for passive configurations to verify the fallback pandad would send if readiness were signalled.
    inputs = f"{config.safetyModel.raw} {config.safetyParam} {cp.alternativeExperience}\n{sp.safetyParam}\n"
    calls = subprocess.check_output([panda_probe], input=inputs, text=True).splitlines()
    assert calls == ["model 3 1", "ready", "alternative 5120 1" if enhanced else "alternative 3072 0",
                     f"model {33 if angle else 19} {int(angle and kit and alpha)}"]


@pytest.mark.parametrize("kit,alpha", [(False, True), (True, False), (True, True)], ids=["angle", "kit-disabled", "angle-long"])
@pytest.mark.parametrize("enhanced", [False, True], ids=["standard", "enhanced"])
def test_controlsd_to_rivian_card_first_frame(monkeypatch, tmp_path, enhanced, kit, alpha):
  # controlsd imports this helper via modeld. Use its defining module without loading the GPU runtime.
  monkeypatch.setitem(sys.modules, "openpilot.selfdrive.modeld.modeld", drive_helpers)
  from openpilot.selfdrive.controls.controlsd import Controls

  card = start_card(monkeypatch, tmp_path, angle=True, kit=kit, alpha=alpha, enhanced=enhanced)
  controls = Controls()
  card.CI.update([])  # subscribe the lazy parsers before the first stock status frame
  status = card.CI.CC.packer.make_can_msg("VDM_AdasSts", 0, {})
  cs, _ = card.CI.update([(10_000_000, [status])])
  cs.canValid = True  # synthetic frame, no bus timing
  controls.sm.data["carState"] = cs.as_reader()
  controls.sm.data["selfdriveState"] = log.SelfdriveState.new_message(enabled=True, active=True).as_reader()
  controls.sm.data["selfdriveStateSP"] = custom.SelfdriveStateSP.new_message(
    mads={"available": True, "enabled": True, "active": True, "state": "enabled"}).as_reader()
  controls.publish(*controls.state_control())
  controls.get_params_sp(controls.sm)
  controls.run_ext(controls.sm, controls.pm)

  def published(pm, service):
    send = pm.sock[service].send
    send.assert_called_once()
    event = messaging.log_from_bytes(send.call_args.args[0])
    assert event.valid and event.which() == service
    return event

  published(controls.pm, "controlsState")
  cc = published(controls.pm, "carControl")
  sp = published(controls.pm, "carControlSP")
  assert cc.carControl.latActive and sp.carControlSP.mads.active
  assert cc.carControl.longActive == (kit and alpha)
  card.sm.update_msgs(1., [cc, sp])
  monkeypatch.setattr(messaging, "drain_sock_raw", lambda *args, **kwargs: [can_list_to_can_capnp([status])])
  update = card.CI.update

  def update_with_valid_timing(frames):
    state, state_sp = update(frames)
    state.canValid = True
    return state, state_sp

  monkeypatch.setattr(card.CI, "update", update_with_valid_timing)
  card.step()
  assert card.initialized_prev and card.params.get_bool("ControlsReady")
  expected = [(0x100, 0, 8), (0x110, 0, 8), (0x120, 0, 8), (0x162, 2, 8), (0x321, 2, 7)]
  if kit and alpha:
    expected.append((0x160, 0, 5))
  assert sorted((m.address, m.src, len(m.dat)) for m in published(card.pm, "sendcan").sendcan) == sorted(expected)
