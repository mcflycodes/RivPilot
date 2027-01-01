import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpilot.common.basedir import BASEDIR
from openpilot.common.markdown import parse_markdown
from openpilot.common.software_info import commit_day, current_description, package_version, put_installed_info, with_product
from openpilot.common.version import get_build_metadata, get_display_branch

NOTES = """RivPilot 1.0 Build 17
=====================
* New stalk controls:
  * Tap up once: "steering" & cruise
* Lane centering is on by default"""


class FakeParams(dict):
  def put(self, key, value, block=False):
    self[key] = value


class TestSoftwareInfo(unittest.TestCase):
  def installed(self, notes=NOTES, *, checkout_branch=None, **changes):
    """The installed info at boot before any writes from the updater."""
    build = {"version": "RivPilot 1.0 Build 17", "release_notes": notes, "git_commit": "0123456789abcdef0123456789abcdef01234567",
             "git_commit_date": "'1798270851 2026-12-26 00:40:51 -0700'", **changes}
    params = FakeParams()
    with tempfile.TemporaryDirectory() as directory:
      (Path(directory) / "build.json").write_text(json.dumps({"channel": "main", "openpilot": build}))
      metadata = get_build_metadata(directory)
      if checkout_branch is not None:
        (Path(directory) / ".git").mkdir()
      with patch("openpilot.common.version.get_short_branch", return_value=checkout_branch):
        display_branch = get_display_branch(metadata.channel, directory)
      put_installed_info(params, metadata, display_branch=display_branch)
    return params

  def test_description_without_git(self):
    params = self.installed()
    self.assertRegex(params["UpdaterCurrentDescription"], r"^RivPilot 1\.0 Build 17 / main / 0123456 / Dec 2[56]$")
    # both screens split it into these four parts
    self.assertEqual(len([part for part in params["UpdaterCurrentDescription"].split(" / ") if part]), 4)
    for date in ("", "unknown", "''"):
      self.assertEqual(self.installed(git_commit_date=date)["UpdaterCurrentDescription"], "RivPilot 1.0 Build 17 / main / 0123456 / unknown date")
    self.assertEqual(commit_day("'99999999999999999999 x'"), "unknown date")

  def test_checkout_branch_in_installed_description(self):
    archive = self.installed()
    for checkout_branch, expected in (("release", "release"), ("dev", "dev"), ("HEAD", "main")):
      with self.subTest(checkout_branch=checkout_branch):
        params = self.installed(checkout_branch=checkout_branch)
        self.assertEqual(params["UpdaterCurrentDescription"], archive["UpdaterCurrentDescription"].replace(" / main / ", f" / {expected} / "))
        self.assertEqual(params["UpdaterCurrentReleaseNotes"], archive["UpdaterCurrentReleaseNotes"])

  def test_notes_are_what_the_updater_shows(self):
    changelog = (Path(BASEDIR) / "CHANGELOG.md").read_text().split("\n\n", 1)[0]
    notes = self.installed(changelog)["UpdaterCurrentReleaseNotes"]
    self.assertEqual(notes, parse_markdown(changelog).encode())  # parse_release_notes in updated.py
    assert b"<li>" in notes
    assert b"trial build" not in notes
    assert b"<h1>RivPilot 1.0 Build 17</h1>" in self.installed()["UpdaterCurrentReleaseNotes"]

  def test_the_build_keeps_its_name_after_the_updater_ran(self):
    updater = "2026.003.000 / rivpilot-1.0-prebuilt / abcdef0 / Dec 30"
    self.assertEqual(current_description(updater, "RivPilot 1.0 Build 17"), "RivPilot 1.0 Build 17 / rivpilot-1.0-prebuilt / abcdef0 / Dec 30")
    self.assertEqual(current_description(updater, None), updater)
    self.assertEqual(current_description(None, "RivPilot 1.0 Build 17"), "RivPilot 1.0 Build 17")
    self.assertEqual(current_description("", None), "")

  def test_the_name_of_a_waiting_update(self):
    with tempfile.TemporaryDirectory() as directory:
      assert package_version(directory) is None  # a source checkout: updated.py keeps the number from version.h
      for content, version in (('{"openpilot": {"version": "RivPilot 1.0 Build 18"}}', "RivPilot 1.0 Build 18"), ("{", None), ("[]", None),
                               ('{"openpilot": null}', None), ('{"openpilot": {}}', None), ('{"openpilot": {"version": ""}}', None)):
        (Path(directory) / "build.json").write_text(content)
        self.assertEqual(package_version(directory), version)

  def test_the_product_is_named_once(self):
    self.assertEqual(with_product("RivPilot 1.0 Build 18 / main"), "RivPilot 1.0 Build 18 / main")
    self.assertEqual(with_product("2026.003.000"), "RivPilot 2026.003.000")
    self.assertEqual(with_product(""), "RivPilot")


if __name__ == "__main__":
  unittest.main()
