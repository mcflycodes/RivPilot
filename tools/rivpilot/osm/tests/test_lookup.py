import math
import sqlite3
import xml.etree.ElementTree as ET

import pytest

from tools.rivpilot.osm.build import build
from tools.rivpilot.osm.lookup import METRES_PER_DEGREE, ControlMap, LookupStatus, lookup_across

LAT, LON = 40.0, -105.0


def _position(east, north):
  return LAT + north / METRES_PER_DEGREE, LON + east / (METRES_PER_DEGREE * math.cos(math.radians(LAT)))


def _build(temp, nodes, ways):
  root = ET.Element("osm", version="0.6")
  for node_id, (east, north, tags) in nodes.items():
    lat, lon = _position(east, north)
    node = ET.SubElement(root, "node", id=str(node_id), lat=f"{lat:.8f}", lon=f"{lon:.8f}", version="1")
    for key, value in tags.items():
      ET.SubElement(node, "tag", k=key, v=value)
  for ident, references, details in ways:
    way = ET.SubElement(root, "way", id=str(ident), version="1")
    for ref in references:
      ET.SubElement(way, "nd", ref=str(ref))
    for key, value in ({"highway": "residential"} | details).items():
      ET.SubElement(way, "tag", k=key, v=value)
  temp.mkdir(exist_ok=True)
  source = temp / "controls.osm"
  ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)
  output = temp / "controls.sqlite3"
  build(source, output)
  return output


@pytest.fixture(scope="module")
def database(tmp_path_factory):
  # Main Street is east-west. Cross Street has a southbound stop just before
  # the junction. A separate cycleway has a light closer to the approach.
  nodes = {
    1: (-130, 0, {}),
    2: (-90, 0, {"highway": "crossing", "crossing": "traffic_signals"}),
    3: (-70, 0, {"highway": "crossing", "crossing:signals": "yes"}),
    4: (-45, 0, {"highway": "traffic_signals", "traffic_signals:direction": "forward"}),
    5: (0, 0, {}),
    6: (42, 22, {}),
    7: (85, 22, {"highway": "stop", "stop": "all"}),
    8: (140, 22, {}),
    9: (0, 85, {}),
    10: (0, 15, {"highway": "stop", "stop": "minor", "stop:direction": "forward"}),
    11: (0, -70, {}),
    12: (85, 80, {}),
    13: (85, -45, {}),
    14: (-120, 5, {}),
    15: (-100, 5, {"highway": "traffic_signals"}),
    16: (-85, 5, {}),
    17: (-90, -2, {"highway": "traffic_signals"}),
    18: (200, 100, {}),
    19: (240, 100, {"highway": "stop"}),
    20: (290, 100, {}),
    21: (200, 140, {}),
    22: (240, 140, {"highway": "stop", "direction": "backward"}),
    23: (300, 140, {}),
    24: (200, 220, {}),
    25: (240, 220, {"highway": "stop", "stop:direction": "backward", "direction": "forward"}),
    26: (300, 220, {}),
    27: (-130, 10, {}),
    28: (-70, 10, {}),
    29: (0, 10, {}),
    30: (390, 120, {}),
    31: (430, 120, {"highway": "stop", "stop": "minor"}),
    32: (450, 120, {}),
    33: (480, 120, {}),
    34: (450, 160, {}),
  }
  ways = [
    (101, (1, 2, 3, 4, 5, 6, 7, 8), {"name": "Main Street"}),
    (102, (9, 10, 5, 11), {"name": "Cross Street"}),
    (103, (12, 7, 13), {}),
    (104, (14, 15, 16), {"highway": "cycleway"}),
    (105, (18, 19, 20), {"oneway": "-1"}),
    (106, (21, 22, 23), {}),
    (107, (24, 25, 26), {}),
    (108, (27, 28, 29), {"highway": "service"}),
    (109, (30, 31, 32, 33), {}),
    (110, (32, 34), {}),
  ]
  return _build(tmp_path_factory.mktemp("osm"), nodes, ways)


@pytest.fixture
def lookup(database):
  with ControlMap(database) as maps:

    def query(east, north, bearing, lookahead=150):
      return maps.lookup(*_position(east, north), bearing, 8, lookahead_m=lookahead).control

    yield query


def test_pedestrian_and_detached_signals_excluded(lookup, database):
  result = lookup(-118, 0, 90)
  assert result is not None and result.node_id == 2 and result.applies is True
  with sqlite3.connect(database) as db:
    assert dict(db.execute("SELECT id, kind FROM control WHERE id IN (2, 3, 15, 17)")) == {
      2: "signalized_crossing",
      3: "signalized_crossing",
      15: "off_road_signal",
      17: "off_road_signal",
    }
    assert db.execute("SELECT way FROM control_way WHERE control=4").fetchall() == [(101,)]


def test_next_ahead_follows_polyline(lookup):
  result = lookup(-20, 0, 90)
  assert result is not None and result.node_id == 7 and result.kind == "all_way_stop"
  assert result.distance_m == pytest.approx(20 + math.hypot(42, 22) + 43, abs=0.15)
  assert lookup(-20, 0, 90, lookahead=100) is None


@pytest.mark.parametrize(
  ("east", "north", "bearing", "expected", "lookahead"),
  [
    (-53, 0, 90, 4, 150),
    (-20, 0, 270, None, 35),
    (0, 26, 180, 10, 150),
    (0, -25, 0, None, 150),
    (270, 100, 270, 19, 150),
    (210, 100, 90, None, 150),
    (272, 140, 270, 22, 150),
    (219, 140, 90, None, 150),
    (405, 120, 90, 31, 150),
    (446, 120, 270, 31, 150),
  ],
)
def test_direction(lookup, east, north, bearing, expected, lookahead):
  result = lookup(east, north, bearing, lookahead)
  if expected is None:
    assert result is None
  else:
    assert result is not None and result.node_id == expected
    if expected == 31:
      assert result.applies is None and result.confidence <= 0.35
    else:
      assert result.applies is True


def test_direction_conflict_is_uncertain(lookup):
  result = lookup(210, 220, 90)
  assert result is not None and result.node_id == 25
  assert result.applies is None and result.confidence <= 0.35


def test_perpendicular_approach_uses_its_own_control(lookup):
  assert lookup(-17, 0, 90, lookahead=45) is None
  crossing = lookup(0, 21, 180, lookahead=45)
  assert crossing is not None and crossing.node_id == 10 and crossing.approach_way_id == 102


@pytest.mark.parametrize(("north", "bearing"), [(46, 180), (-16, 0)])
def test_all_way_stop_applies_on_cross_street(lookup, north, bearing):
  result = lookup(85, north, bearing)
  assert result is not None and result.node_id == 7 and result.applies is True


def test_ambiguous_parallel_road(database):
  with ControlMap(database) as controls:
    result = controls.lookup(*_position(-80, 5), 90, 8)
  assert result.status is LookupStatus.AMBIGUOUS_MATCH
  assert result.control is not None and result.control.applies is None


def _query(database, east, north, bearing, lookahead=100):
  with ControlMap(database) as controls:
    return controls.lookup(*_position(east, north), bearing, 8, lookahead_m=lookahead)


@pytest.mark.parametrize("has_junction", [True, False])
def test_direction_inference_follows_split_and_ignores_driveway(tmp_path, has_junction):
  nodes = {
    1: (0, -85, {}),
    2: (0, -29, {}),
    3: (0, -23, {"highway": "stop", "stop": "minor"}),
    4: (0, -8, {}),
    5: (0, 0, {}),
    6: (0, 60, {}),
    7: (-50, 0, {}),
    8: (50, 0, {}),
    9: (-42, -29, {}),
  }
  ways = [
    (101, (1, 2, 3, 4), {"name": "North Street"}),
    (102, (4, 5, 6), {"name": "North Street"}),
    (103, (9, 2), {"highway": "service", "service": "driveway"}),
  ]
  if has_junction:
    ways.append((104, (7, 5, 8), {"highway": "primary"}))
  database = _build(tmp_path, nodes, ways)
  with sqlite3.connect(database) as db:
    assert db.execute("SELECT direction FROM control WHERE id = 3").fetchone()[0] == ("inferred_forward" if has_junction else "unknown")
  for north, bearing in [(-47, 0), (-14, 180)]:
    found = _query(database, 0, north, bearing)
    assert found.status is LookupStatus.CONTROL_AHEAD
    assert found.control is not None and found.control.node_id == 3
    assert found.control.applies is None and found.control.confidence <= 0.35


@pytest.mark.parametrize(("east", "position"), [(0.4, "at_control"), (1, "passed"), (3, "passed"), (14, "passed")])
def test_recently_passed_stop_stays_visible_for_latch(tmp_path, east, position):
  nodes = {
    1: (-60, 0, {}),
    2: (0, 0, {"highway": "stop", "direction": "forward"}),
    3: (40, 0, {"highway": "traffic_signals", "direction": "forward"}),
    4: (80, 0, {}),
  }
  database = _build(tmp_path, nodes, [(101, (1, 2, 3, 4), {})])
  result = _query(database, east, 0, 90)
  assert result.status is LookupStatus.CONTROL_AHEAD
  retained = result.control if position == "at_control" else result.passed_control
  ahead = result.next_control if position == "at_control" else result.control
  assert retained is not None and retained.node_id == 2
  assert retained.applies is True and retained.position == position
  assert retained.distance_m == pytest.approx(-east, abs=0.02)
  assert ahead is not None and ahead.node_id == 3 and ahead.applies is True
  assert ahead.position == "ahead"
  if position == "passed":
    assert result.next_control is None
  later = _query(database, 16, 0, 90)
  assert later.control is not None and later.control.node_id == 3 and later.control.position == "ahead"


def test_opposite_untagged_approach_signal_is_uncertain(tmp_path):
  nodes = {
    1: (-65, 0, {}),
    2: (-22, 0, {"highway": "traffic_signals"}),
    3: (0, 0, {}),
    4: (22, 0, {"highway": "traffic_signals"}),
    5: (65, 0, {}),
    6: (0, -30, {}),
    7: (0, 30, {}),
  }
  database = _build(tmp_path, nodes, [(101, (1, 2, 3, 4, 5), {}), (102, (6, 3, 7), {})])
  with sqlite3.connect(database) as db:
    assert list(db.execute("SELECT id, direction FROM control ORDER BY id")) == [(2, "inferred_forward"), (4, "inferred_backward")]
  result = _query(database, 0, 0, 90)
  assert result.control is not None and result.control.node_id == 4
  assert result.control.applies is None and result.control.confidence <= 0.35


@pytest.mark.parametrize(("stop_tag", "direction"), [("minor", "both"), (None, "both"), ("minor", "E")])
def test_junction_stop_does_not_infer_all_way_priority(tmp_path, stop_tag, direction):
  tags = {"highway": "stop", "direction": direction}
  if stop_tag is not None:
    tags["stop"] = stop_tag
  nodes = {1: (-60, 0, {}), 2: (0, 0, tags), 3: (60, 0, {}), 4: (0, 50, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {"highway": "primary"}), (102, (4, 2), {})])
  for east, north, bearing in [(-22, 0, 90), (0, 24, 180)]:
    result = _query(database, east, north, bearing)
    assert result.control is not None and result.control.node_id == 2
    expected = True if direction == "E" and east == 0 else None
    assert result.control.applies is expected
    if expected is None:
      assert result.control.confidence <= 0.35


@pytest.mark.parametrize(
  ("tag", "kind"),
  [
    ("blinker", "flashing"),
    ("blink_mode", "flashing"),
    ("ramp_meter", "ramp_meter"),
    ("level_crossing", "level_crossing"),
    ("emergency", "emergency"),
  ],
)
def test_distinct_signal_types(tmp_path, tag, kind):
  nodes = {1: (-50, 0, {}), 2: (0, 0, {"highway": "traffic_signals", "traffic_signals": tag}), 3: (50, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {"oneway": "yes"})])
  result = _query(database, -25, 0, 90)
  assert result.control is not None and result.control.kind == kind and result.control.applies is True


def test_crosswalk_deduplicates_only_with_reachable_junction_signal(tmp_path):
  crossing = {"highway": "crossing", "crossing": "traffic_signals"}
  nodes = {
    1: (-60, 0, {}),
    2: (-9, 0, crossing),
    3: (0, 0, {"highway": "traffic_signals"}),
    4: (60, 0, {}),
    5: (0, -65, {}),
    6: (0, 65, {}),
    7: (-50, 10, {}),
    8: (7, 10, crossing),
    9: (55, 10, {}),
    10: (-6, 5, crossing),
    11: (-6, 12, {}),
    12: (-6, 24, {}),
  }
  ways = [(101, (1, 2, 3, 4), {}), (102, (5, 3, 6), {}), (103, (7, 8, 9), {}), (104, (10, 11, 12), {"highway": "footway"})]
  database = _build(tmp_path, nodes, ways)
  with sqlite3.connect(database) as db:
    assert dict(db.execute("SELECT id, duplicate_of FROM control WHERE id IN (2, 8, 10)")) == {2: 3, 8: None, 10: None}
    assert db.execute("SELECT kind FROM control WHERE id = 10").fetchone()[0] == "off_road_signalized_crossing"
  main = _query(database, -18, 0, 90)
  assert main.control is not None and main.control.node_id == 2 and main.control.duplicate_of == 3
  assert main.next_control is not None and main.next_control.node_id == 3
  short = _query(database, -18, 0, 90, lookahead=12)
  assert short.control is not None and short.control.node_id == 2 and short.control.kind == "signalized_crossing"
  parallel = _query(database, -18, 10, 90)
  assert parallel.control is not None and parallel.control.node_id == 8 and parallel.control.kind == "signalized_crossing"


def test_road_statuses_and_sharp_same_named_turn(tmp_path):
  tags = {"name": "Same Street"}
  nodes = {1: (-70, 0, {}), 2: (0, 0, {}), 3: (0, 45, {"highway": "stop", "direction": "both"}), 4: (0, 65, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2), tags), (102, (2, 3, 4), tags)])
  assert _query(database, -25, 0, 90).status is LookupStatus.AMBIGUOUS_FORK
  assert _query(database, -25, 0, 90, lookahead=10).status is LookupStatus.CLEAR_MAPPED_ROAD
  assert _query(database, -25, -40, 90).status is LookupStatus.NO_ROAD_MATCH
  assert _query(database, 10_000, -40, 90).status is LookupStatus.NO_COVERAGE


@pytest.mark.parametrize(("cardinal", "bearing", "east"), [("E", 90, -20), ("west", 270, 20), ("E", 270, 20)])
def test_cardinal_direction_is_metadata_only(tmp_path, cardinal, bearing, east):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": cardinal}), 3: (60, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {})])
  result = _query(database, east, 0, bearing)
  assert result.status is LookupStatus.CONTROL_AHEAD
  assert result.control is not None and result.control.node_id == 2 and result.control.applies is None
  assert result.control.confidence <= 0.35 and result.excluded is None
  assert result.control.tag_bearing == (270 if cardinal == "west" else 90)


def _straight_database(temp, control_id, distance, tags):
  return _build(temp, {1: (-55, 0, {}), control_id: (distance, 0, tags), 90: (130, 0, {})}, [(101, (1, control_id, 90), {})])


def test_lookup_across_preserves_nearer_uncertain_control(tmp_path):
  near_path = _straight_database(tmp_path / "near", 2, 18, {"highway": "stop"})
  far_path = _straight_database(tmp_path / "far", 3, 67, {"highway": "traffic_signals", "direction": "both"})
  with ControlMap(near_path) as near, ControlMap(far_path) as far:
    result = lookup_across((far, near), *_position(0, 0), 90, 8)
  assert result.status is LookupStatus.CONTROL_AHEAD
  assert result.control is not None and result.control.node_id == 2 and result.control.applies is None


@pytest.mark.parametrize(("secondary_id", "distance", "kind"), [(2, 55, "stop"), (3, 24, "traffic_signals")])
def test_lookup_across_flags_conflicting_distances_or_nearby_controls(tmp_path, secondary_id, distance, kind):
  first = _straight_database(tmp_path / "first", 2, 20, {"highway": "stop", "direction": "both"})
  second = _straight_database(tmp_path / "second", secondary_id, distance, {"highway": kind, "direction": "both"})
  with ControlMap(first) as a, ControlMap(second) as b:
    result = lookup_across((a, b), *_position(0, 0), 90, 8)
  assert result.status is LookupStatus.AMBIGUOUS_MATCH
  assert result.control is not None and result.control.node_id == 2 and result.control.applies is None


def test_extrapolated_terminal_stop_is_retained_without_certainty(tmp_path):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "both"})}
  database = _build(tmp_path, nodes, [(101, (1, 2), {})])
  found = _query(database, 3, 0, 90)
  assert found.control is None and found.status is LookupStatus.INCOMPLETE_ROAD
  assert found.passed_control is not None and found.passed_control.node_id == 2
  assert found.passed_control.position == "passed" and found.passed_control.applies is None


def test_compass_tag_with_no_aligned_road_is_uncertain(tmp_path):
  database = _straight_database(tmp_path, 2, 20, {"highway": "stop", "direction": "N"})
  found = _query(database, 0, 0, 90)
  assert found.control is not None and found.control.node_id == 2 and found.control.applies is None


def test_same_named_split_is_still_an_ambiguous_road_match(tmp_path):
  tags = {"name": "Main Street"}
  stop = {"highway": "stop", "direction": "both"}
  nodes = {1: (-60, 0, {}), 2: (0, 0, {}), 3: (45, 14, stop), 4: (45, -14, stop), 5: (85, 24, {}), 6: (85, -24, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2), tags), (102, (2, 3, 5), tags), (103, (2, 4, 6), tags)])
  found = _query(database, 12, 0, 90)
  assert found.status is LookupStatus.AMBIGUOUS_MATCH
  assert found.control is not None and found.control.node_id in (3, 4) and found.control.applies is None


def test_driveway_does_not_make_untagged_approach_signal_bidirectional(tmp_path):
  nodes = {1: (-50, 0, {}), 2: (0, 0, {"highway": "traffic_signals"}), 3: (50, 0, {}), 4: (0, 40, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {}), (102, (2, 4), {"highway": "service", "service": "driveway"})])
  for east, bearing in [(-20, 90), (20, 270)]:
    result = _query(database, east, 0, bearing)
    assert result.control is not None and result.control.node_id == 2
    assert result.control.applies is None and result.control.confidence <= 0.35


def test_lookup_distinguishes_unresolved_ahead_fork_from_clear_road(tmp_path):
  stop = {"highway": "stop", "direction": "both"}
  nodes = {1: (-75, 0, {}), 2: (0, 0, {}), 3: (45, 15, stop), 4: (45, -15, stop), 5: (70, 25, {}), 6: (70, -25, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2), {}), (102, (2, 3, 5), {}), (103, (2, 4, 6), {})])
  assert _query(database, -24, 0, 90, lookahead=15).status is LookupStatus.CLEAR_MAPPED_ROAD
  assert _query(database, -24, 0, 90, lookahead=90).status is LookupStatus.AMBIGUOUS_FORK


@pytest.mark.parametrize('highway', ['motorway', 'motorway_link', 'trunk'])
def test_compiler_retains_class_without_a_control(tmp_path, highway):
  path = _build(tmp_path, {1: (0, 0, {}), 2: (100, 0, {}), 3: (200, 0, {})},
                [(1, [1, 2, 3], {'highway': highway, 'oneway': 'yes'})])
  db = ControlMap(path)
  result = db.lookup(*_position(20, 0), 90., 10., lookahead_m=60.)
  assert result.highway == highway
  assert lookup_across([db], *_position(20, 0), 90., 10., lookahead_m=60.).highway == highway
  # An old schema-compatible database without this way metadata must fall back to P4.
  with sqlite3.connect(path) as conn:
    conn.execute('DELETE FROM way')
  assert db.lookup(*_position(20, 0), 90., 10., lookahead_m=60.).highway == ''


def test_road_class_transition_is_not_hidden_by_same_corridor(tmp_path):
  path = _build(tmp_path, {1: (0, 0, {}), 2: (100, 0, {}), 3: (200, 0, {})},
                [(1, [1, 2], {'highway': 'motorway', 'oneway': 'yes', 'ref': 'I 1'}),
                 (2, [2, 3], {'highway': 'motorway_link', 'oneway': 'yes', 'ref': 'I 1'})])
  db = ControlMap(path)
  assert db.lookup(*_position(99.9, 0), 90., 10., lookahead_m=60.).highway == ''
