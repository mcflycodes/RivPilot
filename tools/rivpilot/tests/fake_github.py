"""GitHub as the release tools see it through gh: releases, drafts, files, tags and one branch head, in memory."""
import copy
import hashlib
import json
import re
from pathlib import Path

from tools.rivpilot.publish_github import REPO, GitHubError


class FakeGitHub:
  """Stands in for publish_github.gh. Names in lost do their work and then fail; names in broken only fail."""

  def __init__(self, head):
    self.head, self.releases, self.tags, self.data = head, [], {}, {}
    self.calls, self.lost, self.broken = [], set(), set()
    self.digests, self.moves_to = True, None
    self.next_id = 1

  def writes(self):
    return [call for call in self.calls if (call[0] == 'release' and call[1] != 'download') or '-X' in call]

  def by_tag(self, tag):
    return next(release for release in self.releases if release['tag_name'] == tag)

  def add_asset(self, release, name, content, state='uploaded'):
    self.next_id += 1
    self.data[self.next_id] = content
    release['assets'].append({'id': self.next_id, 'name': name, 'state': state, 'size': len(content),
                              'digest': f'sha256:{hashlib.sha256(content).hexdigest()}' if self.digests else None})

  def add_release(self, tag, name, sha, body, *, draft, prerelease=False, files=()):
    self.next_id += 1
    release = {'id': self.next_id, 'tag_name': tag, 'name': name, 'target_commitish': sha, 'body': body.replace('\n', '\r\n'), 'draft': draft,
               'prerelease': prerelease, 'assets': [], 'latest': None}
    for path in files:
      self.add_asset(release, Path(path).name, Path(path).read_bytes())
    self.releases.insert(0, release)
    if not draft:
      self.tags[tag] = sha
    return release

  def __call__(self, *args, timeout=60, stdout=None):
    assert args[0] != 'release' or args[args.index('--repo') + 1] == REPO
    self.calls.append(args)
    step = ' '.join(args[:2]) if args[0] == 'release' else 'publish' if '-X' in args else 'read'
    if step in self.broken or (step == 'release upload' and Path(args[3]).name in self.broken):
      raise GitHubError(f'{step}: HTTP 403')
    result = self._answer(args, stdout)
    if step in self.lost or (step == 'release upload' and Path(args[3]).name in self.lost):
      raise GitHubError(f'{step}: no answer')
    return None if result is None else json.dumps(result).encode()

  def _answer(self, args, stdout):
    def value(name):
      return args[args.index(name) + 1]

    if args[:2] == ('release', 'create'):
      assert '--draft' in args and args[3] == '--repo', 'only an empty draft is ever created'
      self.add_release(args[2], value('--title'), value('--target'), Path(value('--notes-file')).read_text(), draft=True, prerelease='--prerelease' in args)
      return None
    if args[:2] == ('release', 'upload'):
      release, path = self.by_tag(args[2]), Path(args[3])
      assert release['draft'], 'a published release was changed'
      if '--clobber' in args:
        release['assets'] = [asset for asset in release['assets'] if asset['name'] != path.name]
      assert path.name not in [asset['name'] for asset in release['assets']]
      self.add_asset(release, path.name, path.read_bytes())
      return None
    if args[:2] == ('release', 'download'):
      for asset in self.by_tag(args[2])['assets']:
        (Path(value('--dir')) / asset['name']).write_bytes(self.data[asset['id']])
      return None
    assert args[0] == 'api', args
    path = next(arg for arg in args[1:] if arg.startswith('repos/')).removeprefix(f'repos/{REPO}/').split('?')[0]
    if '-X' in args:
      assert args[1:3] == ('-X', 'PATCH') and args[4:6] == ('-F', 'draft=false') and args[6] == '-f' and len(args) == 8, args
      release = self._release(path)
      release |= {'draft': False, 'latest': args[7].removeprefix('make_latest=')}
      self.tags.setdefault(release['tag_name'], release['target_commitish'])
      return release
    if path == 'branches/sp-1.0':
      head, self.head = self.head, self.moves_to or self.head
      return {'commit': {'sha': head}}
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

  def _release(self, path):
    return next(release for release in self.releases if path == f"releases/{release['id']}")
