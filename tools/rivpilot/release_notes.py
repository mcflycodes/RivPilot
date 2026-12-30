#!/usr/bin/env python3
"""Release inputs and human release notes of a RivPilot build. docs/RELEASING.md is the policy.

The notes have one source, the first block of CHANGELOG.md: the device shows it (updated.py), build.json carries it and
the GitHub Release body is rendered from it. Standard library only: the build workflow runs this on the bare runner,
before anything is compiled.

validate-inputs: checks the workflow's inputs and, for a numbered build, the notes. Prints the build's names.
render-github: writes the GitHub Release body.
check-release: compares a published GitHub Release with what was meant to be published.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import NamedTuple

from openpilot.system.ui.lib.rivpilot_brand import comma_version, format_stamp, format_version, parse_stamp

ROOT = Path(__file__).resolve().parents[2]
KINDS = ('trial', 'dev', 'rc', 'release')
RELEASE_REF = 'refs/heads/sp-1.0'
ASSETS = ('prebuilt.tar.gz', 'prebuilt.tar.gz.sha256', 'published-models.json', 'published-tree.json',
          'qcom-model-verification.json', 'receipt.json')

MAX_CHARS, MAX_LINES, MAX_LINKS, MIN_BULLETS = 3500, 35, 2, 3
MAX_BODY_CHARS = 4500
BULLET = re.compile(r'^( *)[*-] +(.+)$')
# what a driver has no use for, or must not be published: rule name -> pattern
FORBIDDEN = {
  'benchmark percentile (p50, p95, p99)': re.compile(r'\bp(?:50|95|99)\b', re.IGNORECASE),
  'bench backend name (ane-both)': re.compile(r'ane-both', re.IGNORECASE),
  'desktop shortcut (Command-N)': re.compile(r'Command-', re.IGNORECASE),
  'the word "parity"': re.compile(r'parity', re.IGNORECASE),
  'the word "gitlink"': re.compile(r'gitlink', re.IGNORECASE),
  'the word "submodule"': re.compile(r'submodule', re.IGNORECASE),
  'the word "AGNOS"': re.compile(r'AGNOS', re.IGNORECASE),
  'the word "trial"': re.compile(r'\btrials?\b', re.IGNORECASE),
  'full commit hash': re.compile(r'[0-9a-f]{40}', re.IGNORECASE),
  'file:line reference': re.compile(r'\.[a-z]+:\d+'),
  'local or private path': re.compile(r'/home/|/data/|\bwork/|scratchpad|backups/', re.IGNORECASE),
  'driver monitoring': re.compile(r'driver[- ]monitoring|\bdm patch', re.IGNORECASE),
  'generated GitHub notes': re.compile(r'New Contributors|Full Changelog:', re.IGNORECASE),
  'internal setting name': re.compile(r'IsOffroad|DisableUpdates'),
  'upstream pull request list': re.compile(r'sunnypilot/sunnypilot/pull/', re.IGNORECASE),
}


class Inputs(NamedTuple):
  kind: str
  number: int | None
  stage_number: int | None


def _number(name, value, maximum):
  if not re.fullmatch(r'[1-9][0-9]*', value) or len(value) > len(str(maximum)) or int(value) > maximum:
    raise ValueError(f'{name} must be a whole number from 1 to {maximum}, not {value!r}')
  return int(value)


def parse_inputs(kind, build_number='', stage_number='', publish=False, ref='') -> Inputs:
  """Validate the workflow's inputs. A trial is never numbered or published; every other build is numbered."""
  build_number, stage_number = (build_number or '').strip(), (stage_number or '').strip()
  if kind not in KINDS:
    raise ValueError(f'release_kind must be one of {", ".join(KINDS)}, not {kind!r}')
  if kind == 'trial':
    if build_number or stage_number:
      raise ValueError('a trial build has no build_number or stage_number: pick release_kind dev, rc or release for a numbered build')
    if publish:
      raise ValueError('a trial build is never published: pick release_kind dev, rc or release')
    return Inputs(kind, None, None)
  number = _number('build_number', build_number, 9999)
  if kind == 'release':
    if stage_number:
      raise ValueError('a release has no stage_number: leave it empty, or pick release_kind dev or rc')
    if publish and ref != RELEASE_REF:
      raise ValueError(f'a release is published only from {RELEASE_REF}, not {ref!r}')
    return Inputs(kind, number, None)
  return Inputs(kind, number, _number('stage_number', stage_number, 999))


def build_stamp(root, inputs, run_id, run_attempt) -> str:
  comma = comma_version(str(root))
  if inputs.kind == 'trial':
    stamp = f'{comma}-trial-{run_id}-{run_attempt}'
  else:
    stamp = format_stamp(comma, inputs.kind, inputs.number, inputs.stage_number)
  if parse_stamp(stamp) != (comma, *inputs):
    raise ValueError(f'cannot stamp this build: {stamp!r}')
  return stamp


def read_changelog_top_block(changelog_path) -> str:
  """The part of CHANGELOG.md the device shows: everything before the first blank line, sliced as updated.py does."""
  return Path(changelog_path).read_bytes().split(b'\n\n', 1)[0].decode('utf-8')


def forbidden_rules(text) -> list[str]:
  return [name for name, pattern in FORBIDDEN.items() if pattern.search(text)]


def validate_human_notes(text, build_number) -> None:
  """Raise ValueError, naming every broken rule but never quoting the notes, unless a driver could read them."""
  lines = text.splitlines()
  problems = []
  if len(text) > MAX_CHARS:
    problems.append(f'{len(text)} characters, more than {MAX_CHARS}')
  if len(lines) > MAX_LINES:
    problems.append(f'{len(lines)} lines, more than {MAX_LINES}')
  if len(lines) < 2 or not lines[1].startswith('===') or not re.search(rf'\bBuild {build_number}\b', lines[0]):
    problems.append(f'the first line must be a heading that names Build {build_number}, underlined with ===')
  bullets = [match[2] for match in map(BULLET.match, lines) if match]
  if sum('http' not in bullet and len(re.findall(r"[A-Za-z']{2,}", bullet)) >= 3 for bullet in bullets) < MIN_BULLETS:
    problems.append(f'fewer than {MIN_BULLETS} bullets in plain words')
  if len(re.findall(r'https?://', text)) > MAX_LINKS:
    problems.append(f'more than {MAX_LINKS} links')
  problems += [f'forbidden: {name}' for name in forbidden_rules(text)]
  if problems:
    raise ValueError('CHANGELOG.md release notes: ' + '; '.join(problems))


def render_github_notes(text, source_sha, archive_name='prebuilt.tar.gz', version=None) -> str:
  """The GitHub Release body: the notes as Markdown and a standard footer. version defaults to the notes' heading."""
  if not re.fullmatch(r'[0-9a-f]{40}', source_sha):
    raise ValueError('source_sha must be a full commit SHA')
  heading, _, *notes = text.splitlines()
  body = '\n'.join([f'## {heading}', '', *(BULLET.sub(r'\1- \2', line) for line in notes), '',
                    '## Download and verify', '',
                    f'Download `{archive_name}` and `{archive_name}.sha256` from the assets below, then run:', '',
                    '```sh', f'sha256sum -c {archive_name}.sha256', '```', '',
                    '---', f'{version or heading} · Source commit `{source_sha[:8]}` · Built for comma four', ''])
  problems = forbidden_rules(body)
  if len(body) > MAX_BODY_CHARS:
    problems.append(f'{len(body)} characters, more than {MAX_BODY_CHARS}')
  if problems:
    raise ValueError('GitHub release notes: ' + '; '.join(problems))
  return body


def check_release(release, stamp, body, directory) -> None:
  """Compare GitHub's record of a release (REST API) with the build, its notes and its files."""
  build = parse_stamp(stamp)
  if build is None or build.kind == 'trial':
    raise ValueError(f'{stamp!r} is not a build that can be published')
  expected = {'tag_name': f'rivpilot-{stamp}', 'name': format_version(stamp), 'prerelease': build.kind != 'release', 'draft': False}
  problems = [f'{key} is {release.get(key)!r}, not {value!r}' for key, value in expected.items() if release.get(key) != value]
  published = (release.get('body') or '').replace('\r\n', '\n').strip()
  if published != body.strip() or f'Build {build.number}' not in published:
    problems.append('the body differs from the rendered notes')
  assets = {asset['name']: asset for asset in release['assets']}
  if sorted(asset['name'] for asset in release['assets']) != sorted(ASSETS):
    problems.append(f'the assets are {sorted(assets)}')
  for name in assets.keys() & set(ASSETS):
    digest = assets[name].get('digest')  # GitHub may omit it
    if digest:
      with (Path(directory) / name).open('rb') as stream:
        if digest != f"sha256:{hashlib.file_digest(stream, 'sha256').hexdigest()}":
          problems.append(f'{name} differs from the verified file')
  if problems:
    raise ValueError('published release: ' + '; '.join(problems))


def main():
  env = os.environ.get
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  common = argparse.ArgumentParser(add_help=False)
  common.add_argument('--kind', default=env('RIVPILOT_RELEASE_KIND') or 'trial')
  common.add_argument('--build-number', default=env('RIVPILOT_BUILD_NUMBER', ''))
  common.add_argument('--stage-number', default=env('RIVPILOT_STAGE_NUMBER', ''))
  operations = parser.add_subparsers(dest='operation', required=True)
  inputs_parser = operations.add_parser('validate-inputs', parents=[common], help='check the inputs and notes, print the names')
  inputs_parser.add_argument('--publish', choices=('true', 'false'), default='false')
  inputs_parser.add_argument('--ref', default=env('GITHUB_REF', ''))
  inputs_parser.add_argument('--changelog', type=Path, default=ROOT / 'CHANGELOG.md')
  render_parser = operations.add_parser('render-github', parents=[common], help='write the GitHub Release body')
  render_parser.add_argument('--changelog', type=Path, required=True)
  render_parser.add_argument('--source-sha', required=True)
  render_parser.add_argument('--out', type=Path, required=True)
  check_parser = operations.add_parser('check-release', parents=[common], help='check a published release')
  check_parser.add_argument('--release', type=Path, required=True, help="GitHub's REST record of the release")
  check_parser.add_argument('--notes', type=Path, required=True)
  check_parser.add_argument('directory', type=Path, help='the verified files')
  args = parser.parse_args()

  publish = args.operation != 'validate-inputs' or args.publish == 'true'
  inputs = parse_inputs(args.kind, args.build_number, args.stage_number, publish, getattr(args, 'ref', RELEASE_REF))
  run_id, run_attempt = env('GITHUB_RUN_ID') or '1', env('GITHUB_RUN_ATTEMPT') or '1'
  stamp = build_stamp(ROOT, inputs, run_id, run_attempt)
  version = format_version(stamp)
  if args.operation == 'validate-inputs':
    if inputs.kind == 'trial':
      artifact = f'rivpilot-{comma_version(str(ROOT))}-arm-trial-{run_id}-{run_attempt}'
    else:
      validate_human_notes(read_changelog_top_block(args.changelog), inputs.number)
      artifact = f'rivpilot-{stamp}-{run_id}-{run_attempt}'
    # KEY=value lines for $GITHUB_OUTPUT; every value is built from validated inputs
    print(f'artifact_name={artifact}\nstamp={stamp}\nversion={version}')
    if inputs.kind != 'trial':
      print(f'tag=rivpilot-{stamp}')
  elif args.operation == 'render-github':
    text = read_changelog_top_block(args.changelog)
    validate_human_notes(text, inputs.number)
    args.out.write_text(render_github_notes(text, args.source_sha, version=version))
  else:
    check_release(json.loads(args.release.read_text()), stamp, args.notes.read_text(), args.directory)
    print(f'Published {version}')


if __name__ == '__main__':
  try:
    main()
  except ValueError as e:
    sys.exit(f'error: {e}')
