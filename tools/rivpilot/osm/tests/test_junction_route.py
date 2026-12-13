"""Exercise phase-2 matching against the actual compiler's synthetic topology."""
from datetime import UTC, datetime
import sqlite3

import pytest

from tools.rivpilot.osm.junction_route import JunctionRoute
from tools.rivpilot.osm.lookup import ControlMap
from tools.rivpilot.osm.tests.test_lookup import _build, _position


@pytest.mark.parametrize('split', [False, True])
@pytest.mark.parametrize('hazard', ['priority', 'unknown', 'signal', 'minor', 'fork'])
def test_compiled_corridor(tmp_path, split, hazard):
  nodes = {1: (0, 0, {}), 2: (200, 0, {}), 3: (400, 0, {}), 4: (800, 0, {}),
           5: (400, -100, {}), 6: (400, -20, {'highway': 'stop'} if hazard == 'priority' else {}),
           7: (400, 20, {}), 8: (800, 10, {})}
  if hazard == 'signal':
    nodes[3] = (400, 0, {'highway': 'traffic_signals'})
  road = {'highway': 'primary', 'name': 'Synthetic'}
  ways = [(10, [1, 2], road), (11, [2, 3, 4], road)] if split else [(10, [1, 2, 3, 4], road)]
  ways.append((20, [5, 6, 3], {'highway': 'service' if hazard == 'minor' else 'residential'}))
  if hazard == 'fork':
    ways.append((30, [2, 8], road))
  path = _build(tmp_path, nodes, ways)
  with sqlite3.connect(path) as db:
    db.execute("UPDATE metadata SET value=? WHERE key='replication_timestamp'", (datetime.now(UTC).isoformat(),))
  with ControlMap(path) as db:
    assert JunctionRoute(db).clear(*_position(75, 0), 90., 500., now=datetime.now(UTC).timestamp()) is (hazard == 'priority')


@pytest.mark.parametrize('distance', [126., 250.])
def test_same_named_through_way_is_not_a_simple_split(tmp_path, distance):
  nodes = {1: (0, 0, {}), 2: (200, 0, {}), 3: (400, 0, {}), 4: (800, 0, {}), 5: (200, -100, {})}
  road = {'highway': 'primary', 'name': 'Synthetic'}
  path = _build(tmp_path, nodes, [(10, [1, 2], road), (11, [5, 2, 3, 4], road)])
  with sqlite3.connect(path) as db:
    db.execute("UPDATE metadata SET value=? WHERE key='replication_timestamp'", (datetime.now(UTC).isoformat(),))
  with ControlMap(path) as db:
    assert not JunctionRoute(db).clear(*_position(75, 0), 90., distance, now=datetime.now(UTC).timestamp())
