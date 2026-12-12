"""Synthetic OSM contracts for the optional junction index; legacy tests stay unchanged."""
import sqlite3

import pytest

from tools.rivpilot.osm.lookup import ControlMap
from tools.rivpilot.osm.testing import build_road_db
from tools.rivpilot.osm.tests.test_lookup import _build as build_fixture, _position


def _build(tmp_path, nodes, ways):
  # Junction queries are now stored only for phase-2 road classes. Keep the
  # synthetic current road eligible; side-road classes remain explicit/default.
  ways = [(ident, refs, ({"highway": "primary"} if ident == 10 else {}) | tags) for ident, refs, tags in ways]
  return build_fixture(tmp_path, nodes, ways)


def tee(tmp_path, tags=None, cross_tags=None, main_tags=None, extra_nodes=None, extra_ways=()):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (200, 0, {}), 4: (0, -100, {}), 5: (0, -20, tags or {})}
  nodes.update(extra_nodes or {})
  ways = [(10, [1, 2, 3], {"highway": "primary"} | (main_tags or {})),
          (20, [4, 5, 2], {"highway": "residential"} | (cross_tags or {})), *extra_ways]
  return _build(tmp_path, nodes, ways)


def query(path, forward=True, distance=150):
  with ControlMap(path) as m:
    return m.next_junctions(10, 100 if forward else 300, forward, distance)


@pytest.mark.parametrize(('tags', 'known'), [
  ({'highway': 'stop'}, True),
  ({'highway': 'give_way'}, True),
  ({}, False),
  ({'highway': 'stop', 'direction': 'forward'}, True),
  ({'highway': 'stop', 'direction': 'backward'}, False),
  ({'highway': 'give_way', 'give_way:direction': 'backward'}, False),
  ({'highway': 'give_way', 'give_way:direction': 'forward'}, True),
  ({'highway': 'stop', 'direction': 'forward', 'stop:direction': 'backward'}, False),
  ({'highway': 'stop', 'direction': 'north'}, False),
  ({'highway': 'stop', 'direction': 'both'}, True),
])
def test_t_junction_priority(tmp_path, tags, known):
  path = tee(tmp_path, tags)
  for forward in (True, False):
    result = query(path, forward)
    assert result.complete and result.clear == known
    j, = result.junctions
    assert j.node_id == 2 and j.distance_m == pytest.approx(100, abs=.05)
    assert j.known_priority == known and not j.has_control
    cross, = j.cross_roads
    assert (cross.way_id, cross.highway, cross.incoming, cross.controlled) == (20, 'residential', True, known)


def test_every_incoming_branch_needs_evidence(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (200, 0, {}),
           4: (0, -100, {}), 5: (0, -20, {'highway': 'stop', 'direction': 'forward'}),
           6: (0, 20, {}), 7: (0, 100, {})}
  ways = [(10, [1, 2, 3], {'highway': 'primary'}), (20, [4, 5, 2, 6, 7], {})]
  path = _build(tmp_path / 'one', nodes, ways)
  j, = query(path).junctions
  assert not j.known_priority
  assert sorted(c.controlled for c in j.cross_roads) == [False, True]
  nodes[6] = (0, 20, {'highway': 'give_way', 'direction': 'backward'})
  assert query(_build(tmp_path / 'both', nodes, ways)).clear


@pytest.mark.parametrize('location', ['junction', 'cross', 'own'])
def test_signalized_junction(tmp_path, location):
  extra = {2: (0, 0, {'highway': 'traffic_signals'})} if location == 'junction' else {}
  if location == 'own':
    extra[1] = (-30, 0, {'highway': 'traffic_signals', 'direction': 'forward'})
  path = tee(tmp_path, {'highway': 'traffic_signals'} if location == 'cross' else {'highway': 'stop'}, extra_nodes=extra)
  with ControlMap(path) as m:
    result = m.next_junctions(10, 0, True, 250)
  j, = result.junctions
  assert j.has_control and not j.known_priority and not result.clear


@pytest.mark.parametrize('oneway, known', [('yes', True), ('-1', False)])
def test_oneway_approach(tmp_path, oneway, known):
  path = tee(tmp_path, {'highway': 'stop', 'direction': 'forward'}, {'oneway': oneway})
  j, = query(path).junctions
  assert j.known_priority == known
  assert j.cross_roads[0].incoming == known


def test_reverse_oneway_and_illegal_current_direction(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (200, 0, {}), 4: (0, -100, {}),
           5: (0, -20, {'highway': 'stop', 'direction': 'backward'})}
  path = _build(tmp_path, nodes, [(10, [1, 2, 3], {'oneway': '-1'}), (20, [2, 5, 4], {'oneway': '-1'})])
  assert not query(path).complete
  assert query(path, False).clear


@pytest.mark.parametrize('highway', ['service', 'track', 'road', 'busway', 'footway', 'cycleway', 'path'])
def test_minor_branches_retained_non_motor_roads_ignored(tmp_path, highway):
  result = query(tee(tmp_path, cross_tags={'highway': highway, 'service': 'driveway'}))
  assert result.complete
  if highway in ('service', 'track', 'road', 'busway'):
    j, = result.junctions
    cross, = j.cross_roads
    assert cross.minor and not cross.controlled and not j.has_control
    assert not j.known_priority and not result.clear
  else:
    assert result.clear and not result.junctions


def test_link_is_not_ignored_even_with_same_name(tmp_path):
  path = tee(tmp_path, cross_tags={'highway': 'primary_link', 'name': 'Main'}, main_tags={'name': 'Main'})
  j, = query(path).junctions
  assert not j.known_priority and j.cross_roads[0].highway == 'primary_link'


def test_roundabout_is_unknown(tmp_path):
  path = tee(tmp_path, {'highway': 'give_way'}, main_tags={'junction': 'roundabout'})
  assert not query(path).complete and not query(path).clear
  path = tee(tmp_path / 'cross', {'highway': 'give_way'}, cross_tags={'junction': 'roundabout'})
  assert not query(path).clear


def test_dual_carriageways_do_not_share_priority_evidence(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (200, 0, {}),
           4: (-200, 30, {}), 5: (0, 30, {}), 6: (200, 30, {}),
           7: (0, -100, {}), 8: (0, -15, {'highway': 'stop', 'direction': 'forward'}), 9: (0, 100, {})}
  ways = [(10, [1, 2, 3], {'highway': 'primary', 'oneway': 'yes', 'name': 'Main'}),
          (11, [6, 5, 4], {'highway': 'primary', 'oneway': 'yes', 'name': 'Main'}),
          (20, [7, 8, 2, 5, 9], {'oneway': 'yes'})]
  path = _build(tmp_path, nodes, ways)
  assert query(path).clear
  with ControlMap(path) as m:
    second = m.next_junctions(11, 100, True, 150)
  assert second.complete and not second.clear and not second.junctions[0].known_priority


def test_overpass_distinct_nodes_is_not_a_junction(tmp_path):
  path = _build(tmp_path, {1: (-200, 0, {}), 2: (0, 0, {}), 3: (200, 0, {}),
                           4: (0, -200, {}), 5: (0, 0, {}), 6: (0, 200, {})},
                [(10, [1, 2, 3], {}), (20, [4, 5, 6], {'bridge': 'yes'})])
  assert query(path).clear and not query(path).junctions


def test_shared_stop_never_proves_priority(tmp_path):
  path = tee(tmp_path, extra_nodes={2: (0, 0, {'highway': 'stop'})})
  j, = query(path).junctions
  assert j.has_control and not j.known_priority


def test_old_map_and_unknown_extension_are_unknown(tmp_path):
  path = build_road_db(tmp_path / 'old.sqlite3')
  with ControlMap(path) as m:
    assert not m.next_junctions(1, 10, True, 100).clear
    assert not m.next_junctions(1, 10, True, 100).complete
  path = tee(tmp_path / 'new', {'highway': 'stop'})
  with sqlite3.connect(path) as db:
    db.execute("UPDATE metadata SET value = '999' WHERE key = 'junction_version'")
  assert not query(path).complete


@pytest.mark.parametrize('along, forward, distance', [(-1, True, 100), (999, True, 100), (100, True, 0),
                                                     (float('nan'), True, 100), (100, True, float('inf')), (100, 1, 100)])
def test_invalid_position_is_unknown(tmp_path, along, forward, distance):
  with ControlMap(tee(tmp_path)) as m:
    assert not m.next_junctions(10, along, forward, distance).complete
    assert not m.next_junctions(999, 100, True, 100).complete


def test_way_end_is_unknown_and_range_is_indexed(tmp_path):
  path = tee(tmp_path, {'highway': 'stop'})
  result = query(path, distance=500)
  assert not result.complete and not result.clear and result.covered_m == pytest.approx(300, abs=.05)
  with sqlite3.connect(path) as db:
    plan = db.execute('EXPLAIN QUERY PLAN SELECT * FROM junction WHERE way = ? AND along >= ? AND along <= ? ORDER BY along', (10, 0, 400))
    detail = ' '.join(str(row) for row in plan)
  assert 'SEARCH junction USING PRIMARY KEY' in detail and 'SCAN' not in detail


def test_range_endpoints_and_order(tmp_path):
  path = tee(tmp_path)
  with sqlite3.connect(path) as db:
    along, = db.execute('SELECT along FROM junction WHERE way=10').fetchone()
  with ControlMap(path) as m:
    assert len(m.next_junctions(10, along - 100, True, 100).junctions) == 1
    assert len(m.next_junctions(10, along + 100, False, 100).junctions) == 1
    assert m.next_junctions(10, along, True, 1).junctions[0].distance_m == 0
    assert not m.next_junctions(10, along + 1, True, 100).junctions


def test_existing_lookup_identical_without_extension(tmp_path):
  path = tee(tmp_path, {'highway': 'stop'})
  queries = [(*_position(x, y), b, 10) for x, y, b in [(-100, 0, 90), (100, 0, 270), (0, -50, 0)]]
  with ControlMap(path) as m:
    before = [m.lookup(*q) for q in queries]
  with sqlite3.connect(path) as db:
    db.executescript("DROP TABLE junction; DROP TABLE junction_way; DELETE FROM metadata WHERE key='junction_version';")
  with ControlMap(path) as m:
    assert before == [m.lookup(*q) for q in queries]


@pytest.mark.parametrize('distance, known', [(59, True), (61, False)])
def test_priority_evidence_horizon(tmp_path, distance, known):
  path = tee(tmp_path, extra_nodes={5: (0, -distance, {'highway': 'stop', 'direction': 'forward'})})
  assert query(path).clear == known


def test_stop_evidence_across_degree_two_way_split(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (200, 0, {}), 4: (0, -100, {}),
           5: (0, -40, {'highway': 'stop', 'direction': 'backward'}), 6: (0, -20, {})}
  # The remote segment reverses OSM order: direction must be local to its way.
  ways = [(10, [1, 2, 3], {}), (20, [6, 2], {}), (21, [6, 5, 4], {})]
  assert query(_build(tmp_path, nodes, ways)).clear


def test_ambiguous_untagged_between_two_junctions(tmp_path):
  path = tee(tmp_path / 'real', {'highway': 'stop'},
             extra_nodes={4: (0, -35, {}), 6: (100, -35, {}), 7: (-100, -35, {})},
             extra_ways=[(30, [7, 4, 6], {})])
  assert not query(path).clear


def test_roundabout_ring_and_entry(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (20, 20, {}), 4: (40, 0, {}), 5: (20, -20, {}),
           6: (-20, 0, {'highway': 'give_way', 'direction': 'forward'})}
  path = _build(tmp_path, nodes, [(10, [1, 6, 2], {}), (20, [2, 3, 4, 5, 2], {'junction': 'roundabout'})])
  with ControlMap(path) as m:
    result = m.next_junctions(10, 100, True, 101)
    assert result.junctions and not result.clear
    assert not m.next_junctions(20, 1, True, 20).complete


def test_self_intersection_is_unknown(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (100, 100, {}), 4: (100, -100, {}), 5: (-200, 100, {})}
  path = _build(tmp_path, nodes, [(10, [1, 2, 3, 4, 2, 5], {})])
  assert not query(path).clear and len(query(path).junctions) == 1


def test_multiple_junctions_in_distance_order(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (100, 0, {}), 4: (300, 0, {}),
           5: (0, -100, {}), 6: (100, -100, {})}
  path = _build(tmp_path, nodes, [(10, [1, 2, 3, 4], {}), (20, [5, 2], {}), (30, [6, 3], {})])
  with ControlMap(path) as m:
    assert [j.node_id for j in m.next_junctions(10, 100, True, 250).junctions] == [2, 3]
    assert [j.node_id for j in m.next_junctions(10, 400, False, 250).junctions] == [3, 2]


def test_incomplete_geometry_flag_is_unknown(tmp_path):
  path = tee(tmp_path, {'highway': 'stop'})
  with sqlite3.connect(path) as db:
    db.execute('UPDATE junction_way SET complete=0 WHERE way=10')
  assert not query(path).complete


def test_conflicting_way_orders_at_sign_are_unknown(tmp_path):
  nodes = {1: (-200, 0, {}), 2: (0, 0, {}), 3: (200, 0, {}), 4: (0, -100, {}),
           5: (0, -20, {'highway': 'stop', 'direction': 'forward'})}
  ways = [(10, [1, 2, 3], {}), (20, [5, 2], {}), (21, [5, 4], {})]
  assert not query(_build(tmp_path, nodes, ways)).clear


def test_signal_control_is_recorded_per_cross_approach(tmp_path):
  j, = query(tee(tmp_path, {'highway': 'traffic_signals', 'direction': 'forward'})).junctions
  assert j.has_control and not j.known_priority
  cross, = j.cross_roads
  assert cross.controlled and not cross.minor


@pytest.mark.parametrize('direction', [None, 'forward', 'backward'])
def test_all_way_stop_on_cross_approach_blocks_both_directions(tmp_path, direction):
  tags = {'highway': 'stop', 'stop': 'all'}
  if direction:
    tags['direction'] = direction
  path = tee(tmp_path, tags)
  for forward in (True, False):
    result = query(path, forward)
    j, = result.junctions
    assert result.complete and j.has_control and not j.known_priority and not result.clear


@pytest.mark.parametrize('highway', ['service', 'track', 'road', 'busway'])
@pytest.mark.parametrize('kind', ['stop', 'give_way', 'traffic_signals'])
@pytest.mark.parametrize('at_node', [False, True])
def test_minor_controls_cannot_disappear(tmp_path, highway, kind, at_node):
  tags = {'highway': kind, 'direction': 'forward'}
  path = tee(tmp_path, {} if at_node else tags, cross_tags={'highway': highway},
             extra_nodes={2: (0, 0, tags)} if at_node else None)
  for forward in (True, False):
    result = query(path, forward)
    j, = result.junctions
    cross, = j.cross_roads
    assert result.complete and j.has_control and not j.known_priority and not result.clear
    assert cross.minor and cross.highway == highway
    if not at_node:
      assert cross.controlled


@pytest.mark.parametrize('distance, direction, oneway, veto', [
  (59, 'forward', 'yes', True), (61, 'forward', 'yes', False),
  (20, 'backward', 'yes', False), (20, 'forward', '-1', False),
])
def test_minor_control_distance_and_arrival(tmp_path, distance, direction, oneway, veto):
  path = tee(tmp_path, cross_tags={'highway': 'service', 'oneway': oneway},
             extra_nodes={5: (0, -distance, {'highway': 'stop', 'direction': direction})})
  for forward in (True, False):
    j, = query(path, forward).junctions
    assert j.has_control == veto


def test_minor_control_also_vetoes_an_otherwise_known_major_junction(tmp_path):
  path = tee(tmp_path, {'highway': 'stop', 'direction': 'forward'},
             extra_nodes={6: (0, 100, {}), 7: (0, 20, {'highway': 'give_way', 'direction': 'forward'})},
             extra_ways=[(30, [6, 7, 2], {'highway': 'service'})])
  j, = query(path).junctions
  assert j.has_control and not j.known_priority
  assert {c.way_id: c.minor for c in j.cross_roads} == {20: False, 30: True}


@pytest.mark.parametrize('change', [
  'DELETE FROM junction',
  "DELETE FROM metadata WHERE key='junction_count'",
  "UPDATE metadata SET value='-1' WHERE key='junction_count'",
  "UPDATE metadata SET value='invalid' WHERE key='junction_count'",
  "UPDATE metadata SET value='1' WHERE key='junction_version'",
])
def test_partial_junction_data_is_unknown(tmp_path, change):
  path = tee(tmp_path, {'highway': 'stop'})
  with sqlite3.connect(path) as db:
    assert db.execute('SELECT count(*) FROM junction_way').fetchone()[0] == 1
    db.execute(change)
  # Even a horizon before the missing junction must not appear clear.
  with ControlMap(path) as m:
    assert not m.next_junctions(10, 10, True, 20).complete
    assert not m.next_junctions(10, 10, True, 20).clear


@pytest.mark.parametrize('payload', ['not json', 'null', '{}', '[]', '[null]', '[[20,"service",true]]',
                                    '[[20,"service",true,true,true,0]]', '[["20","service",true,true,true,true]]'])
def test_corrupt_cross_roads_is_unknown(tmp_path, payload):
  path = tee(tmp_path, {'highway': 'stop'})
  with sqlite3.connect(path) as db:
    db.execute('UPDATE junction SET cross_roads=?', (payload,))
  result = query(path)
  assert not result.complete and not result.clear and not result.junctions


@pytest.mark.parametrize('highway', ['primary', 'trunk', 'secondary', 'primary_link', 'trunk_link', 'secondary_link',
                                    'motorway', 'motorway_link', 'tertiary', 'tertiary_link', 'residential', 'service'])
def test_only_phase_two_ways_are_packed(tmp_path, highway):
  eligible = highway in ('primary', 'trunk', 'secondary', 'primary_link', 'trunk_link', 'secondary_link')
  path = tee(tmp_path, {'highway': 'stop'}, main_tags={'highway': highway})
  with sqlite3.connect(path) as db:
    assert db.execute('SELECT count(*) FROM junction_way').fetchone()[0] == int(eligible)
    assert db.execute('SELECT count(*) FROM junction').fetchone()[0] == int(eligible)
    assert db.execute("SELECT value FROM metadata WHERE key='junction_count'").fetchone()[0] == str(int(eligible))
    assert not db.execute("SELECT name FROM sqlite_master WHERE name='junction_evidence'").fetchall()
  assert query(path).complete == eligible


def test_valid_zero_junction_count_can_be_clear(tmp_path):
  path = tee(tmp_path, cross_tags={'highway': 'footway'})
  result = query(path)
  assert result.complete and result.clear and not result.junctions


def test_compass_evidence_uses_shared_parser_only_in_extraction(tmp_path):
  from tools.rivpilot.osm.build import EXTRACTION_SCHEMA, _compile
  path = tee(tmp_path, {'highway': 'give_way', 'direction': 'north'})
  assert not query(path).clear
  with sqlite3.connect(':memory:') as db:
    db.executescript(EXTRACTION_SCHEMA)
    _compile(db, tmp_path / 'controls.osm', 'flex_mem')
    assert db.execute('SELECT kind,applies,tag_bearing FROM junction_evidence WHERE control=5').fetchone() == ('give_way', None, 0.)


def test_minor_control_at_upstream_junction_is_retained_as_uncertain(tmp_path):
  path = tee(tmp_path, {'highway': 'traffic_signals'}, cross_tags={'highway': 'service'},
             extra_nodes={8: (50, -20, {})}, extra_ways=[(30, [5, 8], {'highway': 'service'})])
  j, = query(path).junctions
  assert j.has_control and not j.known_priority
  cross, = j.cross_roads
  assert cross.minor and not cross.controlled



def test_integrity_count_runs_once_per_connection(tmp_path):
  with ControlMap(tee(tmp_path)) as m:
    statements = []
    m._db.set_trace_callback(statements.append)
    m.next_junctions(10, 100, True, 150)
    m.next_junctions(10, 110, True, 140)
    assert sum('SELECT count(*) FROM junction' in sql for sql in statements) == 1


def test_minor_signal_veto_is_independent_of_legacy_control_lookup(tmp_path):
  from tools.rivpilot.osm.lookup import LookupStatus
  path = tee(tmp_path, {'highway': 'traffic_signals'}, cross_tags={'highway': 'service'})
  with ControlMap(path) as m:
    assert m.lookup(*_position(-100, 0), 90, 10, lookahead_m=150).status is LookupStatus.CLEAR_MAPPED_ROAD
    result = m.next_junctions(10, 100, True, 150)
    assert result.junctions[0].has_control and not result.clear
