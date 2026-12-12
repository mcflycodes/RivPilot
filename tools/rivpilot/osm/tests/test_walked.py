"""The lookup's statement about how far it walked before leaving coverage, and the extract's bounds, both used by the
combined speed map gate to tell 'no mapped control within the retained tiles' from 'no map here'."""
import math

import pytest

from tools.rivpilot.osm import testing as road
from tools.rivpilot.osm.lookup import CELL, E7, MAX_LOOKAHEAD_M, ControlMap, LookupStatus, lookup_across


@pytest.fixture(scope="module")
def database(tmp_path_factory):
  return road.build_road_db(tmp_path_factory.mktemp("osm") / "road.sqlite3")


def _lookup(controls, east, speed, lookahead):
  lat, lon = road.position(east)
  return controls.lookup(lat, lon, 90.0, speed, lookahead_m=lookahead)


def test_walked_distance_is_reported_only_when_the_walk_left_coverage(database):
  with ControlMap(database) as controls:
    ahead = _lookup(controls, 0.0, 10.0, 300.0)
    assert ahead.status is LookupStatus.CONTROL_AHEAD and ahead.walked_m is None
    clear = _lookup(controls, 200.0, 1.0, 60.0)  # the horizon is walked inside the retained tiles
    assert clear.status is LookupStatus.CLEAR_MAPPED_ROAD and clear.walked_m is None
    off = _lookup(controls, 200.0, 25.0, 600.0)  # the road leaves the retained tiles about 350 m on
    assert off.status is LookupStatus.NO_COVERAGE and off.walked_m == pytest.approx(350.0, abs=5.0)
    dropped = _lookup(controls, 600.0, 1.0, 60.0)  # the position's own tile was dropped, inside the extract
    assert dropped.status is LookupStatus.NO_COVERAGE and dropped.walked_m == 0.0


def test_leaving_the_extract_reports_no_walk(tmp_path):
  with ControlMap(road.build_road_db(tmp_path / "edge.sqlite3", covered_to=700.0)) as controls:
    assert controls.in_extract(*_cell(500.0)) and not controls.in_extract(*_cell(800.0))
    off = _lookup(controls, 200.0, 25.0, 600.0)  # leaves the retained tiles ~350 m on, still inside the extract
    assert off.status is LookupStatus.NO_COVERAGE and off.walked_m == pytest.approx(350.0, abs=5.0)
    outside = _lookup(controls, 800.0, 1.0, 60.0)
    assert outside.status is LookupStatus.NO_COVERAGE and outside.walked_m is None


def _cell(east):
  lat, lon = road.position(east)
  return math.floor(lon * E7 / CELL), math.floor(lat * E7 / CELL)


def test_walked_distance_survives_lookup_across(database):
  with ControlMap(database) as controls:
    lat, lon = road.position(200.0)
    result = lookup_across([controls], lat, lon, 90.0, 25.0, lookahead_m=600.0)
    assert result.status is LookupStatus.NO_COVERAGE and result.walked_m == pytest.approx(350.0, abs=5.0)


def test_the_lookahead_may_cover_a_motorway_stop(database):
  assert MAX_LOOKAHEAD_M >= 1000.0
  with ControlMap(database) as controls:
    result = _lookup(controls, 0.0, 30.0, 1000.0)
    assert result.status is LookupStatus.CONTROL_AHEAD


def test_bounds_in_degrees(database):
  with ControlMap(database) as controls:
    lon_min, lon_max, lat_min, lat_max = controls.bounds_deg
  lat0, lon0 = road.position(-5000.0, -5000.0)
  lat1, lon1 = road.position(1200.0 + 5000.0, 5000.0)
  assert (lon_min, lon_max, lat_min, lat_max) == pytest.approx((lon0, lon1, lat0, lat1), abs=1e-6)
