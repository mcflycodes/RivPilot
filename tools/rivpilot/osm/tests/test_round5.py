"""Endpoint, stop-line, and continuation evidence must survive road projection."""

import sqlite3

import pytest

from tools.rivpilot.osm.lookup import ControlMap, LookupStatus
from tools.rivpilot.osm.tests.test_lookup import _build, _query


@pytest.mark.parametrize("distance", [0.3, 3, 8])
@pytest.mark.parametrize("reverse_way", [False, True])
def test_stop_before_exit_edge_at_right_angle_bend(tmp_path, distance, reverse_way):
  nodes = {1: (0, -80, {}), 2: (0, 0, {"highway": "stop", "direction": "both"}), 3: (150, 0, {})}
  database = _build(tmp_path, nodes, [(101, (3, 2, 1) if reverse_way else (1, 2, 3), {})])
  entry = _query(database, 0, -distance, 0)
  assert entry.control is not None and entry.control.node_id == 2 and entry.control.applies is True
  exit_leg = _query(database, -distance, 0, 90)
  assert exit_leg.status is LookupStatus.CONTROL_AHEAD
  assert exit_leg.control is not None and exit_leg.control.node_id == 2 and exit_leg.control.applies is True
  assert exit_leg.control.distance_m == pytest.approx(distance, abs=0.02)
  short = _query(database, -distance, 0, 90, lookahead=distance / 2)
  assert short.control is None


@pytest.mark.parametrize("distance", [0.3, 2])
def test_duplicate_node_before_stop_keeps_uncertain_candidate(tmp_path, distance):
  nodes = {1: (-80, 0, {}), 2: (0, 0, {}), 3: (0, 0, {"highway": "stop", "direction": "both"}), 4: (150, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3, 4), {})])
  far = _query(database, -10, 0, 90)
  assert far.status is LookupStatus.INCOMPLETE_ROAD and far.control is None
  near = _query(database, -distance, 0, 90)
  assert near.status is LookupStatus.AMBIGUOUS_MATCH
  assert near.control is not None and near.control.node_id == 3 and near.control.applies is None
  assert near.control.confidence <= 0.35 and near.control.distance_m == pytest.approx(distance, abs=0.02)
  passed = _query(database, 2, 0, 90)
  assert passed.passed_control is not None and passed.passed_control.node_id == 3 and passed.passed_control.position == "passed"


@pytest.mark.parametrize("distance", [0.3, 2])
def test_name_change_at_stop_keeps_applicability(tmp_path, distance):
  nodes = {1: (-80, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "forward"}), 3: (150, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2), {"name": "Approach"}), (102, (2, 3), {"name": "Continuation"})])
  result = _query(database, -distance, 0, 90)
  assert result.status is LookupStatus.CONTROL_AHEAD
  assert result.control is not None and result.control.node_id == 2 and result.control.applies is True
  assert result.control.distance_m == pytest.approx(distance, abs=0.02)


def test_prestart_opposing_control_is_excluded_without_hiding_next(tmp_path):
  nodes = {
    1: (0, 0, {"highway": "stop", "direction": "backward"}),
    2: (40, 0, {"highway": "traffic_signals", "direction": "both"}),
    3: (150, 0, {}),
  }
  result = _query(_build(tmp_path, nodes, [(101, (1, 2, 3), {})]), -2, 0, 90)
  assert result.control is not None and result.control.node_id == 2 and result.control.applies is True
  assert result.excluded is not None and result.excluded.node_id == 1 and result.excluded.applies is False
  assert result.excluded.distance_m == pytest.approx(2, abs=0.02)


def test_prestart_crosswalk_uses_pending_junction_handling(tmp_path):
  nodes = {
    1: (0, 0, {"highway": "crossing", "crossing": "traffic_signals"}),
    2: (9, 0, {"highway": "traffic_signals"}),
    3: (150, 0, {}),
    4: (9, -60, {}),
    5: (9, 60, {}),
  }
  result = _query(_build(tmp_path, nodes, [(101, (1, 2, 3), {}), (102, (4, 2, 5), {})]), -2, 0, 90)
  assert result.control is not None and result.control.node_id == 1 and result.control.duplicate_of == 2
  assert result.next_control is not None and result.next_control.node_id == 2
  assert result.control.distance_m == pytest.approx(2, abs=0.02)
  assert result.next_control.distance_m == pytest.approx(11, abs=0.02)


@pytest.mark.parametrize("east", [-20, -8.7, -6])
def test_linked_crosswalk_and_junction_both_stay_visible(tmp_path, east):
  nodes = {
    1: (-60, 0, {}),
    2: (-9, 0, {"highway": "crossing", "crossing": "traffic_signals"}),
    3: (0, 0, {"highway": "traffic_signals"}),
    4: (80, 0, {}),
    5: (0, -60, {}),
    6: (0, 60, {}),
  }
  database = _build(tmp_path, nodes, [(101, (1, 2, 3, 4), {}), (102, (5, 3, 6), {})])
  result = _query(database, east, 0, 90)
  candidates = {c.node_id: c for c in (result.control, result.next_control, result.passed_control) if c is not None}
  assert set(candidates) == {2, 3}
  assert candidates[2].distance_m == pytest.approx(-9 - east, abs=0.02)
  assert candidates[3].distance_m == pytest.approx(-east, abs=0.02)
  assert all(c.applies is True for c in candidates.values())
  assert candidates[2].duplicate_of == 3
  if east <= -8.5:
    assert result.control.node_id == 2 and result.next_control.node_id == 3
  else:
    assert result.control.node_id == 3 and result.passed_control.node_id == 2


@pytest.mark.parametrize("end_status", [LookupStatus.AMBIGUOUS_FORK, LookupStatus.NO_COVERAGE])
def test_at_control_retains_ahead_walk_failure_status(tmp_path, end_status):
  endpoint = 130 if end_status is LookupStatus.NO_COVERAGE else 30
  nodes = {
    1: (-80, 0, {}),
    2: (0, 0, {"highway": "stop", "direction": "forward"}),
    3: (endpoint, 0, {}),
    4: (endpoint + 50, 15, {}),
    5: (endpoint + 50, -15, {}),
  }
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {}), (102, (3, 4), {}), (103, (3, 5), {})])
  if end_status is LookupStatus.NO_COVERAGE:
    with sqlite3.connect(database) as db:
      db.execute("DELETE FROM tile WHERE x >= -104999")
  result = _query(database, 0.3, 0, 90, lookahead=200)
  assert result.status is end_status
  assert result.control is not None and result.control.node_id == 2 and result.control.applies is True
  assert result.control.position == "at_control"


def test_area_way_cannot_create_a_road_junction(tmp_path):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "forward"}), 3: (60, 0, {}), 4: (60, 40, {}), 5: (0, 40, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {}), (102, (2, 3, 4, 5, 2), {"area": "yes"})])
  with sqlite3.connect(database) as db:
    assert db.execute("SELECT id FROM way ORDER BY id").fetchall() == [(101,)]
    assert db.execute("SELECT way FROM control_way WHERE control = 2").fetchall() == [(101,)]
  result = _query(database, -20, 0, 90)
  assert result.control is not None and result.control.node_id == 2 and result.control.applies is True


def test_schema_four_database_is_rejected(tmp_path):
  database = _build(tmp_path, {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "both"})}, [(101, (1, 2), {})])
  with sqlite3.connect(database) as db:
    db.execute("PRAGMA user_version = 4")
  with pytest.raises(ValueError, match="Unsupported OSM control database version 4"):
    with ControlMap(database):
      pytest.fail("Area-way filtering requires recompilation")
