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
ROW = re.compile(r'^\| `(?P<key>\w+)` \| `(?P<default>[^`]*)` \| (?P<rivian>[^|]+?) \| [^|]*\|$')


def documented_rows():
  text = DOC.read_text()
  table = text.split('### Defaults at a glance', 1)[1].split('\n### ', 1)[0]
  rows = {}
  for line in table.splitlines():
    match = ROW.match(line.strip())
    if match:
      assert match['key'] not in rows, f"duplicate row for {match['key']}"
      rows[match['key']] = (match['default'], match['rivian'].strip())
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
    assert rivian.startswith(expected), f'{key}: SETTINGS.md says {rivian!r}, the Rivian initialization gives {expected!r}'
    if expected == 'not written':
      assert rivian == 'not written' or rivian.startswith('not written '), key


def test_every_rivpilot_and_initialized_setting_is_documented():
  rows = documented_rows()
  written = set(defaults.migration_values({}, CP, CP_SP)) - {defaults.MARKER}
  missing = (RIVPILOT_SETTINGS | written) - set(rows)
  assert not missing, f'SETTINGS.md has no row for {sorted(missing)}'


def test_combined_speed_is_documented_off_with_the_builds_4_to_9_note():
  rows = documented_rows()
  assert rows['RivPilotCombinedSpeed'][0] == '0' and 'not written' in rows['RivPilotCombinedSpeed'][1]
  text = DOC.read_text()
  assert 'Builds 4 to 9' in text and 'offline replay only; not road validated' in text
