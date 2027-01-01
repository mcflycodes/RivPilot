"""RivPilot's public OTA branches."""

RIVPILOT_PUBLIC_CHANNELS = ('release', 'dev')
LEGACY_PREBUILT_BRANCH = 'rivpilot-1.0-prebuilt'


def available_channels(branches: str | None) -> list[str]:
  available = (branches or '').split(',')
  return [channel for channel in RIVPILOT_PUBLIC_CHANNELS if channel in available]


def show_target_branch(branch: str | None, tested: bool) -> bool:
  return branch in RIVPILOT_PUBLIC_CHANNELS or not tested
