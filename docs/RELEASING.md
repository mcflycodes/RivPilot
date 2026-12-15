# Releasing RivPilot

Publishing `rivpilot` is a deployment: devices tracking it may install its new commit.
Do not promote based only on a green host test run. Review the source, build provenance,
known risks and any device validation needed for the change. No workflow contacts a device.

## Branches and prerequisites

| Ref | Purpose |
|---|---|
| main | Protected source trunk; PRs and required CI checks |
| rivpilot-staging | Generated candidate prebuilt; never a source branch |
| rivpilot | Generated approved prebuilt tracked by devices |
| rivpilot-release-RUN-ATTEMPT | Permanent tag at an exact released prebuilt commit; its GitHub Release is titled `RivPilot Build N` |
| rivpilot-builds | Generated append-only release record (build numbers); written only with a promotion |

On `rivpilot` and `rivpilot-staging`, Quickboot Mode is hidden and its callback cannot
remove the prebuilt marker. The updater and the base, sunnypilot, and mici branch lists
(including the mici Developer selector) restrict choices to these two prebuilt channels,
including cached lists; a stale source target falls back to
the installed branch. These artifact guards do not change upstream channel classification
or disable alpha longitudinal, angle steering, or other developer controls. Healthy source
installs retain their existing branch choices and Quickboot behavior.

If channel detection fails, artifact guards stay enabled (Quickboot stays locked and branch
choices stay restricted) while detection retries at most once every five seconds.
Persistent detection failure keeps those restrictions, even on a source checkout; a
successful lookup is cached until process restart. The first empty git lookup may make
one extra attempt to bypass upstream's cached failure; subsequent retries are rate-limited.
Branch names rely on the protected publication process above; they are not verification of
a downloaded artifact.

Before enabling deployment, configure the public repository's `release` environment with
a required reviewer and a deployment branch policy allowing only `main`. A maintainer must
approve in the UI. Merely naming an environment in YAML does **not** configure its approval
rules. For a solo maintainer who dispatches and approves, leave prevent-self-review disabled;
require a second person before enabling that option. Disable administrator bypass where available.
Protect main with PRs, required checks, no deletion and no force push. Protect release tags from
update/deletion. Keep the generated branches outside the source ruleset; restrict their writers
where GitHub permits it. Workflow review and repository access control are part of the trust model.

Required PR check names: **C8 gates**, **Tool suites**, **Workflow and spelling lint**,
**Dependency review**. The first three also run on main pushes. Dependency review is PR-only.
Scorecard is scheduled/default-branch analysis, not a required PR check. It publishes only from
the canonical repository's main branch. The two upstream model-diagnostic workflows stay manual.
All jobs have timeouts; CI cancels superseded runs. Deployment writers serialize and are never
automatically canceled midway through publication.

## Build a candidate

The device shows the first block of `CHANGELOG.md`. Put each release's notes at the top with an `=`-underlined heading and `*` bullets, followed by a blank line.

Release notes must state, for every mode or feature the release changes, whether the change has
been road validated (driven on the maintainer's truck, and on which vehicle) or has only offline
replay or synthetic test evidence. A new or changed default must be stated as such. Keep the
README's validation status table and [the settings reference](SETTINGS.md) in step with the notes.

1. Merge reviewed source through a PR. Wait for the **CI** workflow's push run on main to succeed.
2. Dispatch **Build Prebuilt (ARM)** from main with the full 40-character `source_sha`:

   ```bash
   gh workflow run build-prebuilt-arm.yaml --repo mcflycodes/RivPilot --ref main -f source_sha=FULL_SOURCE_SHA
   ```

3. The workflow requires source ancestry on main and successful push CI for that exact SHA.
   PR CI or a manual CI run is insufficient. It repeats the full gate, builds in the pinned
   AGNOS image on a hosted ARM runner, and publishes only `rivpilot-staging`.
4. Record the staging commit from the run summary. Its commit message and `rivpilot-manifest.json`
   identify source SHA, CI run URL and build run URL. The manifest hashes all other tracked files,
   including symlink bytes and executable modes. A small immutable `staging-provenance` artifact
   binds the exact prebuilt commit and manifest hash to the successful build run.

5. For the first build-4 ARM prebuilt, confirm the hash-checked control-map compiler wheel vendoring
   and AGNOS import commands succeeded in the manually dispatched build above (PR CI does not run it).
   Before promotion, validate the candidate on an authorized parked device: with
   `PYTHONPATH=/data/openpilot/openpilot/third_party/control_map_deps`, run the device's
   Python interpreter with `-c "import osmium; import osmium.io"` and record success.
   See [control-map provisioning](../tools/rivpilot/osm/PROVISIONING.md) for installation requirements.

No 1.2 GB prebuilt artifact is uploaded. The small provenance receipt expires after 90 days;
promote before it expires or build a new candidate. The code and build workflow must both come
from protected main history. A failed or incomplete build, or missing receipt, cannot be promoted.

## Non-release trial

For workflow validation before merge, dispatch the reviewed workflow branch with
`-f source_sha=FULL_MAIN_SHA -f trial=true`. Source ancestry and exact main push CI
remain mandatory. This uses the same standard ARM runner and AGNOS build/import
checks, but uploads `prebuilt-trial-RUN_ID` for seven days instead of publishing
staging. The separate trial caller grants only `contents: read` and `actions: read`;
the reusable build job inherits those permissions and never configures Git credentials
in the trial path (the source and release record are public). Normal staging uses
a separate caller with `contents: write` and the existing staging-writer lock.
The trial repeats the publication guards, manifest, local commit and receipt validation,
but never pushes a ref or release record. Its local receipt is not uploaded; only
normal publication uploads `staging-provenance`. `SHA256SUMS` uses relative filenames
so it can be checked from the downloaded artifact directory.
The artifact includes the payload, manifest, size and checksum. Its numeric
`RIVPILOT_BUILD` stamp is unchanged; only the run summary uses `Build N-trial`.
The trial does not authorize installation or promotion. Normal builds still require
the workflow to run from main and retain their existing publication guards.

## Build numbers

On the promoted `rivpilot` channel the device identifies a release by a human build number. The
comma four home screen reads `RivPilot`, then `Build 4 · Dec 10` and the branch, then the version
string and short commit in smaller text (for example `2026.12.10-6 · 1977df6`). Settings > Software
shows `Build 4` above the version and date, or above the version and `rivpilot (short commit)` when
updates are disabled; on the larger devices the current-version row is prefixed `Build 4 · `.

- **What it counts.** Build N is the Nth distinct commit published to `rivpilot`. A rollback or
  rerun that republishes an earlier commit keeps that commit's number and does not use one up.
- **The release record.** Numbers come from an append-only record on the generated branch
  `rivpilot-builds`: one file, `builds.tsv`, with one line per publication (`N`, commit, release
  tag). It always begins with the three publications made before the record existed (9b7af508f = 1,
  4ae47631027 = 2, 1977df6a335 = 3, fixed in `release.py`); until the first recorded promotion the
  branch does not exist and those lines are the record. Every line must name an existing release tag
  at the same commit, a commit's first line takes the next number and later lines repeat it, and
  every commit on the branch may only append lines to its parent. Release tags that are not in the
  record are ignored, so a stray `rivpilot-release-*` tag cannot change any number. A fork whose
  repository has no legacy publications starts at Build 1.
- **Stamp and check.** Promotion publishes the exact staging commit and never rewrites it, so the
  number cannot be added at promotion. The candidate build stamps the record's next number into a
  `RIVPILOT_BUILD` file at the root of the prebuilt (the bytes of one decimal integer and an optional
  LF, hashed by the manifest like every other file). Promotion validates the live record, refuses a
  candidate whose stamp is not the number the record assigns, appends the publication and pushes the
  record in the same atomic push as `rivpilot` and the release tag, so a failed GitHub Release call
  cannot lose it. That push leases the record on the head that was read and validated (or on its
  absence before the first recorded promotion) and the new record must extend it, so a record that
  moved, was deleted or was recreated since it was read rejects the whole publication, leaving
  `rivpilot` and the tag untouched. If another commit was promoted after a candidate was built,
  build a new candidate. A candidate without a stamp (built before this existed) cannot be
  promoted; rollback to an unstamped release is allowed and keeps that release's number.
- **Tag checkpoint (fail closed).** Release tags cannot be moved or deleted, so they back the record
  up: every `rivpilot-release-*` tag whose commit carries a stamp must appear in the record with that
  number (read through GitHub's API, since a tagged prebuilt is too large to fetch). If the record
  branch is deleted, recreated or rewound after a stamped release, or a stamped commit is tagged
  outside a promotion, both stamping and promotion stop with an error instead of handing a number
  out twice. Tags at the three legacy commits are known to be unstamped. Repair a record by
  restoring its last good head (a fast-forward of what remains), never by editing tags.
- **Residual risk (accepted).** Anyone with write access to the repository (the owner and the agents
  working for him) can still append a well-formed line to `rivpilot-builds` or tag a stamped commit
  outside a promotion; the checks reject inconsistent appends but cannot tell an authorized append
  from an unauthorized one. Closing that would need a dedicated GitHub App credential for the
  promotion workflow, which is out of proportion for a display label. The branch must be in a
  ruleset that blocks deletion and force pushes.
- **Display.** The number is shown only when the installed channel is `rivpilot`. A staging
  candidate carries the stamp but shows the previous display, as do source checkouts and builds
  1 to 3. A stamp that is not a small regular file of exactly those bytes (a symlink, FIFO,
  directory, CRLF or oversized file) is ignored and the previous display is shown.
- **What it does not change.** The `Version` string (`YYYY.MM.DD-RUN`, the build workflow's run
  counter), `version.h`, the updater descriptions and the tag names are unchanged; nothing parses
  the build number.

## Approve and promote

```bash
gh workflow run promote-release.yaml --repo mcflycodes/RivPilot --ref main -f prebuilt_sha=FULL_STAGING_SHA
```

Review the requested commit before approving the `release` environment job in GitHub. After
approval the job requires the supplied commit to equal the current staging head, verifies every
manifest entry and provenance field, checks successful CI/build runs through GitHub's API and
compares the authenticated build receipt. It reads Git blobs without executing candidate code.
It also requires the candidate's stamped build number to be the one the release record assigns
(see Build numbers) and appends the publication to the record.
It atomically moves `rivpilot` to **exactly that commit**, creates a release tag and appends the
release record. No rebuild
occurs. A GitHub Release titled `RivPilot Build N` records the build number, the same provenance
and the manifest hash.

If the final GitHub Release API call fails after the atomic ref update, the branch and tag have
already moved. Treat that as a deployment, inspect the run and restore the missing notes from
its summary; do not assume nothing shipped. A rerun needs approval again. The tagged commit
retains its manifest and provenance even if artifact storage is later cleaned up.

## Rollback

Choose a previously published release and copy its exact tag and prebuilt SHA. Dispatch the same
workflow from main with both inputs:

```bash
gh workflow run promote-release.yaml --repo mcflycodes/RivPilot --ref main \
  -f prebuilt_sha=FULL_PREVIOUS_RELEASE_SHA -f previous_release=rivpilot-release-RUN-ATTEMPT
```

The same environment approval is required. Rollback verifies the old manifest, successful source
CI/build provenance, and an existing published release whose tag and notes bind the same commit
and manifest hash. It does not require the expired staging receipt or rebuild the old payload.
The new release branch points exactly to the old commit, with a new tag/Release recording the
rollback, titled `RivPilot Build N (rollback)` with the restored commit's original number. Restoring software does not undo persistent settings or schema/data migrations; review
compatibility before approval. If a recorded workflow run has been deleted, verification fails
closed and needs investigation rather than bypassing the guard.

## Force-push audit and trust boundary

Only build-prebuilt-arm.yaml writes `rivpilot-staging`; only promote-release.yaml writes `rivpilot`
and `rivpilot-builds`. The record branch is only ever fast-forwarded; protect it against force
pushes and deletion with a ruleset that allows the workflow to fast-forward it.
Both use a lease against the observed destination SHA (or absence on first publication). Promotion
updates its branch, new tag and release record atomically. No source branch or existing release tag is force-pushed.
Do not push generated branches by hand. Restrict who can modify workflows and repository settings;
a manifest is an integrity check, not a signature against a malicious repository administrator.
The authenticated build receipt prevents a self-authored manifest from impersonating a build.
Previously published release tags and notes are the rollback trust anchor and must be protected.

## Upstream merges

Upstream synchronization remains deliberate and local; no scheduled merge bot is enabled.
Run `tools/rivpilot/upstream-merge.sh` from a clean checkout with a local main branch and an
AdventurePilot `upstream` remote. It fetches dev-a-src, creates a work/merge-upstream branch,
merges with --no-ff, prepares the test environment and runs the full gate. Resolve conflicts,
review upstream changes and submit the resulting branch as a PR to main. Never bypass source
protection with a direct trunk update. A successful merge does not deploy anything; use the
candidate/promotion process above.

If a future optional bot uses GITHUB_TOKEN to open merge PRs, GitHub will not trigger normal PR
CI from that event. The CI workflow supports workflow_dispatch for a reviewed branch:
`gh workflow run ci.yaml --repo mcflycodes/RivPilot --ref REVIEW_BRANCH`. Run dependency review
through a subsequent human-generated PR event as well. Never use that manual run as evidence
of successful main push CI for a release. No PAT or app is required for the manual procedure.

## When a merge conflicts on a patched line

The patches are marked one-line hooks to Speed Limit Assist in three upstream files, plus the fork's
own `speed_limit/limit_freshness.py`, which upstream never touches (see SPEED_LIMIT_ASSIST.md). A conflict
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

- `.github/workflows/build-prebuilt-arm.yaml` (caller) and
  `.github/workflows/build-prebuilt-arm-job.yaml` (shared job): port upstream build-body
  changes into the shared job even when Git reports no conflict; keep watching the caller too. Preserve manual-only dispatch, exact source SHA,
  main ancestry and successful main push CI checks, local gates, candidate-only publishing,
  hash manifest and authenticated build receipt. Do not restore upstream auto-publishing.
- `.github/workflows/promote-release.yaml`: preserve environment approval, exact-commit
  promotion, provenance validation, and generated-branch-only force pushes.
- `openpilot/sunnypilot/selfdrive/controls/lib/tests/test_longitudinal_planner_sp_targets.py`: one
  fixture line gives the stand-in SLA `is_active = False`. Keep it; change no assertion.

1. Take upstream's version of the hunk first (`git checkout --theirs <file>` is too blunt when the
   file has other upstream changes; edit the hunk), so every upstream change is kept.
2. Re-apply the patch's intent on top. Each patched line carries a `device-patch <name>` comment
   naming the patch, and the SLA behavior guide and patch commits say what each one is for.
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
