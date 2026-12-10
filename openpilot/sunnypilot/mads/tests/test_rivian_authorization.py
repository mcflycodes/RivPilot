"""Host-only synthetic reproduction; no vehicle recordings or identifying data."""
import ast
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest

from openpilot.cereal import custom, log
from opendbc.car import structs
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP
from openpilot.selfdrive.selfdrived.events import Events, ET
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.sunnypilot.mads.mads import ModularAssistiveDrivingSystem
from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake
from openpilot.sunnypilot.selfdrive.controls.controlsd_ext import ControlsExt
from openpilot.sunnypilot.mads.state import State
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
from tools.rivpilot.tests.host_env import MemoryParams

E = log.OnroadEvent.EventName
SP = custom.OnroadEventSP.EventName
Button = structs.CarState.ButtonEvent.Type


def setup(brand='rivian'):
  cs = structs.CarState.new_message()
  cs.cruiseState.available = True
  cp = structs.CarParams.new_message(brand=brand, pcmCruise=True)
  params = MemoryParams({'Mads': True, 'MadsUnifiedEngagementMode': True, 'MadsSteeringMode': MadsSteeringModeOnBrake.PAUSE})
  sd = SimpleNamespace(CP=cp, CP_SP=SimpleNamespace(flags=RivianFlagsSP.ENHANCED_MADS), params=params,
                       events=Events(), events_sp=EventsSP(), state_machine=StateMachine(), enabled=False, active=False,
                       initialized=True, CS_prev=structs.CarState.new_message(),
                       sm={'pandaStates': [SimpleNamespace(safetyModel=structs.CarParams.SafetyModel.rivian, controlsAllowedLateral=False)]})
  sd.sm['pandaStates'] += [SimpleNamespace(safetyModel=model, controlsAllowedLateral=False)
                           for model in (structs.CarParams.SafetyModel.silent, structs.CarParams.SafetyModel.noOutput)]
  with patch('openpilot.sunnypilot.mads.mads.Params', return_value=params):
    sd.mads = ModularAssistiveDrivingSystem(sd)
  return sd, cs


def tick(sd, cs, events=(), sp=()):
  sd.events.clear()
  sd.events_sp.clear()
  for event in events:
    sd.events.add(event)
  for event in sp:
    sd.events_sp.add(event)
  sd.state_machine.current_alert_types = []
  sd.mads.update(cs)
  sd.CS_prev = cs.as_reader()
  controls: Any = SimpleNamespace(CP=sd.CP, blinker_pause_lateral=SimpleNamespace(update=lambda _: False))
  sm: Any = {'carState': cs, 'selfdriveStateSP': SimpleNamespace(laneChangePaused=False,
        mads=SimpleNamespace(available=True, active=sd.mads.active))}
  assert ControlsExt.get_lat_active(controls, sm) == sd.mads.active


def grant(sd, allowed=True):
  sd.sm['pandaStates'][0].controlsAllowedLateral = allowed


@cache
def production_step():
  # Execute the production step unchanged without importing its hardware/process
  # dependencies. All ordering and event filtering come from the actual AST.
  source = Path(__file__).resolve().parents[3] / 'selfdrive/selfdrived/selfdrived.py'
  cls = next(n for n in ast.parse(source.read_text()).body if isinstance(n, ast.ClassDef) and n.name == 'SelfdriveD')
  method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == 'step')
  namespace: dict[str, Any] = {'ET': ET, 'EventName': E}
  exec(compile(ast.Module(body=[method], type_ignores=[]), str(source), 'exec'), namespace)
  return namespace['step']


def real_step(sd, cs):
  sd.data_sample = lambda: cs
  sd.update_events = Mock()
  sd.update_alerts = Mock()
  sd.button_state_tracker = SimpleNamespace(update=Mock())
  sd.publish_selfdriveState = Mock()
  production_step()(sd)


def test_refused_acc_step_preserves_alert_without_arming_even_with_panda_grant():
  sd, cs = setup()
  grant(sd)
  sd.events.add(E.buttonEnable)
  sd.events.add(E.doorOpen)
  real_step(sd, cs)
  assert ET.NO_ENTRY in sd.state_machine.current_alert_types
  assert sd.events.has(E.doorOpen)
  assert not sd.events.has(E.buttonEnable)
  assert sd.mads.state_machine.state == State.disabled
  # Other brands keep their existing paused-on-no-entry behavior.
  other, cs = setup('toyota')
  other.events.add(E.buttonEnable)
  other.events.add(E.doorOpen)
  real_step(other, cs)
  assert other.mads.state_machine.state == State.paused


def test_refused_acc_door_speed_sequence_never_arms_or_mismatches():
  sd, cs = setup()
  cs.standstill = True
  for frame in range(360):
    cs.vEgo = 0. if frame < 30 else 8.
    cs.standstill = frame < 30
    events = (E.buttonEnable, E.doorOpen) if frame < 10 else ()
    sp = (SP.belowMadsMinEngageSpeed,) if frame < 30 else ()
    tick(sd, cs, events, sp)
    assert sd.mads.state_machine.state == State.disabled
    assert not sd.mads.active
    assert sd.mads.lateral_mismatch_counter == 0
    assert not sd.events_sp.has(SP.controlsMismatchLateral)
  assert not sd.mads.enabled


@pytest.mark.parametrize('engage_kind', ['up', 'pcm'])
@pytest.mark.parametrize('delay', [0, 1, 20])
def test_real_request_waits_for_panda_then_engages_and_pauses_resumes(engage_kind, delay):
  sd, cs = setup()
  # First prove arbitrary ENABLE cannot bypass the authorization gate.
  tick(sd, cs, (E.buttonEnable,))
  assert not sd.mads.active
  assert sd.events_sp.contains(ET.NO_ENTRY)
  events = (E.pcmEnable,) if engage_kind == 'pcm' else ()
  cs.buttonEvents = [{'type': Button.lkas, 'pressed': True}] if engage_kind == 'up' else []
  grant(sd, delay == 0)
  sd.events.clear()
  sd.events_sp.clear()
  for event in events:
    sd.events.add(event)
  real_step(sd, cs)
  assert sd.enabled == (engage_kind == 'pcm')
  cs.buttonEvents = []
  for _ in range(delay):
    assert not sd.mads.active
    tick(sd, cs)
  grant(sd)
  tick(sd, cs)
  assert sd.mads.active
  # A brake pause retains the granted session while panda temporarily revokes.
  sd.enabled = False  # ACC has disengaged on braking.
  cs.brakePressed = True
  grant(sd, False)
  tick(sd, cs)
  assert sd.mads.state_machine.state == State.paused
  assert not sd.mads.active
  cs.brakePressed = False
  tick(sd, cs)
  assert not sd.mads.active
  grant(sd)
  tick(sd, cs)
  assert sd.mads.active
  cs.standstill = True
  tick(sd, cs, (E.doorOpen,))
  assert sd.mads.state_machine.state == State.paused
  tick(sd, cs)
  assert sd.mads.active


@pytest.mark.parametrize('pandas', [[], [False], [True, False]])
def test_missing_or_disagreeing_pandas_block_all_active_states(pandas):
  sd, cs = setup()
  sd.sm['pandaStates'] = [SimpleNamespace(safetyModel=structs.CarParams.SafetyModel.rivian, controlsAllowedLateral=x) for x in pandas]
  sd.sm['pandaStates'].append(SimpleNamespace(safetyModel=structs.CarParams.SafetyModel.noOutput, controlsAllowedLateral=True))
  for state in (State.disabled, State.paused, State.enabled, State.overriding, State.softDisabling):
    sd.mads.state_machine.state = state
    sd.mads.active = state not in (State.disabled, State.paused)
    tick(sd, cs, sp=(SP.lkasEnable,))
    assert not sd.mads.active
    assert (ET.NO_ENTRY in sd.state_machine.current_alert_types) == (state not in (State.disabled, State.paused))
    assert sd.mads.state_machine.state == (State.paused if state == State.paused else State.disabled)


@pytest.mark.parametrize('cancel', [False, True])
def test_pending_request_expires_or_cancels_without_late_engagement(cancel):
  sd, cs = setup()
  cs.buttonEvents = [{'type': Button.lkas, 'pressed': True}]
  tick(sd, cs)
  assert not sd.mads.active
  cs.buttonEvents = []
  for frame in range(60 if not cancel else 2):
    tick(sd, cs, (E.doorOpen,) if cancel and frame == 0 else ())
  grant(sd)
  tick(sd, cs)
  assert not sd.mads.active


@pytest.mark.parametrize('resume', [False, True])
@pytest.mark.parametrize('delay', range(1, 11))
def test_panda_status_delay_does_not_announce_refusal(resume, delay):
  sd, cs = setup()
  if resume:
    grant(sd)
    tick(sd, cs, sp=(SP.lkasEnable,))
    cs.brakePressed = True
    grant(sd, False)
    tick(sd, cs)
    assert sd.mads.state_machine.state == State.paused
    cs.brakePressed = False
  for frame in range(delay):
    tick(sd, cs, sp=(SP.lkasEnable,) if not resume and frame == 0 else ())
    assert not sd.mads.active
    assert ET.NO_ENTRY not in sd.state_machine.current_alert_types
    assert not sd.events_sp.has(SP.rivianLateralUnavailable)
  grant(sd)
  tick(sd, cs)
  assert sd.mads.active
  assert ET.NO_ENTRY not in sd.state_machine.current_alert_types


@pytest.mark.parametrize('resume', [False, True])
def test_panda_timeout_announces_refusal(resume):
  sd, cs = setup()
  if resume:
    grant(sd)
    tick(sd, cs, sp=(SP.lkasEnable,))
    cs.brakePressed = True
    grant(sd, False)
    tick(sd, cs)
    cs.brakePressed = False
  tick(sd, cs, sp=() if resume else (SP.lkasEnable,))
  for _ in range(50):
    tick(sd, cs)
    assert not sd.mads.active
  assert ET.NO_ENTRY in sd.state_machine.current_alert_types
  assert sd.events_sp.has(SP.rivianLateralUnavailable)


def test_active_authorization_loss_announces_refusal_immediately():
  sd, cs = setup()
  grant(sd)
  tick(sd, cs, sp=(SP.lkasEnable,))
  assert sd.mads.active
  grant(sd, False)
  tick(sd, cs)
  assert not sd.mads.active
  assert ET.NO_ENTRY in sd.state_machine.current_alert_types


def test_fresh_request_on_expiry_gets_its_own_panda_wait():
  sd, cs = setup()
  tick(sd, cs, sp=(SP.lkasEnable,))
  for _ in range(49):
    tick(sd, cs)
  cs.buttonEvents = [{'type': Button.lkas, 'pressed': True}]
  tick(sd, cs)
  assert not sd.mads.active
  assert ET.NO_ENTRY not in sd.state_machine.current_alert_types
  cs.buttonEvents = []
  grant(sd)
  tick(sd, cs)
  assert sd.mads.active
