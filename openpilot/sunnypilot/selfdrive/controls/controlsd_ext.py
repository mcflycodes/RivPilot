"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log, custom

from opendbc.car import structs
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD
from openpilot.sunnypilot.livedelay.helpers import get_lat_delay
from openpilot.sunnypilot.modeld_v2.modeld_base import ModelStateBase
from openpilot.selfdrive.car.rivian_steering import NATIVE_CUTOFF, STEERING_PAIR
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.sunnypilot.selfdrive.controls.lib.blinker_pause_lateral import BlinkerPauseLateral
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import LaneCenteringController
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CommandProofs, cycle_time, on_recorded_time
from openpilot.sunnypilot.selfdrive.controls.lib.lateral_target import shaped_target
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_v0 import LatControlTorque as LatControlTorqueV0


class ControlsExt(ModelStateBase):
  def __init__(self, CP: structs.CarParams, params: Params):
    ModelStateBase.__init__(self)
    self.CP = CP
    self.params = params
    self._param_update_time: float = 0.0
    self._cycle_time = cycle_time(0)  # of the control cycle under way: lane_correction.cycle_time
    self._lane_centering_read_at = float("-inf")  # in a replay: the recorded time its settings were last read
    self.blinker_pause_lateral = BlinkerPauseLateral()
    # Validated on the Rivian only, so on any other car the setting is never read as on. controlsd can be started
    # again in the middle of a drive, so it begins with the whole wait that follows the driver steering
    self.lane_centering = LaneCenteringController(params, available=CP.brand == 'rivian', hold_at_start=True, cycle_time=self._cycle_time)
    # What the model process has said about its commands, each statement about one command: lib/lane_correction.py.
    # Its own socket, not one of the SubMaster's, so that it is read after the command and never before it
    self.command_proofs = CommandProofs()
    self._command_proof_sock = messaging.sub_sock('modelDataV2SP', conflate=True)
    self.lat_active = False
    self.rivian_command_time = 0
    self.rivian_cutoff = False
    self.rivian_previous_time = 0
    self._lead_frame = -1
    self._leads: tuple[dict, dict] = ({}, {})

    cloudlog.info("controlsd_ext is waiting for CarParamsSP")
    self.CP_SP = messaging.log_from_bytes(params.get("CarParamsSP", block=True), custom.CarParamsSP)
    cloudlog.info("controlsd_ext got CarParamsSP")

    self.sm_services_ext = ['radarState', 'selfdriveStateSP']
    self.pm_services_ext = ['carControlSP']

  def initialize_lateral_control(self, lac, CI, dt):
    if self.CP.lateralTuning.which() == 'torque' and self.params.get("TorqueControlTune") == 0.0:
      return LatControlTorqueV0(self.CP, self.CP_SP, CI, dt)
    return lac

  def get_params_sp(self, sm: messaging.SubMaster) -> None:
    recorded = on_recorded_time()
    if time.monotonic() - self._param_update_time > PARAMS_UPDATE_PERIOD:
      self.blinker_pause_lateral.get_params()
      if not recorded:
        self.lane_centering.get_params()

      if self.CP.lateralTuning.which() == 'torque':
        self.lat_delay = get_lat_delay(self.params, sm["lateralDelay"].lateralDelay)

      self._param_update_time = time.monotonic()
    # In a replay lane centering's settings are read again by recorded time, the clock it counts everything else
    # on: every PARAMS_UPDATE_PERIOD of the drive, however fast or slow the replay runs. A recorded time that
    # went backwards reads them again too. The reads above stay on the replay's own clock, as they were
    if recorded and not 0.0 <= self._cycle_time - self._lane_centering_read_at <= PARAMS_UPDATE_PERIOD:
      self.lane_centering.get_params()
      self._lane_centering_read_at = self._cycle_time

  def receive_command_proof(self, cycle_log_mono_time: int = 0) -> None:
    """Once per control frame, after the SubMaster has read the command. The model process sends each statement
    before the command it is about, so the one about whichever command was just read has already been sent.
    `cycle_log_mono_time` is the log time of the message this cycle was woken by: in a replay it is the clock
    lane centering counts on, so that a replay run faster or slower than the drive counts the same time."""
    self._cycle_time = self.lane_centering.cycle_time = cycle_time(cycle_log_mono_time)
    msg = messaging.recv_one_or_none(self._command_proof_sock)
    if msg is not None:
      self.command_proofs.add(msg)  # the whole event: its envelope is part of what is checked

  def lateral_target(self, command: float, model_v2, CS, lat_active: bool, model_valid: bool,
                     prev_curvature: float, roll: float, command_log_mono_time: int = 0) -> tuple[float, bool]:
    """Everything controlsd applies between selecting the command and steering to it: lane centering, then
    the curvature limits. The correction goes in before clip_curvature, so the jerk, lateral acceleration and
    curvature limits bound the sum, and everything downstream (the car port and the panda) sees one command.
    Lane centering is added only to a command the model process has said holds nothing of Blendful, naming the
    very message it was read from: `command_log_mono_time` is that modelV2 event's log time. Any other is
    treated like a frame with no valid model: nothing is added and what was being added is dropped at once.
    The driver-steering hold-off still runs on such a frame, as on any other."""
    centering_valid = model_valid and self.command_proofs.free_of_blendful(model_v2, command_log_mono_time)
    target = shaped_target(command, self.lane_centering, model_v2, CS, lat_active, centering_valid)
    return clip_curvature(CS.vEgo, prev_curvature, target, roll)

  def get_lat_active(self, sm: messaging.SubMaster) -> bool:
    self.lat_active = self._get_lat_active(sm)
    return self.lat_active

  def _get_lat_active(self, sm: messaging.SubMaster) -> bool:
    if self.blinker_pause_lateral.update(sm['carState']):
      return False

    ss_sp = sm['selfdriveStateSP']
    if ss_sp.mads.available:
      return bool(ss_sp.mads.active)

    # MADS not available, use stock state to engage
    return bool(sm['selfdriveState'].active)

  @staticmethod
  def get_lead_data(src: log.RadarState.LeadData) -> dict:
    return {
      'dRel': src.dRel,
      'yRel': src.yRel,
      'vRel': src.vRel,
      'aRel': src.deprecated.aRel,
      'vLead': src.vLead,
      'dPath': src.deprecated.dPath,
      'vLat': src.deprecated.vLat,
      'vLeadK': src.vLeadK,
      'aLeadK': src.aLeadK,
      'fcw': src.deprecated.fcw,
      'status': src.present,
      'aLeadTau': src.aLeadTau,
      'modelProb': src.modelProb,
      'radar': src.radar,
      'radarTrackId': src.radarTrackId,
    }

  def state_control_ext(self, sm: messaging.SubMaster) -> custom.CarControlSP:
    if sm.recv_frame['radarState'] != self._lead_frame:
      self._lead_frame = sm.recv_frame['radarState']
      self._leads = (self.get_lead_data(sm['radarState'].leadOne), self.get_lead_data(sm['radarState'].leadTwo))

    # MADS state
    mads_src = sm['selfdriveStateSP'].mads
    mads = {
      'state': mads_src.state,
      'enabled': mads_src.enabled,
      'active': mads_src.active,
      'available': mads_src.available,
    }

    # ICBM state
    icbm_src = sm['selfdriveStateSP'].intelligentCruiseButtonManagement
    icbm = {
      'state': icbm_src.state,
      'sendButton': icbm_src.sendButton,
      'vTarget': icbm_src.vTarget,
    }

    return custom.CarControlSP.new_message(leadOne=self._leads[0], leadTwo=self._leads[1], mads=mads,
                                           intelligentCruiseButtonManagement=icbm)

  @staticmethod
  def publish_ext(CC_SP: custom.CarControlSP, sm: messaging.SubMaster, pm: messaging.PubMaster) -> None:
    cc_sp_send = messaging.new_message('carControlSP')
    cc_sp_send.valid = sm['carState'].canValid
    cc_sp_send.carControlSP = CC_SP

    pm.send('carControlSP', cc_sp_send)

  def run_ext(self, sm: messaging.SubMaster, pm: messaging.PubMaster) -> None:
    CC_SP = self.state_control_ext(sm)
    if self.CP.brand == "rivian":
      stamp = self.rivian_command_time
      # Preserve other extensions, including binary data. Consume the proof
      # once, even if an extension reuses a builder or run_ext is called twice.
      if stamp or any(p.key in (NATIVE_CUTOFF, STEERING_PAIR) for p in CC_SP.params):
        params = [p.to_dict() for p in CC_SP.params if p.key not in (NATIVE_CUTOFF, STEERING_PAIR)]
        if stamp:
          params.append({"key": STEERING_PAIR, "type": "bytes", "value": stamp.to_bytes(8) + self.rivian_previous_time.to_bytes(8)})
          if self.rivian_cutoff:
            params.append({"key": NATIVE_CUTOFF, "type": "time", "value": stamp.to_bytes(8)})
        CC_SP.params = params
      self.rivian_previous_time = stamp
      self.rivian_command_time = 0
    self.publish_ext(CC_SP, sm, pm)
