"""Freshness and held-cap release composed with sign confirmation in both planner modes."""
from types import SimpleNamespace

import pytest

from .test_sla_sign_confirmed_raise_combined import rig as _combined_rig
from .test_sla_sign_confirmed_raise import camera, enable, Button
from .test_sla import DT_MDL, MPH, STEP
from openpilot.sunnypilot.mapd.live_map_data.solution_freshness import SolutionWatch


@pytest.fixture(params=[False, True], ids=['combined-off', 'combined-on'])
def rig(request, monkeypatch):
  yield from _combined_rig.__wrapped__(request, monkeypatch)


def acquire(r, enabled, limit=65., selection=60.):
  enable(r, enabled)
  r.set_speed = selection
  r.sm['liveMapDataSP'].speedLimit = limit * MPH
  camera(r, 0)
  r.drive(STEP, 55)
  camera(r, limit)
  r.drive(STEP, 55)
  assert r.planner.sign_raise.active == enabled


def expire(r):
  # A timing blip, not an invalid/zero road: the same qualified limit can recover.
  r.mapd_publishing = False
  r.sm['liveMapDataSP'].solutionExpiryMonoTime = round(r.now * 1e9)
  r.drive(DT_MDL, 55)


@pytest.mark.parametrize('enabled', [False, True], ids=['raise-off', 'raise-on'])
def test_duplicate_generation_does_not_cancel_sign_agreement(rig, enabled):
  acquire(rig, enabled)
  watch = SolutionWatch()
  watch.observe((1,), rig.now - 2.)
  expiry = watch.observe((2,), rig.now - 1.)
  assert watch.observe((2,), rig.now) == expiry
  rig.mapd_publishing = False
  rig.sm['liveMapDataSP'].solutionExpiryMonoTime = round(expiry * 1e9)
  for _ in range(20):
    rig.drive(DT_MDL, 55)
    assert rig.planner.fresh_limit.deadline is None
    assert rig.planner.sign_raise.active == enabled
  rig.mapd_publishing = True
  rig.drive(DT_MDL, 55)
  assert rig.planner.sign_raise.active == enabled


@pytest.mark.parametrize('enabled', [False, True], ids=['raise-off', 'raise-on'])
def test_bridged_blip_keeps_base_qualification_but_cancels_raise_until_stable(rig, enabled):
  acquire(rig, enabled)
  expire(rig)
  f, sign = rig.planner.fresh_limit, rig.planner.sign_raise
  deadline = f.deadline
  assert deadline is not None and not sign.active
  if enabled:
    assert sign.event == 'cancel:map'
  rig.mapd_publishing = True
  rig.drive(DT_MDL, 55)
  assert f.recovering and f.applied is not None
  for _ in range(39):
    assert f.deadline == deadline and not sign.active
    assert not f.loss_pending
    assert rig.sla.reported_v_target / MPH == pytest.approx(60.)
    rig.drive(DT_MDL, 55)
  rig.drive(2 * DT_MDL, 55)
  assert f.deadline is None and not f.loss_pending
  assert sign.active == enabled
  assert rig.sla.reported_v_target / MPH == pytest.approx(74.75 if enabled else 60.)


@pytest.mark.parametrize('enabled', [False, True], ids=['raise-off', 'raise-on'])
@pytest.mark.parametrize('phase', [DT_MDL, STEP], ids=['grace', 'lost'])
@pytest.mark.parametrize('action', ['accel', 'accumulated', 'selection'])
def test_held_release_inhibits_old_camera_and_new_agreement_works(rig, enabled, phase, action):
  acquire(rig, enabled, limit=25., selection=46.)
  expire(rig)
  rig.drive(phase, 55)
  if action == 'accel':
    rig.sm['carState'].buttonEvents = [SimpleNamespace(type=Button.accelCruise, pressed=True)]
  elif action == 'accumulated':
    rig.sm['selfdriveStateSP'] = SimpleNamespace(buttonsPressed=0, buttonsReleaseToggle=1 << int(Button.accelCruise))
  else:
    rig.set_speed = 56.
  assert rig.drive(DT_MDL, 55)[1] == pytest.approx(rig.set_speed)
  f, sign = rig.planner.fresh_limit, rig.planner.sign_raise
  assert f.hold_released and not sign.active
  if enabled:
    assert sign.inhibit == pytest.approx(25 * MPH)
  rig.sm['carState'].buttonEvents = []
  assert rig.drive(.5, 55)[1] == pytest.approx(rig.set_speed)
  assert not sign.active
  # Ordinary SLA re-caps after qualification, but the old camera reading is inhibited.
  rig.mapd_publishing = True
  assert rig.drive(STEP, 55)[1] == pytest.approx(28.75)
  assert not f.hold_released and not sign.active
  # A distinguishable new sign and a fully qualified map limit re-arm normally.
  camera(rig, 65.)
  rig.sm['liveMapDataSP'].speedLimit = 65 * MPH
  assert rig.drive(STEP, 55)[1] == pytest.approx(74.75 if enabled else rig.set_speed)
  assert sign.active == enabled


@pytest.mark.parametrize('enabled', [False, True], ids=['raise-off', 'raise-on'])
def test_stalled_generation_cancels_raise_at_expiry_without_waiting_for_grace(rig, enabled):
  acquire(rig, enabled)
  origin = rig.now - 1.
  watch = SolutionWatch()
  watch.observe((1,), origin)
  expiry = watch.observe((2,), rig.now)
  rig.mapd_publishing = False
  rig.sm['liveMapDataSP'].solutionExpiryMonoTime = round(expiry * 1e9)
  for _ in range(100):
    # A live bridge retransmits the frozen generation; neither age nor expiry renews.
    rig.sm.recv_time['liveMapDataSP'] = rig.now
    rig.drive(DT_MDL, 55)
    if rig.now > expiry:
      assert not rig.planner.sign_raise.active
    if rig.now > origin + 5.5:
      assert rig.planner.fresh_limit.applied is None
