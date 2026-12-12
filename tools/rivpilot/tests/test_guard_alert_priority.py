"""Guard alert ordering must preserve upstream safety precedence and baseline pins."""
from copy import deepcopy

import pytest

from . import host_env  # noqa: F401
from opendbc.car import structs
from openpilot.cereal import custom
from openpilot.selfdrive.selfdrived import events as upstream
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.sunnypilot.selfdrive.selfdrived import events


def alerts_for(name, guard=False):
  plan = custom.LongitudinalPlanSP.new_message()
  plan.speedGuard.episodes = plan.speedGuard.uncertainEpisodes = 1
  receiver = events.EventsSP() if guard else upstream.Events()
  receiver.add(getattr(custom.OnroadEventSP.EventName if guard else upstream.EventName, name))
  result = receiver.create_alerts([events.ET.WARNING, events.ET.PERMANENT, events.ET.USER_DISABLE],
                                  [structs.CarParams(), structs.CarState(), {'longitudinalPlanSP': plan}, False, 0, None])
  assert len(result) == 1
  return deepcopy(result[0])


@pytest.mark.parametrize('name,priority,text,detail,status,size', [
  ('speedBelowTarget', events.Priority.LOW, 'Speed below target', 'Check road / take control',
   events.AlertStatus.normal, events.AlertSize.small),
  ('uncertainStop', events.Priority.LOW, 'Uncertain stop ahead', 'Model stopping, not on map',
   events.AlertStatus.normal, events.AlertSize.small),
], ids=['speedBelowTarget', 'uncertainStop'])
def test_guard_warnings_are_small_normal_silent_and_low_priority(name, priority, text, detail, status, size):
  alert = alerts_for(name, guard=True)
  assert alert.audible_alert == events.AudibleAlert.none
  assert alert.priority == priority
  assert (alert.alert_text_1, alert.alert_text_2, alert.alert_status, alert.alert_size) == (text, detail, status, size)


@pytest.mark.parametrize('safety', ['driverDistracted1', 'driverUnresponsive1', 'driverDistracted2', 'driverUnresponsive2',
                                    'ldw', 'steerSaturated', 'laneChangeBlocked', 'fcw', 'buttonCancel'])
@pytest.mark.parametrize('guard', ['speedBelowTarget', 'uncertainStop'])
@pytest.mark.parametrize('first', ['guard', 'safety', 'same_guard_first', 'same_safety_first'])
def test_guard_never_wins_or_ties_safety_selection(safety, guard, first):
  protected, diagnostic = alerts_for(safety), alerts_for(guard, guard=True)
  manager = AlertManager()
  for frame in range(60):
    if frame < 10 and first in ('guard', 'safety'):
      current = [diagnostic if first == 'guard' else protected]
    else:
      current = [diagnostic, protected] if first in ('guard', 'same_guard_first') else [protected, diagnostic]
    manager.add_many(frame, current)
    manager.process_alerts(frame, set())
    if len(current) == 2:
      assert manager.current_alert.alert_type == protected.alert_type, (frame, safety, guard, first)
      assert manager.alerts[diagnostic.alert_type].priority_key()[:2] < manager.alerts[protected.alert_type].priority_key()[:2]
  # Both arrival orders AND both equal-start insertion orders must select safety:
  # numeric LOW is shared, but the effective selection must never tie a guard.


@pytest.mark.parametrize('first', ['ldw', 'steerSaturated'])
def test_upstream_equal_priority_order_is_unchanged(first):
  second = 'steerSaturated' if first == 'ldw' else 'ldw'
  older, newer = alerts_for(first), alerts_for(second)
  manager = AlertManager()
  for frame in range(20):
    manager.add_many(frame, [older] if frame < 10 else [older, newer])
    manager.process_alerts(frame, set())
    assert manager.current_alert.alert_type == (older if frame < 10 else newer).alert_type


def test_baseline_generator_is_hashed_by_harness():
  from tools.rivpilot import gates
  rel = 'tools/rivpilot/replay/generate_guard_baseline.py'
  items, problems = gates.harness_items(gates.ROOT)
  assert not problems
  assert rel in items
  assert items[rel] == gates.file_digest(gates.ROOT / rel)
  assert gates.read_manifest(gates.ROOT)[rel] == items[rel]
