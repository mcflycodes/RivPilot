import math
import sqlite3
import xml.etree.ElementTree as ET

import pytest

from tools.watteva.osm.build import build
from tools.watteva.osm.lookup import METRES_PER_DEGREE, ControlMap

LAT, LON = 40.0, -105.0


def _position(east, north):
  return LAT + north / METRES_PER_DEGREE, LON + east / (METRES_PER_DEGREE * math.cos(math.radians(LAT)))


@pytest.fixture(scope="module")
def database(tmp_path_factory):
  root = ET.Element("osm", version="0.6")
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
  for node_id, (east, north, tags) in nodes.items():
    lat, lon = _position(east, north)
    node = ET.SubElement(root, "node", id=str(node_id), lat=f"{lat:.8f}", lon=f"{lon:.8f}", version="1")
    for key, value in tags.items():
      ET.SubElement(node, "tag", k=key, v=value)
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
  for ident, references, details in ways:
    way = ET.SubElement(root, "way", id=str(ident), version="1")
    for ref in references:
      ET.SubElement(way, "nd", ref=str(ref))
    for key, value in ({"highway": "residential"} | details).items():
      ET.SubElement(way, "tag", k=key, v=value)
  temp = tmp_path_factory.mktemp("osm")
  source = temp / "controls.osm"
  ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)
  output = temp / "controls.sqlite3"
  build(source, output)
  return output


@pytest.fixture
def lookup(database):
  with ControlMap(database) as maps:

    def query(east, north, bearing, lookahead=150):
      return maps.lookup(*_position(east, north), bearing, 8, lookahead_m=lookahead)

    yield query


def test_pedestrian_and_detached_signals_excluded(lookup, database):
  result = lookup(-118, 0, 90)
  assert result is not None and result.node_id == 4 and result.applies is True
  with sqlite3.connect(database) as db:
    assert dict(db.execute("SELECT id, kind FROM control WHERE id IN (2, 3, 15, 17)")) == {
      2: "pedestrian_crossing",
      3: "pedestrian_crossing",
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
  ("east", "north", "bearing", "expected"),
  [
    (-85, 0, 90, 4),
    (-20, 0, 270, None),
    (0, 26, 180, 10),
    (0, -25, 0, None),
    (270, 100, 270, 19),
    (210, 100, 90, None),
    (272, 140, 270, 22),
    (219, 140, 90, None),
    (405, 120, 90, 31),
    (446, 120, 270, None),
  ],
)
def test_direction(lookup, east, north, bearing, expected):
  result = lookup(east, north, bearing)
  if expected is None:
    assert result is None
  else:
    assert result is not None and result.node_id == expected and result.applies is True
    if expected == 31:
      assert result.confidence <= 0.72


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


def test_ambiguous_parallel_road(lookup):
  assert lookup(-80, 5, 90) is None
