import tempfile
import unittest
from pathlib import Path

from openpilot.common.rivpilot_channels import available_channels, show_target_branch
from openpilot.common.version import SP_BRANCH_MIGRATIONS, get_display_branch
from tools.rivpilot.release_assets import archive_names
from tools.rivpilot.tests.package import git


class TestChannels(unittest.TestCase):
  def test_selector_intersects_known_channels_in_fixed_order(self):
    self.assertEqual(available_channels('dev,main,release,dev,dependabot/test,feature,test,rivpilot,rivpilot-builds,rivpilot-1.0-prebuilt'),
                     ['release', 'dev'])
    self.assertEqual(available_channels('master,dev'), ['dev'])
    self.assertEqual(available_channels('release,release-mici'), ['release'])
    for branches in (None, '', 'main,release-mici,dev-test'):
      self.assertEqual(available_channels(branches), [])

  def test_selector_stays_visible_for_tested_public_channels(self):
    for branch in ('release', 'dev'):
      self.assertTrue(show_target_branch(branch, tested=True))
    self.assertFalse(show_target_branch('release-mici', tested=True))
    self.assertTrue(show_target_branch('feature', tested=False))

  def test_display_uses_real_branch_and_gitless_or_detached_falls_back(self):
    with tempfile.TemporaryDirectory() as temp:
      root = Path(temp)
      git(root, 'init', '-q', '-b', 'release')
      git(root, 'commit', '--allow-empty', '-m', 'package')
      worktree = root / 'another-checkout'
      git(root, 'worktree', 'add', '-b', 'dev', str(worktree))
      self.assertTrue((worktree / '.git').is_file())
      self.assertEqual(get_display_branch('main', temp), 'release')
      self.assertEqual(get_display_branch('main', str(worktree)), 'dev')

      detached = root / 'detached'
      git(root, 'worktree', 'add', '--detach', str(detached))
      self.assertEqual(get_display_branch('main', str(detached)), 'main')
      archive = root / 'archive'
      archive.mkdir()
      self.assertEqual(get_display_branch('main', str(archive)), 'main')

  def test_only_comma_four_migrates_the_previous_rivpilot_channel(self):
    self.assertEqual(SP_BRANCH_MIGRATIONS['mici', 'rivpilot-1.0-prebuilt'], 'release')
    self.assertNotIn(('mici', 'rivpilot'), SP_BRANCH_MIGRATIONS)
    for device in ('tici', 'tizi'):
      self.assertNotIn((device, 'rivpilot-1.0-prebuilt'), SP_BRANCH_MIGRATIONS)

  def test_archive_names_preserve_published_assets_and_trial(self):
    historical = ('prebuilt.tar.gz', 'prebuilt.tar.gz.sha256')
    self.assertEqual(archive_names(), historical)
    for number in (17, 18):
      self.assertEqual(archive_names(f'rivpilot-1.0-build-{number}'), historical)
    for suffix in ('', '-rc1', '-dev1'):
      tag = f'rivpilot-1.0-build-19{suffix}'
      self.assertEqual(archive_names(tag), (f'{tag}.tar.gz', f'{tag}.tar.gz.sha256'))
    for tag in ('rivpilot-1.0-trial-1-1', 'rivpilot-1.0-build-19\n', '../rivpilot-1.0-build-19', '1.0-build-19'):
      with self.assertRaisesRegex(ValueError, 'not a numbered RivPilot tag'):
        archive_names(tag)
