"""Factory forwarded BSM decoding, continuation protection and timing validity."""
from types import SimpleNamespace

from . import host_env  # noqa: F401
from .test_lane_change import helper, state, step, START, OFF
from .test_lane_change_override import inputs, tick
from opendbc.car import Bus, structs
from opendbc.car.rivian.values import DBC
from opendbc.can.packer import CANPacker
from opendbc.sunnypilot.car.rivian.carstate_ext import CarStateExt
from opendbc.sunnypilot.car.rivian.values import RivianFlagsSP
from openpilot.selfdrive.controls.lib.lane_change_override import LaneChangeOverride
from openpilot.cereal import log


def parser():
  cp = SimpleNamespace(carFingerprint=next(iter(DBC)), openpilotLongitudinalControl=False)
  sp = SimpleNamespace(flags=RivianFlagsSP.LONGITUDINAL_HARNESS_UPGRADE)
  return cp, sp, CarStateExt.get_parser(cp, sp)[Bus.alt]


def receive(cp, nanos, left=0, right=0):
  _ = cp.vl['BSM_BlindSpotIndicator_Fwd']  # Register the same field read used by carstate_ext.
  msg = CANPacker('rivian_park_assist_can').make_can_msg('BSM_BlindSpotIndicator_Fwd', 1, {
    'BSM_BlindSpotIndicator_Left': left, 'BSM_BlindSpotIndicator_Right': right})
  cp.update([(nanos, [msg])])


def decode(cp, sp, park):
  ext = CarStateExt.__new__(CarStateExt)
  ext.CP, ext.CP_SP = cp, sp
  ext.increase_button = ext.decrease_button = False
  ret = structs.CarState()
  ext.update_longitudinal_upgrade(ret, {Bus.alt: park, Bus.adas: None, Bus.pt: None})
  return ret


def test_factory_bsm_values_block_start_and_pause_continuation_on_target_side():
  for left in (True, False):
    for value in (1, 2, 3):
      cp, sp, park = parser()
      receive(park, 1_000_000_000, value if left else 0, 0 if left else value)
      decoded = decode(cp, sp, park)
      assert decoded.leftBlindspot == left and decoded.rightBlindspot != left
      dh = helper()
      cs = state('left' if left else 'right')
      step(dh, cs)
      cs.steeringTorque = 2. if left else -2.
      cs.leftBlindspot, cs.rightBlindspot = decoded.leftBlindspot, decoded.rightBlindspot
      assert step(dh, cs, 20) != START
      # The same real decoded field also stops continuation, without torque debounce.
      guard = LaneChangeOverride()
      out, model = inputs(left)
      assert not tick(guard, out, model)
      out.leftBlindspot, out.rightBlindspot = not left, left  # Other side alone is not the target.
      assert not tick(guard, out, model)
      out.leftBlindspot, out.rightBlindspot = decoded.leftBlindspot, decoded.rightBlindspot
      assert tick(guard, out, model)
      assert guard.paused


def test_missing_and_stale_bsm_forward_fail_closed_for_lane_change_start():
  _, _, park = parser()
  assert park.can_valid
  assert not CarStateExt.bsm_valid({Bus.alt: park})
  dh, cs = helper(), state()
  cs.canValid = park.can_valid
  assert step(dh, cs, bsm_valid=False) == OFF
  cs.steeringTorque = 3.
  assert step(dh, cs, 20, bsm_valid=False) == OFF
  receive(park, 1_000_000_000)
  assert park.can_valid
  # Keep the bus alive using unrelated traffic: only BSM goes stale.
  for i in range(5):
    park.update([(1_510_000_000 + i * 10_000_000, [(0x999, b'\x00', 1)])])
    valid = park.can_valid
  assert valid
  assert not CarStateExt.bsm_valid({Bus.alt: park})
  dh, cs = helper(), state()
  step(dh, cs)
  cs.steeringTorque, cs.canValid = 3., valid
  assert step(dh, cs, 20, bsm_valid=False) == OFF


def test_unavailable_bsm_pauses_pending_change_and_explains_start_block():
  from openpilot.selfdrive.controls.lib.lane_change_override import lane_change_data_event
  from openpilot.sunnypilot.selfdrive.selfdrived.events import EVENTS_SP, ET
  cs, model = inputs()
  guard = LaneChangeOverride()
  assert not tick(guard, cs, model)
  assert cs.canValid
  assert tick(guard, cs, model, bsm_valid=False)
  event = lane_change_data_event(cs, bsm_valid=False)
  alert = EVENTS_SP[event][ET.WARNING]
  assert alert.alert_text_1 == 'Lane change blocked'
  assert 'Blind-spot data unavailable' == alert.alert_text_2
  assert set(EVENTS_SP[event]) == {ET.WARNING}
  cs.canValid = True
  assert lane_change_data_event(cs, bsm_valid=True) is None
  model.meta.laneChangeState = log.LaneChangeState.off
  assert guard.paused  # Restored CAN alone cannot resume the old pulse.


def test_bsm_dropout_is_separate_from_can_valid_and_engagement():
  cp, sp, park = parser()
  assert park.can_valid  # BSM timing alone must never assert canError, even at startup.
  ext = CarStateExt.__new__(CarStateExt)
  ext.CP_SP = sp
  assert not ext.bsm_valid({Bus.alt: park})
  from openpilot.selfdrive.car.helpers import convert_to_capnp
  from openpilot.selfdrive.controls.lib.lane_change_override import bsm_data_valid
  published = convert_to_capnp(structs.CarStateSP(bsmValid=ext.bsm_valid({Bus.alt: park})))
  assert not published.bsmValid
  class SM(dict):
    valid = {'carStateSP': True}
    alive = {'carStateSP': True}
  sm = SM(carStateSP=published)
  assert not bsm_data_valid(sm)
  receive(park, 1_000_000_000)
  assert ext.bsm_valid({Bus.alt: park})
  sm['carStateSP'] = convert_to_capnp(structs.CarStateSP(bsmValid=True))
  assert bsm_data_valid(sm)
  sm.alive['carStateSP'] = False
  assert not bsm_data_valid(sm)
  for i in range(60):
    park.update([(1_010_000_000 + i * 10_000_000, [(0x999, b'\x00', 1)])])
    assert park.can_valid
  assert not ext.bsm_valid({Bus.alt: park})
  cs = state()
  cs.canValid = park.can_valid
  dh = helper()
  dh.update(cs, True, 1., bsm_valid=False)
  cs.steeringTorque = 4.
  for _ in range(20):
    dh.update(cs, True, 1., bsm_valid=False)
    assert dh.lane_change_state != START
  guard = LaneChangeOverride()
  out, model = inputs()
  tick(guard, out, model)
  assert guard.update(True, out, model, model_id=100, bsm_valid=False)
  assert out.canValid
  from openpilot.cereal import custom
  from openpilot.selfdrive.selfdrived.state import StateMachine
  from openpilot.selfdrive.selfdrived.events import Events
  from openpilot.sunnypilot.mads.state import StateMachine as MadsStateMachine
  from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
  from openpilot.selfdrive.controls.lib.lane_change_override import lane_change_data_event
  from openpilot.sunnypilot.selfdrive.controls.controlsd_ext import ControlsExt
  events, events_sp = Events(), EventsSP()
  if not park.can_valid:
    events.add(log.OnroadEvent.EventName.canError)
  events_sp.add(lane_change_data_event(out, bsm_valid=False))
  events.add(log.OnroadEvent.EventName.pcmEnable)
  stock = StateMachine()
  assert stock.update(events) == (True, True)  # Missing BSM does not prevent engagement.
  sd = SimpleNamespace(state_machine=stock, events=events, events_sp=events_sp, enabled=True)
  mads = MadsStateMachine(SimpleNamespace(selfdrive=sd))
  events_sp.add(custom.OnroadEventSP.EventName.lkasEnable)
  assert mads.update() == (True, True)
  events.clear()
  events_sp.clear()
  events_sp.add(lane_change_data_event(out, bsm_valid=False))
  assert stock.update(events) == (True, True)
  assert mads.update() == (True, True)  # Nor disengage an already enabled system.
  ss = custom.SelfdriveStateSP.new_message()
  ss.laneChangePaused = guard.paused
  controls = SimpleNamespace(CP=SimpleNamespace(brand='rivian'))
  assert not ControlsExt.get_lat_active(controls, {'selfdriveStateSP': ss})


def test_wheel_touch_uses_fresh_bus_zero_capacitance_and_stale_fallback():
  from opendbc.can.parser import CANParser
  from openpilot.selfdrive.controls.lib.lane_change_override import wheel_touch_active, lane_change_data_event
  cp = CANParser('rivian_primary_actuator', [('SCCM_WheelTouch', float('nan'))], 0)
  assert CarStateExt.wheel_touch({Bus.pt: cp}) == (False, False)
  packer = CANPacker('rivian_primary_actuator')
  frame = packer.make_can_msg('SCCM_WheelTouch', 0, {
    'SCCM_WheelTouch_CapacitiveValue': 95, 'SCCM_WheelTouch_Calibration': 100})
  cp.update([(1_000_000_000, [frame])])
  assert CarStateExt.wheel_touch({Bus.pt: cp}) == (True, True)
  # A spoofed hands-on frame on bus 2 cannot refresh the original sensor.
  cp.update([(1_510_000_000, [(frame[0], frame[1], 2)])])
  assert CarStateExt.wheel_touch({Bus.pt: cp}) == (False, False)
  class SM(dict):
    valid = {'carStateSP': True}
    alive = {'carStateSP': True}
  sm = SM(carStateSP=SimpleNamespace(wheelTouchValid=True, wheelTouched=True))
  assert wheel_touch_active(sm)
  sm.alive['carStateSP'] = False
  assert not wheel_touch_active(sm)
  cs, _ = inputs()
  assert lane_change_data_event(cs, bsm_valid=False, paused=True) is None
  from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
  manager = AlertManager()
  manager.alerts['laneChangeDataUnavailable/warning'] = object()
  guard = LaneChangeOverride()
  guard.paused = True
  guard.clear_inactive_alerts(manager)
  assert 'laneChangeDataUnavailable/warning' not in manager.alerts
  absent = CANParser('rivian_primary_actuator', [], 0)
  assert CarStateExt.wheel_touch({Bus.pt: absent}) == (False, False)
  assert 'SCCM_WheelTouch' not in absent.vl
  assert absent.can_valid
