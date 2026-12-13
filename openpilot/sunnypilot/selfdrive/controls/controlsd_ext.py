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
from openpilot.sunnypilot.selfdrive.controls.lib.blinker_pause_lateral import BlinkerPauseLateral
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import LaneCenteringController
from openpilot.sunnypilot.selfdrive.controls.lib.lateral_target import shaped_target
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_v0 import LatControlTorque as LatControlTorqueV0
from openpilot.sunnypilot.selfdrive.controls.lib.rivian_offtrack import RivianOfftrack


class ControlsExt(ModelStateBase):
  def __init__(self, CP: structs.CarParams, params: Params):
    ModelStateBase.__init__(self)
    self.CP = CP
    self.params = params
    self._param_update_time: float = 0.0
    self.blinker_pause_lateral = BlinkerPauseLateral()
    self.lane_centering = LaneCenteringController(params)
    self.rivian_offtrack = RivianOfftrack(CP, params)

    cloudlog.info("controlsd_ext is waiting for CarParamsSP")
    self.CP_SP = messaging.log_from_bytes(params.get("CarParamsSP", block=True), custom.CarParamsSP)
    cloudlog.info("controlsd_ext got CarParamsSP")

    self.sm_services_ext = ['radarState', 'selfdriveStateSP']
    self.pm_services_ext = ['carControlSP']

  def initialize_lateral_control(self, lac, CI, dt):
    enforce_torque_control = self.params.get_bool("EnforceTorqueControl")
    torque_versions = self.params.get("TorqueControlTune")
    if not enforce_torque_control:
      if self.CP.lateralTuning.which() == 'torque':
        return LatControlTorqueV0(self.CP, self.CP_SP, CI, dt)  # FIXME-SP: revert when upstream fixes tuning issues with v1
      return lac

    if torque_versions == 0.0:  # v0
      return LatControlTorqueV0(self.CP, self.CP_SP, CI, dt)
    else:
      return lac

  def get_params_sp(self, sm: messaging.SubMaster) -> None:
    if time.monotonic() - self._param_update_time > PARAMS_UPDATE_PERIOD:
      self.blinker_pause_lateral.get_params()
      self.lane_centering.get_params()
      self.rivian_offtrack.get_params()

      if self.CP.lateralTuning.which() == 'torque':
        self.lat_delay = get_lat_delay(self.params, sm["lateralDelay"].lateralDelay)

      self._param_update_time = time.monotonic()

  def lateral_target(self, command: float, model_v2, CS, lat_active: bool, model_valid: bool,
                     prev_curvature: float, roll: float) -> tuple[float, bool]:
    """Everything controlsd applies between selecting the command and steering to it: lane centering,
    off-track compensation and the curvature limits. An exact move of the controlsd lines, so the
    Rivian lane-change guard can evaluate the first resumed target with shaped_target, the same code."""
    target = shaped_target(command, self.lane_centering, self.rivian_offtrack, model_v2, CS, lat_active, model_valid)
    return clip_curvature(CS.vEgo, prev_curvature, target, roll)

  def get_lat_active(self, sm: messaging.SubMaster) -> bool:
    if self.CP.brand == 'rivian' and sm['selfdriveStateSP'].laneChangePaused:
      return False
    if self.blinker_pause_lateral.update(sm['carState']):
      return False

    ss_sp = sm['selfdriveStateSP']
    if ss_sp.mads.available:
      return bool(ss_sp.mads.active)

    # MADS not available, use stock state to engage
    return bool(sm['selfdriveState'].active)

  @staticmethod
  def get_lead_data(_lead, src: log.RadarState.LeadData) -> None:
    _lead.dRel = src.dRel
    _lead.yRel = src.yRel
    _lead.vRel = src.vRel
    _lead.aRel = src.deprecated.aRel
    _lead.vLead = src.vLead
    _lead.dPath = src.deprecated.dPath
    _lead.vLat = src.deprecated.vLat
    _lead.vLeadK = src.vLeadK
    _lead.aLeadK = src.aLeadK
    _lead.fcw = src.deprecated.fcw
    _lead.status = src.present
    _lead.aLeadTau = src.aLeadTau
    _lead.modelProb = src.modelProb
    _lead.radar = src.radar
    _lead.radarTrackId = src.radarTrackId

  def state_control_ext(self, sm: messaging.SubMaster) -> custom.CarControlSP:
    CC_SP = custom.CarControlSP.new_message()

    self.get_lead_data(CC_SP.leadOne, sm['radarState'].leadOne)
    self.get_lead_data(CC_SP.leadTwo, sm['radarState'].leadTwo)

    # MADS state
    mads_src = sm['selfdriveStateSP'].mads
    CC_SP.mads.state = mads_src.state
    CC_SP.mads.enabled = mads_src.enabled
    CC_SP.mads.active = mads_src.active
    CC_SP.mads.available = mads_src.available

    # ICBM state
    icbm_src = sm['selfdriveStateSP'].intelligentCruiseButtonManagement
    CC_SP.intelligentCruiseButtonManagement.state = icbm_src.state
    CC_SP.intelligentCruiseButtonManagement.sendButton = icbm_src.sendButton
    CC_SP.intelligentCruiseButtonManagement.vTarget = icbm_src.vTarget

    # Lane centering, for the on-screen indicator only
    CC_SP.laneCentering.active = bool(self.lane_centering.active)
    CC_SP.laneCentering.holding = bool(self.lane_centering.holding)
    CC_SP.laneCentering.correction = float(self.lane_centering.correction)
    CC_SP.laneCentering.offset = float(self.lane_centering.center_error)
    CC_SP.laneCentering.clipped = bool(self.lane_centering.clipped)
    CC_SP.laneCentering.singleLine = bool(self.lane_centering.single_line)
    CC_SP.laneCentering.lineSide = int(self.lane_centering.line_side)

    self.publish_shaping(CC_SP.laneShaping)
    return CC_SP

  def publish_shaping(self, shaping) -> None:
    """The lane-centering and off-track settings in force for the next control update, as the controllers hold
    them after their own get_params parsing and clipping: controlsd refreshes params after state_control and
    publishes after that, so a resumed frame previewed from these is the frame controlsd produces next."""
    lc = self.lane_centering
    shaping.centeringEnabled = bool(lc.enabled)
    shaping.offset = float(lc.offset)
    shaping.e2eAuthority = float(lc.e2e_authority)
    shaping.gain = float(lc.gain)
    shaping.deadband = float(lc.deadband)
    shaping.singleLine = bool(lc.single_line_enabled)
    shaping.edgeLineDistance = float(lc.edge_line_distance)
    shaping.laneLineDistance = float(lc.lane_line_distance)
    shaping.offtrackGain = float(self.rivian_offtrack.gain)

  @staticmethod
  def publish_ext(CC_SP: custom.CarControlSP, sm: messaging.SubMaster, pm: messaging.PubMaster) -> None:
    cc_sp_send = messaging.new_message('carControlSP')
    cc_sp_send.valid = sm['carState'].canValid
    cc_sp_send.carControlSP = CC_SP

    pm.send('carControlSP', cc_sp_send)

  def run_ext(self, sm: messaging.SubMaster, pm: messaging.PubMaster) -> None:
    CC_SP = self.state_control_ext(sm)
    self.publish_ext(CC_SP, sm, pm)
