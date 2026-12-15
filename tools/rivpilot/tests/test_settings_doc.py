"""docs/SETTINGS.md "Defaults at a glance" must agree with the code, so the documented defaults cannot go stale.

Checks every row's params default against openpilot/common/params_keys.h and its Rivian initialization column against
what rivpilot_defaults.migration_values writes, and that every setting RivPilot adds or initializes has a row.
"""
import re
from pathlib import Path
from types import SimpleNamespace

from openpilot.sunnypilot.system import rivpilot_defaults as defaults

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / 'docs/SETTINGS.md'
KEYS = ROOT / 'openpilot/common/params_keys.h'
CP = SimpleNamespace(brand='rivian', openpilotLongitudinalControl=True, pcmCruise=True)
CP_SP = SimpleNamespace(pcmCruiseSpeed=True)
# User-facing parameters RivPilot added (params_keys.h); the defaults version marker is internal.
RIVPILOT_SETTINGS = {'RivPilotSetSpeedCeiling', 'SpeedLimitAssistLossChime', 'SpeedLimitSignConfirmedRaise', 'RivPilotPersonalitySpeedOffset',
                     'RivPilotSpeedRecovery', 'RivPilotCombinedSpeed'}
# Every line from the separator to the end of the table is a row, and each row has exactly four cells: a backticked
# params default, then exactly one of the three initialization policies ("`value`" written always, "`value` if
# absent", or "not written"), then a non-empty meaning. The table ends at the first blank line. Anything else in it (a
# line without the opening or closing pipe, a fifth cell, an unparseable cell) fails the test instead of being skipped.
CELL_KEY = re.compile(r'`(?P<key>\w+)`')
CELL_DEFAULT = re.compile(r'`(?P<default>[^`]*)`')
CELL_RIVIAN = re.compile(r'`[^`]+`(?: if absent)?|not written')
HEADER = '| Param | Params default | Rivian initialization | Meaning of the values |'
SEPARATOR = '|---|---|---|---|'


def table_lines():
  text = DOC.read_text()
  assert text.count('### Defaults at a glance') == 1, 'SETTINGS.md needs exactly one "Defaults at a glance" section'
  lines = text.split('### Defaults at a glance', 1)[1].splitlines()
  start = lines.index(HEADER)
  assert lines[start + 1] == SEPARATOR, f'unexpected table separator: {lines[start + 1]!r}'
  rows = []
  for line in lines[start + 2:]:
    if not line.strip():
      break
    rows.append(line)
  return rows


def documented_rows():
  rows = {}
  for line in table_lines():
    assert line.startswith('| ') and line.endswith(' |'), f'row must start with "| " and end with " |": {line!r}'
    cells = [cell.strip() for cell in line[2:-2].split(' | ')]
    assert len(cells) == 4 and '|' not in ''.join(cells), f'row must have exactly four cells: {line!r}'
    key, default, rivian, meaning = cells
    key_match, default_match = CELL_KEY.fullmatch(key), CELL_DEFAULT.fullmatch(default)
    assert key_match and default_match and CELL_RIVIAN.fullmatch(rivian) and meaning, f'malformed row: {line!r}'
    assert key_match['key'] not in rows, f"duplicate row for {key_match['key']}"
    rows[key_match['key']] = (default_match['default'], rivian)
  return rows


def test_table_rows_are_all_well_formed():
  lines = table_lines()
  assert len(documented_rows()) == len(lines)


def params_default(key):
  match = re.search(r'\{"' + re.escape(key) + r'",\s*\{[^}]*?,\s*\w+,\s*"([^"]*)"\}\}', KEYS.read_text())
  assert match, f'{key} has no registered default in params_keys.h'
  return match[1]


def rivian_initialization(key):
  fresh = defaults.migration_values({}, CP, CP_SP)
  populated = defaults.migration_values({key: b'stored'}, CP, CP_SP)
  if key in populated:
    return f"`{populated[key].decode()}`"
  if key in fresh:
    return f"`{fresh[key].decode()}` if absent"
  return 'not written'


def test_table_parses_and_is_not_empty():
  assert len(documented_rows()) >= len(RIVPILOT_SETTINGS)


def test_documented_params_defaults_match_params_keys():
  for key, (default, _) in documented_rows().items():
    assert default == params_default(key), f'{key}: SETTINGS.md says {default}, params_keys.h says {params_default(key)}'


def test_documented_rivian_initialization_matches_migration():
  for key, (_, rivian) in documented_rows().items():
    expected = rivian_initialization(key)
    assert rivian == expected, f'{key}: SETTINGS.md says {rivian!r}, the Rivian initialization gives {expected!r}'


def test_rivian_initialization_policies_are_distinguished():
  # The three policies the table names are told apart by the code itself, not by the doc text.
  assert rivian_initialization('SpeedLimitMode') == '`3`'
  assert rivian_initialization('SpeedLimitPolicy') == '`1` if absent'
  assert rivian_initialization('RivPilotCombinedSpeed') == 'not written'


def test_every_rivpilot_and_initialized_setting_is_documented():
  rows = documented_rows()
  written = set(defaults.migration_values({}, CP, CP_SP)) - {defaults.MARKER}
  missing = (RIVPILOT_SETTINGS | written) - set(rows)
  assert not missing, f'SETTINGS.md has no row for {sorted(missing)}'


def test_combined_speed_is_documented_off_with_the_builds_4_to_9_note():
  rows = documented_rows()
  assert rows['RivPilotCombinedSpeed'] == ('0', 'not written')
  text = DOC.read_text()
  assert 'Builds 4 to 9' in text and 'offline replay only; not road validated' in text
