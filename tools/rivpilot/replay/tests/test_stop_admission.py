"""The onset audit includes weak early braking rather than moving onset to a threshold."""
import csv

from tools.rivpilot.replay.stop_admission import audit


def write(path, data):
  with path.open('w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=data[0])
    writer.writeheader()
    writer.writerows(data)


def test_audit_reports_early_braking_delay_and_drag_cost(tmp_path):
  before, after = tmp_path / 'before', tmp_path / 'after'
  before.mkdir()
  after.mkdir()
  frames = [{'route': 'r', 'segment': '0', 'seg_s': str(i / 20), 't': str(i / 20), 'long_active': 'True', 'gas': 'False',
                 'rec_source': 'e2e', 'rec_a_target': '-0.001', 'model_accel': '-0.001', 'v_ego': '20', 'plan_end_accel': '-0.1',
                 'evidence': 'clear', 'arb_model': 'False', 'suppressed': 'True'} for i in range(20)]
  events = [{'route': 'r', 'kind': 'stop', 'segment': '0', 'seg_s': '1', 'duration_s': '2', 'recorded': 'system (model)',
                 'control': '', 'arbiter': 'refused', 'v_start_mph': '45', 'v_min_mph': '0'},
            {'route': 'r', 'kind': 'slowdown', 'segment': '0', 'seg_s': '0', 'duration_s': '1', 'recorded': 'model',
                 'control': '', 'arbiter': 'refused', 'v_start_mph': '45', 'v_min_mph': '40'}]
  write(before / 'frames.csv', frames)
  write(before / 'events.csv', events)
  for f in frames[3:]:
    f['arb_model'] = 'True'
  write(after / 'frames.csv', frames)
  write(after / 'events.csv', events)
  result = audit(before, after)
  assert result['delay_distribution_by_map_state'] == {'clear': {'3': 1}}
  assert result['stops'][0]['onset_s'] == '0.0'
  assert result['readmitted_nonstop_events'] == []  # a slowdown inside this stop approach is not a drag
  assert result['slowdown_events_overlapping_stop_approaches'][0]['readmitted_frames'] == 17
