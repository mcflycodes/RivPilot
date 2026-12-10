"""Public build-4 interface contract; also runnable against the pre-change tree."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_version_key_registered():
  assert '"RivPilotDefaultsVersion"' in (ROOT / 'openpilot/common/params_keys.h').read_text()


def test_camera_extension_append_only():
  schema = (ROOT / 'openpilot/cereal/custom.capnp').read_text()
  assert 'wheelTouched @3 :Bool;' in schema
  assert 'rivianCameraLimitValid @4 :Bool;' in schema
  assert 'rivianCameraLimit @5 :Float32;' in schema


def test_both_uis_have_separate_assist_and_combined_controls():
  mici = (ROOT / 'openpilot/selfdrive/ui/mici/layouts/settings/driving.py').read_text()
  tici = (ROOT / 'openpilot/selfdrive/ui/sunnypilot/layouts/settings/cruise_sub_layouts/speed_limit_settings.py').read_text()
  for text in [mici, tici]:
    assert '"Speed Limit Assist"' in text
    assert '"SpeedLimitMode"' in text
  assert '"RivPilotCombinedSpeed"' in mici
  assert '"LegacySpeedControl"' in mici
