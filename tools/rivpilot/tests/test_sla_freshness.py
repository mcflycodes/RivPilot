"""Timing regressions: fixed generation expiry, recovery and direct sign transitions."""
from types import SimpleNamespace

import pytest

from . import host_env  # noqa: F401 must precede cereal/controls imports
from openpilot.sunnypilot.mapd.live_map_data.solution_freshness import END_TO_END_BUDGET, MAX_SOLUTION_AGE, SolutionWatch
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit import limit_freshness as lf


def rig():
  sm = {"liveMapDataSP": SimpleNamespace(solutionExpiryMonoTime=0, speedLimitValid=True, speedLimit=20.), "gpsLocation": SimpleNamespace(hasFix=True)}

  class Messages(dict):
    alive = dict.fromkeys(sm, True)
    valid = dict.fromkeys(sm, True)
    recv_time = dict.fromkeys(sm, 0.)

  sm = Messages(sm)
  res = SimpleNamespace(speed_limit=20., speed_limit_final_last=23., source=lf.SpeedLimitSource.map,
                        _gps_location_service="gpsLocation", distance=0.)
  return lf.FreshLimit(), sm, res


def frame(fresh, sm, res, now, value=20., valid=True, expiry=None):
  sm.recv_time = dict.fromkeys(sm, now)
  sm.valid["liveMapDataSP"] = valid
  sm["liveMapDataSP"].solutionExpiryMonoTime = round((now + 1.5 if expiry is None else expiry) * 1e9)
  res.speed_limit, res.speed_limit_final_last = value, value * 1.15
  return fresh.update(sm, res, True, now)


def qualified():
  fresh, sm, res = rig()
  frame(fresh, sm, res, 10.)
  assert frame(fresh, sm, res, 12.) == 20.
  return fresh, sm, res


def test_duplicate_generation_tick_covers_next_publish_without_renewing_expiry():
  watch = SolutionWatch()
  assert watch.observe((1,), 10.) == 0.
  expiry = watch.observe((2,), 11.)
  assert watch.observe((2,), 12.) == expiry
  assert expiry >= 13.  # consumers retain the duplicate until the next 1 Hz publish
  assert watch.observe((2,), expiry + .001) == 0.
  assert MAX_SOLUTION_AGE + lf.GRACE == END_TO_END_BUDGET <= 6.


def test_real_stall_loses_limit_within_budget():
  fresh, sm, res = qualified()
  origin, expiry = 12., 12. + MAX_SOLUTION_AGE
  for i in range(1, 122):
    now = origin + i * .05
    value = frame(fresh, sm, res, now, expiry=expiry)
    if now > origin + END_TO_END_BUDGET:
      assert value == 0.
  assert fresh.loss_pending


def test_same_limit_returns_inside_grace_without_loss_or_requalification():
  fresh, sm, res = qualified()
  frame(fresh, sm, res, 12.05, expiry=12.)
  for i in range(51):
    assert frame(fresh, sm, res, 12.5 + i * .05) == 20.
    assert not fresh.loss_pending


def test_flicker_cannot_renew_original_grace():
  for timing_gap in (False, True):
    fresh, sm, res = qualified()
    for now, valid in ((12.1, False), (13.5, True), (13.6, False), (13.9, True), (14.1, False)):
      frame(fresh, sm, res, now, valid=valid or timing_gap,
            expiry=now - .1 if timing_gap and not valid else None)
    assert fresh.speed_limit == 0.
    assert fresh.loss_pending
    assert frame(fresh, sm, res, 14.2) == 0.


@pytest.mark.parametrize("value", [10., 30.])
def test_nonzero_change_has_no_loss_frame_and_preserves_qualification_timing(value):
  fresh, sm, res = qualified()
  for i in range(40):
    assert frame(fresh, sm, res, 12.125 + i * .05, value=value) == 20.
    assert not fresh.loss_pending
  assert frame(fresh, sm, res, 14.125, value=value) == value
  assert not fresh.loss_pending


@pytest.mark.parametrize("failure", ["zero", "invalid", "gps", "expiry"])
def test_strict_loss_for_unusable_road_or_envelope(failure):
  fresh, sm, res = qualified()
  if failure == "gps":
    sm["gpsLocation"].hasFix = False
  for now in (12.1, 14.1):
    value = frame(fresh, sm, res, now, value=0. if failure == "zero" else 20.,
                  valid=failure != "invalid", expiry=11. if failure == "expiry" else None)
  assert value == 0.
  assert fresh.loss_pending


@pytest.mark.parametrize("failure", ["zero", "invalid", "gps"])
def test_explicit_loss_does_not_reuse_qualification_after_short_gap(failure):
  fresh, sm, res = qualified()
  sm["liveMapDataSP"].speedLimitValid = failure != "zero"
  sm["gpsLocation"].hasFix = failure != "gps"
  frame(fresh, sm, res, 12.05, value=0. if failure == "zero" else 20., valid=failure != "invalid")
  sm["liveMapDataSP"].speedLimitValid = True
  sm["gpsLocation"].hasFix = True
  frame(fresh, sm, res, 12.5)
  assert frame(fresh, sm, res, 14.125) == 0.
  assert fresh.loss_pending
  assert frame(fresh, sm, res, 14.5) == 20.
