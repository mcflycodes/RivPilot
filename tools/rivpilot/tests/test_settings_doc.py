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
RIVPILOT_SETTINGS = {'SpeedLimitAssistLossChime', 'SpeedLimitSignConfirmedRaise', 'RivPilotPersonalitySpeedOffset',
                     'RivPilotSpeedRecovery', 'RivPilotCombinedSpeed'}
# Exactly one shape per row: a backticked params default, then exactly one of the three initialization policies
# ("`value`" written always, "`value` if absent", or "not written"), then a non-empty meaning. Every line of the table
# must match: a row this does not parse fails the test instead of being skipped.
ROW = re.compile(r'^\| `(?P<key>\w+)` \| `(?P<default>[^`|]*)` \| (?P<rivian>`[^`|]+`(?: if absent)?|not written) \| [^|]*\S[^|]* \|$')
HEADER = '| Param | Params default | Rivian initialization | Meaning of the values |'
SEPARATOR = '|---|---|---|---|'


def documented_rows():
  text = DOC.read_text()
  assert text.count('### Defaults at a glance') == 1, 'SETTINGS.md needs exactly one "Defaults at a glance" section'
  section = text.split('### Defaults at a glance', 1)[1].split('\n### ', 1)[0]
  lines = [line.strip() for line in section.splitlines() if line.strip().startswith('|')]
  assert lines[:2] == [HEADER, SEPARATOR], f'unexpected table header: {lines[:2]}'
  rows = {}
  for line in lines[2:]:
    match = ROW.match(line)
    assert match, f'malformed row in the defaults table: {line!r}'
    assert match['key'] not in rows, f"duplicate row for {match['key']}"
    rows[match['key']] = (match['default'], match['rivian'])
  return rows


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
