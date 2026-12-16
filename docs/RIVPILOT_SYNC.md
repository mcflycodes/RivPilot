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
   recheck the acknowledgments in the README against it.
3. **Pin the submodules.** Take sunnypilot's new gitlinks for every submodule except
   `opendbc_repo`. For opendbc, merge sunnypilot's new opendbc pin into `sp-1.0-opendbc` through
   its own pull request, then point the gitlink at the merged tip. Push submodule commits only
   to `https://mcflycodes@github.com/mcflycodes/RivPilot.git`, named explicitly: a submodule's
   `origin` may be someone else's repository.
4. **Record it.** Update the pins in `ATTRIBUTION.md` and fill in the PR: the sunnypilot and
   openpilot commits, every submodule pin that moved, and anything upstream changed in Rivian,
   MADS, speed limit, pandad or params code (`git diff <old> <new> -- '*rivian*'` in both trees).
5. **Re-test.** `python tools/rivpilot/check_workflows.py` must pass: a new upstream workflow
   or job must be guarded, or added to its allow list if it is a test that belongs here. CI
   must pass `tests` (build, lint, unit tests, process replay) and `rivpilot` (opendbc,
   safety, mutation, Rivian tests). Compare failures and skips with the baseline below; any new
   one must be explained in the PR. A fresh `git clone --recurse-submodules` of the branch must
   succeed.
6. **Merge with a merge commit**, never squash or rebase, so the sunnypilot parent stays in the
   history.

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
