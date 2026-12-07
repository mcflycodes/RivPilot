import pytest

from tools.watteva.osm.coverage import Approach, CarSample, Fix, _crossing_fraction, _passes, _slow_events
from tools.watteva.osm.lookup import Control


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
