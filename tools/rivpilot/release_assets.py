"""Names of the files in a verified RivPilot build artifact and GitHub Release."""

import sys

from openpilot.system.ui.lib.rivpilot_brand import parse_stamp

HISTORICAL_TAGS = ('rivpilot-1.0-build-17', 'rivpilot-1.0-build-18')


def archive_names(tag: str | None = None) -> tuple[str, str]:
  if tag is not None:
    build = parse_stamp(tag.removeprefix('rivpilot-'))
    if not tag.startswith('rivpilot-') or build is None or build.number is None:
      raise ValueError(f'not a numbered RivPilot tag: {tag!r}')
  archive = 'prebuilt.tar.gz' if tag is None or tag in HISTORICAL_TAGS else f'{tag}.tar.gz'
  return archive, f'{archive}.sha256'


def asset_names(tag: str | None = None) -> tuple[str, ...]:
  return (*archive_names(tag), 'published-models.json', 'published-tree.json', 'qcom-model-verification.json', 'receipt.json')


if __name__ == '__main__':
  stamp, = sys.argv[1:]
  build = parse_stamp(stamp)
  if build is None:
    sys.exit('invalid RivPilot build stamp')
  print(*archive_names(f'rivpilot-{stamp}' if build.number is not None else None))
