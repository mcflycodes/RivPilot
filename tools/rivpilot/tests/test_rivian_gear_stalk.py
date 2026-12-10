"""Exercise gear/ADAS discrimination through CAN decoding, card, MADS and forwarding."""
import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from . import host_env
from opendbc.can import CANPacker
from opendbc.can.dbc import DBC
from opendbc.car import Bus, structs
from opendbc.car.rivian.carcontroller import CarController
from opendbc.car.rivian.carstate import CarState
from opendbc.car.rivian.interface import CarInterface
from opendbc.car.rivian.values import CAR, GEAR_MAP, RivianFlags
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.sunnypilot.mads.tests.test_rivian_authorization import setup as setup_mads, real_step, grant, E, SP, State

ROOT = Path(__file__).resolve().parents[3]
Button = structs.CarState.ButtonEvent.Type


def feedback_method():
  """Compile the actual card feedback logic without its socket/process imports.

  The fallback executes the same inline block on the pre-fix revision, so the
  fail-before run asserts behavior rather than failing on a missing helper.
  """
  source = ROOT / 'openpilot/selfdrive/car/card.py'
  cls = next(n for n in ast.parse(source.read_text()).body if isinstance(n, ast.ClassDef) and n.name == 'Car')
  method = next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'update_engagement_feedback'), None)
  if method is None:
    step = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'state_update')
    start = next(i for i, n in enumerate(step.body) if isinstance(n, ast.If) and 'engage_request_blocked' in ast.unparse(n.test))
    end = next(i for i, n in enumerate(step.body) if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == 'CS_SP')
    method = ast.parse('def update_engagement_feedback(self, CS): pass').body[0]
    assert isinstance(method, ast.FunctionDef)
    method.body = step.body[start:end]
  method.returns = None
  for arg in method.args.args:
    arg.annotation = None
  ns: dict[str, Any] = {}
  exec(compile(ast.fix_missing_locations(ast.Module(body=[method], type_ignores=[])), str(source), 'exec'), ns)
  return ns['update_engagement_feedback']


class Rig:
  def __init__(self, engageable=True, long_control=True):
    self.cp = CarInterface.get_non_essential_params(CAR.RIVIAN_R1)
    self.cp.openpilotLongitudinalControl = long_control
    self.cp.flags = int(self.cp.flags & ~RivianFlags.GEN2)  # trace includes Gen 1 door/seatbelt signals
    self.sp = structs.CarParamsSP(flags=RivianFlagsSP.ENHANCED_MADS | RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE)
    with patch('openpilot.common.params.Params', return_value=host_env.MemoryParams({'RivianResumeEnabled': True})):
      self.cs = CarState(self.cp, self.sp)
    self.cc = CarController({Bus.pt: 'rivian_primary_actuator'}, self.cp, self.sp)
    self.cc.openpilot_engageable = engageable
    self.parsers = self.cs.get_can_parsers(self.cp, self.sp)
    self.cs.update(self.parsers)  # subscribe lazy parser messages before the first packet
    self.packer = CANPacker('rivian_primary_actuator')
    self.park_packer = CANPacker('rivian_park_assist_can')
    self.dbc = DBC('rivian_primary_actuator')
    self.frame = 0
    self.feedback = feedback_method()
    self.card = SimpleNamespace(CI=SimpleNamespace(CS=self.cs, CC=self.cc))
    self.sd, _ = setup_mads()

  def tick(self, stalk=0, speed=0., gear=4, gear_request=4, door=False, brake=False, acc=0, supervisor=0, batch=None, mads_enabled=None):
    self.cs.mads_enabled = self.sd.mads.enabled if mads_enabled is None else mads_enabled
    self.frame += 1
    counter = self.frame % 15
    packets = [
      self.packer.make_can_msg('VDM_PropStatus', 0, {'VDM_Prndl_Status': gear, 'VDM_Prndl_Request': gear_request,
        'VDM_VehicleSpeed': speed, 'VDM_VehicleSpeedQ': 1, 'VDM_PropStatus_Counter': counter}),
      self.packer.make_can_msg('ESP_Status', 0, {'ESP_Vehicle_Speed': speed, 'ESP_Vehicle_Speed_Q': 1}),
      self.packer.make_can_msg('ACM_Status', 2, {'ACM_FeatureStatus': acc, 'ACM_FaultSupervisorState': supervisor}),
      self.packer.make_can_msg('iBESP2', 0, {'iBESP2_BrakePedalApplied': int(brake), 'iBESP2_BrakePedalApplied_Q': 1}),
      self.packer.make_can_msg('EPAS_SystemStatus', 0, {'EPAS_HandsOnLevel': 1}),
      self.packer.make_can_msg('IndicatorLights', 1, dict.fromkeys(
        ('RearDriverDoor', 'FrontPassengerDoor', 'DriverDoor', 'RearPassengerDoor'), 1 if door else 2)),
      self.park_packer.make_can_msg('WheelButtons_Fwd', 1, {'RightButton_Scroll': 255}),
    ]
    packets += [self.packer.make_can_msg('VDM_AdasSts', 0, {'VDM_UserAdasRequest': value}) for value in (batch or [stalk])]
    for parser in self.parsers.values():
      parser.update([(self.frame * 10_000_000, packets)])
    ret, _ = self.cs.update(self.parsers)
    ret.buttonEnable = self.cs.update_button_enable(ret.buttonEvents)
    self.cs.out = ret
    self.feedback(self.card, ret)  # card consumes previous controller feedback
    _, sent = self.cc.update(structs.CarControl().as_reader(), structs.CarControlSP(), self.cs, 0)
    forwarded = [int(self.dbc.addr_to_msg[addr].sigs['VDM_UserAdasRequest'].get_raw_value(data))
                 for addr, data, bus in sent if addr == 0x162 and bus == 2]
    self.sd.events.clear()
    self.sd.events_sp.clear()
    if ret.doorOpen:
      self.sd.events.add(E.doorOpen)
    if ret.buttonEnable:
      self.sd.events.add(E.buttonEnable)
    if any(b.type == Button.altButton2 and b.pressed for b in ret.buttonEvents):
      self.sd.events_sp.add(SP.lkasDisable)  # production car-specific UP_2 event
    real_step(self.sd, ret)
    return ret, forwarded


def no_request(rig, ret, forwarded):
  assert not ret.buttonEnable
  assert not ret.carNotReady
  assert not ret.blockPcmEnable
  assert not any(b.type in (Button.setCruise, Button.resumeCruise, Button.lkas, Button.altButton2) for b in ret.buttonEvents)
  assert not rig.cc.engage_request_blocked
  assert rig.cc.engage_request_refused is None
  assert rig.cc.engage_press_frames == 0
  assert not any(forwarded)
  assert ET.NO_ENTRY not in rig.sd.state_machine.current_alert_types
  assert rig.sd.mads.state_machine.state == State.disabled
  assert not rig.sd.mads.active


@pytest.mark.parametrize('engageable', [False, True])
def test_stationary_drive_selection_trace_never_alerts_or_engages(engageable):
  rig = Rig(engageable)
  trace = json.loads((Path(__file__).parent / 'fixtures/rivian_stationary_stalk.json').read_text())
  presses = 0
  for count, speed, gear, destination, stalk, door, brake, acc, supervisor in trace['samples']:
    for _ in range(count):
      ret, forwarded = rig.tick(stalk, speed, gear, destination, bool(door), bool(brake), acc, supervisor)
      assert ret.gearShifter == GEAR_MAP[gear]
      assert ret.doorOpen == bool(door)
      assert ret.brakePressed == bool(brake)
      assert ret.vEgoRaw == pytest.approx(speed / 3.6)
      no_request(rig, ret, forwarded)
      presses += stalk != 0
  assert presses > 0
  assert rig.frame > 2000


@pytest.mark.parametrize('long_control', [False, True])
def test_held_gear_press_cannot_become_at_speed_engage(long_control):
  rig = Rig(long_control=long_control)
  for speed, stalk in [(0., 3), (1., 4), (40., 4)]:
    ret, forwarded = rig.tick(stalk, speed)
    no_request(rig, ret, forwarded)
  rig.tick(0, 40.)
  ret, forwarded = rig.tick(4, 40.)
  assert forwarded == [4]
  if long_control:
    assert any(b.type == Button.setCruise for b in ret.buttonEvents)
    assert rig.cc.engage_press_frames > 0


@pytest.mark.parametrize('gear,destination', [(4, 2), (4, 1), (4, 3), (2, 4), (1, 4)])
def test_shift_in_progress_at_speed_requires_release(gear, destination):
  rig = Rig()
  ret, forwarded = rig.tick(4, 40., gear, destination)
  no_request(rig, ret, forwarded)
  ret, forwarded = rig.tick(4, 40., 4, 4)
  no_request(rig, ret, forwarded)
  rig.tick(0, 40.)
  ret, forwarded = rig.tick(4, 40.)
  assert forwarded == [4]
  assert any(b.type == Button.setCruise for b in ret.buttonEvents)


def test_stationary_up_does_not_queue_mads_but_moving_up_still_does():
  rig = Rig()
  for stalk in (1, 1, 2, 1, 0):
    ret, forwarded = rig.tick(stalk)
    no_request(rig, ret, forwarded)
  rig.tick(0, 20.)
  grant(rig.sd)
  rig.tick(1, 20.)
  ret, forwarded = rig.tick(1, 20.)
  assert forwarded == [1]
  assert any(b.type == Button.lkas and b.pressed for b in ret.buttonEvents)
  assert rig.sd.mads.active


def test_active_acc_stop_go_is_preserved_after_gear_operation():
  rig = Rig()
  ret, forwarded = rig.tick(4, 0., gear_request=2, acc=1)
  no_request(rig, ret, forwarded)
  rig.tick(0, acc=1)
  ret, forwarded = rig.tick(4, acc=1)
  assert forwarded == [4]
  assert rig.cs._resume_eligible
  rig.tick(0, acc=1)
  ret, forwarded = rig.tick(1, acc=1)
  assert forwarded == [1]  # native cancellation must remain available at a stop


def test_batched_gear_requests_are_neutralized_without_mutating_native_can():
  rig = Rig()
  ret, forwarded = rig.tick(batch=[3, 4, 0])
  no_request(rig, ret, forwarded)
  assert forwarded == [0, 0, 0]
  assert rig.parsers[Bus.pt].vl_all['VDM_AdasSts']['VDM_UserAdasRequest'] == [3, 4, 0]
  assert rig.parsers[Bus.pt].vl['VDM_PropStatus']['VDM_Prndl_Request'] == 4


@pytest.mark.parametrize('reason', ['blocked', 'notReady', 'lowSpeed'])
def test_delayed_feedback_is_discarded_when_current_press_is_gear_selection(reason):
  rig = Rig()
  rig.cc.engage_request_blocked = reason == 'blocked'
  rig.cc.engage_request_refused = None if reason == 'blocked' else reason
  ret, forwarded = rig.tick(4)
  no_request(rig, ret, forwarded)


def test_real_at_speed_refusal_still_alerts_without_arming_mads():
  rig = Rig(engageable=False)
  ret, forwarded = rig.tick(4, door=True)
  no_request(rig, ret, forwarded)
  rig.tick(0, 40., door=True)
  rig.tick(4, 40., door=True)
  assert rig.cc.engage_request_blocked
  ret, forwarded = rig.tick(0, 40., door=True)
  assert ret.buttonEnable
  assert ET.NO_ENTRY in rig.sd.state_machine.current_alert_types
  assert not rig.sd.mads.enabled


def test_rejected_batch_cancels_deferred_up_event():
  rig = Rig()
  rig.tick(1, 20.)
  ret, forwarded = rig.tick(batch=[1, 0])
  no_request(rig, ret, forwarded)


@pytest.mark.parametrize('stalk,below,above', [(4, 8.04, 8.05), (1, 8.04, 8.05)])
def test_existing_adas_speed_floors_bound_ambiguous_gestures(stalk, below, above):
  rig = Rig()
  ret, forwarded = rig.tick(stalk, below)
  no_request(rig, ret, forwarded)
  for _ in range(30):
    rig.tick(0, above)
  ret, forwarded = rig.tick(stalk, above)
  assert forwarded == [stalk]


@pytest.mark.parametrize('stale', [False, True])
def test_low_speed_mads_session_feedback_can_only_cancel(stale):
  rig = Rig()
  # Unknown/no session: the same upward gear gesture must stay silent.
  for stalk in (1, 1, 0):
    ret, forwarded = rig.tick(stalk)
    no_request(rig, ret, forwarded)
  grant(rig.sd)
  if not stale:
    rig.tick(0, 20.)
    rig.tick(1, 20.)
    rig.tick(1, 20.)
    assert rig.sd.mads.enabled
    rig.tick(0)
  ret, forwarded = rig.tick(1, mads_enabled=True)
  assert forwarded == [2]
  assert not any(b.type == Button.lkas for b in ret.buttonEvents)
  assert any(b.type == Button.altButton2 and b.pressed for b in ret.buttonEvents)
  assert not rig.sd.mads.enabled
  assert not rig.sd.mads.active
  assert ET.NO_ENTRY not in rig.sd.state_machine.current_alert_types


@pytest.mark.parametrize('stalk', [1, 4])
def test_acc_hold_filtered_speed_undershoot_preserves_cancel_and_resume(stalk):
  from opendbc.car.rivian.stalk import StalkRequestFilter
  cs = structs.CarState.new_message(gearShifter='drive', standstill=True, vEgoRaw=0., vEgo=-0.02)
  cs.cruiseState.enabled = True
  assert StalkRequestFilter().update(stalk, cs, 4) == stalk


def test_moving_down_below_stock_minimum_reaches_acm_refusal():
  from opendbc.car.rivian.carcontroller import ACM_ENGAGE_TIMEOUT_FRAMES
  rig = Rig()
  for _ in range(30):
    rig.tick(0, 16.)  # moving above 5 mph, below the stock 20 mph minimum
  ret, forwarded = rig.tick(4, 16., supervisor=0)
  assert forwarded == [4]
  assert any(b.type == Button.setCruise for b in ret.buttonEvents)
  for _ in range(ACM_ENGAGE_TIMEOUT_FRAMES - 1):
    rig.tick(0, 16., supervisor=0)
  # The existing controller still identifies an ACM decline as low speed.
  assert rig.cc.engage_request_refused == 'lowSpeed'
  ret, _ = rig.tick(0, 16., supervisor=0)
  assert ret.buttonEnable and ret.blockPcmEnable
  assert not rig.sd.mads.active
