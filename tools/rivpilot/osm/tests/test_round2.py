"""Safety regressions reproduced against d83a012c6 before the round-two fixes."""

import sqlite3

import pytest

from tools.rivpilot.osm.tests.test_lookup import _build, _query


def test_divided_road_ahead_stop_is_primary(tmp_path):
  nodes = {
    1: (0, -80, {}),
    2: (0, -8, {"highway": "stop", "direction": "forward"}),
    3: (0, 0, {}),
    4: (0, 4, {"highway": "stop", "direction": "forward"}),
    5: (0, 16, {}),
    6: (0, 80, {}),
    10: (-60, 0, {}),
    11: (60, 0, {}),
    12: (-60, 16, {}),
    13: (60, 16, {}),
  }
  ways = [(101, (1, 2, 3, 4, 5, 6), {}), (102, (10, 3, 11), {"oneway": "yes"}), (103, (13, 5, 12), {"oneway": "yes"})]
  result = _query(_build(tmp_path, nodes, ways), 0, 2, 0)
  assert result.control is not None and result.control.node_id == 4 and result.control.applies is True
  assert result.control.distance_m == pytest.approx(2, abs=0.02)
  assert result.passed_control is not None and result.passed_control.node_id == 2 and result.passed_control.applies is True
  assert result.passed_control.distance_m == pytest.approx(-10, abs=0.02)


@pytest.mark.parametrize(("oneway", "direction", "east", "bearing"), [("yes", "backward", -25, 90), ("-1", "forward", 25, 270)])
def test_illegal_oneway_direction_is_uncertain(tmp_path, oneway, direction, east, bearing):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": direction}), 3: (60, 0, {})}
  result = _query(_build(tmp_path, nodes, [(101, (1, 2, 3), {"oneway": oneway})]), east, 0, bearing)
  assert result.control is not None and result.control.applies is None and result.control.confidence <= 0.35
  assert result.excluded is None


@pytest.mark.parametrize(("direction", "east", "bearing"), [("E", 20, 270), ("west", -20, 90), ("ESE", 20, 270)])
def test_opposing_compass_is_never_excluded(tmp_path, direction, east, bearing):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": direction}), 3: (60, 0, {})}
  result = _query(_build(tmp_path, nodes, [(101, (1, 2, 3), {})]), east, 0, bearing)
  assert result.control is not None and result.control.applies is None and result.control.confidence <= 0.35
  assert result.excluded is None


@pytest.mark.parametrize("direction", ["90", "90°"])
def test_numeric_compass_is_metadata_only(tmp_path, direction):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": direction}), 3: (60, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {})])
  aligned = _query(database, -20, 0, 90)
  assert aligned.control is not None and aligned.control.applies is None and aligned.control.tag_bearing == 90
  assert aligned.control.confidence <= 0.35 and aligned.excluded is None
  opposite = _query(database, 20, 0, 270)
  assert opposite.control.applies is None and opposite.excluded is None


@pytest.mark.parametrize("tags", [{}, {"direction": "forward"}, {"stop": "minor", "direction": "forward"}])
@pytest.mark.parametrize("terminates_at_start", [False, True])
def test_junction_stop_resolves_only_terminating_arrival(tmp_path, tags, terminates_at_start):
  if terminates_at_start and tags.get("direction") == "forward":
    tags = tags | {"direction": "backward"}
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop"} | tags), 3: (60, 0, {}), 4: (0, 60, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {"highway": "primary"}), (102, (2, 4) if terminates_at_start else (4, 2), {})])
  arrival = _query(database, 0, 25, 180)
  assert arrival.control is not None and arrival.control.applies is True and arrival.control.approach_way_id == 102
  for east, bearing in [(-25, 90), (25, 270)]:
    through = _query(database, east, 0, bearing)
    assert through.control is not None and through.control.applies is None and through.control.confidence <= 0.35
    assert through.excluded is None


@pytest.mark.parametrize(("direction", "east", "bearing"), [("forward", -25, 90), ("backward", 25, 270)])
def test_consistently_oriented_way_split_keeps_direction(tmp_path, direction, east, bearing):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": direction}), 3: (60, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2), {}), (102, (2, 3), {})])
  result = _query(database, east, 0, bearing)
  assert result.control is not None and result.control.applies is True
  opposite = _query(database, -east, 0, (bearing + 180) % 360)
  assert opposite.control is None and opposite.excluded is not None and opposite.excluded.applies is False


def test_duplicate_location_break_is_not_clear_road(tmp_path):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {}), 3: (0, 0, {}), 4: (30, 0, {"highway": "stop", "direction": "both"}), 5: (60, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3, 4, 5), {})])
  result = _query(database, -20, 0, 90)
  assert result.status.value == "incomplete_road"
  assert result.control is None


@pytest.mark.parametrize("end_status", ["ambiguous_fork", "no_coverage"])
def test_passed_stop_preserves_ahead_walk_status(tmp_path, end_status):
  nodes = {
    1: (-60, 0, {}),
    2: (0, 0, {"highway": "stop", "direction": "forward"}),
    3: (30, 0, {}),
    4: (60, 15, {}),
    5: (60, -15, {}),
  }
  if end_status == "no_coverage":
    nodes[3] = (130, 0, {})
    nodes[4] = (180, 15, {})
    nodes[5] = (180, -15, {})
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {}), (102, (3, 4), {}), (103, (3, 5), {})])
  if end_status == "no_coverage":
    # Remove continuation tiles, leaving the query's matched edge available.
    with sqlite3.connect(database) as db:
      db.execute("DELETE FROM tile WHERE x >= -104999")
  result = _query(database, 3, 0, 90, lookahead=200)
  assert result.status.value == end_status
  assert result.control is None
  assert result.passed_control is not None and result.passed_control.node_id == 2
  assert result.passed_control.applies is True


@pytest.mark.parametrize("tag", ["forward", "backward"])
def test_inconsistently_oriented_split_stays_uncertain(tmp_path, tag):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": tag}), 3: (60, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2), {}), (102, (3, 2), {})])
  for east, bearing in [(-25, 90), (25, 270)]:
    result = _query(database, east, 0, bearing)
    assert result.control is not None and result.control.applies is None and result.excluded is None


@pytest.mark.parametrize("tags", [{"direction": "backward"}, {"direction": "forward", "stop:direction": "backward"}])
def test_junction_tag_conflicting_with_arrival_stays_uncertain(tmp_path, tags):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop"} | tags), 3: (60, 0, {}), 4: (0, 60, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {}), (102, (4, 2), {})])
  for east, north, bearing in [(-25, 0, 90), (0, 25, 180)]:
    result = _query(database, east, north, bearing)
    assert result.control is not None and result.control.applies is None and result.excluded is None


def test_near_signal_is_primary_without_hiding_passed_stop(tmp_path):
  nodes = {
    1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "forward"}),
    3: (12, 0, {"highway": "traffic_signals", "direction": "forward"}), 4: (80, 0, {}),
  }
  result = _query(_build(tmp_path, nodes, [(101, (1, 2, 3, 4), {})]), 10, 0, 90)
  assert result.control is not None and result.control.node_id == 3 and result.control.applies is True
  assert result.passed_control is not None and result.passed_control.node_id == 2 and result.passed_control.applies is True


def test_lookup_across_keeps_passed_stop_and_primary_far_signal(tmp_path):
  from tools.rivpilot.osm.lookup import ControlMap, lookup_across
  from tools.rivpilot.osm.tests.test_lookup import _position

  stop_nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "forward"}), 4: (80, 0, {})}
  signal_nodes = {1: (-60, 0, {}), 3: (60, 0, {"highway": "traffic_signals", "direction": "forward"}), 4: (80, 0, {})}
  stop_path = _build(tmp_path / "stop", stop_nodes, [(101, (1, 2, 4), {})])
  signal_path = _build(tmp_path / "signal", signal_nodes, [(101, (1, 3, 4), {})])
  with ControlMap(stop_path) as stop_map, ControlMap(signal_path) as signal_map:
    for maps in [(stop_map, signal_map), (signal_map, stop_map)]:
      result = lookup_across(maps, *_position(3, 0), 90, 8)
      assert result.control is not None and result.control.node_id == 3 and result.control.applies is True
      assert result.passed_control is not None and result.passed_control.node_id == 2 and result.passed_control.applies is True
      assert result.next_control is None
