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
  assert not park.can_valid  # Missing from startup, even before any VL access.
  dh, cs = helper(), state()
  cs.canValid = park.can_valid
  assert step(dh, cs) == OFF
  cs.steeringTorque = 3.
  assert step(dh, cs, 20) == OFF
  receive(park, 1_000_000_000)
  assert park.can_valid
  # Keep the bus alive using unrelated traffic: only BSM goes stale.
  for i in range(5):
    park.update([(1_510_000_000 + i * 10_000_000, [(0x999, b'\x00', 1)])])
    valid = park.can_valid
  assert not valid
  dh, cs = helper(), state()
  step(dh, cs)
  cs.steeringTorque, cs.canValid = 3., valid
  assert step(dh, cs, 20) == OFF


def test_invalid_can_data_pauses_pending_change_and_explains_start_block():
  from openpilot.selfdrive.controls.lib.lane_change_override import lane_change_data_event
  from openpilot.sunnypilot.selfdrive.selfdrived.events import EVENTS_SP, ET
  cs, model = inputs()
  guard = LaneChangeOverride()
  assert not tick(guard, cs, model)
  cs.canValid = False
  assert tick(guard, cs, model)
  event = lane_change_data_event(cs)
  alert = EVENTS_SP[event][ET.WARNING]
  assert alert.alert_text_1 == 'Lane change blocked'
  assert 'CAN/BSM data unavailable' == alert.alert_text_2
  assert set(EVENTS_SP[event]) == {ET.WARNING}
  cs.canValid = True
  assert lane_change_data_event(cs) is None
  model.meta.laneChangeState = log.LaneChangeState.off
  assert guard.paused  # Restored CAN alone cannot resume the old pulse.
