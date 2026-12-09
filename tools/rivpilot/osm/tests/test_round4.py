"""Compass metadata must not decide applicability or hide candidate evidence."""

import math
import sqlite3
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.rivpilot.osm.lookup import ControlMap, LookupStatus
from tools.rivpilot.osm.tests.test_lookup import _build, _query
from tools.rivpilot.osm.tests.test_round3 import _junction_database


@pytest.mark.parametrize(("tag", "bearing"), [("E", 90), ("west", 270), ("N", 0), ("180", 180), ("ESE", 112.5), ("90°", 90)])
@pytest.mark.parametrize("kind", ["stop", "traffic_signals"])
def test_compass_only_control_is_uncertain_on_every_approach(tmp_path, tag, bearing, kind):
  dx, dy = math.sin(math.radians(bearing)), math.cos(math.radians(bearing))
  nodes = {1: (-60 * dx, -60 * dy, {}), 2: (0, 0, {"highway": kind, "direction": tag}), 3: (60 * dx, 60 * dy, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {})])
  for sign, heading in [(-1, bearing), (1, (bearing + 180) % 360)]:
    result = _query(database, sign * 25 * dx, sign * 25 * dy, heading)
    assert result.control is not None and result.control.node_id == 2 and result.control.applies is None
    assert result.control.confidence <= 0.35 and result.excluded is None
    assert result.control.tag_bearing == bearing
  with sqlite3.connect(database) as db:
    assert db.execute("SELECT direction, tag_bearing FROM control WHERE id = 2").fetchone() == ("unknown", bearing)


@pytest.mark.parametrize("tag", ["N", "E", "0", "ESE"])
def test_terminating_arrival_ignores_compass_orientation(tmp_path, tag):
  database = _junction_database(tmp_path, {"direction": tag})
  stem = _query(database, 0, 25, 180)
  assert stem.control is not None and stem.control.node_id == 2 and stem.control.applies is True
  assert stem.excluded is None
  for east, bearing in [(-25, 90), (25, 270)]:
    through = _query(database, east, 0, bearing)
    assert through.control is not None and through.control.applies is None and through.excluded is None


def test_compass_metadata_does_not_override_oneway_uncertainty(tmp_path):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "E"}), 3: (60, 0, {})}
  result = _query(_build(tmp_path, nodes, [(101, (1, 2, 3), {"oneway": "yes"})]), -25, 0, 90)
  assert result.control is not None and result.control.applies is None and result.control.tag_bearing == 90
  assert result.excluded is None


@pytest.mark.parametrize("direction_way", [None, 101])
def test_runtime_never_trusts_bearing_direction_encoding(tmp_path, direction_way):
  nodes = {1: (-60, 0, {}), 2: (0, 0, {"highway": "stop", "direction": "E"}), 3: (60, 0, {})}
  database = _build(tmp_path, nodes, [(101, (1, 2, 3), {})])
  with sqlite3.connect(database) as db:
    db.execute("UPDATE control SET direction = 'bearing:90', direction_way = ? WHERE id = 2", (direction_way,))
  result = _query(database, -25, 0, 90)
  assert result.control is not None and result.control.applies is None and result.excluded is None


def test_version_three_database_requires_rebuild(tmp_path):
  database = _junction_database(tmp_path, {})
  with sqlite3.connect(database) as db:
    db.execute("PRAGMA user_version = 3")
  with pytest.raises(ValueError, match="Unsupported OSM control database version 3"):
    with ControlMap(database):
      pytest.fail("Version three cannot supply separate compass metadata")


@pytest.mark.parametrize("status", [LookupStatus.CONTROL_AHEAD, LookupStatus.AMBIGUOUS_FORK])
def test_readme_example_consumes_candidate_union(monkeypatch, status):
  ahead, passed, following = object(), object(), object()
  result = SimpleNamespace(control=ahead, passed_control=passed, next_control=following, status=status)
  monkeypatch.setattr("tools.rivpilot.osm.lookup.ControlMap", lambda path: nullcontext(SimpleNamespace(lookup=lambda *args: result)))
  seen = []
  example = (Path(__file__).parents[1] / "README.md").read_text().split("### Query API", 1)[1].split("```python", 1)[1].split("```", 1)[0]
  exec(example, {"lat": 0, "lon": 0, "bearing_deg": 0, "speed_mps": 0, "consider_control": lambda candidate, status: seen.append((candidate, status))})
  assert seen == [(ahead, status), (passed, status), (following, status)]
