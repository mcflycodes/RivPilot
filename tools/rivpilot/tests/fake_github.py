"""GitHub as the release tools see it through gh: releases, drafts, files, tags and one branch head, in memory."""
import copy
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote

from tools.rivpilot.publish_github import REPO, GitHubError


def step(args) -> str:
  """What a gh command does: read, 'release create', 'upload FILE', delete, notes, publish, ..."""
  if args[0] == 'release':
    return ' '.join(args[:2])
  if '-X' not in args:
    return 'read'
  method = args[args.index('-X') + 1]
  if method == 'PATCH':
    return 'publish' if args[5] == 'draft=false' else 'notes' if args[5].startswith('body=@') else 'unknown'
  return 'delete' if method == 'DELETE' else f"upload {unquote(args[-1].partition('?name=')[2])}"


class FakeGitHub:
  """Stands in for publish_github.gh. Names in lost do their work and then fail; names in broken only fail."""

  def __init__(self, head, repo=REPO):
    self.head, self.releases, self.tags, self.data = head, [], {}, {}
    self.repo = repo
    self.repo_path = f'repos/{repo}/'
    self.uploads = f'https://uploads.github.com/{self.repo_path}releases'
    self.calls, self.lost, self.broken = [], set(), set()
    self.digests = True
    self.branch_checks = []  # what happens during each check of the branch, in turn
    self.next_id = 1

  def writes(self):
    return [call for call in self.calls if step(call) not in ('read', 'release download')]

  def steps(self):
    return [step(call) for call in self.writes()]

  def by_tag(self, tag):
    return next(release for release in self.releases if release['tag_name'] == tag)

  def add_asset(self, release, name, content, state='uploaded'):
    self.next_id += 1
    self.data[self.next_id] = content
    release['assets'].append({'id': self.next_id, 'name': name, 'state': state, 'size': len(content),
                              'digest': f'sha256:{hashlib.sha256(content).hexdigest()}' if self.digests else None})

  def add_release(self, tag, name, sha, body, *, draft, prerelease=False, files=()):
    self.next_id += 1
    release = {'id': self.next_id, 'upload_url': f'{self.uploads}/{self.next_id}/assets{{?name,label}}',
               'tag_name': tag, 'name': name, 'target_commitish': sha, 'body': body.replace('\n', '\r\n'), 'draft': draft,
               'prerelease': prerelease, 'assets': [], 'latest': None}
    for path in files:
      self.add_asset(release, Path(path).name, Path(path).read_bytes())
    self.releases.insert(0, release)
    if not draft:
      self.tags[tag] = sha
    return release

  def __call__(self, *args, timeout=60, stdout=None):
    assert args[0] != 'release' or args[args.index('--repo') + 1] == self.repo
    self.calls.append(args)
    names = set(step(args).split(' ', 1)) | {step(args)}
    if names & self.broken:
      raise GitHubError(f'{step(args)}: HTTP 403')
    result = self._answer(args, stdout)
    if names & self.lost:
      raise GitHubError(f'{step(args)}: no answer')
    return b'' if result is None else json.dumps(result).encode()

  def _answer(self, args, stdout):
    def value(name):
      return args[args.index(name) + 1]

    if args[:2] == ('release', 'create'):
      assert '--draft' in args and args[3] == '--repo', 'only an empty draft is ever created'
      self.add_release(args[2], value('--title'), value('--target'), Path(value('--notes-file')).read_text(), draft=True, prerelease='--prerelease' in args)
      return None
    if args[:2] == ('release', 'download'):
      for asset in self.by_tag(args[2])['assets']:
        (Path(value('--dir')) / asset['name']).write_bytes(self.data[asset['id']])
      return None
    assert args[0] == 'api', f'{args} is not allowed: a release is only ever written by its ID'
    if '-X' in args:
      return self._write(args)
    path = next(arg for arg in args[1:] if arg.startswith(self.repo_path)).removeprefix(self.repo_path).split('?')[0]
    if path == 'branches/main':
      if self.branch_checks:
        self.branch_checks.pop(0)()
      return {'commit': {'sha': self.head}}
    if path == 'releases':
      return [copy.deepcopy(self.releases)]
    if path.startswith('git/matching-refs/tags/'):
      prefix = path.removeprefix('git/matching-refs/')
      return [[{'ref': f'refs/tags/{tag}'} for tag in self.tags if f'tags/{tag}'.startswith(prefix)]]
    if match := re.fullmatch(r'commits/refs/tags/(.+)', path):
      return {'sha': self.tags[match[1]]}
    if match := re.fullmatch(r'releases/tags/(.+)', path):
      release = self.by_tag(match[1])
      if release['draft']:
        raise GitHubError('HTTP 404')
      return release
    if match := re.fullmatch(r'releases/assets/(\d+)', path):
      stdout.write(self.data[int(match[1])])
      return None
    return self._release(path)

  def _write(self, args):
    kind, rest = step(args), args[4:]
    if kind.startswith('upload '):
      assert args[1:6] == ('-X', 'POST', '-H', 'Content-Type: application/octet-stream', '--input') and len(args) == 8, args
      release = next(release for release in self.releases if args[7].startswith(f"{self.uploads}/{release['id']}/assets?name="))
      name = kind.removeprefix('upload ')
      assert name == Path(args[6]).name and name not in [asset['name'] for asset in release['assets']]
      self.add_asset(release, name, Path(args[6]).read_bytes())
    elif kind == 'delete':
      release = next(release for release in self.releases if any(args[3] == f"{self.repo_path}releases/assets/{asset['id']}" for asset in release['assets']))
      assert not rest, args
      release['assets'] = [asset for asset in release['assets'] if not args[3].endswith(f"/assets/{asset['id']}")]
    else:
      release = self._release(args[3].removeprefix(self.repo_path))
    assert release['draft'], f'a published release was changed: {args}'
    if kind == 'notes':
      release['body'] = Path(rest[1].removeprefix('body=@')).read_text()
    elif kind == 'publish':
      assert rest[0] == '-F' and rest[2] == '-f' and len(rest) == 4, args
      release |= {'draft': False, 'latest': rest[3].removeprefix('make_latest=')}
      self.tags.setdefault(release['tag_name'], release['target_commitish'])
    return release if kind != 'delete' else None

  def _release(self, path):
    return next(release for release in self.releases if path == f"releases/{release['id']}")
