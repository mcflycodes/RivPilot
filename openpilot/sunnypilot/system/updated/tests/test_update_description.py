"""The name updated.py gives a waiting update, and that it only names it: branch and commit decide what is an update."""
import json
import tempfile
from pathlib import Path

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.system.updated import updated
from openpilot.system.updated.updated import Updater


class TestUpdateDescription(OpenpilotTestCase):
  def test_a_waiting_build_is_shown_by_its_own_name(self, mocker):
    def run(cmd, cwd=None):
      return "1798270851\n" if cmd[1] == "show" else "rivpilot-1.0-prebuilt\n" if "--abbrev-ref" in cmd else "0123456789abcdef\n"

    with tempfile.TemporaryDirectory() as directory:
      header = Path(directory) / "openpilot/sunnypilot/common/version.h"
      header.parent.mkdir(parents=True)
      header.write_text('#define SUNNYPILOT_VERSION "2026.003.000"\n')
      (Path(directory) / "CHANGELOG.md").write_text("notes\n")
      (Path(directory) / ".overlay_consistent").touch()
      mocker.patch.object(updated, "run", side_effect=run)
      mocker.patch.object(updated, "FINALIZED", directory)
      mocker.patch.object(updated, "set_offroad_alert")
      params, updater = Params(), Updater()

      for metadata, version in ((None, "2026.003.000"), ({"openpilot": {"version": "RivPilot 1.0 Build 18"}}, "RivPilot 1.0 Build 18")):
        if metadata:
          (Path(directory) / "build.json").write_text(json.dumps(metadata))
        # the same commit on the same branch is no update, another commit is one, whatever the build is called
        for commit, waiting in (("0123456789abcdef", False), ("f" * 16, True)):
          updater.branches["rivpilot-1.0-prebuilt"] = commit
          updater.set_params(False, 0, None)
          description = params.get("UpdaterNewDescription")
          assert description.startswith(f"{version} / rivpilot-1.0-prebuilt / 0123456 / Dec 2"), description
          assert params.get_bool("UpdateAvailable") == waiting
