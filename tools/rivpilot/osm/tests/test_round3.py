"""Regressions for the schema and candidate contract after round two."""

import sqlite3

import pytest

from tools.rivpilot.osm.lookup import ControlMap, LookupStatus
from tools.rivpilot.osm.tests.test_lookup import _build, _query


def _junction_database(tmp_path, tags, stem="residential", through="residential"):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop"} | tags), 3: (60, 0, {}), 4: (0, 60, {})}
  return _build(tmp_path, nodes, [(101, (1, 2, 3), {"highway": through}), (102, (4, 2), {"highway": stem})])


def test_version_two_database_is_rejected(tmp_path):
  database = _junction_database(tmp_path, {})
  with sqlite3.connect(database) as db:
    db.execute("PRAGMA user_version = 2")
  with pytest.raises(ValueError, match="Unsupported OSM control database version 2"):
    with ControlMap(database):
      pytest.fail("A stale database must never be queried")


def test_builder_publishes_schema_six(tmp_path):
  database = _junction_database(tmp_path, {})
  with sqlite3.connect(database) as db:
    assert db.execute("PRAGMA user_version").fetchone() == (6,)
    assert db.execute("SELECT count(*) FROM coverage").fetchone()[0] >= 1
  with ControlMap(database) as controls:
    assert controls is not None


@pytest.mark.parametrize("direction", ["S", "180"])
def test_compass_does_not_change_terminating_arrival(tmp_path, direction):
  database = _junction_database(tmp_path, {"direction": direction})
  stem = _query(database, 0, 25, 180)
  assert stem.control is not None and stem.control.node_id == 2 and stem.control.applies is True
  assert stem.excluded is None
  for east, bearing in [(-25, 90), (25, 270)]:
    through = _query(database, east, 0, bearing)
    assert through.control is not None and through.control.applies is None and through.excluded is None


@pytest.mark.parametrize("gap", [20, 30, 40])
def test_candidate_union_preserves_stop_and_primary_ahead_signal(tmp_path, gap):
  nodes = {
    1: (-60, 0, {}),
    2: (0, 0, {"highway": "stop", "direction": "forward"}),
    3: (gap, 0, {"highway": "traffic_signals", "direction": "forward"}),
    4: (gap + 60, 0, {}),
  }
  database = _build(tmp_path, nodes, [(101, (1, 2, 3, 4), {})])
  for east in (0.4, 1, 3, 10, 14, 16):
    result = _query(database, east, 0, 90)
    candidates = {c.node_id: c for c in (result.control, result.passed_control, result.next_control) if c is not None}
    assert set(candidates) == ({2, 3} if east <= 15 else {3})
    assert all(c.applies is True for c in candidates.values())
    assert result.status is LookupStatus.CONTROL_AHEAD
    assert result.control is not None and result.control.node_id == (2 if east <= 0.5 else 3)
    assert candidates[3].distance_m == pytest.approx(gap - east, abs=0.02)
    if east <= 15:
      assert candidates[2].distance_m == pytest.approx(-east, abs=0.02)
    if 0.5 < east <= 15:
      assert result.passed_control is not None and result.passed_control.node_id == 2


@pytest.mark.parametrize(("stem", "through"), [("primary", "residential"), ("secondary", "tertiary")])
@pytest.mark.parametrize("tags", [{}, {"direction": "forward"}])
def test_higher_class_terminating_arrival_is_uncertain(tmp_path, stem, through, tags):
  database = _junction_database(tmp_path, tags, stem, through)
  for east, north, bearing in [(0, 25, 180), (-25, 0, 90), (25, 0, 270)]:
    result = _query(database, east, north, bearing)
    assert result.control is not None and result.control.node_id == 2
    assert result.control.applies is None and result.control.confidence <= 0.35 and result.excluded is None
