# Upstream merge routine

How AdventurePilot's source trunk `dev-a-src` gets into `rivpilot`. Merges are deliberate: nothing
reaches the truck until a merge passes the gates, is reviewed, and a prebuilt is built from it
(see README.md, "Getting a build onto the truck").

The fork is public. Device pulls use anonymous HTTPS; no deploy keys or repository
credentials are needed. Preserve manual-only workflows across upstream merges;
never restore scheduled synchronization or automatic release publishing.

## Routine

1. From a clean checkout or worktree: `tools/rivpilot/upstream-merge.sh`
   (or `tools/rivpilot/upstream-merge.sh upstream/<other-ref>`).
   It fetches `upstream/dev-a-src`, lists upstream commits that touch patched code, creates
   `work/merge-upstream-<yyyymmdd>` from `rivpilot`, merges with a merge commit (`--no-ff`), refreshes
   the submodules the tests need and the venv, and runs `tools/rivpilot/gates.py`.
2. Review the merge: `git diff rivpilot...HEAD -- <patched files>` and the list of upstream commits
   that touched patched code. Read their messages: an upstream fix can make a patch unnecessary
   (for example sunnypilot lifting the Rivian Speed Limit Assist block).
3. If the gates pass: `git fetch . work/merge-upstream-<date>:rivpilot` (fast-forward only).
4. Before it goes to the truck: build the prebuilt, then score the next drive (C1 scorecard) as
   the behavioral gate. Push and build steps are in README.md.

The script never pushes and never rewrites `rivpilot`. Throw away a bad attempt with
`git switch rivpilot && git branch -D work/merge-upstream-<date>`.

## When a merge conflicts on a patched line

The patches are marked one-line hooks to Speed Limit Assist in three upstream files, plus the fork's
own `speed_limit/limit_freshness.py`, which upstream never touches (list in README.md). A conflict
means upstream edited the same line or the lines around it.

The `sla-fresh` patch also spans three files that must move together in any merge, because the
solution's expiry travels from the bridge to the planner in the message:

- `openpilot/cereal/custom.capnp`: the fork's field `solutionExpiryMonoTime @6 :UInt64` appended to
  sunnypilot's own `LiveMapDataSP` (the planner treats a missing or zero expiry as not fresh).
- `openpilot/sunnypilot/mapd/live_map_data/base_map_data.py`: the marked bridge hooks that read the
  solution through `solution_freshness.py` and stamp the expiry into the message.
- `openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/limit_freshness.py` (fork-owned) with its
  planner hook: the expiry is enforced on the planner's own monotonic clock.

Keep schema, bridge and planner in step: a bridge without the field leaves the planner with no map
limit (fail closed), and a planner without the check would trust a late message again. Because the
field sits in sunnypilot's struct, a future sunnypilot field at `@6` in `LiveMapDataSP` conflicts
with it. Never resolve that by silently renumbering or reusing the ordinal: logs already written on
the truck carry this field as `@6` with this type and meaning (CLOCK_MONOTONIC ns of the producing
boot). Resolve it with an explicitly versioned migration that preserves the field's ID, type and
clock meaning for written logs (for example by reserving the ordinal upstream or by a new struct
version with a documented translation), with the owner's approval. Replayed logs need a clock
translation for this field: the expiry belongs to the boot that wrote the log, so an offline replay
on another uptime does not reproduce the recorded freshness decisions unless the replay clock is
translated (an offline replay limitation, not an onroad one).

Two other upstream files carry fork changes and can conflict the same way:

- `.github/workflows/build-prebuilt-arm.yaml`: publishing moved from a separate `publish` job into
  the build job, so no 1.2 GB artifact is uploaded (README.md, "Capacity plan"). Take upstream's
  changes, then keep the shape: no `Upload Artifact` step, no `publish` job, the publish script as
  the last build step reading `steps.meta.outputs.sha` and `steps.buildver.outputs.version`. Apply
  upstream's changes to the publish script inside that step. Keep the binding to one gated commit:
  manual dispatch only, `source_branch` restricted to `rivpilot`, the `source_sha` input and `GATED_SHA`, the checkout of that commit with full history, the
  "Record source commit" and "Gates on the gated commit" steps, and the `publish-guard.sh` refusal
  at the top of the publish step (README.md, "Getting a build onto the truck", step 4).
- `openpilot/sunnypilot/selfdrive/controls/lib/tests/test_longitudinal_planner_sp_targets.py`: one
  fixture line gives the stand-in SLA `is_active = False`. Keep it; change no assertion.

1. Take upstream's version of the hunk first (`git checkout --theirs <file>` is too blunt when the
   file has other upstream changes; edit the hunk), so every upstream change is kept.
2. Re-apply the patch's intent on top. Each patched line carries a `device-patch <name>` comment
   naming the patch, and README.md's patch table and the two patch commits say what each one is for.
   Keep the same value and behavior. `git rerere` (enabled by the script for the merge) records the
   resolution so the next merge of the same shape resolves itself.
3. If the intent no longer maps cleanly, stop and ask the repository owner before resolving.
   Examples: upstream renames or restructures a setting, changes the stock value the patch replaced
   (the patch's "was" value no longer matches), moves the Speed Limit Assist state machine, or adds
   a new safety check around the patched code. Speed-control values are safety limits: a resolution
   that changes behavior is a new safety change and needs the owner's explicit approval with the
   consequence stated.
4. Commit the merge (`git commit --no-edit`), then run the gates:
   `uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py --base upstream/dev-a-src`

## When a gate fails

- `ruff`: fix the style issue in the lines we own; leave upstream's own lines alone unless the
  merge made them ours.
- `patches` (tools/rivpilot/tests): a patch was lost or changed in the merge. Fix the resolution;
  never edit the test to match. If upstream's change makes a test's assumption wrong (for example a
  method was renamed), update the test so it checks the same behavior, and say so in the merge commit.
- `upstream`, "NEW FAILURE", "NEW ERROR" or "NEW SKIPPED": a test did not pass and is not one of
  the inventory's expected failures (`gate-inventory.json`). Either the merge broke something (fix it), or a patch
  now contradicts a new upstream test. Add an expected failure only when it is the intended effect
  of an approved patch, confirmed by applying that patch alone to the upstream commit, with its
  `patch`, the exact `failing_line` and a `why`, and with the owner's approval. An error is never an
  expected failure.
- `upstream`, "EXPECTED FAILURE now passes": the patch named on that line was lost or neutralized.
  Restore it. If upstream changed the test so it no longer conflicts with the patch, remove the
  entry and say why in the commit.
- `upstream`, "expected failure is error" or "failed on another line": the test still fails, but
  not the way the patch makes it fail (another source line, or the same text at another file:line),
  so something else broke and the expected failure would hide it. Find out what. When upstream only
  moved the assertion (lines added above it) or reworded it, `--print-inventory` shows the new
  `failing_line` and `failing_location`; update the entry after reading the upstream diff, and say
  so in the merge commit.
- `upstream`, a module's count changed, or a module is unlisted or missing: upstream added, removed
  or renamed tests. Run `python tools/rivpilot/gates.py --print-inventory` (inside the same `uv run`)
  and compare it with `gate-inventory.json`; update the counts after reading what changed. A drop to
  0 or a module that stops collecting is a problem to fix, not a count to update.
- `patches`, "required patch test missing" or "not in the inventory": a patch test was renamed,
  removed or added. Keep `patch_tests` in the inventory and the tests in step.
- "did not complete normally", "without writing results", "lack a complete setup/call/teardown
  report" or "NEW INCOMPLETE": pytest was interrupted (including `pytest.exit` from a fixture or
  hook), crashed or killed. Read the log the gate prints the path of; nothing about the patches is known from that run.
- A collection error: usually a new upstream test module that needs scons-built code. Add it to
  `NEEDS_SCONS` in `gates.py` with the reason, or install what it needs.
