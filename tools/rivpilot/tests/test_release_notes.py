import re
import tempfile
import unittest
from pathlib import Path

from tools.rivpilot import release_notes as rn

SHA = '0123456789abcdef0123456789abcdef01234567'
NOTES = """RivPilot 1.0 Build 17
=====================
* New stalk controls:
  * Tap up once: steering turns on.
  * Pull all the way up: everything turns off.
* Lane centering is on by default.
* Try it on a quiet road first."""


class TestInputs(unittest.TestCase):
  def test_valid(self):
    for args, expected in (
      (('trial',), ('trial', None, None)),
      (('trial', ' ', None), ('trial', None, None)),
      (('release', '17'), ('release', 17, None)),
      (('release', ' 9999 ', ''), ('release', 9999, None)),
      (('rc', '17', '1'), ('rc', 17, 1)),
      (('dev', '1', '999'), ('dev', 1, 999)),
      (('release', '17', '', True, 'refs/heads/sp-1.0'), ('release', 17, None)),
      # a build that is not published, or not a release, may come from another branch
      (('release', '17', '', False, 'refs/heads/feat/x'), ('release', 17, None)),
      (('rc', '17', '1', True, 'refs/heads/feat/x'), ('rc', 17, 1)),
    ):
      self.assertEqual(rn.parse_inputs(*args), expected, args)

  def test_invalid(self):
    for args, message in (
      (('trial', '16'), 'pick release_kind dev, rc or release'),
      (('trial', '', '1'), 'pick release_kind dev, rc or release'),
      (('trial', '', '', True), 'never published'),
      (('release', ''), 'build_number'),
      (('release', '17', '1'), 'no stage_number'),
      (('rc', '17', ''), 'stage_number'),
      (('dev', '17'), 'stage_number'),
      (('dev', '17', '1000'), 'stage_number'),
      (('rc', '17', 'rc1'), 'stage_number'),
      (('', '17'), 'release_kind'),
      (('Release', '17'), 'release_kind'),
      (('release', '17', '', True, 'refs/heads/main'), 'only from refs/heads/sp-1.0'),
      (('release', '17', '', True, 'refs/tags/sp-1.0'), 'only from refs/heads/sp-1.0'),
      (('release', '17', '', True, ''), 'only from refs/heads/sp-1.0'),
    ):
      with self.assertRaisesRegex(ValueError, message, msg=args):
        rn.parse_inputs(*args)
    for number in ('0', '017', '-1', '1.5', 'abc', '10000', '17; rm -rf /', '１７', '9' * 5000):
      with self.assertRaisesRegex(ValueError, 'build_number', msg=number[:20]):
        rn.parse_inputs('release', number)

  def test_stamps(self):
    with tempfile.TemporaryDirectory() as directory:
      header = Path(directory) / 'openpilot/common/version.h'
      header.parent.mkdir(parents=True)
      header.write_text('#define COMMA_VERSION "1.1"\n')
      for inputs, stamp in ((('trial', None, None), '1.1-trial-12-3'), (('release', 1, None), '1.1-build-1'),
                            (('rc', 1, 2), '1.1-build-1-rc2'), (('dev', 1, 2), '1.1-build-1-dev2')):
        self.assertEqual(rn.build_stamp(directory, rn.Inputs(*inputs), '12', '3'), stamp)
      with self.assertRaises(ValueError):
        rn.build_stamp(directory, rn.Inputs('trial', None, None), '', '')


class TestHumanNotes(unittest.TestCase):
  def fails(self, text, message, number=17):
    with self.assertRaisesRegex(ValueError, message) as caught:
      rn.validate_human_notes(text, number)
    self.assertLess(len(str(caught.exception)), 1000)

  def test_good_notes(self):
    rn.validate_human_notes(NOTES, 17)
    rn.validate_human_notes(NOTES + '\n* See https://example.com/a and https://example.com/b', 17)

  def test_the_changelog_is_ready(self):
    text = rn.read_changelog_top_block(rn.ROOT / 'CHANGELOG.md')
    match = re.match(r'RivPilot [0-9.]+ Build ([0-9]+)\n', text)
    assert match, 'CHANGELOG.md must start with the notes of a RivPilot build'
    self.assertEqual(rn.read_human_notes(rn.ROOT / 'CHANGELOG.md', int(match[1])), text)
    rn.render_github_notes(text, SHA)

  def test_top_block_is_what_the_device_shows(self):
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / 'CHANGELOG.md'
      for raw in (f'{NOTES}\n\nolder junk p99\n\nmore\n', f'{NOTES}\n\n', NOTES):
        path.write_text(raw)
        self.assertEqual(rn.read_changelog_top_block(path), NOTES)
        # the slice of updated.py's parse_release_notes
        self.assertEqual(rn.read_changelog_top_block(path).encode(), path.read_bytes().split(b'\n\n', 1)[0])
    self.assertIn(r"split(b'\n\n', 1)[0]", (rn.ROOT / 'openpilot/system/updated/updated.py').read_text())

  def test_walls_of_text(self):
    self.fails(NOTES + '\n* ' + 'long words ' * 350, 'characters, more than 3500')
    self.fails(NOTES + '\n* one more plain bullet' * 30, 'lines, more than 35')

  def test_heading_and_bullets(self):
    self.fails('', 'heading')
    self.fails(NOTES, 'names Build 1,', number=1)
    self.fails(NOTES, 'names Build 18', number=18)
    self.fails(NOTES.replace('=', ''), 'underlined')
    self.fails('\n'.join(NOTES.splitlines()[:4]), 'fewer than 3 bullets')
    self.fails('RivPilot 1.0 Build 17\n===\n' + '* a change by someone in https://example.com/1\n' * 3, 'fewer than 3 bullets.*more than 2 links')

  def test_every_forbidden_rule(self):
    examples = {
      'benchmark percentile (p50, p95, p99)': ('23.7 ms p99', 'P50'),
      'bench backend name (ane-both)': ('the ane-both plan',),
      'desktop shortcut (Command-N)': ('press Command-3',),
      'the word "parity"': ('Parity passed',),
      'the word "gitlink"': ('gitlink table',),
      'the word "submodule"': ('Submodules moved',),
      'the word "AGNOS"': ('needs AGNOS 20',),
      'the word "trial"': ('a trial build', 'RivPilot 1.0-trial-5-1'),
      'full commit hash': (SHA,),
      'file:line reference': ('see stalk.py:36',),
      'local or private path': ('/home/someone', '/data/openpilot', 'branch work/x', 'scratchpad', 'backups/a'),
      'driver monitoring': ('driver-monitoring', 'Driver monitoring', 'DM patch'),
      'generated GitHub notes': ('New Contributors', 'Full Changelog: x'),
      'internal setting name': ('IsOffroad', 'DisableUpdates'),
      'internal setting key': ('enable JetlinkLink in settings',),
      'upstream pull request list': ('https://github.com/sunnypilot/sunnypilot/pull/1',),
    }
    self.assertEqual(examples.keys(), rn.FORBIDDEN.keys())
    for rule, texts in examples.items():
      for text in texts:
        self.fails(f'{NOTES}\n* {text}', re.escape(rule))

  def test_product_names_are_fine(self):
    rn.validate_human_notes(NOTES + '\n* JetLink support is included and off by default\n* Open MADS Settings, or Blendful', 17)

  def test_a_blank_line_does_not_cut_the_notes_short(self):
    with tempfile.TemporaryDirectory() as directory:
      path = Path(directory) / 'CHANGELOG.md'
      older = 'sunnypilot Version 2026.002.000 (2026-06-28)\n========================\n* older notes\n'
      path.write_text(f'{NOTES}\n\n{older}')
      self.assertEqual(rn.read_human_notes(path, 17), NOTES)
      more = '\n* one more plain bullet\n* and one after that'
      for gap in ('\n', '\n\n', '\n  '):
        path.write_text(f'{NOTES}{gap}{more}\n\n{older}')
        with self.assertRaisesRegex(ValueError, 'blank line inside release notes block splits bullets|must be a bullet'):
          rn.read_human_notes(path, 17)
      path.write_text(f'{NOTES}\n{more.replace("*", "  -")}\n\n{older}')
      with self.assertRaisesRegex(ValueError, 'blank line inside release notes block splits bullets'):
        rn.read_human_notes(path, 17)

  def test_every_line_is_a_bullet(self):
    for text in ('\nRivPilot 1.0 Build 16', '\n================', '\n ', '\n  the rest of a wrapped bullet'):
      self.fails(NOTES + text, 'must be a bullet')

  def test_upstream_pull_request_dump(self):
    dump = ('sunnypilot Version 2026.002.000 (2026-06-28)\n========================\n* What\'s Changed (sunnypilot/sunnypilot)\n' +
            '  * ui: update gates by @someone in https://github.com/sunnypilot/sunnypilot/pull/1830\n' * 12 + '* New Contributors')
    self.fails(dump, 'names Build 17.*fewer than 3 bullets.*links.*generated GitHub notes.*upstream pull request list')


class TestGitHubNotes(unittest.TestCase):
  def test_rendering(self):
    self.assertEqual(rn.render_github_notes(NOTES, SHA, version='RivPilot 1.0 Build 17 RC1'), """## RivPilot 1.0 Build 17

- New stalk controls:
  - Tap up once: steering turns on.
  - Pull all the way up: everything turns off.
- Lane centering is on by default.
- Try it on a quiet road first.

## Download and verify

Download `prebuilt.tar.gz` and `prebuilt.tar.gz.sha256` from the assets below, then run:

```sh
sha256sum -c prebuilt.tar.gz.sha256
```

---
RivPilot 1.0 Build 17 RC1 · Source commit `01234567` · Built for comma four
""")
    self.assertIn('\nRivPilot 1.0 Build 17 · Source', rn.render_github_notes(NOTES, SHA))

  def test_the_longest_allowed_notes_stay_short_and_clean(self):
    notes = NOTES + '\n* ' + 'x' * (rn.MAX_CHARS - len(NOTES) - 3)
    rn.validate_human_notes(notes, 17)
    body = rn.render_github_notes(notes, SHA)
    self.assertLessEqual(len(body), rn.MAX_BODY_CHARS)
    self.assertEqual(rn.forbidden_rules(body), [])

  def test_refuses(self):
    for args in ((NOTES + ' p99', SHA), (NOTES, SHA[:8]), (NOTES + 'x' * 5000, SHA)):
      with self.assertRaises(ValueError):
        rn.render_github_notes(*args)


class TestDocs(unittest.TestCase):
  def test_links(self):
    docs = rn.ROOT / 'docs'
    for name in ('RELEASING.md', 'RIVPILOT_1_0_TRIAL.md'):
      text = re.sub(r'^ *```.*?^ *```', '', (docs / name).read_text(), flags=re.M | re.S)
      links = re.findall(r'\]\(([^)\s]+)\)', text)
      self.assertTrue(links)
      for link in links:
        if link.startswith('https://'):
          continue
        with self.subTest(file=name, link=link):
          path, _, anchor = link.partition('#')
          if path.endswith('INSTALLING.md'):  # the install guide is written in its own pull request, next to this file
            self.assertEqual(link, 'INSTALLING.md')
            continue
          target = docs / (path or name)
          self.assertTrue(target.is_file(), link)
          if anchor:
            headings = re.findall(r'^#+ (.+)$', target.read_text(), re.M)
            self.assertIn(anchor, [re.sub(r'[^\w\- ]', '', heading.lower()).replace(' ', '-') for heading in headings])
    self.assertIn('(INSTALLING.md)', (docs / 'RELEASING.md').read_text())


if __name__ == '__main__':
  unittest.main()
