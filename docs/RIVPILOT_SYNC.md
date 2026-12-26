# Taking a sunnypilot sync

RivPilot 1.0 (`sp-1.0`) follows sunnypilot `master` through reviewed sync pull requests. Never
merge sunnypilot's build channels (`staging`, `release-*`, `dev`, `master-dev`), AdventurePilot
history or an unpinned branch tip.

1. **Pick the commit.** Choose one sunnypilot `master` commit, preferably a
   `Sync: commaai/openpilot:master` merge with green upstream CI. Write its full SHA in the PR.
2. **Merge it on a branch.** From `sp-1.0`, create `sync/sp-<date>`, fetch the commit by SHA
   from `https://github.com/sunnypilot/sunnypilot.git` and `git merge --no-ff <sha>`, so
   `sp-1.0` stays the first parent and the sunnypilot commit is the second. Resolve conflicts:
   keep RivPilot's `README.md` and `ATTRIBUTION.md`; keep the `opendbc` URL and branch in
   `.gitmodules`; in workflows take sunnypilot's change and keep the repository guards.
   `LICENSE` and `LICENSE.md` must match sunnypilot's byte for byte. If `LICENSE.md` changed,
   recheck the acknowledgments in `README.md` and `ATTRIBUTION.md` against it.
3. **Pin the submodules.** Take sunnypilot's new gitlinks for every submodule except
   `opendbc_repo`. For opendbc, merge sunnypilot's new opendbc pin into `sp-1.0-opendbc` through
   its own pull request, then point the gitlink at the merged tip. On that branch run
   `python tools/rivpilot/check_workflows.py --opendbc`: opendbc's workflows run in this
   repository on `sp-1.0-opendbc`, so every job it lists (publishing to PyPI, scheduled updates,
   `pull_request_target` comments) gets `github.repository == 'sunnypilot/opendbc' &&` in that
   pull request.
4. **Push safely.** Run `./lfs.py pull --exclude ""` on the merged branch first: it downloads
   every LFS object the branch references and fails if one is missing from sunnypilot's bucket.
   Then push with the hook's upload turned off and the RivPilot URL named explicitly, never a
   remote name, for the parent and for submodule commits alike (a submodule's `origin` may be
   someone else's repository):
   `GIT_LFS_SKIP_PUSH=1 git push https://mcflycodes@github.com/mcflycodes/RivPilot.git sync/sp-<date>`.
   Without `GIT_LFS_SKIP_PUSH=1` the repository's pre-push hook tries to upload LFS objects to
   sunnypilot's bucket. A RivPilot change that adds its own LFS files needs its own LFS storage first.
5. **Record it.** Update `ATTRIBUTION.md` (the sunnypilot and openpilot commits, every submodule
   pin, the acknowledgments if `LICENSE.md` changed) and the sunnypilot commit and version in
   `README.md`. Fill in the PR: the sunnypilot and openpilot commits, every submodule pin that
   moved, and anything upstream changed in Rivian, MADS, speed limit, pandad or params code
   (`git diff <old> <new> -- '*rivian*'` in both trees).
6. **Re-test.** `python tools/rivpilot/check_workflows.py` must pass: a new upstream workflow
   or job must be guarded, or added to its allow list if it is a test that belongs here. CI
   must pass `tests` (build, lint, unit tests, process replay) and `rivpilot` (opendbc,
   safety, mutation, Rivian tests). Compare failures and skips with the baseline below; any new
   one must be explained in the PR. A fresh `git clone --recurse-submodules` of the branch must
   succeed.
7. **Merge with a merge commit**, never squash or rebase, so the sunnypilot parent stays in the
   history.

## Additional 1.0 checks

Every ordinary PR, including a stacked PR, runs these three checks alongside the thirteen
transition checks. Pushes to `sp-1.0` and `main` run the first two additional checks.

The transition checks include **Rivian producer replay**, independent of **process replay**.
It requires read-only contents access and checks out the event revision with submodules
without persisting credentials. It verifies the public input before running offline with
private shared memory. Every step must succeed.

- **Tool suites** audits the parent and pinned opendbc workflows, verifies the gitlinks,
  and runs the RivPilot tool and branding tests. These cover trial manifests and extraction,
  model comparison, offroad acceptance logic, workflow guards, UI wording and version labels.
  The inventory in `tools/rivpilot/tool_suites.py` requires each module to meet its minimum
  case count and every case to pass. The locationd generator and parity suites become
  mandatory with their implementations. The generator tests use SCons and pinned rednose.
  When the build gate is present, CI also builds the native replay dependencies and runs
  the gate suite, including all three public segment cases and eleven real sandbox cases.
  A missing recording, unsupported sandbox or skipped case fails the check.
- **Workflow and spelling lint** runs checksum-pinned actionlint on every workflow and
  codespell on the maintained root documents, `docs/RIV*.md`, `.github` and `tools/rivpilot`.
  As in the legacy job, the ShellCheck and Pyflakes integrations are off. Only the constant
  false diagnostic in `tests.yaml` and `ui_preview.yaml` is exempt so the simulator and UI
  preview stay disabled. The workflow guard checks the exception list.
- **Dependency review** compares the PR base and head through GitHub's dependency graph
  and blocks introduced vulnerabilities at moderate severity or higher. It runs without
  a checkout or PR comments. A local workflow audit cannot verify the hosted comparison.

The names match the legacy checks. The legacy branch-selector test and the archive,
OSM, detector, release and replay tool suites are absent on this line. The trial manifest
tests do not cover release publication or promotion. The existing process replay job
does not exercise the legacy replay tools. These checks establish no release parity.

To reproduce locally, run the shell steps in
[tool-checks.yaml](../.github/workflows/tool-checks.yaml) from a clean checkout on
Linux x86-64 with uv 0.13.7, a C++ toolchain and a writable `RUNNER_TEMP`. The workflow
extracts checksum-pinned bubblewrap without installing it on the host. It needs unprivileged
user namespaces. Tool suites uses the standard Ubuntu 22.04 image because
[Ubuntu 24.04 restricts unprivileged namespaces](https://github.com/ubuntu/ubuntu-release-notes/blob/main/docs/24.04/index.md).
Qualify a replacement with the full sandbox suite before the
[March 2027 runner brownouts](https://github.com/actions/runner-images/issues/14254).
Public replay uses the network and the checkout's own built environment.

## Baseline

Sunnypilot `273a337e40` on standard runners, before any Rivian change (`tests` dispatched on
the untouched branch, `rivpilot` on the foundation pull request, which changes no tested code):

| Job | Result |
|---|---|
| tests: build release, build macOS, static analysis, UI report | pass |
| tests: unit tests | 1940 test methods collected; 1847 passed, 55 skipped, 1 xfailed, 0 failed |
| tests: process replay | 0 changed, 80 passed, 0 errors |
| tests: simulator driving | skipped upstream (`if: false`) |
| rivpilot: opendbc `./test.sh` | ruff, codespell, ty, cpplint, MISRA pass; 12709 tests OK, 1465 skipped |
| rivpilot: opendbc safety | 11786 tests OK, 1114 skipped (UBSan run and coverage run) |
| rivpilot: safety mutation | 2140 mutants, 2140 killed, 0 survived |
| rivpilot: rivian | 302 test methods collected; 202 passed, 20 skipped |

The unit-test skips are device-only classes (pandad, SPI, loopback, camerad, sensord, encoder,
amplifier, pigeond, onroad, power draw), tests that need network data (log reader, car
segments, athena ping, live model manifest) and a few cases upstream skips. The 1 xfail is
upstream's `test_handle_state_change`. `tools/test_runner.py` collects test methods but reports a
class skipped in `setUpClass` (such as a safety test base class) as one skip, so its outcomes
add up to fewer than it collects.
