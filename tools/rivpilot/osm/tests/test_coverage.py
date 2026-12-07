from types import SimpleNamespace

import pytest

from tools.rivpilot.osm.coverage import (
  REVIEWED_ROLLING_STOP,
  Approach,
  CarSample,
  CrossingReview,
  Fix,
  PassRow,
  StopRow,
  _annotate_crossings,
  _approaches,
  _classify,
  _crossing_fraction,
  _merge_creep,
  _passes,
  _slow_events,
  _trip_boundary,
)
from tools.rivpilot.osm.lookup import Control, LookupStatus


def _samples(speeds):
  distance = 0.0
  for i, speed in enumerate(speeds):
    if i:
      distance += 0.2 * (speeds[i - 1] + speed) / 2
    yield CarSample(i * 0.2, 0, i * 0.2, speed, speed < 0.2, distance)


def test_counts_distinct_standstills_and_rolling_near_stop():
  samples = list(_samples([4, 4, 2, 0.3, 0.1] + [0.15] * 55 + [2, 4, 4, 1.9, 1.2, 1.3, 3, 4, 1.9, 0.1, 0.1]))
  events = [(sample.speed, event) for sample, event in _slow_events(samples)]
  assert events == [(0.1, "standstill"), (1.2, "near_stop"), (0.1, "standstill")]


def test_does_not_count_stops_during_log_gap():
  a = CarSample(0, 0, 59.9, 10, False, 20)
  b = CarSample(61, 2, 0.9, 0, True, 20)
  assert list(_slow_events([a, b])) == []


def test_crossing_requires_approach_direction_and_lateral_proximity():
  control = Control(1, "signal", 40, -105, 25, True, 0.9, 2, 90)
  before = Fix(0, 40, -105.0001, 90, 3, 2, 12)
  after = Fix(1, 40, -104.9999, 90, 3, 2, 12)
  offset = Fix(1, 40.001, -104.9999, 90, 3, 2, 12)
  assert _crossing_fraction(control, before, after) == pytest.approx(0.5)
  assert _crossing_fraction(control, after, before) is None
  assert _crossing_fraction(control, before, offset) is None


@pytest.mark.parametrize(("approach_speed", "at_speed"), [(0, False), (5, True)])
def test_crossing_at_speed_accounts_for_upstream_stop(approach_speed, at_speed):
  control = Control(1, "stop", 40, -105, 15, True, 0.9, 2, 90)
  cars = [
    CarSample(time, 0, time, speed, speed == 0, distance)
    for time, speed, distance in [(1, approach_speed, 4), (1.5, 4, 6), (2, 5, 9), (2.5, 6, 13), (3, 8, 17), (3.5, 8, 21)]
  ]
  fixes = [Fix(time, 40, lon, 90, 3, 2, speed) for time, lon, speed in [(1, -105.0002, 5), (2.5, -105.00005, 6), (3.5, -104.99995, 8)]]
  approaches = [Approach(fixes[0], cars[0], control)]
  rows = _passes("test", cars, [car.time for car in cars], fixes, approaches)
  assert len(rows) == 1
  assert rows[0].at_speed is at_speed


@pytest.mark.parametrize(
  ("distance", "applies", "status", "kind", "classification", "reason"),
  [
    (15, True, LookupStatus.CONTROL_AHEAD, "signal", "signal", "mapped_approach"),
    (10, True, LookupStatus.CONTROL_AHEAD, "flashing", "flashing", "mapped_approach"),
    (62, True, LookupStatus.CONTROL_AHEAD, "signal", "queued", "mapped_control_ahead"),
    (115, True, LookupStatus.CONTROL_AHEAD, "signal", "unmapped", "no_mapped_approach"),
    (18, None, LookupStatus.CONTROL_AHEAD, "stop", "map_miss", "uncertain_direction_or_match"),
    (12, False, LookupStatus.CLEAR_MAPPED_ROAD, "stop", "map_miss", "opposing_control_skipped"),
    (12, None, LookupStatus.AMBIGUOUS_MATCH, "stop", "map_miss", "ambiguous_road_match"),
  ],
)
def test_classify_distinguishes_queues_and_misses(distance, applies, status, kind, classification, reason):
  car = CarSample(20, 1, 20, 0, True, 100)
  fix = Fix(20, 40, -105, 90, 3, 1, 0)
  control = Control(1, kind, 40, -105, distance, applies, 0.95 if applies else 0.35, 2, 90)
  classified = _classify("test", car, "standstill", (40, -105), [Approach(fix, car, control, status)], [20])
  assert classified.classification == classification
  assert classified.reason == reason
  if classification != "unmapped":
    assert classified.control_kind == kind and classified.distance_m == distance


def test_classify_reports_missing_coordinates():
  car = CarSample(20, 1, 20, 0, True, 100)
  row = _classify("test", car, "standstill", (None, None), [], [])
  assert (row.classification, row.reason) == ("unmapped", "no_usable_gps")


@pytest.mark.parametrize(
  ("segment", "distance", "started", "ended", "expected"),
  [
    (0, 20, True, True, "trip_start"),
    (0, 20, False, True, "unmapped"),
    (0, 90, True, True, "unmapped"),
    (2, 180, True, True, "trip_end"),
    (2, 180, True, False, "unmapped"),
    (1, 180, True, True, "unmapped"),
  ],
)
def test_trip_boundary_requires_known_endpoint_and_short_distance(segment, distance, started, ended, expected):
  first = CarSample(0, 0, 0, 0, True, 0)
  last = CarSample(180, 2, 60, 0, True, 200)
  car = CarSample(100, segment, 20, 0, True, distance)
  row = StopRow("test", segment, 20, "standstill", 0, 40, -105, "unmapped", "no_mapped_approach")
  assert _trip_boundary(row, car, first, last, started=started, ended=ended).classification == expected


def test_queue_creep_merges_observations_but_keeps_distinct_controls_and_later_stops():
  cars = [
    CarSample(time, 1, time, speed, speed == 0, distance) for time, speed, distance in [(10, 0, 100), (14, 2.0, 104), (20, 0, 112), (25, 0, 117), (72, 0, 120)]
  ]
  events = [
    (car, StopRow("test", 1, car.time, "standstill", 0, 40, -105, kind, "mapped", node_id=node))
    for car, kind, node in [(cars[0], "queued", 7), (cars[2], "signal", 7), (cars[3], "stop", 8), (cars[4], "stop", 8)]
  ]
  rows = _merge_creep(events, cars, [car.time for car in cars])
  assert [(row.classification, row.node_id, row.observations) for row in rows] == [("signal", 7, 2), ("stop", 8, 1), ("stop", 8, 1)]


def test_distinct_signals_within_32_metres_are_both_counted():
  from tools.rivpilot.osm.lookup import local_xy

  a, b, c = (Fix(time, 40, -105 + east, 90, 3, 2, 12) for time, east in [(0, -0.0002), (2, 0), (4, 0.0002)])
  cars = [CarSample(time / 2, 0, time / 2, 9, False, 4.25 * time) for time in range(11)]
  controls = [
    Control(index, "signal", 40, -105 + offset, local_xy(-105 + offset, 40, fix.lon, fix.lat)[0], True, 1, 4, 90)
    for index, offset, fix in [(1, -0.0001, a), (2, 0.0001, b)]
  ]
  events = _passes("test", cars, [car.time for car in cars], [a, b, c], [Approach(a, cars[0], controls[0]), Approach(b, cars[4], controls[1])])
  assert [event.node_id for event in events] == [1, 2]


def test_independent_review_is_associated_with_only_the_reviewed_crossing():
  first = PassRow("test", 1, 20, "stop", 15, 40, -105, 8, True, 0.9)
  later = PassRow("test", 1, 36, "stop", 15, 40, -105, 8, True, 0.9)
  reviewed = CrossingReview("test", 1, 20.25, 15, REVIEWED_ROLLING_STOP)
  rows, matched = _annotate_crossings([first, later], [reviewed])
  assert [row.review for row in rows] == [REVIEWED_ROLLING_STOP, ""]
  assert matched == {reviewed}


@pytest.mark.parametrize("status", [LookupStatus.CONTROL_AHEAD, LookupStatus.AMBIGUOUS_FORK, LookupStatus.NO_COVERAGE, LookupStatus.AMBIGUOUS_MATCH])
def test_replay_keeps_passed_control_independent_of_ahead_status(monkeypatch, status):
  passed = Control(1, "stop", 40, -105, -3, True, 0.9, 2, 90)
  result = SimpleNamespace(control=None, next_control=None, excluded=None, passed_control=passed, status=status)
  monkeypatch.setattr("tools.rivpilot.osm.coverage.lookup_across", lambda *args, **kwargs: result)
  car = CarSample(20, 1, 20, 3, False, 100)
  fix = Fix(20, 40, -105, 90, 3, 1, 3)
  approaches = _approaches([], [car], [20], [fix])
  assert len(approaches) == 1 and approaches[0].control is passed
  assert approaches[0].status is (LookupStatus.AMBIGUOUS_MATCH if status is LookupStatus.AMBIGUOUS_MATCH else LookupStatus.CONTROL_AHEAD)
