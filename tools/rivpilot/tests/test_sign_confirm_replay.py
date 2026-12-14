"""The labelled-data replay scores exact agreement with the production rule and counts false raises by sign truth."""
from pathlib import Path

from tools.rivpilot.replay import sign_confirm_replay as replay_tool

EVENTS = """route,MST,CAN_mph,duration_seconds,OSM_mph_at_onset,road,vehicle_mph
r1,2026-12-09T23:01:04.651-07:00,65,21.0,65.0,Highway A,54.8
r1,2026-12-09T23:02:29.971-07:00,60,21.0,65.0,Highway A,63.3
r1,2026-12-09T23:03:36.589-07:00,55,21.0,60.0,Highway A,53.6
r1,2026-12-09T23:05:52.421-07:00,55,21.0,55.0,Avenue B,45.7
r1,2026-12-09T23:09:03.960-07:00,55,21.0,0,Street C,43.4
r1,2026-12-09T23:14:04.631-07:00,75,21.5,75.0,Interstate D,67.4
r1,2026-12-09T23:14:55.440-07:00,65,21.9,75.0,Interstate D,73.0
r2,2026-12-05T15:03:08.712-07:00,60,21.0,55.0,Highway E,35.9
r2,2026-12-05T15:30:48.072-07:00,35,21.0,35.0,Boulevard F,31.8
"""
SIGNS = """mst,segment,frame,posted_mph,road,quality
2026-12-09T23:01:03.072-07:00,7,408,65,Highway A initial,readable
2026-12-09T23:02:28.472-07:00,8,916,unreadable,Highway A,dark
2026-12-09T23:03:35.171-07:00,9,1050,55,Highway A after green,readable
2026-12-09T23:05:50.171-07:00,12,150,55,Highway A later,readable
2026-12-09T23:14:03.500-07:00,20,100,70,Interstate D work zone,readable
2026-12-05T15:30:47.000-07:00,3,10,35,Boulevard F,readable
"""


def write(tmp_path: Path):
  events, signs = tmp_path / 'events.csv', tmp_path / 'signs.csv'
  events.write_text(EVENTS)
  signs.write_text(SIGNS)
  return events, signs


def test_counts_confirmations_truth_and_false_raises(tmp_path):
  events, signs = write(tmp_path)
  result = replay_tool.replay(replay_tool.load_events(events), replay_tool.load_signs(signs), window=5.)
  assert result['events'] == 9
  assert result['confirmed'] == 4  # 65/65, 55/55, 75/75, 35/35
  assert result['confirmed_with_truth'] == 4 and result['confirmed_without_truth'] == 0
  assert result['false_raises'] == 1  # the 75 agreement beside a posted 70 work-zone sign
  assert result['false_raise_rows'] == [{'route': 'r1', 'road': 'Interstate D', 'confirmed_mph': 75., 'posted_mph': 70.}]
  assert result['camera_higher_than_map'] == 1 and result['camera_lower_than_map'] == 3 and result['map_missing'] == 1


def test_no_truth_file_reports_confirmations_without_false_raises(tmp_path):
  events, _ = write(tmp_path)
  result = replay_tool.replay(replay_tool.load_events(events), [], window=5.)
  assert result['confirmed'] == 4 and result['confirmed_without_truth'] == 4 and result['false_raises'] == 0


def test_truth_outside_the_window_or_unreadable_does_not_count(tmp_path):
  events, signs = write(tmp_path)
  result = replay_tool.replay(replay_tool.load_events(events), replay_tool.load_signs(signs), window=0.5)
  assert result['confirmed'] == 4 and result['confirmed_with_truth'] == 0 and result['false_raises'] == 0


def test_cli_prints_the_summary(tmp_path, capsys):
  events, signs = write(tmp_path)
  assert replay_tool.main([str(events), '--signs', str(signs)]) == 0
  out = capsys.readouterr().out
  assert '9 events: 4 confirmed by exact agreement (4 with a posted sign in the window, 0 without), 1 false raise(s)' in out
  assert 'false raise: route r1 Interstate D: confirmed 75, posted 70' in out
  assert replay_tool.main([str(events), '--json']) == 0
  assert '"false_raises": 0' in capsys.readouterr().out
