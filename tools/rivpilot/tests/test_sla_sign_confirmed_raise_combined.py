"""The sign-confirmed raise through the fork's full planner with RivPilotCombinedSpeed OFF and ON.

The raise is decided in the speed_limit layer (assist_safety, before any candidate or arbiter), so the
combined-speed setting must not change it: the raised target is the cruise candidate's speed either way,
and the combined arbiter, the model, the lead MPC and the curve cap can only lower the acceleration.
"""
import pytest

from .test_sla import MessageRig, MPH, STEP, DT_MDL, EXPIRY_LEAD, PlanSource, expiry_ns
from .test_sla_sign_confirmed_raise import LAPSE, camera, enable
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.combined_speed import arbiter as arb
from openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlannerSP
from openpilot.sunnypilot.selfdrive.controls.lib.tests import test_model_controls_speed as fixture

RAISED = 74.75  # 65 x 1.15, under the 85 mph ceiling


class CarStateProxy:
  """The fixture's capnp CarState with the SLA rig's button events (plain objects a capnp list refuses) beside it."""

  def __init__(self, struct):
    object.__setattr__(self, '_struct', struct)
    object.__setattr__(self, 'buttonEvents', [])

  def __getattr__(self, name):
    return getattr(self._struct, name)

  def __setattr__(self, name, value):
    if name == 'buttonEvents':
      object.__setattr__(self, name, value)
    else:
      setattr(self._struct, name, value)


class FullPlannerRig(MessageRig):
  """The SLA rig's messages and clock driving openpilot/selfdrive/controls/lib/longitudinal_planner.py (the fork's
  planner with the combined-speed arbiter) through the REAL LongitudinalPlannerSP.update_targets, with the
  deterministic MPC and model plan of the combined-speed fixture."""

  def build(self, monkeypatch, combined: bool, model_accel: float = 1.0):
    real_update_targets = LongitudinalPlannerSP.update_targets
    if combined:
      planner, usm = fixture._setup_combined(monkeypatch, raw=model_accel, cruise=0., lead=3.0)
    else:
      planner, usm = fixture._setup(monkeypatch, True, raw=model_accel, cruise=0., lead=3.0)
      fixture._far_lead(usm)
    monkeypatch.setattr(LongitudinalPlannerSP, 'update_targets', real_update_targets)  # the fixture's seam, undone
    sp = self.planner
    for name in ('sla', 'resolver', 'scc', 'events_sp'):
      setattr(planner, name, getattr(sp, name))
    planner.__dict__['fresh_limit'] = sp.fresh_limit  # the descriptors' per-planner state, shared with the rig's
    planner.__dict__['sign_raise'] = sp.sign_raise
    for name in ('modelV2', 'selfdriveState', 'controlsState', 'radarState', 'vehicleParameters'):
      self.sm[name] = usm[name]
      self.sm.alive[name] = self.sm.valid[name] = True
      self.sm.recv_time[name] = self.now
    self.sm['carState'] = CarStateProxy(usm['carState'])
    self.sm.logMonoTime = {'modelV2': int(self.now * 1e9)}
    self.sm.recv_frame = {}
    self.sm.updated = dict.fromkeys(self.sm, True)
    self.sm.all_checks = lambda service_list=None: True
    self.planner = planner
    self.combined = combined
    return self

  def drive(self, seconds, v_ego_mph, set_by_hand=None, engaged=True):
    self.begin_step(set_by_hand, engaged)
    cs = self.sm['carState']
    cs.vEgo = v_ego_mph * MPH
    cs.vCruise = self.set_speed * MPH * CV.MS_TO_KPH
    self.sm['controlsState'].longControlState = 'pid' if engaged else 'off'
    self.sm['selfdriveState'].enabled = engaged
    fixture._plan(self.sm, cs.vEgo, max(1., (cs.vEgo - .5) * 10.))
    for _ in range(int(round(seconds / DT_MDL))):
      self.tick()
      if self.mapd_publishing:
        self.sm.recv_time['liveMapDataSP'] = self.now
        self.sm['liveMapDataSP'].solutionExpiryMonoTime = expiry_ns(self.now - self.delivery_delay + EXPIRY_LEAD)
        self.sm.alive['liveMapDataSP'] = self.sm.valid['liveMapDataSP'] = True
      self.sm.recv_time['carStateSP'] = self.sm.recv_time['carState'] = self.now
      self.sm.logMonoTime['modelV2'] = int(self.now * 1e9)
      self.feed_gps()
      self.planner.update(self.sm)
      self.clear_manual_button()
    assert self.planner.combined_active == self.combined
    return self.sla.state, self.planner.output_v_target / MPH

  def snapshot(self):
    p = self.planner
    return (round(p.output_v_target / MPH, 4), p.source, round(float(p.a_cruise), 6), round(float(p.output_a_target), 6),
            p.mpc.source, p.model_controls_speed, p.combined_active)


@pytest.fixture(params=[False, True], ids=['combined-off', 'combined-on'])
def rig(request, monkeypatch):
  r = MessageRig('setUp')
  r.setUp()
  r.set_speed = 60
  r.sm['liveMapDataSP'].speedLimit = 65 * MPH
  r.sm['liveMapDataSP'].roadName = 'Ute Highway'
  enable(r)
  FullPlannerRig.build(r, monkeypatch, request.param)
  r.__class__ = FullPlannerRig
  camera(r, 0)
  r.drive(LAPSE, 60)  # engaged before any sign, then the camera's usual "none"
  yield r
  r.doCleanups()


def test_agreement_raises_the_cruise_candidate_above_the_selection(rig):
  camera(rig, 65)
  assert rig.drive(STEP, 60)[1] == pytest.approx(RAISED)
  assert rig.planner.source == PlanSource.speedLimitAssist
  assert rig.planner.sign_raise.active and rig.planner.sign_raise.above_selection
  assert rig.planner.a_cruise > 0.05  # the cruise law pulls toward the raised target from the selection
  assert rig.planner.output_a_target > 0.05  # nothing lower in the candidate set: the plan accelerates


@pytest.mark.parametrize('reading', [0, 60, 70])
def test_disagreement_or_no_camera_keeps_the_selection(rig, reading):
  camera(rig, reading)
  assert rig.drive(STEP, 60)[1] == pytest.approx(60)
  assert not rig.planner.sign_raise.active
  assert abs(rig.planner.a_cruise) < 0.05 and rig.planner.output_a_target < 0.05  # at the selection: nothing to gain


def test_stale_map_drops_the_raise_whatever_the_combined_setting(rig):
  camera(rig, 65)
  assert rig.drive(STEP, 60)[1] == pytest.approx(RAISED)
  rig.freeze()
  assert rig.drive(DT_MDL, 70)[1] == pytest.approx(60)
  assert not rig.planner.sign_raise.active
  assert rig.targets(40, v_ego_mph=70) == [60.] * 40


def test_lower_candidates_still_win_over_the_raise(rig):
  camera(rig, 65)
  assert rig.drive(STEP, 60)[1] == pytest.approx(RAISED)
  rig.sm['modelV2'].action.desiredAcceleration = -1.0  # the model wants to brake: combined admits it, plain sunnypilot has it
  rig.sm['modelV2'].velocity.x = [60 * MPH - j / 8. for j in range(33)]
  frames = arb.ENTER_CONFIRM_FRAMES + 20 if rig.combined else 2
  for _ in range(frames):
    rig.drive(DT_MDL, 60)
  assert rig.planner.output_v_target / MPH == pytest.approx(RAISED)  # the raise stands
  assert rig.planner.output_a_target < -0.5  # the brake wins the acceleration
  rig.planner.mpc = fixture.DeterministicMPC(-2.0)  # a lead in the MPC
  rig.drive(DT_MDL, 60)
  assert rig.planner.output_a_target == pytest.approx(-2.0, abs=1e-6)


def schedule(r, readings):
  trace = []
  for mph, limit, selection, seconds, engaged in [(0, 65, 60, LAPSE, True), (65, 65, 60, STEP, True), (65, 65, 60, 1., True), (0, 65, 60, 1., True),
                                                   (65, 75, 60, STEP, True), (75, 75, 60, 1., True), (75, 75, 59, 1., True),
                                                   (75, 0, 59, STEP, True), (75, 75, 59, STEP, False), (75, 75, 59, STEP, True)]:
    camera(r, mph if readings else 0)
    r.sm['liveMapDataSP'].speedLimitValid = limit > 0
    r.sm['liveMapDataSP'].speedLimit = (limit or 65) * MPH
    for _ in range(int(round(seconds / DT_MDL))):
      r.drive(DT_MDL, 62, set_by_hand=selection if selection != r.set_speed else None, engaged=engaged)
      trace.append(r.snapshot())
  return trace


def full_rig(monkeypatch, combined, toggle):
  r = MessageRig('setUp')
  r.setUp()
  r.set_speed = 60
  r.sm['liveMapDataSP'].speedLimit = 65 * MPH
  if toggle:
    enable(r)
  FullPlannerRig.build(r, monkeypatch, combined)
  r.__class__ = FullPlannerRig
  return r


@pytest.mark.parametrize('combined', [False, True], ids=['combined-off', 'combined-on'])
def test_toggle_off_is_todays_planner_output_frame_for_frame(monkeypatch, combined):
  traces = []
  for readings in (False, True):
    r = full_rig(monkeypatch, combined, toggle=False)
    try:
      traces.append(schedule(r, readings))
      assert not r.planner.sign_raise.active
    finally:
      r.doCleanups()
  assert traces[0] == traces[1]
  assert all(row[0] <= 60 for row in traces[0])


@pytest.mark.parametrize('combined', [False, True], ids=['combined-off', 'combined-on'])
def test_toggle_on_only_ever_raises_the_cruise_candidate(monkeypatch, combined):
  off = full_rig(monkeypatch, combined, toggle=False)
  try:
    base = schedule(off, True)
  finally:
    off.doCleanups()
  on = full_rig(monkeypatch, combined, toggle=True)
  try:
    trace = schedule(on, True)
  finally:
    on.doCleanups()
  assert any(a != b for a, b in zip(trace, base, strict=True))
  for row_on, row_off in zip(trace, base, strict=True):
    assert row_on[0] >= row_off[0]  # the target never lower than today's
    assert row_on[0] == row_off[0] or 60 < row_on[0] <= 85
    assert row_on[5:] == row_off[5:]  # who has the speed and whether combined is active: untouched
  assert max(row[0] for row in trace) == pytest.approx(85)  # 75 x 1.15 capped by the ceiling
