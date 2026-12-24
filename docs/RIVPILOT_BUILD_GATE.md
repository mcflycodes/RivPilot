# RivPilot build gate

The build gate answers one question before a build goes on a vehicle: on drives that were already recorded,
would this build have asked the car for anything different from the build it replaces, and does what it asks
for stay inside fixed limits?

It replays the control stack of two builds on the same recorded windows and compares the requests each one
would have put on the bus. It runs on a development machine, CPU only. It does not replace a drive.

This is phase 1. It covers the radar, the longitudinal planner, the controls, the car port and the parameter
learner. The driving model is not run: its outputs are taken from the recording. See [Limits](#limits).

## Running it

Both builds must be built checkouts with their own environment (`uv sync`, then `scons`). The gate starts each
tree's own interpreter for the replays, so the two builds never share code.

```
tools/rivpilot/gate/run.py \
  --manifest /path/to/pack/manifest.json \
  --baseline /path/to/baseline-tree=baseline \
  --candidate /path/to/candidate-tree=candidate \
  --out /path/to/report-dir
```

| Option | Meaning |
|---|---|
| `--baseline`, `--candidate` | Built tree, optionally `TREE=label` for the report. |
| `--out` | Directory for `report.md` and `report.json`. |
| `--work` | Directory for replay outputs. Default `OUT/work`. |
| `--jobs` | Replays run at once. Each one starts about five processes. Fewer are run where their memory limits need it, and the gate says so. |
| `--only GLOB` | Only scenarios whose id or kind matches. Repeatable. |
| `--declare KIND:METRIC` | A change this build means to make. Both parts are required. Globs allowed. Repeatable. |
| `--declarations FILE` | JSON list of `{"kind" or "scenario", "metric", "reason"}`, every part given. |
| `--strict` | Also fail on limits the baseline misses as well. |
| `--release` | A verdict to release on. See [A verdict to release on](#a-verdict-to-release-on). |
| `--check-report DIR` | Only check that `report.json` and `report.md` in `DIR` are of one run. Exit `0` or `2`. |
| `--reuse` | Reuse replay outputs when build, scenario, recording and worker are known to be unchanged. |
| `--timeout` | Seconds one replay may take before it is ended. |

Exit status: `0` every scenario passed, `1` a scenario failed, `2` a scenario was not replayed or could not
be judged. Only a scenario that was replayed, measured and judged counts as a pass.

### Each replay in a sandbox of its own

A replay shares memory through `/dev/shm` and names pipes in `/tmp` by process number. The builds replayed
are historical: what they leave behind there, and the processes they leave running when a replay ends badly,
cannot be fixed in them. Left alone, each replay left files in the host's shared memory until it was full and
replays stalled. So every worker, also the one that only reads whose car a recording is, is started by
[bubblewrap](https://github.com/containers/bubblewrap) (`bwrap`, as installed on the host; nothing is installed
and no privilege is needed beyond user namespaces):

- `/dev/shm` and `/tmp` are new, empty file systems in memory of that worker alone, each held to a number of
  bytes and of files, and gone with the worker. Temporary files go there too: the worker is given no `TMPDIR`
  of the host's.
- Of the host's `/tmp`, only what the replay reads is put back, each by its own path and to read only: the
  tree, the gate's worker files, the interpreter, a recording. The one place there it may write is its own
  directory under the work directory. The directory above a path is not put back, and `/tmp` itself never is.
- Nothing of the host's `/dev/shm` is ever put back. A tree, a recording or a work directory that lies there
  is refused, and the scenario is NOT RUN: `a replay is given nothing of the host's shared memory`. So is one
  that is only reached through it: a link kept there says where the path goes, wherever that is. The path is walked as written: a `..` is taken where the links before it lead, so a way in and out again counts. The runner asks this of each tree, of `--manifest`, `--out` and `--work` as they were given, before it makes any of them real, and a run given such a place does not start. It asks the same of every place it works out for itself, before it writes anything anywhere: `OUT/work` when `--work` is not given, and below the work directory the directory of each build and of each replay, any of which may be there already as a link. So may the files a run keeps under names of its own, and they are asked about as files, by those names: the report pair and its lock (`.report.lock`) in the output directory, and each replay's lock (`.lock`), `meta.json`, `signals.npz` and `worker.log`. `--check-report DIR` asks it of `DIR` and of the three files it reads there. Each replay asks once more of its own directory before it makes it; a recording the manifest names through such a place is handed to the replay as written, which is then refused, and a `params` file named so is not read. A result
  kept from an earlier run is not taken for such a replay either: one list names every place a replay is
  given (its output, the worker, the build's interpreter and the installation it resolves to, the
  recordings, the tree, the wrapper), and it is looked at before a replay is started and before anything
  kept is accepted in its place, whichever build is asked first.
- The worker has process numbers of its own. When it ends, by itself, by a crash, by the timeout, by an
  interrupt, or because the gate was killed outright, every process started in it is killed with it, also one
  that left the worker's group or session.

The first process inside (`inbuild/isolated.py`, run by the build's interpreter) checks that it is apart from
the host before it changes anything, sets the limits, gives up the one privilege it was started with, and
confirms that each place is a new, empty file system in memory with exactly those limits. Only then is the
worker started. It writes a receipt beside the job, on disk; the runner counts a replay only with a receipt of
this very start that confirms, and only when the sandbox itself ended the way the receipt says its worker did.
A receipt that says the worker ended well from a sandbox that was killed, or that ended with an error of its
own, counts for nothing.

There is no other way to start a worker and no fallback to the host's shared memory. Where the sandbox cannot
be made (no `bwrap`, user namespaces refused, a limit that cannot be set), no worker is started and every
scenario is NOT RUN with `this host cannot isolate a replay, so none is run here: ...` and the reason.

The first process inside reads what the replay holds four times a second while it runs, and once more at its
end. A replay seen with less than a sixteenth of a limit left, at its end or at any look, is NOT RUN as well,
whatever its worker said: it may have been refused memory without saying so.

| Limit | Chosen | Measured at the end | Measured at most |
|---|---|---|---|
| `/dev/shm`, bytes | 512 MiB | under 3 MB | about 60 MB (half of the replays: under 40 MB) |
| `/dev/shm`, files | 65,536 | about 600 | about 850 |
| `/tmp`, bytes | 1 GiB | none | about 12 kB with recordings on disk, about 11 MB when a recording is downloaded |
| `/tmp`, files | 65,536 | none | under 40 |
| Replays at once | `--jobs`, and no more than fit in half the host's memory at these limits; one where the memory is not known | | |

Measured on the development host, inside the sandbox, over several hundred replays of two builds of this car
and of a public recording. "At most" is the most seen at a look, four times a second: what a replay held for
less than that between two looks is not in it. What a replay holds at its end is what it used to leave behind
on the host; most of what it holds while it runs it frees itself. The limits are several times the most seen.
They are ceilings, not reservations: memory is taken only for what a replay writes. Every replay prints both
figures to `worker.log`, beside the limits.

### Fresh results

Every replay is a new worker process, and its result counts only when all of this holds: the worker exited
with status 0, the result it wrote names the one-time value the runner gave this replay, it says the replay
succeeded, and the signals file has the digest the result names. Outputs of an earlier run are removed before
a replay starts. A worker that is killed, times out or fails leaves no signals behind and an error in place
of a result, so nothing of an earlier run can be compared or reused later. A worker is ended together with
every process it started, when it times out and when it finishes. When the run itself is interrupted, every
replay still going is ended and none is started afterwards.

The signals of a replay are read from the disk once. The bytes whose digest was checked are the bytes that are
compared: the file is not opened again in between, so nothing can take its place.

**The recording a replay read.** A worker reads each recording once, parses those bytes and no others, and
names their digest in its result. The runner takes the digest of a local recording once per run. A result
that does not name what it read, or names other bytes than the run first saw, is no result, and two builds
that read different bytes are not compared. So a recording replaced while the gate runs, between the two
builds or between the digest and the read, ends in `NOT RUN` and never in a comparison of two recordings.

**Two runs at once.** Each replay runs in a directory of its own, made for that one invocation under a name
nothing else knows: its job file, its log, its result and its signals. Two runs of the gate that share a work
directory and replay the same scenario therefore never read each other's job or output, whatever builds they
are given. What is kept for `--reuse` is written after the result has been checked, result and signals as a
pair and with the scenario's directory locked, and it is read under the same lock. When two runs keep a
result for the same scenario and role, the later one stays. The run's own directory is removed when the
replay ends. A gate that is killed outright leaves it behind (`run-*` in the scenario's directory); nothing
reads it.

### Reuse

A build is named by what its tree was when the gate started. After every replay the tree is read again, and
the result is taken as that build's, and kept for later runs, only if it is still the same: its commit, every
change git can see, and the same in every submodule. If it is not, the scenario is `NOT RUN` and nothing of
that replay is kept. A kept result is checked the same way before it is reused. What this cannot see is what
git cannot: a file git ignores (build outputs, the environment), and a change that was made and undone while
the worker ran.

`--reuse` skips a replay only when its output carries a key made from everything it depends on, the
signals file still has the digest recorded with it, and the result says whether the replay started in the
recorded state. A kept result that does not say is replayed again; a result of this run that does not say
makes the scenario `INVALID`. Neither is ever read as a replay that started as recorded. The key covers:

- the build: its commit, every change to tracked files, the content of every file git does not track and
  does not ignore, and the same for each submodule, at any depth. Each submodule is held against the commit
  the tree above it records: one checked out at another commit, or one whose commit is staged and not
  committed, is a change to the tree like any other;
- the scenario as the manifest gives it, and the content of each recording it names, read again by every run
  of the gate (nothing is kept from one run to the next, also not within one interpreter);
- the gate's own worker files;
- the sandbox the replay ran in: the files that make it and its limits. The kept result says so itself, too.
  One that does not, as every result from before there was a sandbox, or one made in another sandbox, is
  replayed again. So is every kept result on a host where the sandbox cannot be made: there nothing is
  reused, no worker is started, and the scenarios are NOT RUN.

A tracked file git was told not to look at (`git update-index --assume-unchanged` or `--skip-worktree`, or one
held valid for a file monitor) is left out of every diff, so a change to it would look like no change. A tree
or a submodule with such a file has no identity: it is not taken for its commit, nothing replayed from it is
reused, and `--release` refuses it. Clear the flag to use the tree.

Objects are read as they are stored. An object git was told to take for another (`git replace`, a graft) is
not: every git command the gate starts, and every git that one starts in a submodule, runs with replacement
off, so a committed file replaced by a changed one is a change like any other.

When any of these is unknown the replay is never reused and its output gets no key: a tree that is not the
top of a git checkout, a submodule that is not checked out, a recording given as a URL or one that cannot be
read. The report says so. Files git ignores (build outputs, caches, the environment) are not part of the key:
rebuild both trees from their sources before a run, and do not use `--reuse` across a rebuild whose inputs
changed outside git.

A run that reuses a result starts no replay for it, so no replay tells the run which car the recording is
of. The run asks a worker of that build for the car's identification number alone, once per recording; it is
kept in memory, never on disk. If that build's worker cannot read it, the other build's is asked. A kept
result is taken only when a worker of this run has read the recording and said whose car it is (or that the
recording names none) and the recording still holds the bytes this run first read. What a worker said counts
for that only once it has ended well, in a sandbox whose receipt was verified, with everything it wrote read
to the end: a line from a worker that then fails, is killed, or ran with no sandbox confirmed settles nothing.
And it counts only for the bytes it was said of: the worker names the digest of every segment as it read
them, each read to its end, and they have to be the digests this run first read. A worker that read other
bytes, read a recording only as far as its log reader could decode it, or cannot read the car's number has
told the run nothing; a number that cannot be read is not a car without one.

A recording the log reader could not decode to its end is not replayed at all, however little is missing:
the reader says so in a warning only and gives the part it could read, and a replay of part of a recording
is not a replay of the recording the manifest names. The scenario is NOT RUN (`the recording could not be
read to its end`), so it is never a PASS, and nothing of it is kept or reused. The runner holds to the same: a result that comes from a worker which says it read only part of its recording is not taken. Nor is one
from a worker that never says it read the recording to its end (`the worker did not say that it read the
recording to its end`): that word is what makes a result one of the whole recording, and a result without it
is NOT RUN like one of a part. What such a worker kept of the recording by itself is not taken either, so
nothing is reported of the road from a recording that is not known to be whole. A recording whose segments
are not all of one car (two identification numbers, a number in one place and none in another, another
platform or brand) is refused the same way before anything is replayed (`the segments of the recording are
not all of one car`), and tells the run of no car. Every number such a recording holds is still kept out of
everything written, by value, also where it runs into other text. Last of all the build's tree is
read once more: a kept result is taken only while the tree is still what the gate named the build by.
Otherwise the scenario is replayed, and the replay's own worker says it.

A recording whose bytes change while the gate runs is another recording under the same name. From then on the
run does not know whose car it is, whatever it was told before and whatever a worker says after: what is
written about it is written as for any car the run was not told of (see [The report](#the-report)), and its
replays are not counted. What a failed worker wrote is cleared by the car's number only when that very worker
read the car and named it. A number another worker named for the same recording is not known to be this
worker's car, so everything that could hold a number run together with other text is withheld.

Replay outputs in the work directory hold decoded signals from the recordings. Keep that directory, the
manifest and the recordings out of the repository.

**What the gate writes is its owner's alone.** A report, a kept replay, a worker's log and the job a worker
reads hold what a recorded drive holds. Under a shell's usual umask (022) a new file is everyone's to read and
a new directory everyone's to list, so the gate does not leave it to the umask. Every directory it makes (the
output directory, the work directory, one per build and scenario, a worker's own `run-…` or `identify-…`
directory) can be entered, listed and written by its owner only (mode 0700), and every file it makes (the
report pair, `meta.json`, `signals.npz`, `worker.log`, what a failed worker kept, the lock files, the job
file, the sandbox's token and receipt, and each file while it is still being written beside the one it
replaces) can be read and written by its owner only (mode 0600). That goes for what is kept between runs and
for what is there only while a run lasts. A worker's temporary files are in a `/tmp` and `/dev/shm` of its own,
in memory, gone with it.

And only under the names the gate gives its files. A link that stands where one of them belongs is never
followed: the gate opens, makes and locks nothing through it, wherever it points and whether or not anything is
there, and it reads nothing through it either. A replay whose lock is such a link has no result (the scenario
is NOT RUN); a run whose report lock is one ends with `NOT RUN: the report could not be written` and `2`. A
kept `meta.json` or `signals.npz` that is a link is no kept result, and the replay is made again; a report
pair of which either file is a link is one that cannot be read (`--check-report` exits `2`), whether a pair
that is whole stands where the link leads or not. The same holds in a worker's own directory, which the
worker can write in: a link it leaves under the name of its result, its signals, the sandbox's receipt, its
log or what it kept of a failure is not followed, and nothing it points at is read or kept. A scenario's id names the directory its
replays are kept in, so `.` and `..` are no ids (the manifest is refused), and an id that begins with a dot is
kept under a name made from its digest, as an id that holds an identification number is. Two scenarios are two
directories: a manifest in which two ids come to one name (one of them called exactly what the other is kept
under) is refused before anything is written.

Only what the gate makes. A directory that is there before the run (an output directory you made, a work
directory of an earlier run) keeps the mode it has, and so does every file in it that the run does not
replace: the gate changes the mode of nothing it finds. A file it replaces (a report, a kept result) is a new
file, made as above. When the output or the work directory was there before and is open to others, the run
says so on standard error and goes on; closing it (`chmod -R go-rwx`) or pointing `--out` at a new directory
is yours to do. What the replayed build's own code writes outside the gate's directories (a cache in the home
directory, bytecode in its tree) is not the gate's and follows the umask as before.

## The scenario manifest

The scenario pack is not part of this repository. A manifest is a JSON file next to the recordings it names:

```json
{
  "version": 1,
  "name": "example pack",
  "defaults": {"pre_roll_s": 15, "post_roll_s": 1},
  "tolerances": {"wire_angle_diff_p95abs": 2.0},
  "bounds": {"red_light": {"required_decel_peak": {"max": 3.0}}},
  "scenarios": [
    {
      "id": "red-light-01",
      "kind": "red_light",
      "segments": ["logs/drive-a/12/rlog.zst", "logs/drive-a/13/rlog.zst"],
      "window": [1520.0, 1541.5],
      "params": "params/drive-a.json",
      "recorded_commit": "0123abcd",
      "note": "empty junction, no vehicle ahead"
    }
  ]
}
```

| Key | Meaning |
|---|---|
| `segments` | Log files or URLs in drive order. Relative paths are relative to the manifest. |
| `window` | Start and end in log monotonic seconds, not negative. Metrics are worked out over this window, on steps of 10 ms from its start. No step lies after its end, and nothing after its end is read. A window need not be a whole number of steps long: wire frames between the last step and the end are still checked (see [Limits](#limits)). |
| `pre_roll_s`, `post_roll_s` | Extra recording replayed before and after the window so the processes settle. Not negative. |
| `kind` | What the scenario tests. Selects the limits. See below. |
| `params` | Device parameters the drive ran with: `{"Key": "text"}` or `{"Key": {"b64": "..."}}`, inline or a file. Without it the parameters in the log's own header are used. |
| `recorded_commit` | The build that made the recording: its commit hash, or at least the first 7 characters. Limits on recorded behaviour apply to that build only, and that build's replay has to reproduce the recording. A prefix that fits both builds, when they are different commits, makes the scenario `INVALID`. `--release` takes the whole hash only. |
| `fingerprint` | The car platform the scenario is for, as the builds name it. A build that identifies the recorded car as anything else is not replayed. |
| `takeover_t`, `rest_t` | When the driver started braking, and when the vehicle came to rest. Found from the log when absent. A `rest_t` later in a stop is that stop: the approach ends, and the radar is asked for the vehicle ahead, at the stop's first step at rest, not at the moment named (a gap given with `stop_gap_m` is the gap where the truck stands at the named moment). Each has to lie inside the window, with the takeover not after the rest; see below. |
| `stop_gap_m`, `distance_at_takeover_m` | Gap to the vehicle ahead at rest, and the distance left to the stop line when the driver took over (for stops the recording does not finish). Without `stop_gap_m` the gap is the radar's at the step the truck came to rest. Where the radar shows no vehicle at that step and shows one within a second of it, the gap is not known: none is made up, the stop is not judged as one with open road ahead, and the scenario is `INVALID` until `stop_gap_m` names it. A stop behind a vehicle (`stopped_lead`) needs the gap whenever the radar last showed the vehicle: without a valid range at the moment what is judged ends (the rest, the takeover or the window's end) it is `INVALID` until `stop_gap_m` names the gap where room is reckoned from it: at a rest in the window, or, with `distance_at_takeover_m`, at the takeover. Named for a window that has neither (the driver took over and no distance is named, or the window ends before the truck stands), it is a gap nowhere: it is not used, it does not stand in for the radar, and the scenario stays `INVALID`. A stop behind a vehicle that the driver took over before the truck came to rest is judged to the takeover by what the radar showed up to then, and the radar at the later rest is not read at all (see [What is measured](#what-is-measured)). |
| `tolerances`, `bounds` | Overrides for this scenario. |

`takeover_t` and `rest_t` say where to look, never what happened. A manifest with either outside its window, or
with the takeover after the rest, is refused. A `rest_t` at which the recorded truck is still moving (0.3 m/s
or more), a `takeover_t` after the truck came to rest, a `takeover_t` at which the driver is not braking in
the recording, or one that names a press of the brake of a second or less after which the system resumed for
half a second or more (a tap, which a takeover read from the recording is never taken from either), makes the scenario `INVALID`: such a moment would end
the approach where it does not end and leave out what happened after it, the gap to a vehicle ahead included. In that case the driver's
braking is still read from the recording and reported.

At the top level, `tolerances`, `bounds` and `recorded_bounds` (limits on the recording, per kind) replace the
built-in values.

Names are checked when the manifest is read, at every level. A limit or a tolerance has to be on a metric the
gate has; a key the gate does not know, at the top level, among the defaults or in a scenario, is refused. A
misspelt name would otherwise be left out without a word and the built-in value applied. Two names among
`bounds` are settings and take a plain number: `steer_limit_deg` and `min_stop_gap_m`. Everything else among
`bounds` and `recorded_bounds` is a limit, and a plain number is refused there: it says neither `min` nor
`max`.

A name also has to be one the entry can apply to. Some metrics are worked out from the recording alone, once
(the recorded wheel rate and reversals, the lane metrics, the measured deceleration, whether the driver
braked). No two builds differ in them, so a tolerance on one is refused, and so is a limit on one among
`bounds`, which are held against each build's replay: it belongs among `recorded_bounds`. The other way
round, a metric of a build's replay is refused among `recorded_bounds`. A metric of the two builds together
(the `*_diff_*` and `*_mismatch_*` metrics, one value for the pair) is refused among both: neither build has a
value of its own to hold to a limit, and how far apart the builds may be is its tolerance.

Kinds: `red_light`, `stop_sign`, `stopped_lead`, `sharp_turn`, `crawl`, `lane_keep`, `green_light`,
`control`. A `control` scenario is a window where nothing is expected to change; its tolerances are a
quarter of the usual ones.

A scenario has one set of tolerances: the built-in ones, replaced by the manifest's and then by its own, and
a quarter of that in a `control` scenario. Everything held to a tolerance is held to that set: a metric
between the two builds, the replay of the recording's build against the recording, and a wire command no
step of the comparison sees.

Every number in a manifest has to be a finite number: a window, a tolerance or a limit that is not one is
refused when the manifest is read. A limit is `{"max": x}`, `{"min": x}` or both, with the min not above the
max. The same checks apply to `bounds` and `recorded_bounds`, at every level. Manifests, parameter files,
declaration files and replay results are read as JSON proper: `NaN` and `Infinity` are errors. The report is
written the same way, with a value that is not a number as `null`.

## What is replayed

A recording holds its sources interleaved, each message where the logger got it, and the worker merges them by
time. Before it does, each source's own messages have to be in the order of their times: a recording in which
one source goes back in time is refused (the scenario is NOT RUN), and so is a replay whose outputs do. Sorting
them would make a series that nobody published. The frames a build sends are looked at as one source, message by
message, before they are taken apart into one series for each signal.

For every scenario and each build the gate runs, on the recorded inputs:

1. the car port (`card`, with the car's own `CarController`), `radard`, `plannerd` and `controlsd` together,
   each fed by the others' replayed outputs;
2. `paramsd` alone on the recorded inputs.

The frames the build asks to send are decoded with that build's own DBC, using the wire profile of the car
brand (`tools/rivpilot/gate/wire.py`): for each actuator request, the frame, the on/off field and the request
itself. For every frame the gate also records whether it has the length the DBC gives it and a correct
checksum, and whether the on/off field holds a value the profile defines. The frames in the recording are
decoded the same way. A brand without a wire profile cannot be gated, and a build whose DBC lacks a signal of
the profile is not replayed.

**The car.** The recorded car is named the way the build names it now: a recording may carry a name the
platform had when it was made, and the build's own table of old names is applied, as the replay engine does.
The car port of the replay has to settle on that same platform, and on the one the manifest names when it
names one. The two builds have to agree on brand, platform and wire signals. Otherwise the scenario is not
run.

**CarParams.** Each replayed process starts with the `CarParams` and `CarParamsSP` the replayed car port
published, and with no other copy. The gate waits until the car port has written both. The replay engine has
a step of its own that writes a `CarParams` for each process, which is already running and takes the first
one it finds. That step runs, whatever it is called and however a build wraps it, with a `Params` that takes
no `CarParams` from it. Then the car port's bytes go in, each file in one step. This is checked and not
assumed: the files must not exist before, they are read back afterwards, and every process of every stage
has to be accounted for. A copy that got in another way, or an engine this cannot be done with, is an error
and the scenario is not run. The car port is the first process of its stage, and a stage without it needs
one that ran earlier. A series comes from one stage only.

Recorded and taken as input: camera model outputs, pose and calibration, vehicle state (`carState`),
engagement state, driver monitoring, and the device parameters of the drive.

### When a process gets another's results

The replay engine hands a process's results on when that process is next started. For one that runs once per
camera frame, the planner or the radar tracker, that is a whole frame later than on the road, and everything
after it then works with results one cycle older than the recording did: a stop is handed to the controller
late, and the request it holds at standstill is a different one.

The gate collects what a process published as soon as its cycle ends. Each result keeps the time the engine
gives it, the cycle's last input plus the process's processing time, and goes into the engine's own
time-ordered queue. A process therefore gets the newest result made by the time its cycle starts, never one
from after it, and nothing is handed out twice or left behind at the end. A result that still only turns up
at the next start is counted, and a replay with any is an error, not a result. An engine that does not step
its processes this way is not replayed.

### State from before the window

A window starts mid-drive, and some state cannot be rebuilt from the window. The gate takes it from the
recording, once, before what is judged, and its notes say for each piece whether it was applied and if not
why.

One rule holds for all of it: **the replay may give a build valid state from before, and never overrides
what the build decides.** State is written before the build's own step of a cycle, so that step, with its
resets, limits and refusals, has the last word in that cycle and in every later one. No output of the build
is replaced. What the recording is taken to show comes from messages it marks valid and frames with a right
length and checksum, from the first control cycles of the replay and no later moment.

- **Steering assistance was switched on.** Taken from the recording only when it shows the permission on
  in every sample of the first quarter second, with no gap: off and then on, on and then off, a sample
  marked not valid and a stretch without samples are all no evidence, and the notes say which it was. A port
  started mid-drive fills its message readers one message at a time, and what it judges meanwhile it judges
  on half a bus. Nothing is given and nothing is put back while that lasts. In the first cycle in which the
  port has a complete bus, before its own step:
  - a port that has the permission by itself is left alone, whatever it did while filling;
  - a port that does not have it is given it, once, and only on what the recording has said by that moment:
    its last sample at or before the newest message the port has read shows the permission on, and is no
    older than 50 ms. A sample from after that moment is no evidence for it, however soon it follows. A bus
    that is complete before the recording's first sample gets nothing;
  - the recording is read for this over its first 0.25 s, and that is a span of log time, not a number of
    the port's cycles. A port whose newest message is from after that span is past what the recording was
    read for, however few cycles it has run: cycles that come late or are dropped do not stretch the span.
    It is given nothing and nothing is put back, also when it is the build that made the recording. The
    recording may show the permission off by then;
  - a port that took it back while it was filling is given it only when, besides that, it is the build that
    made the recording, at that commit with a verified, unmodified tree. The same code read the same frames
    on a complete bus then and held the permission at that very moment, as the recording shows, so the half
    bus is what made it take it back. For any other build that cannot be shown: it might have taken the
    permission back on a complete bus as well;
  - a port that held a cancel, or a wait one left, at any cycle while it was filling (also one it came with
    and let go of in its first step) and let go of it before
    its bus was complete is given nothing, whichever build it is. It read a request and acted on it, and
    that the recording's build is the one replayed does not show the same request would have left it with
    the permission. What stands is the port giving the permission itself afterwards;
  - a port that holds a cancel when its bus is complete (a cancel in force, or a wait for the stalk to go
    down or back to neutral that a cancel left) is given nothing, whichever build it is: it would take the
    permission back in its next step, so the start would not be one the port stands by;
  - a port that was refusing the permission before it had read anything of the car is given nothing either,
    whichever build it is: no half bus made it refuse. In both cases the scenario is INVALID for that build.

  Whenever a port that lacks the permission is not given it, the scenario is `INVALID`: the replay did not
  start in the recorded state. From that cycle on nothing is touched. A permission the port takes away on a
  complete bus, for a lost signal, a cancel or the brake, stays away. A bus that is not complete within the
  quarter second the evidence covers is treated the same way: nothing is given, and the scenario is
  `INVALID` unless the port has the permission by itself.
- **Steering was already on the angle channel.** The port starts an angle request only when the rack reports
  the channel free. A rack that is already steering on it never does, so a port started mid-drive would take
  the torque channel and stay there. If the recording's first control cycle asked for steering and sent a
  well-formed angle frame that is on, in a `sendcan` message that is itself marked valid (the request and the frame have to be of one cycle: the frame is the first angle frame, every `carControl` up to it is valid and asks for steering, and the last of them is no more than 20 ms before it; a request that was withdrawn before the frame, or a frame that comes cycles after the request, is no such start), then once, in the first second and not before that recorded moment,
  (the first second of the replay in the recording's time, which the worker reads from the recording, and no
  more than 100 cycles of the port: a port that runs few cycles in that second is given nothing after it)
  when the car's own messages show the rack steering on that channel with no fault, no hands on the wheel,
  no override and no pause, the port is told before its step that steering was already on. A fault, a
  pause, hands on the wheel or an override in any cycle before that ends it for good: in a cycle in which
  steering is not asked for and in one before the recorded moment as much as in the deciding one. So do
  steering switched off and the end of that second. It is never applied a second
  time: steering that goes off and comes back later is the port's own fresh engagement. A port that does not
  run on the recording's time is left alone.
- **The car's messages to the planner.** This is an input, not state, and it is given whether or not a warm
  start is asked for. The Rivian planner reads the car's CAN by itself, on a socket of its own, for the speed
  limit the camera shows, and holds the car to it. The upstream replay gives the planner no CAN, so a
  replayed planner never had a limit and the recorded one did. The worker publishes the recorded CAN to the
  planner too: each message as it is in the log, in the log's order, up to the model message that starts
  each planner cycle. The reader's first drain, which it throws away unread, stays its own. The reader also
  times signs with the clock of the computer it runs on; in a replay it is given the log time of the cycle's
  model message instead, and nothing else of its clock. No sign, limit or qualification is given or changed.
  The report the hook writes is read in its order: first that the hook is in place, then the planner's
  decision on a reader, said either way and once, then one drain for each planner cycle and the times the
  reader was given. A report without the first two, or with them elsewhere, is never read as a planner
  without a reader. The first line is the marker itself, `true` and alone in its line (a `1` is not it), and a
  line that says a thing twice (one key two times) is a report that cannot be read. The worker holds it against the recording and against the plans the replay published:
  the plans are one for each cycle in the cycles' order (none twice, none for an older cycle, none for a
  model message that started no cycle; only the last cycle, in which the process is stopped, may be without
  one); every cycle that published a plan has its drain; each drain is the recording's for that cycle (the
  model message's time, which drain is thrown away, the number of messages, a digest of their bytes, with
  messages of one time in the log's order); and after every drain but the first of a cycle that published a
  plan, the last included, the reader was given a time, each one that cycle's model message's. Anything
  else, a reader that asks its clock for something the replay cannot say, or a report that cannot be read
  leaves the replay unsettled, and the scenario is `INVALID`. A planner that decides on no reader (the
  camera's limit switched off) takes nothing. A build with no such module has no reader; a build whose
  module is there and does not load, or loads without the reader, is not known to have none: nothing is
  fed, and the scenario is `INVALID`, **inconclusive**, with a reason of its own that names what did not load
  (it is not reported as a reader that was fed something else than the recording).
  **Enough of the drive.** The reader keeps a limit long after its sign is gone, and whether a later sign
  replaces it depends on what it held. A replay starts with none of that and is given none. What a build's
  reader would hold at the window is known for one kind of replay only: one that begins where the drive
  began and has all of it. The recording says so by itself, the same for every build: it marks the start of
  its drive once, at or before the first model message replayed, which comes no more than 20 s after the
  mark (a recording with the mark and without the drive's first minutes is not the drive); no two model
  messages replayed lie more than a second apart; and the car's valid messages that carry frames begin within 0.1 s of the
  mark and have no hole of more than 0.1 s up to the last model message (a message of the bus with no frame in
  it covers nothing). This shows that the logger had the car's buses throughout. It is not asked of the two
  frames the reader reads, or of their bus alone: both frames come at a steady rate on one bus (they are
  periodic, not sent on an event), and in recordings of this car, public ones included, that bus is silent
  for a while near the start of a drive while the other buses go on, so a bound for it has to be set from more recordings
  than were looked at. A recording that lost that one bus for a while mid-drive and kept the others would not
  be found. The bounds are several times what
  recordings of this car show. Nothing a planner published is taken as evidence: a speed shared with the
  recorded planner says nothing of a limit that is held and not yet binding, and two planners may agree for
  a moment and hold different limits. A replay that begins mid-drive, as every window with a pre-roll of
  seconds does, is **inconclusive** for a planner that made a reader: the replay is unsettled and the
  scenario is `INVALID`, with a warm start or without. Such a scenario is judged only when its replay is
  given the drive from its start (its segments from the first on, and a pre-roll that reaches back past the
  first message).
- **The integral term of the longitudinal controller**, only when both builds compared are the build that
  made the recording: at `recorded_commit`, each with a verified, unmodified tree. A tree with changes that are not
  committed is not the build its commit names, and gets no state of that build. The term in a recording is the state of that build's controller,
  with its gains and its history. Another build's controller would have summed something else: the
  recording's term in its place replaces that build's state with another's, and with it real differences
  between two builds. Given to one build of two, it starts them from different places. So two different
  builds are each replayed from the term their own run-in before the window produces, from the same start
  and the same inputs, and overlapping windows replayed from one start give each build the same samples.
  One seed, when it is given: the term of the controller state the
  recording has before the last control cycle that starts strictly before the window, given to the build
  before its own step of that cycle. The recorded state has to be marked valid, recent, belong to a control
  cycle, and come from a controller that was regulating; the replayed controller has to have been regulating
  in the cycle before, and the term has to lie inside the limits the build's controller has. Otherwise
  nothing is seeded and the build starts the term as it does by itself. Because the seed comes before the
  step, a build that switches off, stops or lowers its limit in that very cycle resets or holds the term as
  it would on the road, and from there it integrates with its own gains, limits and resets, so a changed
  integral gain changes what the replay asks for.

A build that lacks one of these places is replayed without it, and the notes say so. Whether a replay that
went without still reproduces its recording is checked like any other: see [Verdicts](#verdicts).

Each of these reports how it ended, once, and the replay's result is taken only with all of those reports: a
piece of state was given or it was not, and which of the two decides what the replay started from. A report
that is missing or cut off, a line that cannot be read, a piece with no decision or with two all make the
scenario `INVALID`. Nothing is assumed about a start nobody reported.

## What is measured

A vehicle ahead is one the radar shows in a message that is valid. A range in a message that is not valid is
not a measurement: no gap, clearance or contact is taken from it, and where it is the message at the step the
truck came to rest, the gap it stopped at is not known and the scenario is `INVALID` unless the manifest names
the gap (`stop_gap_m`).

**A later radar message does not take back an earlier one.** A stop behind a vehicle (`stopped_lead`) is judged
by what the radar showed of the vehicle up to the moment the judging ends, and every valid message up to then
is an observation of its own: the nearest range, the shortest time to reach the vehicle and the strongest
braking needed are each taken over all of them.

- Where the driver took over before the truck came to rest, the judging ends at the takeover, and the radar is
  read up to that moment only. Where the vehicle was when the truck later came to rest is not room the build
  had: it may have moved on while the driver stopped the truck. The radar at the rest is not read, so it
  neither stands in for what was seen before (a vehicle 2 m ahead at the takeover and 6 m ahead at the rest was
  2 m ahead) nor makes the scenario `INVALID` when that message is not valid. A window that ends before the rest
  and one that holds it give the same metrics and the same verdicts. A gap the manifest names with
  `stop_gap_m` is the manifest's word about the rest and is used for the room reckoned back from it; the radar's
  observations up to the takeover count beside it.
- The gap what is judged ends with has to have been measured. That is the radar's range in force, in a valid
  message, at the moment of rest, or at the takeover, or at the window's end where the truck neither stands
  nor is taken over. Where the radar shows no vehicle then, the scenario is `INVALID` unless the manifest
  names the gap, however long before that the radar last showed the vehicle: one it lost three seconds
  before the truck stood was lost, and the gap the stop ended with is as unknown as for one it lost half a
  second before. Nothing stands in for the gap, and in particular not the point where the truck itself came
  to stand: the room to that point is what a build has to brake within, and it is no gap, no clearance and
  no contact. (Taken as one, every such stop would end at a gap of nothing, whatever the gap was.) Nor does
  `distance_at_takeover_m` stand in for it: that names how far the truck still was from where it stood when
  the driver took over, a distance to a point on the road by which the braking is judged. A stop behind a
  vehicle that names it and whose radar shows no vehicle at the takeover is `INVALID` like one that does not. What the
  radar did show on the way is still measured and still listed: a range inside the gap that has to stay
  free is out of bounds beside the `INVALID`.
- A gap the manifest names stands in for the radar's where it is a gap at a place the room is reckoned from:
  where the truck stood at a rest of the window (`stop_gap_m`, at `rest_t` or at the rest the recording has),
  or beyond the point `distance_at_takeover_m` names at the takeover. In a window with neither (the driver
  took over and no distance is named, or the window ends while the system is still braking) no room is
  reckoned from it and it is used for nothing. It does not stand in there: with a valid range of the radar
  where what is judged ends the stop is judged by the radar, every figure and verdict as without the gap
  named, and without one the scenario is `INVALID`, as without the gap named. (Named so, it used to lift the
  `INVALID` and nothing else: a stop whose radar lost the vehicle 1.6 s before the takeover passed on what
  the radar had shown before then.)
- The gap such a stop ends with is the same with the distance named and without: the radar's range in force at
  the moment of the takeover, less all the build has travelled beyond the recording by that moment. The
  radar's last message may be some tens of milliseconds old by then, and a build that is faster than the
  recording goes on gaining in them. With the takeover at 12.60 s, the radar's last message at 12.55 s
  showing 3.32375 m and a build that asks for 0.36 m/s² more from 11 s on, 3.005 m are left when the message
  is sent and 2.985 m at the takeover: the gap is 2.985 m, and the clearance is missed. So is the gap with
  what the four seconds let go of put back (see [a verdict to release on](#a-verdict-to-release-on)): it is
  reckoned at the takeover too. (The range held to the takeover is not a newer measurement of the vehicle.
  It is the last one there is, and the build's own travel since is known.)
- The same goes for every step before the takeover. What the clearance to the vehicle is measured by is one
  body of evidence, with the distance named and without: the radar's valid messages at their own moments,
  the range each step holds of the message in force at it, with what the build has travelled by that step,
  and the range in force at the takeover. With the radar at 10 Hz a step holds a range for up to 90 ms after
  it was sent, and a build that is faster than the recording comes nearer in them: with 3.455 m at 12.45 s
  and 3.600 m at 12.55 s, the step at 12.54 s still holds the 3.455 m, and a build that is 3.2404 m away when
  that message is sent is 3.2132 m away there. Naming the distance changes what the braking is judged by,
  the distance to the point and the radar's messages at their own moments, and nothing about the gap: the
  ranges the steps hold count for the gap, the clearance and a contact, by the figure and with what was let
  go put back, and the braking needed and the time to the vehicle are not taken from them.
- And it is the same body of evidence whatever else the manifest names. `stop_gap_m` on a stop the driver took
  over is the manifest's word for where the vehicle stood, and the room it reckons is still what the braking
  is judged by and still a gap of its own. It does not stand in for what the radar showed up to the
  takeover: the messages at their own moments, the range each step before the takeover holds and the range
  in force at the takeover count beside it, with `stop_gap_m` alone, with `distance_at_takeover_m` too, and
  whether or not the truck comes to rest later in the window. (Where the gap is named, the range in force at
  the takeover is a gap to the vehicle and the braking is not judged by it, as it was not.)
- A step before the takeover and the takeover are two moments. Where the driver takes over after the
  window's last step (the takeover at 12.549 s, the window to 12.5495 s, its last step at 12.54 s), that
  step is a step before the takeover like the others: it keeps the range it holds, and the range in force at
  the takeover counts beside it, not in its place. With 3.465 m at 12.45 s and 3.600 m at 12.548 s, the gap
  at the step of 12.54 s is reckoned from the 3.465 m it holds.
- `distance_at_takeover_m` is the distance at the moment the driver took over, and the room is reckoned from
  that moment, by the car's own samples: not from the step that stands for the takeover. Where the driver
  takes over after the window's last step (at 12.549 s, the window to 12.5495 s, its last step at 12.54 s),
  what the truck travels from that step to the takeover is part of the way to the point: a truck at
  0.575 m/s travels 0.005175 m in those 9 ms, and with them left out the time to the point came to 3.9997375 s
  where it is 4.000255 s. The braking is the same figure wherever the window ends.
- At the moment of the takeover the room is what the manifest names and nothing else: the distance, and with
  `stop_gap_m` the gap beyond the point. 0.1 m and 2.9 m are three metres, and three metres are kept; a
  distance the last digit short of that is short of three metres. (The room at a step is that and what the
  truck travels from the step to the moment, summed outwards from the moment. It is not the distance put on
  what the truck had travelled since the window began and taken off again, which comes back a few parts in
  10^15 more or less: enough to miss three metres that were named, or to keep three that were not.)
- The gap what is judged ends with, where the manifest names it so, is the gap at that moment, wherever in a
  step the driver took over and wherever the window ends. Where he took over between two steps, the step
  that stands for the takeover lies after it, and the recorded truck is nearer there by what it travelled
  under his foot: that step is still what the braking is judged at, as it was, and it is not a gap of what
  is judged. Where he took over after the window's last step, that step is a step before the takeover, and
  the gap at the moment counts beside it. A build that is further along than the recording is nearer by
  that, by the rule of every step and observation (what it had by then, and the worst of the steps around
  it).
- It is the same where the driver took over before a rest of the window and the room is reckoned back from
  that rest (the gap `stop_gap_m` names there; for a stop at a light or a sign also the radar's at the rest).
  The rest stays what the room is reckoned from, and what is judged ends at the takeover: the gap it ends with
  is the gap at the rest and what the recorded truck travelled from the moment of the takeover to the rest,
  those stretches summed by themselves. With the takeover at 12.595 s and 2.896 m named where the truck
  stands at 13.0 s, the truck travels 0.1050625 m between the two and the gap at the takeover is 3.0010625 m:
  three metres kept. The step of 12.60 s that stands for the takeover has 2.9985 m, which is no gap of the
  approach: by it both builds missed three metres, the miss was a known one, and a build with 2.7760625 m
  once what it let go of is put back passed a release it is now withheld from. The braking is judged at the
  steps, as it was.
- None of this is for a stop the system finished: with no takeover before the rest, the room is reckoned back
  from the rest as below, and the radar's messages count at their own moments.
- Where the system stopped the truck itself, the room is reckoned back from the rest and the radar's gap
  there, as before. The radar's valid messages on the way count beside it: one that showed the vehicle nearer
  than that reckoning has it is not taken back by where the vehicle stood at the end.
- The gap reckoned back from a rest is reckoned from the rest outwards. At a step it is the gap at the rest
  (the one `stop_gap_m` names, or the radar's there) and what the recorded truck travels between the step and
  the rest: more before the rest, less after it by what the truck has crept on. Those stretches are summed by
  themselves and each sum is rounded once. The gap is followed to the moment the hold ends, when the recorded
  truck moves off or the window ends, and that moment's gap is reckoned the same way: the gap at the rest
  less what the truck crept from the rest to that moment. Two things follow.
  - A truck that comes to rest and moves off again between two steps has a gap at the moment it moves off.
    At 0.31 m/s, saying 0.29 m/s at 13.175 s and 0.31 m/s again at 13.178 s, it travels 0.87 mm at rest, and
    3.001 m at the rest are 3.00013 m when it moves off: three metres kept. The step of 13.18 s is the first
    that knows of the rest, and by then the truck has moved on another 0.62 mm, to 2.99951 m. That is where
    it went once it was moving again and no gap of the stop. By it both builds missed three metres, the miss
    was a known one, and a build with 2.77513 m once what it let go of is put back passed a release it is
    now withheld from.
  - What a creep leaves is what it leaves. A truck that creeps at 0.0625 m/s for a second has crept 0.0625 m,
    and 3.0625 m at the rest are then 3.0 m: kept. At 0.125 m/s with 2^-44 m less than 3.125 m at the rest,
    2^-44 m less than three metres are left: missed. Reckoned as the travel to the rest since the window began
    less the travel to the step, two sums of some ninety metres, the first came back as 3.000000000000057 m
    or as 2.9999999999986 m with where the steps lay, and the second as three metres kept. No tolerance is
    put on the three metres for this; the sums are rounded once and compared as they are.
  - A message of the radar is the range it gave when it was sent, as it is. What the recorded truck creeps
    from the hold's last step to the moment the hold ends is taken off the room at that step, and off no
    message that is counted at that step: the creep up to the message is in its range already, and where the
    gap went after the rest is reckoned from the rest. With no gap named, the truck at rest from 13.175 s
    behind a vehicle the radar shows at 3.002 m then, and the window ending at 13.178 s after its last step
    of 13.17 s, the gap the hold ends with is 3.00113 m. The message had the creep from 13.17 s on taken off
    it as well, the 5 ms before it was sent included: 2.99958 m, a miss of both builds, and a known one
    that a build with 2.77613 m put back passed a release by.
  - Where a build is when the hold ends is where it is at that moment, wherever the moment lies. A build
    that asks for 0.30 m/s2 more from 5.5 s to 6.0 s and never takes it back is 0.10 m/s faster from then on
    (the 0.1 m/s2 that is no difference is not counted), and at 13.178 s it is 0.7433 m further along once
    what the four seconds let go of is put back. With the truck moving off at 13.178 s, 2 ms before the step
    that stands for the rest, the build was taken with what it has by that step: 0.2 mm more, so that
    3.74427 m at the rest left 2.9999 m and no release, where the same stop in a window that ends before
    that step left 3.0001 m. It is reckoned to the moment now, and nothing a build does after the hold has
    ended counts at that step or the one before it. The gap by the figure and the gap with what was let go
    put back are then the same wherever the window ends.
  - The step a hold ends in is followed as far as the hold goes, and by nothing after it. Four things are of
    the part of that step up to the moment, for the gap alone (the braking is judged at the steps as they
    are):
    - what the build travels in it, at what it is faster or slower by, for as long as the part lasts;
    - what the four seconds take off again: what the build gained in the same part of the step four seconds
      before, which is what is four seconds old at the moment, and only as far as the build still moves
      forward in the part, by the ground the recorded truck covers up to the moment;
    - the lowest speed the car said, which a build is not slower than: from the step up to the moment, and
      no sample the car sent after it;
    - and the recorded truck has come to rest by then, so ground a build covered before it last stood still
      is not taken off there.

    What a build stayed behind by is put forward again for the whole of that step, as at every step: that
    depends on the step four seconds before alone, and it is the reading that leaves less room, by up to
    one step of what the build was slower by then.

    Two stops show what this is for. The truck is at rest from 13.175 s and moves off at 13.178 s. A build
    gains 0.225 m that the four seconds let go of and is then 0.29 m/s slower by 13.17 s, as slow as the truck
    at rest.
    - With 2.7869 m at the rest, and the build 0.01 m/s faster for the one step of 9.17 s: of that 0.1 mm,
      0.08 mm is four seconds old at 13.178 s, and the gap the hold ends with is 3.00003 m. Taken for the
      whole step it was 3.00005 m where the window goes on. Where the window ends 0.5 ms after the moving
      off none of it was taken off, because the build's forward motion was reckoned by the truck's ground
      up to the window's end and the build's own for the whole step: 2.99995 m, a miss of both builds, a
      known one, and the release passed that the longer window withheld.
    - With 2.78689 m at the rest the gap is 3.00004 m. A sample the car sent at 13.179 s, after the truck had
      moved off, that says 0.28 m/s was read as the lowest speed of the step of 13.17 s: the build could
      not be 0.29 m/s slower, was 0.01 m/s faster for that step, and had 2.99996 m, again a known miss
      and a release passed.

  Two things in the figures are left as they were, and both come to the same: an observation counted with
  what the build had one step further back than another reading of the same stop has it.
  - A message of the radar sent after the window's last step is counted at that step, with the worst of what
    the build had by the two steps before it. Where the step after is a step of the window, the same message
    is counted there, and what the build had is looked for one step less far back.
  - Where a rest lies between two steps and the hold goes on to the step after it or beyond (the truck does
    not move off before that step), that step is judged as the moment of the rest is: with the worst of what
    the build had by the two steps before it. Where the truck moves off before that step, the gap the hold
    ends with is of the moment it ends at.

  The two readings differ by one step of the build's travel, towards less room: for a build that is falling
  behind by 0.29 m/s, 2.9 mm. The braking is judged by the same counting, and it is not changed. A result can
  turn on it all the same, by the rule for a miss that is known: a gap under three metres that the recording's
  build also has passes a release that is not strict, and a gap of three metres with less than that once what
  was let go is put back does not. With the radar's message at the rest showing 2.79 m and no gap named, the
  slower build above has 2.9988 m in a window that ends 0.5 ms after the moving off, a known miss; where the
  window goes on it has 3.0017 m and 2.7767 m put back, and the release is withheld. Both figures stand, in
  the report and in every comparison. A release is not left to which of them a window happens to have: it
  is asked of both, and withheld in both windows (see
  [One stop, wherever its window ends](#one-stop-wherever-its-window-ends)).

  The time to the vehicle and the braking needed are judged by the room at the steps as before, and are the
  same to the last digit. So is the room at a takeover the manifest names a distance for.

**The truck was as fast as the car said when the radar saw the vehicle.** The braking a vehicle ahead calls for
is not judged below 3 m/s. How fast the truck was at an observation is what the car said last at the moment the
radar sent it, not what the step holds that the observation is counted at: that step lies up to 10 ms later and
may hold a sample the car sent afterwards. With the radar at 3.001 s showing a vehicle 4 m ahead, the driver
taking over at 3.002 s and the car's sample at 3.010 s saying 2.99 m/s, the truck was doing what the car said
at 3.001 s, and the observation is judged. The same goes for the last step of an approach the driver ended: it
stands for the moment of the takeover, with the radar's message and the car's speed in force at that moment. A
sample that says the truck was slower before the radar's message, or at its very moment, is how fast it was,
and the speed below which nothing is judged is unchanged.

For a stop at a light or a sign (`red_light`, `stop_sign`) nothing of this changes: the room is to where the
truck came to rest.

A step of the comparison holds the last sample before it, and what happened when is said by the sources' own
samples at their own times. The truck came to rest at the car's first sample below the rest speed, and the
gap is the radar's in the message in force at that moment, not in a later one the step holds. A press of the
brake lasts from the car's first sample with it pressed to its first without, and the request is back from
the first frame in force after the press to the first that is not, or to the moment of rest: a press from
6.001 s to 7.005 s covers a hundred steps and is longer than a second. A press after the last step and
inside the window counts. And two builds read one recording when they have its messages sample for sample,
at the same times, each valid or not in both, not only the same values at the steps. That is asked of every
sample a window reads, and of the car's state before the window those are the one in force when it begins,
what a start at its first step is told by, and what the car said when the radar sent an observation of the
vehicle ahead that the window begins on. What it said at the moment of a radar message that shows no vehicle is
not read, and is not compared.

These events are established on the samples first and only then put on the steps. A rest after the last step
and inside the window is a rest of the window. Each press of the brake is one press, as long as it was: two
that a step cannot tell apart are two. A braking a build asked for holds from the first frame at or below the
braking threshold to the first that is not, so 249 ms of it are not a quarter of a second, and two brakings
are one when the frames between them are less than a second apart. A moment the manifest names (`rest_t`,
`takeover_t`) is held against what the car said last at that moment, not against the nearest step. The radar
message in force at rest has to be valid whether or not it shows a vehicle: one that is not valid does not
show the road open. And an event rests on messages that are vouched for: where the car's message the truck
came to rest by, or one a judged press begins or ends by, is not valid, or a request is in force in a frame
with a wrong length or checksum, the scenario is `INVALID`.

**Time is counted between samples, in one place.** Whatever the gate counts in time, or over time, it counts
between the sources' own samples and not in steps: the window's first moment, every step, and every sample of
the sources that are read together are the marks, in whole nanoseconds, and between two marks nothing changes
(`metrics.Timeline`). A stretch lasts from the first mark that has it to the first that does not, whichever
source says which. Four things are measured this way:

- **How long steering or a request was away** (`assist_off_longest_s`, `assist_off_below_limit_longest_s`,
  `lat_active_lost_longest_s`, `long_active_lost_longest_s`). An outage from 1.001 s to 1.102 s lasts 101 ms
  and is over a limit of 100 ms, though the ten steps from 1.01 s to 1.10 s hold it and make a tenth of a
  second of it. One from 1.0095 s to 1.1005 s lasts 91 ms. Where two sources end it (both steering channels
  off, one comes back), it ends when the first of them says so. An outage still going at the window's last
  step is not shorter for running out of the window: it lasts to the window's end, and at least as long as the
  steps that hold it, each counted in full.
- **How long the truck sat in its lane** (`lane_eligible_s`): the longest stretch without a break, see below.
- **What the recorded truck travelled**: every stretch at the speed the car said last, from the sample that
  says it to the next, never backwards, and only by messages the car vouches for. A truck that creeps on at
  0.2 m/s from 14.005 s to 15 s has crept 0.199 m, not the 0.198 m of the steps from 14.01 s on, and a gap of
  3.1985 m at rest is then less than the 3 m that have to stay free. The room to a stop is reckoned from this
  travel, to the moment the truck came to rest and not to the step after it.
- **What a build asks for after the stop** (`accel_request_departure_min`, `wire_accel_departure_min`): what
  it sends after the moment the truck came to rest or the driver took over, see the table below.

An interval ends where what is judged ends: a braking held at the last step is counted to the window's end, the
moment of rest or the takeover, and not through the step after it, whatever a build sends there. An event
rests on the very sample that says it, by its place and not by its time, since two samples may carry one
time. A message of the car that is not valid does not say the truck moved off again. A vehicle the radar
shows within a second of the moment of rest counts by the radar's own messages, one between two steps
included. A request also has to end by a frame that is sound in a message that is valid. And a wire signal
whose message the DBC gives no checksum to verify is not read at all, unless its profile says the message
carries none (`"checksum": false`); no profile of this gate does.

The same rules hold everywhere they apply. An event is read from the samples the car vouches for, and from
those alone: a message that is not valid neither begins a stop, a press or a departure nor breaks one, and
where one that lies between the two valid samples an event falls between says the event had happened
already, when it happened is not known and the scenario is `INVALID`. The samples are those the window reads:
where the one in force when the window begins is not valid, the last valid one before it is read, as it is
for what the first step holds. A press of the brake that sample says is on, is on when the window begins,
though the sample at the window's start is not valid and the next valid one says the brake is let go: it is
the driver's takeover unless the system resumes after it, like the same press with a valid sample at the
start. (How long a press had been on before the window is not read, with either: a press is as long as the
samples the window reads show it.) A braking let go by a frame at the very
moment the judged part ends is let go there. An approach is the system's when the recording build had a
request in force before the moment it ends at, by its own frames, not when a step that also holds the rest
has one. Where it ends at the driver's takeover, the request has to have been in force over some part of the
window before that moment. With the takeover at the window's first moment there is no such part: a request in
force from 10 ms before the window to 10 ms into it was in force before the window and after the takeover,
on an approach of no length. The stop is not one the system made in the window, nothing of it is judged, and
a stop behind a vehicle is `INVALID` for it, whatever the build asks for later in the window. A press that
begins 5 ms into the window leaves 5 ms of approach, and a request in force over them makes it the system's,
as before. A truck does not reverse by braking: a request below the recorded one takes speed off down to a
standstill and no further, so braking at a standstill makes no room for a creep that follows. The nearest the
radar showed the vehicle ahead counts by its own valid messages, one between two steps included. And two
builds have read one recording only when they also have its plan, its controller request, the car's CAN
validity and the soundness of each recorded frame alike.

What a step holds of the car is likewise the last sample the car vouches for, so a message that is not valid
cannot split an outage or a stretch by saying the truck stood. Nor can a valid one that gives no speed: a
speed that is not a number does not say that the truck stands, so steering that is away there is away from a
truck that moves, and an outage of 110 ms with such a sample in the middle of it is one outage of 110 ms. (A
recording with such a sample is `INVALID`; the outage is reported with it.) A build's speed is followed step
by step and is never below zero: speed that braking would have taken off beyond a standstill is gone, wherever
the build comes to stand, so a build that stops earlier stands further back and a creep that follows is counted
in full from there. The standstill is the car's own, also between two steps: the speed a build cannot go below
is the lowest the car said from a step to the next, not the one the step holds. The recorded truck's travel is
counted by the car's own samples, so where the car says the truck stood for half a step it travelled nothing in
that half, and a build that brakes harder has not travelled less than nothing there. It is not taken back over
ground the truck never covered, and no room is made that way for a creep that comes later. The last step stands for what is left of the window after it: a braking let go there is not held
through it, and a radar message there counts. A valid radar message that shows the vehicle near is not taken
back by a later one that shows none or is not valid; the messages read are the ones two builds are held to
have read alike. A request held from before the window has to end by a sound frame like any other. The
strongest deceleration measured under the system is taken from every sample the car vouches for.

One rule says which samples of a series are read: its valid ones. A controller's message that is not valid
switches nothing on or off at a step and asks for nothing, in the recording as in a build; the wheel, the
blinkers and the driver's hands are what the car vouches for. Every valid radar message of the window is an
observation of its own, and the nearest range, the shortest time to reach the vehicle and the strongest
braking needed are each taken over all of them: they need not come from the same message. A vehicle a valid
message shows with a range that is not a number was not measured, and an output with one is `INVALID`, also
where one build alone shows it. The gap behind a vehicle is followed to the moment the recorded truck moves
off, or the window ends, wherever in a step that moment lies. And two builds have read one recording only
when they have alike everything a window reads of it: where the sample in force when the window begins is not
valid, the last valid one before it is read, and is compared; so is the recorded curvature. That sample is
read like any other. In every series a window reads, what it says has to be a number, and it has to have been
measured within half a second of the window's start, which is the longest a series may go without a sample
inside the window. A first step that holds something else is `INVALID`.

A step holds the last message of a series that is valid, and it holds it no longer than a series may stop
for. That is so for one build's output and for two that are compared step by step, a replay and its own
recording included: of the planner's target and of the radar's range as of the controller's request, each side
has at a step what its last valid message said. A message that is not valid does not end a difference the
last valid one before it shows: the difference stands until a valid message says otherwise, and the range is
compared wherever both sides hold a vehicle by their last valid message. Whether the two agree that a vehicle
is ahead (`lead_mismatch_share`) is asked of the message in force at each step. Where both are valid, they
agree where they say the same. A build whose message there is not valid is not agreed with by one whose
message is, whatever either says: a message that is not valid does not say that a vehicle is ahead, and it
does not say that none is, so a vehicle it shows is not the open road the other build's valid message shows,
and neither is the open road it shows. Where neither side's message is valid, the two agree where their
last valid messages do. (The frames on the wire are compared as they were sent. And
what a stop ends with is not read this way: the radar's message in force at the moment of rest or of the
takeover has to be valid, see above.) Messages that are sent and are not valid leave a step holding an old measurement exactly as messages that
are not sent do, so they are held to the same half second: from one valid message to the next, from the last
one before the window to the first in it, from the window's start to the first where there is none before it
(a series that begins with messages that are not valid, as a recording may), and from the last to the window's
end. Fifty messages in a row that
are not valid are under 1 % of a minute at 100 Hz, and they are half a second in which nothing was measured:
the scenario is `INVALID`. A validity flag that is not a number does not say its message is valid. It is counted
with the messages that are not, and is itself a value the window reads that is none.

What is asked of a moment is asked of that moment, wherever it lies. The radar's message a window begins on
was sent before the window, and the truck was as fast then as the car said last at that moment, not as fast
as the window's first step holds: a truck doing 3.01 m/s when the radar saw a vehicle 4 m ahead is judged on
it, also where the first step, five milliseconds later, holds 2.99 m/s. That sample of the car is one the
window reads, so the two builds have to have read it alike. A speed the car has not said is not a speed of
zero. Where the car gives no valid speed for the window's first step of a stop, or for the moment of a radar
message a stop behind a vehicle reads (it had said nothing yet, nothing that is a number, or nothing within
half a second), the truck is not known to have been below walking pace there, and the scenario is `INVALID`
and not judged as if it had been.

What is judged of an approach ends at a moment, and nothing a source sent after it is evidence of it: where the
driver took over between two steps, the radar's message in force at that moment is what the step that follows
is given, and no later one counts. A hold counts what the recorded truck itself still travels up to the moment
it ends, as it counts a build's. The truck has sat in its lane at a moment only by lane lines, car state and a
controller's message that are valid then, and it has to have sat there for five seconds without a break before
where it sat is judged (see below). What the learner ends at is what its last valid message says. A range that
is not a number counts wherever it is read, the last valid message before a window that begins on one that is
not valid included. And two builds are held to have read alike what a start at the first step is told by, which
lies before the window: the frames that show what a request was one step before it, and the wheel as it was
measured then. A distance the manifest names at a takeover is the distance at that moment: what the recorded
truck travelled from it to the step that stands for it is taken off, by the car's own valid samples, and
nothing where the moment is a step's.

A message is valid where its flags say so in numbers: a flag that is not a finite number vouches for nothing,
and a step that holds such a message is not counted towards the time a lane scenario needs. A range the radar
gave is a range without a closing speed: it counts for the gap, and what was needed to stop is then not worked
out from it. What the recorded truck travels to a moment between two steps follows its own valid samples in
between. A learner's value at the end of a window is what its last valid message of the window said, also one
after the last step.

Times are whole nanoseconds, as a recording has them, and are counted as such by the worker that cuts the
window out of the recording and by the comparison alike: a sample exactly at the edge of a window, or at the
step between the approach and what follows it, is on the side its nanosecond is on, however the time was
written down in seconds. A step is 10 000 000 ns, and a window has the whole steps that fit: one that ends a
nanosecond before a step does not have that step. A frame sent a nanosecond after a step belongs to the next
one. A rate rests on frames that come often enough: the frame a step holds is no older than 50 ms (50 000 000
ns is fresh, one more is not), and the next frame, where the steps reach it, comes no more than 50 ms after
it. A frame after the last step is not looked at: nothing after the window changes what is said of it. A run of frames in force
does not begin with a frame that is not sound or is in a message not valid: such a frame says nothing, and
where it is all that shows what the request was before a start, the start is not known.

Per build, over the window:

| Metric | Meaning |
|---|---|
| `assist_off_longest_s`, `assist_off_share` | Steering wanted, vehicle moving, and neither steering channel requested. The longest time is counted between the sources' own samples (see above); the share is of the steps. |
| `assist_off_below_limit_longest_s` | The same with the wheel inside the angle limit (90 degrees unless set). |
| `assist_off_past_limit_share` | The same with the wheel past the limit. |
| `angle_channel_share`, `torque_channel_share` | Share of the wanted time each channel is requested. |
| `angle_cmd_rate_peak`, `angle_cmd_reversals` | Angle request rate, averaged over 0.2 s, and how often it swings from one direction to the other. A rate is taken wherever the angle channel steers through one whole 0.2 s, however short the window. Where it never does there is no rate, which is not a rate of zero: the metric has no value, and a kind with a limit on it is `INVALID`. Reversals take two rates in a row, so 0.2 s and one step more. A rate rests on the frames the build sent, by their own times, and not on a frame held from step to step: every step of an interval has to have a frame no older than 50 ms behind it. A request that is in force at a step only because an older frame is still held there leaves the metric without a value for the whole window. The recording's own angle request is held to its frames the same way wherever one of these two has a limit: both builds are replayed against it, so a recorded request held on an older frame makes the scenario `INVALID`. |
| `angle_start_step_max` | Largest gap between the first angle request of a stint and the wheel. A stint starts where the channel is on at a step and a frame shows it off one step before, or where the frames in force that the step holds began after the step before and the frame before them shows it off (a request switched off and on again between two steps starts again, also when both steps show it in force); for the first step of the window that is the step before the window, and the same rule holds at every step inside it. A stint that was already going on then is no start. What the step before shows is the last frame at or before it, and it counts only when it is no older than 50 ms, sound (length and checksum), in a message its sender marked valid, and has an enable value the profile defines. Each start is held against the wheel the recording measured when the starting frame was sent: its last car state at or before that moment, not the one the following step holds, which may be later than the frame. Where the channel is on at the first step and the step before shows no such frame, whether it starts there is not known, for the replay or for the recording: the scenario is INVALID for that build in every mode, whatever is declared. Inside the window that is a step that holds a new frame with the request in force after frames stopped for more than 50 ms or said nothing (a step that holds no new frame starts nothing). Later starts in the window are still measured; with none, the metric has no value, which is not a start step of zero. Every start is held against the wheel as the recording measured it at that step: its last car state sample at or before the step (never a later one), no older than 50 ms, a number, with the message and CAN valid. A start with no such measurement is not held against a wheel of zero: the scenario is INVALID in every mode. |
| `torque_cmd_peak` | Largest torque request. |

A channel a build never uses in the window has no request to measure, so its metrics have no value. No value
is not zero: it is never taken as meeting a limit.

| Metric | Meaning |
|---|---|
| `lat_active_lost_longest_s` | Longest time the recording was steering, the vehicle moving, and the build was not, between their own samples. |
| `curvature_abs_peak` | Largest desired curvature. |
| `accel_request_min`, `plan_accel_min` | Strongest braking the controller asked for and the planner planned, up to the driver's takeover. The controller's is the lowest of every request it made with the request in force, the ones between two steps of the comparison included: a limit on braking holds each of them. |
| `wire_accel_min` | Strongest braking delivered on the wire: the lowest of every frame sent with the request in force, between two steps as well. |
| `accel_request_departure_min`, `wire_accel_departure_min` | The same after the recorded rest or takeover (with neither, the whole window is approach, from its first moment, every sample of that moment included, to its end): the strongest braking asked for and delivered there with the request in force, at any step, between two steps, and after the window's last step up to its end. What comes after is what a build sends after the moment the truck came to rest or the driver took over, by its own samples and frames at their own times, and not after the step that first knows of that moment, which lies up to a step later: at rest from 3.001 s, a request made at 3.005 s and let go at 3.015 s is on no step after the one at 3.01 s and is a request of this part all the same. (One sent at the moment itself is the approach's last. What is sent between the moment and the step that first knows of it is held to the limits of both parts. Where the moment lies after the window's last step, no step knows of it, and what is sent between that step and the moment is the approach's: nothing a build sends in the window is in neither part.) No value when the window has nothing after it. Limits only, with no tolerance between builds: what differs after the stop is compared by the departure differences. |
| `long_active_lost_longest_s` | Longest time the recording had an acceleration request in force and the build had none, over the whole window, between their own frames. |
| `brake_onset_s`, `no_brake_onset` | When the braking that leads to the stop begins. |
| `brake_missing` | 1 when the recording braked for the stop and the build never did. |
| `required_decel_at_onset`, `required_decel_peak` | The constant deceleration needed to stop in the room left: the worst value before the build begins to brake, and the worst over the approach. |
| `onset_ttc_s` | Lowest time to collision before the build begins to brake. |
| `lead_gap_min_m`, `lead_contact` | Smallest gap to the vehicle ahead, down to where the build stands and for as long as the recorded truck does, and 1 when it reaches zero. |
| `lead_clearance_min_m` | The same gap less the gap that has to stay free (`min_stop_gap_m`). Below zero, the build is inside it. |
| `lead_select_s`, `lead_select_range_m`, `lead_present_share`, `lead_missing_after_select_s` | When and how far away the radar first reports a vehicle ahead, and how well it keeps it. |
| `angle_offset_deg_end`, `angle_offset_average_deg_end`, `steer_ratio_end`, `stiffness_factor_end` | The parameter learner's result at the end of the window. |

Frame by frame, candidate minus baseline: `wire_angle_diff_*` (median, mean, 95th percentile of the absolute
difference, and the median at speed on a straight), `wire_torque_diff_*` (the signed torque request, where
both builds use the torque channel), `wire_torque_sign_mismatch_share` (share of those frames where the two
requests are both above 5 wire units and point opposite ways), `wire_accel_diff_*` (the delivered
acceleration request), `curvature_diff_*`, `accel_request_diff_*`, `plan_accel_diff_*`,
`angle_channel_mismatch_share`, `torque_channel_mismatch_share`, `accel_channel_mismatch_share` (one build
has a request in force and the other has not), `lat_active_mismatch_share`, `long_active_mismatch_share`,
`lead_mismatch_share`, `lead_range_diff_p95abs`, `angle_offset_diff_end`. A replay held against its own recording is held to `lead_range_diff_p95abs` as well, wherever the two have a vehicle ahead at the same step: two replays that agree on a vehicle the recording has elsewhere do not stand for it.

The channel shares are taken over the frames where steering is wanted: a build has it active or the recording
had, and the truck moves. A channel in force outside those frames is on the wire all the same.
`angle_channel_unwanted_mismatch_s` and `torque_channel_unwanted_mismatch_s` count the seconds, anywhere else
in the window, in which one build has the channel in force and the other has not. Tolerance 0.05 s.

A metric either build has is compared. One that exists for one build only counts as moved. A comparison rests
on however many frames there are: a burst of a few frames is compared like a long stretch, and only a
comparison with no frame at all has no value.

**After the stop.** The stop metrics end at the recorded rest or the driver's takeover, and so do the
longitudinal comparisons above. What the builds do in the rest of the window (standing, and moving off again)
is compared separately under names with `departure` in them: `accel_request_departure_diff_*`,
`wire_accel_departure_diff_*`, `plan_accel_departure_diff_*`, `accel_channel_departure_mismatch_share` and
`long_active_departure_mismatch_share`, with the same tolerances.

### What counts as delivered

The car acts on frames, so the stop and activity metrics are worked out from the wire, not from the
controller's messages:

- A request is **in force** only while the on/off field of its frame holds the value the profile defines as
  on. A request that is sent with the field off is not a request.
- The **delivered** acceleration is the request in the frame while it is in force, and zero otherwise. It
  includes everything the car port does between the controller and the bus (holding at standstill, feed
  forward, clipping, zeroing when not allowed), so a port change that alters the frame is measured even when
  the controller's request is unchanged.
- **Steering wanted** means the build or the recording was steering and the vehicle was moving. A build that
  stops steering where the recording steered is therefore measured as a gap, and cannot pass because it no
  longer wants to steer. The same holds for the acceleration request.
- **Braking** is the delivered request at or below -0.5 m/s² for 0.25 s. Stretches less than a second apart
  are one braking. The onset is the start of the braking that holds into the stop. A short braking the build
  lets go of long before the stop is not the onset, and the time after it is judged like any other time
  without braking.
- **Takeover** is the driver braking for the stop, at any speed down to the one the truck is at rest below: a press in the last metre is the driver stopping the truck, and a press while it stands is not. The press is looked for in every sample of the car's state and not only in the one a step holds: a sample between two steps with the brake pressed while the truck moves counts for the step after it. A press is a takeover unless it is a blip: at most one
  second long, with the recorded system's request in force again afterwards for at least half a second before
  the vehicle comes to rest (the step it comes to rest at is not part of the half second). After a blip the approach is judged through to the stop. A longer press is the
  driver's braking even when the system comes back for the last metres. A `takeover_t` at a moment the recorded
  truck is at rest names no takeover, and the scenario is `INVALID`: the approach would end there, and the gap
  would not be followed for as long as the truck stands.

From the recording itself (what the vehicle did, driver included): lane position from the model's lane lines
where they are confident and the road is straight, steering wheel rate and reversals, whether the driver
braked, peak measured deceleration.

**Five seconds in the lane, without a break.** Where the truck sat in its lane is judged only where it sat
there for five seconds in one stretch (`lane_eligible_s` is the longest such stretch): assisted, at speed, the
wheel near straight, confident lane lines a lane apart, no blinker, no hand on the wheel, and the lane lines,
the car's state and the controller's message each valid. Seconds that only add up to five, with breaks between
them, are not that. A break is whatever the recording's own messages say, also between two steps: one message
that is not valid, or that says the driver signalled or steered, ends the stretch at its own moment though a
valid one follows before the next step and no step holds it. Every sample is asked, and not only the last of
its time: where a source has two samples of one time and the first says the blinker is on, it was on. The
stretch ends there, though every step and every moment between two steps holds the second sample, and a new
stretch begins at that same moment. With less than five seconds the lane limits are
not judged, and for the build that made the recording the scenario is `INVALID`. Once there are five seconds,
the offsets are taken over every step the truck sat in its lane at, the shorter stretches included. A window
holds what lies between its first and its last moment: one of 4.99 s does not hold five seconds.

**What each build reads of the recording.** The recording is one, but each build decodes it for itself, and
the two do not have to agree. The limits on the recording are held on what the build that made it reads of it
itself. Where the two builds read a limited value differently, the scenario is `INVALID` (neither read is the
gate's to prefer), and a limit that either read shows as missed is kept: see [The report](#the-report).

### Required deceleration

Room is measured in the recording: to the vehicle ahead when the vehicle does not stop in the window, otherwise
to the point where it came to rest (plus the gap it left, when known). A build that asks for what the
recording asked for gets the recorded approach back exactly. Where a build's request differs, its speed and
position are moved by that difference, carried for four seconds: past that the build would have been reacting
to a different situation from the recorded one, and its request on the recorded inputs says nothing more.
Differences under 0.1 m/s² are treated as replay noise. The difference is taken against the recording build's
own delivered request, read from the recorded frames, and exists only while that build had a request in
force. A build that has no request in force delivers zero there.

What a build asks for changes its speed and position from then on, and nothing before. A step is judged with
what the build's requests up to the step before had given it. A message of the radar, and a takeover that falls
between two steps, are judged at their own moment, with what the requests up to two steps before had given it:
the request after that had been in force for part of a step, and that part is not reckoned. Where the requests
since would make the build faster or further along, that counts instead. So nothing a build asks for after the
radar saw a vehicle, or after the driver took over, makes the approach to that moment better, and a later
request can still make it worse.

A build's position never goes backwards. What it gained on the recorded truck is dropped after four seconds
with the request that gained it, but only as far as the build still moves forward in that step. And once the
recorded truck has come to rest, ground a build covered before it last stood still is not dropped at all: a
build that creeps, stands, and creeps again starts the second creep where the first ended, however long after.
What a build is faster or slower by is one number. A request above the recorded one and one below it by as
much leave the build as fast as the recorded truck, in either order, from the moment the second has undone the
first: nothing is left of the two to drop four seconds later. So a build is faster than the recorded truck
only by a request above the recorded one in the last four seconds, and slower only by one below it that asks
for more than giving back what the build had gained; it gets
faster only in a step it asks for more in, and slower only in one it asks for less in; and when a difference is
four seconds old, dropping it only ever brings the build back towards the recorded speed. A build that brakes a
little harder and then eases off by as much just before a stop stands where the recorded truck stands, and is
not set rolling four seconds later by nothing it asked for; a creep that is over does not slow a later one.
A difference undoes the oldest of what is still carried the other way, so two differences cancel whenever the
second begins within four seconds of the first. What a truck that stands braked harder by is not kept: asking
for more afterwards sets it rolling. And ground covered stays covered: a build that eased off and then braked
by as much is as slow as the recorded truck again, further on by what it gained.
A build is never slower than the recorded truck by giving back speed it gained. What it was made faster by and
has not taken back is remembered when it is dropped after four seconds, and a request below the recorded one
takes that back first, the oldest first: only what is left of it undoes anything still carried or makes the
build slower. So it does not matter what the two requests look like or when the second begins: a build that
was 0.10 m/s faster and gives 0.10 m/s back is as fast as the recorded truck at the end of it, not slower for
four seconds and behind, whether it begins a step before the first is four seconds old, runs across that
moment, or comes a minute later. Nothing is remembered the other way: a build that braked harder and asks for
more once that is dropped is faster by all it asks for.

The required deceleration is not judged below 3 m/s: the formula has no meaning at walking pace. How fast the
truck was is what the car said last at the moment judged (the step, or the moment the radar sent its
message, one sent before the window included), and a moment the car gives no valid speed for makes the
scenario `INVALID`: it is not left out as if the truck had stood. The gap to
the vehicle ahead is followed at any speed, through the time the recorded truck stands, until it moves off
again. The gap a stop ends with counts: a recorded stop that ends inside the gap that has to stay free is out
of bounds for both builds, and so known unless strict. A build that lets go of the brake at walking pace, or
creeps while the recorded truck stands, is held to `lead_clearance_min_m` and `lead_contact` there.

The evaluation stops when the driver takes over. If the build had not begun to brake by then, the value at
takeover is the result.

## Verdicts

A scenario is `PASS`, `FAIL`, `INVALID` or `NOT RUN`. Validity is settled first, then two independent checks.
Under `--release` a scenario that would pass can still be **inconclusive**, which is `INVALID` as well: see
[Room that was only let go](#room-that-was-only-let-go).

**Valid.** A scenario is `INVALID` when it does not measure what its kind says. No declaration, known fault
or setting clears this, and it is the same with and without `--strict`:

- Replay output or recording that is not sound, for either build: a series the comparison needs is missing or
  empty; it starts more than 0.25 s after the window does or ends that much before it; it stops for more than
  0.5 s inside the window, or has no valid message for more than 0.5 s of it (from one valid message to the
  next, from the window's start to the first, or from the last to the window's end); a value in the window is not a finite number, a validity flag
  included, or the times are out of order; more
  than 1 % of the messages in the window are flagged not valid, or of the car state frames flagged CAN not
  valid; more than 1 % of the frames of a wire signal have a wrong length or checksum; an on/off field holds
  a value the profile does not define; a wire signal does something between two steps of the comparison
  that no step sees (it is switched on and off again, or off and on again, or a request in force lies
  outside the values of the frames in force around it by more than two builds may differ at their worst
  frames in this scenario (its own p95 tolerance for that signal, a quarter of it in a `control`; for acceleration the tolerance of the part of the window the frame is in, the approach up to the moment of the recorded rest or takeover or the departure after it, and the smaller of the two from that moment to the first step of the departure, which includes what is sent after the moment and before the step that first knows of it, and after the last step of a window whose approach ends on it), or has no frame in force that a step sees on either side; a frame before the window that the first
  step does not hold is not such a frame); a request is in force in a `sendcan` message its sender marked not
  valid (frames that are off in such messages count as messages not valid, like any series);
  the angle request is in force at the first step of the window, or at a step inside it that holds a new
  frame, and the step before shows nothing to tell a start from a request that goes on (see
  `angle_start_step_max`);
  a wire signal has no frame in the window and its last frame before the window is not plainly off (a
  request held from before the window would count as in force throughout, measured nowhere); the first sample the window starts on is more than 0.5 s older than the next one
  (a series that resumes just inside the window after a long gap); the recording has no steering frames; the recording has frames of a
  wire signal and the replay sent none; there is no wire profile.
- The two builds read the recording differently: anything the gate reads from it, which is the truck's
  speed, acceleration, wheel angle and rate, the driver's brake, hands and blinkers, whether steering and
  acceleration were engaged, the vehicle ahead, the lane lines, and the recorded wire frames (a DBC that
  scales them another way).
- What a limit reads from the recording is not a measurement, whichever build made the recording: the
  recorded radar for a stop behind a vehicle, and for a stop at a light or a sign unless the manifest gives
  the gap (`stop_gap_m`); the recorded lane lines for `lane_keep`, and with them the blinkers and the
  driver's hands on the wheel, which decide where the truck is held to its lane. They are held to the same
  rules as a replay output: complete, in order, live, finite, valid. A blinker or a hand the recording does
  not have is not one that was off. Nothing is worked out from lane lines, blinkers or hands that fail this,
  so no lane position is reported for them, met or missed.
- A series starts the window on a value that is none: the first steps of a window hold the last sample from
  before it, and that sample is held to the same rules as those inside (a number, and for a wire frame an
  on/off value the profile defines).
- `rest_t` or `takeover_t` contradicts the recording (see the manifest).
- A difference cannot be taken where both sides have the thing compared: both builds hold a vehicle ahead
  and the range of one is not a number, both have a request in force and one's value is not a number. Such
  frames are counted and named, never left out of the difference. An infinite value is no number here, like
  NaN: nothing is subtracted from it, two of them do not agree, and a speed made of one is not squared (the
  braking it would need is reported as infinite, which is no value). What the recording shows beyond a limit
  beside such a sample is still listed.
- A replay did not start in the recorded state (see [State from before the window](#state-from-before-the-window)).
- A limit of the kind cannot be worked out for the candidate, or a limit on the recording for the build that
  made it. A red light with no stop in the window, a stopped lead with no vehicle ahead, an approach that is
  entirely below 3 m/s, or one the recorded system never controlled, tests nothing.
- The replay of the build that made the recording does not reproduce the recording. Its activity, channels,
  wire requests, plan and lead are compared with the recorded ones, with the scenario's tolerances between
  builds as the limits (a quarter of the usual ones in a `control`). A replay that is further from its own recording than two builds may be from each other measures
  the replay and not the build.

Whether a limit applies is stated, never inferred from a missing value:

- A limit marked optional applies only when its metric exists: contact with a vehicle ahead at a light or a
  sign, where there may be none.
- A limit on the angle request applies when the recording or either build used the angle channel in the
  window. On a truck steered through the torque overlay only, it is shown as not applicable with that reason.
  When the recording steered by angle and the candidate has no angle request, it is not judged.
- A limit on the recording binds the build that made it, baseline or candidate. One that cannot be worked out
  (no recorded wheel rate, no confident lane lines) makes the scenario `INVALID` for either.
- Each comparison of a replay with its own recording names what the recording has to hold for it to apply (a
  channel that was in force, time after the stop). It is then `ok`, `off`, `not applicable` with the reason,
  or `not judged`. Not judged, and a recording that lacks the series to compare with, make the scenario
  `INVALID`.
- Whether something is in force at all (steering active, a steering channel, an acceleration request, before
  and after the stop) is compared as soon as the recording or its replay has it. A replay with a request in
  force where its recording had none is `off`, even though the request itself has nothing recorded to be
  compared with there. Only when neither side has it is the comparison not applicable.

**Changed.** A metric moved from the baseline by more than its tolerance. The built-in tolerances are in
`tools/rivpilot/gate/compare.py`. A move in either direction counts: an improvement nobody intended is still
an unexplained change. A metric that exists for one build only (one braked, the other never did) counts as
moved.

**Out of bounds.** Limits the candidate has to meet whatever the baseline did:

| Kind | Limit |
|---|---|
| every kind | neither steering channel off for more than 0.1 s while wanted, inside the angle limit; not steering, or no acceleration request in force, for at most 0.1 s where the recording had it. Each is the time between the samples that say so, not a number of steps: 101 ms are over the limit, whatever the baseline had and whatever is declared |
| `red_light`, `stop_sign` | braking begins while 2.5 m/s² still stops the vehicle; never more than 3 m/s² needed; the build brakes where the recording did; no contact with a vehicle ahead, when there is one |
| `stopped_lead` | braking begins with at least 4 s to collision; never more than 3 m/s² needed to keep a 3 m gap; the build brakes where the recording did; no contact; the 3 m gap stays free down to rest |
| `sharp_turn` | neither channel off for more than 0.2 s |
| `crawl` | angle request rate at most 180 deg/s, at most 3 reversals |
| `green_light` | no braking beyond 1 m/s², requested or delivered, anywhere in the window: up to the recorded rest or takeover, and in everything a build sends after that moment with a request in force, on a step or between two |

On the recording, for the build that made it: lane offset median at most 0.20 m and 95th percentile at most
0.40 m (`lane_keep`, over five seconds in the lane without a break); wheel rate at most 180 deg/s and at most 3
reversals (`crawl`); the driver did not have to brake and deceleration stayed within 3 m/s² (stops).

A limit the baseline misses as well is reported as **known** and does not fail the scenario, so the gate stays
usable while a known fault is open. `--strict` fails those too. A known miss stays known only while the
candidate is no further past the limit than the baseline, within the metric's tolerance. A candidate that
makes it worse fails, in every mode, whatever is declared.

A metric that cannot be worked out is shown as skipped in the comparison. A limit that cannot be worked out
is shown as not judged and makes the scenario `INVALID`. Neither is ever a pass.

### Declaring a change

A build that means to change behaviour says so, and the gate then lists the change instead of failing on it:

```
--declare sharp_turn:assist_off_*  --declare '*:lead_range_diff_p95abs'
```

A declaration names its scenarios and its metrics in so many words. `--declare` needs both parts, and an
entry in a file needs `kind` or `scenario` (one of them), `metric` and `reason`. A `kind` pattern is matched
against the kind only and a `scenario` pattern against the id only. Nothing is declared by leaving a part out:
such an entry is refused. To declare everything, write `*`.

A file given with `--declarations`:

```json
[{"kind": "sharp_turn", "metric": "torque_channel_*", "reason": "torque keeps steering past the angle limit"}]
```

Declarations clear the changed check only. They never clear a limit, a known miss made worse, or a scenario
that could not be judged.

A metric with a limit that has a value for the candidate and none for the baseline is a difference without a
baseline. In an ordinary run it is a change like any other, to declare or not. Under `--release` the scenario
is `INVALID`, declared or not: nothing shows the limit was held before, and a declaration does not stand in
for a baseline that was not measured. That holds for a limit marked optional as well: it applies wherever its
metric has a value, so with one for the candidate alone the release is `INVALID`, and with none for either
build it does not apply.

### A verdict to release on

A replay says something about the road only as far as it reproduces a recording, and that can be checked
only for a build that made the recording. The gate holds a build's replay against the recording when the
manifest names the recording's commit (`recorded_commit`) and that build is at it. For every other scenario
the two replays are compared with each other and with nothing real: two builds that are wrong in the same
way agree.

Each scenario's result says which it was (`fidelity_established`, and the reason when not; it is false as well where the build that made the recording was replayed and its replay is not shown to reproduce it): the manifest does
not say which build made the recording, neither build of the run made it, or the build at that commit has a
tree that is modified or could not be verified. The report counts these scenarios, and an ordinary run that has any opens with a warning that
it is not a verdict to release on.

`--release` makes the difference binding:

- both trees have to be git checkouts that were verified against their commit, with nothing modified, or
  the run is refused before anything is replayed. Verified means all the way down: nothing git can see
  differs from the commit, every submodule the commit records is checked out at exactly the commit recorded
  for it, the index records the same, and the same holds inside each submodule. A submodule that is not
  checked out leaves nothing to verify, and such a tree is not taken for its commit;
- a scenario is judged only when a verified, unmodified build of the run made its recording, and the manifest
  names that build by its whole commit hash. Part of a hash names whatever commit starts with it. Every
  other scenario is `INVALID`, whatever is declared and with or without `--strict`.

The same verification decides who counts as the build that made a recording everywhere else: for the
permission above, for the integral term, and for holding a replay against its recording.

A build at the recording's commit with a modified tree is still held against the recording in an ordinary
run, and its recorded limits still bind it. That is the stricter reading. It only cannot establish anything.

A pack in which most recordings were made by builds other than the two compared will be mostly `INVALID`
under `--release`. That is the pack's coverage, stated. Record the scenarios with the baseline or the
candidate, or compare a build with itself, to raise it.

### Room that was only let go

Two figures say how near a build comes to a vehicle it stops behind, and they are not the same thing:

- `lead_gap_min_m` is the **gap**: metres between the truck and the vehicle, at its smallest.
- `lead_clearance_min_m` is the **clearance**: what is over of that gap beyond the gap that has to stay free
  (`min_stop_gap_m`, 3 m unless a manifest or a scenario sets another). A gap of 3.139 m is a clearance of
  0.139 m with 3 m to stay free and of 1.139 m with 2 m. The limit a `stopped_lead` scenario is held to is on
  the clearance (at least 0), so what it asks of the gap moves with the setting.

Both are what a build's requests of the last four seconds make of the recorded stop (see
[Required deceleration](#required-deceleration) and the limit "Four seconds is as far as a difference is
followed" under [Limits](#limits)). Two things are let go when their four seconds are over, and both are ground
the build may be further along by than the figures have it:

- ground it had gained on the recorded truck while both were under way, which is taken off again;
- speed it was made faster by and never took back, which is no longer carried: the build is taken to be as
  fast as the recorded truck from there, where a truck that really is that much faster goes on gaining ground,
  moment after moment, until a request below the recorded one takes the speed back. It counts to the moment
  the hold ends at, not to the end of the step that moment lies in.

The figures stay what they are. They are compared with the baseline's, held to their limits and reported in
every run, with `--release` and without, and nothing else that is measured changes. But a gap that holds only
because that way forward was let go is not room shown to have been there, and a release is not cleared on it.
Under `--release` the candidate's gap is worked out once more with what was let go put back, and two things
are asked of it, each by itself:

- **Three metres of gap, whatever the scenario makes of the figure.** A gap that is 3 m or more by the figure
  has to be 3 m or more with what was let go put back. This is a gap in metres and it is fixed: no
  `min_stop_gap_m`, no limit on `lead_clearance_min_m` (lower, higher, without a least value, or optional) and
  nothing else a manifest or a scenario holds moves it. Nor does how the scenario classes the figure: a
  clearance that meets its limit, one that misses it, and one that misses it as the baseline does (a known
  miss) are asked the same. A scenario that keeps 3.25 m free makes a gap of 3.125 m a miss, and a known one
  where the baseline stands there too; the three metres with what was let go put back are asked for all the
  same.
- **The scenario's own limits, each where the figure meets it.** The clearance with what was let go put back
  has to meet the limit on the clearance too, and the gap with it put back a limit the scenario sets on
  `lead_gap_min_m` itself. A scenario may say that it wants more than three metres by keeping 3.25 m free, by
  asking for a clearance of a quarter of a metre, or by a limit of 3.25 m on the gap: each is held to. And
  the gap has to be 3 m or more with what was let go put back, also where the scenario asks for less than
  three metres and the figure is under them already.

Where either is missed, the scenario is inconclusive and its verdict is `INVALID`. The report says so, with the
gap and the clearance each by its name and the gap that has to stay free (`inconclusive` in `report.json`;
"Inconclusive for a release" in `report.md`). Further:

- That is so whatever is declared, and with or without `--strict`. A declaration explains a change; it does
  not show room.
- Exactly three metres holds, and exactly the scenario's limit. Where what was let go cannot be reckoned, the
  answer is not yes, and the scenario is inconclusive.
- Only the way forward is put back. What a build stayed behind by is let go after four seconds as well, and no
  more is credited for it here than the figures credit: a figure with what was let go is never larger than the
  figure itself. A build is never further forward, by a truck that keeps every difference for good and only
  never drives backwards, than this has it.
- Where nothing was let go at the smallest gap, there is nothing to put back: the figures are the metrics, and
  the scenario's limit has judged them. So a scenario that asks for less than three metres, with a build that
  let nothing go, passes a release on less than three metres of gap. It is the scenario's doing and shows in
  its bounds.
- **A gap that is under three metres by the figure itself is judged as in any run.** Where its clearance is
  missed, that is out of bounds, and nothing more is asked here. Where the baseline misses it as well and the
  candidate is no further past the limit, within the metric's tolerance, it is a known miss, which does not
  fail the scenario unless `--strict` (see [Verdicts](#verdicts)), with a release as
  without. What was let go is not put back into that comparison. So a build that the figures have as far in
  as the baseline, and that is further in by more than the tolerance only with what was let go put back,
  passes a release that is not strict, as a known miss. This is a limit of the rule, kept as it was; a
  release that must not rest on known misses is run with `--strict`.
- What fails by itself fails. A clearance that is missed on the figure and is not known, or is made worse on
  the figure, is out of bounds as in any run: that the build stayed behind earlier is not credited, there as
  here. A scenario with a change that was not declared, or a limit that is missed and fails it, stays `FAIL`;
  an inconclusive gap is listed beside that. `INVALID` for this reason is what an otherwise passing scenario
  is, and a known miss that does not fail the scenario is one of those.
- Without `--release` nothing is inconclusive. Such a run compares two builds and says what the figures say.

This can leave a release inconclusive on a build that had the room: one that was slower for a while, more than
four seconds before it was faster again by as much, is behind where the recorded truck was, and only the
second half counts here. That is the reading that leaves less room. It withholds a release; it fails nothing.

The rule is about the gap behind a vehicle in a scenario held to a clearance or to a gap (`stopped_lead`, or a
kind a manifest gives a limit on `lead_clearance_min_m` or `lead_gap_min_m`). A `red_light` or `stop_sign` scenario with a vehicle ahead is held to no contact
and to no clearance, with a release as without.

### One stop, wherever its window ends

A stop the system finished is the same stop in every window that holds it: the approach, the rest, and the
hold to the moment the recorded truck moves off. What is recorded after that moment is of no stop. So a window
that ends just after the moving off and one that goes on for seconds hold the same evidence of it, and a
release is cleared on that stop in both or in neither.

The figures alone do not promise that. A step of the comparison is 10 ms, and a moment lies where it lies. The
gap counts a moment at a step, with the worst of what a build had by the steps around it, and which steps those
are depends on where the window's last step lies (the two things left as they were, under
[What is measured](#what-is-measured)). The figure is on the careful side of the moment either way, by up to a
step of the build's travel. But what follows from it does not always follow it down: a gap under three metres
that the baseline has as well is a known miss and passes a release that is not strict, and a gap of three
metres with less than that once what was let go is put back does not
([Room that was only let go](#room-that-was-only-let-go)). So the smaller figure could pass where the larger
one is withheld.

Under `--release`, a scenario that this window's figures would pass is therefore asked again of every other
way the same stop is read. Nothing else changes: the figures, their comparison and every other verdict are what
they were.

- **By the times themselves.** A message of the radar sent after the window's last step has what the build had
  at that step and at the moment the hold ends, as it has in a window that goes on. A rest between two steps
  has the gap at the rest with what the build has at that moment, and the step after it has the room at that
  step with what the build has there. This is another reading only where a window has one of the two.
- **To the moving off.** The gap as the window measures it that ends at the moment the recorded truck moves
  off, where this window goes on after that.
- **At the moments.** Every step, every message of the radar, the rest and the moment the hold ends at, each
  with what the build has at that very moment and nothing of a step before or after it. The two readings
  above, like the figures, take the worst of what the build had around a moment; that is the careful side
  of the moment and no measurement of it. A build that is falling behind has a smaller gap by them than it
  had, and the smaller gap can be the known miss that passes where the gap it had is three metres that do
  not hold with what was let go put back. The gap the hold ends with is the room at that moment less what
  the build has there, worked out in that order wherever the window ends: the figures take the truck's
  creep off both in one window and not in another, which comes out a last digit apart.

Each reading is the same number in every window that holds the stop to the moving off: the first two to the
twelfth place, the stop at its moments to the last digit. Each is asked what the window's own figures are
asked of a gap, by the same rules and the same limits, for both builds: whether the build is at the vehicle
(`lead_contact`), the clearance and a limit on the gap, as a miss the baseline does not have, one further out
than the baseline's by more than the tolerance, or any miss under `--strict`; and the three metres and the
scenario's limits with what was let go put back. (The two ends of what the car's samples leave open are
asked across, the candidate at one and the baseline at the other: see below.) Refused in one reading, the
scenario is inconclusive and its
verdict is `INVALID`, whatever is declared and with or without `--strict`. The report gives the gap as the
window measures it, the gap by the other reading and what was missed there, under `inconclusive`, once for
each reading that refuses it.

With the radar's message at the rest showing 2.79 m, the build that gains 0.225 m, lets it go and is then
slower has 2.9988 m where the window ends 0.5 ms after the moving off, a miss the baseline has as well, and
3.0017 m where it goes on, with 2.7767 m once what was let go is put back. By the times the shorter window has
the 3.0017 m too: a release is withheld in both. The same build with nothing let go has 2.9988 m and 3.0017 m
as well; a release that is not strict passes in both windows, and under `--strict` the shorter one fails the
known miss and the longer one, which read to the moving off has that miss, is withheld.

The same build with the radar's one near message on a step, 2.79 m at 13.17 s, has 2.9988 m by the figure in
every window: the message is counted with what the build had a step before. At 13.17 s it was 0.2117 m behind
the recorded truck, the gap was 3.0017 m, and 2.7767 m with what was let go put back: a release is withheld in
every window. A build that was faster and is falling back, with the radar's message at the rest showing the
vehicle 0.030 m off, is 0.2 mm past the vehicle by the figure of the shorter window and fails; the longer
window's figure is 0.7 mm short of the vehicle, and read to the moving off it has the contact too: no release.

What this does and does not do:

- **Nothing is cleared by it.** It is asked only of what would pass, and it can only withhold. A release that
  a window's own figures refuse is refused as before, with the same verdict.
- **What fails by itself fails.** A scenario whose own figures fail it is `FAIL`, and another window of the
  same stop that is withheld for the same reason is `INVALID`: neither is a release, and the two verdicts
  are not made one. Under `--strict` that is the case for every known miss a shorter window measures.
- **A known miss that every reading has passes as before.** Where the gap is under three metres however the
  stop is read, and the baseline's is too, a release that is not strict passes in every window.
- **New evidence can change the verdict.** A window that ends while the truck still stands holds less of the
  hold than one that goes on: the truck may creep on, and the build with it. That is more of the stop, and
  what it shows counts. Only where a moment lies among the steps does not.
- **The other figures are not read again.** The time to the vehicle and the braking needed are judged at the
  steps, in a release as in any run, and so are all comparisons without `--release`: an ordinary run says
  what the window's figures say.
- **Readings that disagree are all kept.** The stop at its moments does not replace the careful ones: a
  contact, a miss or a crossing that any reading has withholds the release, also where the moment itself
  shows room.
- **Every message of the radar is followed to its own moment**, and so is the rest, wherever the truck moves
  off afterwards, in the same step or later. What a build has inside a step does not lie between what it
  has at the step's two ends: ground it stayed behind by four seconds before is given back as the step
  goes, and ground it gained is taken off. So no message is left out for what the build has around it. That
  is one projection for each message between two steps, for a release that would otherwise pass.
- **Whether the truck has come to rest by a moment is said by the moment's own time.** Once it has, ground a
  build covered before it last stood still is not taken off again. The step that stands for the rest is the
  first one at the rest or after it, and where the window ends before that step it is the last step there
  is, which begins before the rest. A moment in that step and before the rest is under way, as it is in a
  window that goes on; a moment after the rest, and the moment the hold ends at, are at rest.
- **What the car's samples leave open is read at both ends, each through the whole stop.** The car says in
  samples whether the truck moves. From its last sample before the rest to the rest nothing says when the
  truck came to rest. That is the last sample the car itself sent and vouches for: a step of the grid is no
  sample, and where the car sent nothing for a step or more the stretch is as long as that. When the truck
  came to rest decides what a build has from then on, at every moment through the hold to where it ends,
  because ground a build covered before it last stood still is taken off it only while the truck is under
  way. So the stop is read twice more, each as one history of the whole stop:
  - `at the moments, standing`: the truck stands from that last sample on. Every step and part of a step
    from then on is followed as at rest, and the step that sample lies in is under way up to it. Nothing
    is taken off that any time of rest would have left: the least room a build can have.
  - `at the moments, to the rest`: the truck is under way until the rest itself. The step the rest lies in
    is split there, also where the hold ends in that same step. The most room a build can have.

  For every time of rest between the two, a build has at every moment no less room than the first and no
  more than the second. Each is a reading of its own where it differs from the stop at its moments, for a
  stop the system finished.
- **The two builds are asked across the stretch, not at one time of rest each.** A candidate can be further in
  than the baseline by more than the tolerance for a time of rest between the two ends and for neither end.
  The candidate is asked at each of its two ends. A figure of its that misses a limit is held against the
  baseline wherever, from one of the baseline's two ends to the other, the baseline is nearest to what the
  limit allows. For a limit from below, and for whether the build is at the vehicle, that is the candidate
  standing from the last sample against the baseline under way until the rest; for a limit from above it
  is the other way round. The difference between the builds at any one time of rest is no more than that.
  A limit from both sides is not two limits asked one at a time: a baseline under it at one end and over it
  at the other meets it for a time of rest between, so its two misses are no miss that a candidate's can
  be passed by, and the release is withheld. Where the baseline's two ends do not reach into what the limit
  allows, the candidate is further out by what it is outside less the least the baseline is. A release
  that would pass and is refused by this is `INVALID`, and its reason names both ends. This asks more than
  any one time of rest does: a stop can be withheld where no single time of rest has the candidate over the
  tolerance, by as much as the baseline's own two ends are apart.
- **Two builds followed from the same things are not set against each other.** Where both ask for the same
  beyond the recorded request at every step up to the one the hold ends in, less the 0.1 m/s2 that is no
  difference, one has at every moment what the other has whenever the truck came to rest. Less than the
  0.1 m/s2 is no difference whichever way it is less. What a build asks for after the hold has ended is no
  part of this, so the two builds are the same pair in a window that ends there and in one that goes on.
  The baseline is
  then read at the candidate's end, so a build is never further out than itself, with any tolerance and
  with none. Only that comparison is left out. What is asked of the candidate alone is asked at both ends
  as before: its own limits, and its gap with what was let go put back. A gap of three metres and more
  with the truck under way until the rest, and less with what was let go put back, is not cleared.
- **A limit is asked wherever, from one end to the other, the candidate meets it.** The two ends are two
  figures of one stretch: for some time of rest the candidate has each figure from the one to the other. A
  gap that meets its limit has to meet it with what was let go put back as well, and leave three metres,
  and that holds for every figure of the stretch that the limit allows, not for the two ends only. An end
  can miss where a time of rest between the two does not: under a limit from both sides at one end and over
  it at the other, or over a limit from above at one end only. Each such miss can be one the baseline has,
  and passes as known. And an end can meet its limit with nothing let go, which is its own figure put back
  and is asked nothing more, where every later time of rest has something let go. So what was let go put
  back, as either end has it, is asked for all of the stretch that the limit allows, less only an end
  with nothing let go: it has to meet the limit and leave three metres, or the release is `INVALID`. The
  limit's two edges and whether an end meets or misses come into it only as where that part of the stretch
  begins and stops. One figure with nothing let go, and no other that the limit allows, stays what it was.
  This is asked of the candidate alone, whatever the baseline has and whether or not the two builds are
  followed from the same things, so the same build twice is withheld by it too. Where an end that the
  limit allows has something let go, its own reading asks the same and says it; and a figure outside the
  limit whenever the truck came to rest is a miss throughout. With the limits as they are (three metres
  to stay free) nothing comes of this that the ends do not say: a gap that meets them is three metres, and
  the end with the most room asks that of it.
- **What was let go, put back, is one figure in every reading.** What is taken off a build and what is let go
  of its way are the same ground, so the gap with it put back does not depend on when the truck came to
  rest. The two ends take it from the stop at its moments, to the bit, and exactly three metres is three
  metres in all of them.
- **A part of a step is travelled forward and never back.** How far a build moves in the part of a step
  before the truck is taken as standing is worked out from that part alone: stretch by stretch at the
  speed the car said last, each from its own length, none below zero. It is not a difference of what the
  truck has travelled in all, which after tens of metres is off by more than a few nanoseconds of travel
  come to.
- **A stop the driver took over** has its gap at the takeover, which is in the window by itself, and is read
  one way.

## The report

`report.md` has the verdict, counts per kind (passed, failed, could not be judged, not run), the metrics that
moved and in how many scenarios, one line per scenario with the reason, and the numbers behind every scenario
that did not pass. A limit the truck missed in the recording, for the build that made it, is listed and counted
on its own and stays in the report whatever becomes of the replay, including when the scenario could not be
judged. It is taken from what the build that made the recording read of it. Where the two builds read the
recording differently, a miss that either read shows is kept and labelled: the line says that the reads differ
and what each build reads, and in `report.json` the entry has `conflict`, both values under `read`, and under
`read_by` the build whose read shows the miss. The other build's read does not take the miss away, whichever of
the two is the newer, and neither does the scenario being `INVALID` or `NOT RUN`. The overall verdict is
`NOT RUN` when a scenario was not replayed, else `INVALID` when one could not be judged or is inconclusive for
a release, else `FAIL` when one failed. A scenario that is inconclusive for a release says why under
`inconclusive`, also where it fails for another reason and its verdict is `FAIL`. For a scenario recorded by one of the two builds it also shows how closely that build's replay
reproduces its own recording, which is the measure of how far the replay can be trusted there.

A scenario that was not replayed keeps this too, when a worker read the recording: what the truck did on the
road does not depend on the replay. Every output there is of the scenario is read for it, not the first one
alone. Where only one build has an output, that read stands for the recording, and a miss taken from the other
build's output than the one that made the recording says so (`read_by`). A worker keeps the recording's side by
itself before it replays anything, so this also holds when both replays fail after that. It holds as well when
a replay is not taken for another reason: its output cannot be opened, though its digest is the one its result
names, or the build's tree changed while its worker ran. What that worker kept of the recording is still what
its build read of the road. The miss it shows is kept, the other build's read does not stand in for it, and
where the two builds read the recording differently both reads are shown, as in a run that was judged. An
output that does not open as an archive of arrays is refused as soon as the worker is done (`the replay output
could not be read`), so it is never kept; and a kept one that does not open is not taken again with `--reuse`,
where no worker would read the road for it: its build is replayed. That goes for whatever the bytes are: one
array by itself, an archive that holds text or anything else that is not an array of numbers, one cut short.
It goes as well for an archive that opens and is not what a worker writes, which is series of numbers: one
with no arrays in it or none that holds a value, a number by itself or a table where a row of numbers belongs,
an array of anything but numbers or flags (text, dates, and durations, which the array library counts among
its whole numbers),
a column that is not as long as the times of its series, a word about the output (which signals the car's
profile has) with no value. What the numbers are is not asked there: a series with no message, a missing
column, a value that is no number are findings of the comparison (`INVALID`). The one check is made wherever an
output is taken: when the worker is done, before its result is kept; of a kept result a later run finds; when
the two outputs are compared; and of what a worker kept of the recording by itself. And should the comparison
fail on an output all the same, in a way nobody has thought of, the scenario is NOT RUN with that failure
named, the run goes on to its report, and what each worker read of the road is reported.
None of them is an error of the run. Nor is a result that cannot be written where results are kept, on a full
disk for one: the replay is not taken (`the replay's result could not be written where results are kept`),
neither half of the pair stays, the scenario is NOT RUN, and what the worker read of the road is reported. A
replay whose directory cannot be made at all has no worker and no read of the road; the scenario is NOT RUN on
what the other build read. The
recording's side is taken only from a worker that said it read the recording to its end. With it the worker
leaves a receipt, written in one step, that names the run, the kept file and the recording bytes: a worker that
is killed while it replays writes no result, and the receipt is what vouches for what it kept. What a failed
worker kept is taken on the same terms as a result (it is this run's, whole, and of the recording bytes the run
knows) and is never kept for a later run. A receipt counts only when the worker left no result at all: it is
not a second word where a result does not vouch for the file.

Each scenario's result names the recording bytes that were replayed (`recording_sha256`, one digest per
segment, as the workers read them).

The two files are put in place one after the other under a lock (`.report.lock` in the output directory),
each whole, and `report.md` ends with the digest of the `report.json` of its run. Two runs that write to one
directory therefore do not interleave. The pair is not replaced in one step, though: a run that is killed
between the two files leaves the new `report.json` beside the old `report.md`. That cannot be prevented, and
it can be seen:

```
tools/rivpilot/gate/run.py --check-report /path/to/report-dir
```

says whether `report.md` names the `report.json` beside it and is the text that file is written out as, and
exits `2` when not. The check writes nothing: it takes the lock a run left there to read under, makes none
where there is none, and follows no link under the lock's name or under the name of either file: the pair is
the two files in that directory. `report.md` is produced from the bytes of `report.json` and nothing else, so the check
writes it again and compares: a text edited after the run, or cut short, is found. What the check does not
show is that `report.json` itself is what a run wrote. Nothing signs it, and someone who changes it and
writes the matching text gets a pair that passes. Check before relying on a report directory that a run may
have been interrupted in. The next whole run repairs the pair.

The manifest digest in the report names what the run was judged on: the scenarios that ran, each with its
window, moments, device parameters and its own limits and tolerances, and the limits, recorded limits,
tolerances and defaults the manifest sets for all of them. Two reports with the same digest were held to the
same rules on the same scenarios. The parameters are in the digest by value and appear nowhere else.

`report.json` holds every metric of every scenario. Everything that may differ between two identical runs
(times, durations) is under the `run` key; the rest is the same from run to run for the same inputs.

The report opens with a warning when the candidate changes code the gate does not replay, when the two trees
cannot be compared for that (a tree that is not a git checkout), and when a build has no identity for reuse.

Worker logs, error messages and the report never carry the vehicle identification number. What a worker and
its processes print is filtered line by line before it reaches the disk, so no raw output exists at any
time, also when a run is interrupted. Every text in the report is filtered as well: labels, notes, the
manifest name, scenario ids, reasons, errors. So is every text in a replay's result, and whatever a worker
keeps of a failure. Anything shaped like an identification number is replaced: 17 letters and digits without
I, O and Q and with at least one letter, in upper or lower case, standing between anything that is not a
letter or a digit (a space, an underscore, a hyphen, a slash). The number in the recording is replaced
wherever the worker itself writes, in any case. The worker also tells the runner that number, on a line of
its output that is never written anywhere, and from then on the runner takes it out of logs, results, errors
and the report wherever it stands, also run together with other letters or digits, where its shape does not
give it away.

Until a worker has said that, the number is not known and cannot be looked for by value. The same holds
when a worker has read the car and the recording gives no number for it: there is nothing to look for, so
what is written stays as careful as before, in the worker's own result too. What is written
about a recording meanwhile is written without any unbroken run of 17 or more letters and digits that has a
digit in it, whatever it is: `[withheld]`. That covers the lines a worker prints before it has read the
car, everything a worker keeps or reports when it fails before that, and, when no worker of the run could
read the car of some recording, the whole report and what is kept of those replays; the report then opens
with a warning. A recording counts as one no worker has read from before the first replay is scheduled until
a worker of the run says it has, so a run whose replays never get as far as a worker (a replay's directory
that cannot be made, a full disk) writes its report with the same care: the scenario is NOT RUN, the warning
is there, and a number run together with other text in a label or in the manifest's name is not in the
report. Two kinds of run stay: a word without a digit, and a run of nothing but digits and the
lower-case letters a to f, which is how the gate writes commits and digests. A scenario whose id holds one gets a directory named without
it, with a short digest that keeps two such scenarios apart. A directory is named before any worker has read
the car, and has to have the same name in every run, so there a number run together with other text cannot
be looked for by value: a scenario id with an unbroken run of 17 or more letters and digits names its
directory by a digest alone (`scenario-…`).

Not filtered: what the gate prints to the terminal, and the paths you give it (`--out`, `--work`, the
recordings). The job file a worker reads holds the label and the id as given, and the device parameters. It is written as a new file only its owner reads: whatever had its name is taken away first, and nothing is written to or through it. It
is private to the user, sits in the run's own directory and is removed when the replay ends.

## Limits

- **A host without the sandbox replays nothing.** Linux with `bwrap` and unprivileged user namespaces is
  needed. Some hosted runners and containers refuse user namespaces; macOS has no `bwrap`. There the gate
  reports every scenario NOT RUN and says why.
- **What a replay holds is looked at, not metered.** It is read four times a second and at its end. A replay
  that came near a limit and freed it again between two looks is not noticed, unless the build itself failed on
  being refused. The limits are several times the most seen on one car's recordings on one host.
- **The sandbox is not a security boundary.** It keeps a replay's shared memory and processes to itself. The
  worker still reads and writes the host's files as the user, apart from `/dev/shm` and `/tmp`. A build keeps a
  few empty directories under the home directory while it replays and removes them at its end: a replay that is
  killed, by the timeout or with the gate, leaves those behind.
- **The model is not run.** Model outputs come from the recording, so a change to the model, to the code that
  feeds it or to how its outputs are post-processed is not tested. The report warns when the candidate touches
  that code. Running the model on recorded video is a later phase.
- **Open loop.** The vehicle in the recording does not react to the replayed build. A request that differs is
  visible; where the vehicle would have ended up because of it is not. Lane position, the steering rack's
  response and anything else that needs the loop closed are only known for the build that made the recording.
- **The rack's replies are the recording's.** If a build asks for torque where the recording steered by angle,
  the rack in the recording never confirms torque, and the car port reacts to that as it would to a rack that
  refuses. Read channel differences in such windows with that in mind.
- **Engagement comes from the recording.** `selfdrived` is not replayed, so changes to engagement, alerts and
  events are not tested.
- **Set speed.** `carState` comes from the recording, including the set speed, because the car port's
  set-speed logic depends on button presses from before the window.
- **Safety firmware is not modelled.** Frames the recording shows as refused are replayed as refused; whether
  the safety firmware would accept a different request is not checked.
- **Recordings without the frames a kind needs.** A recording made with the car's own cruise control has no
  acceleration frames from the system, so a stop scenario on it cannot be judged and is `INVALID`. Such a
  recording can still be a `control` or steering scenario.
- **The rest of a truncated recording is not guessed.** A window that runs past the end of its recording is
  `INVALID`, by however little: each worker says what the recording it was given holds, from its first message
  to its last, and the runner holds the window against that, to the nanosecond, for a fresh result and a kept
  one alike. A series may still end up to 0.25 s before a window does, which is about how often a source
  speaks; it is not a licence to judge a window the recording does not reach on values held from before it
  ended. A kept result that does not say what its recording holds is replayed again. Fix the window in the
  manifest.
- **Build outputs are not part of a build's identity.** See [Reuse](#reuse).
- **A replay does not always reproduce its recording.** Where it does not, the scenario is `INVALID` and says
  which comparison is off. Causes found in separate diagnostics and not fixed here: speed history from the
  camera before the window, the steering torque duration and torsion logic, and the order in which a driver
  override clears. Each needs state from before the window or the timing of the live system. The limits are
  not widened for them.
- **Two different builds start from the integral term of their own run-in**, which is open loop and is not
  the term either had on the road. The replay of the build that made the recording can therefore miss its
  own recording in the longitudinal request; such a scenario is `INVALID` and says so. The recorded term is
  used only when a build is compared with itself, which measures the replay and no change.
- **The integral seed is an initial condition, not a correction.** After it the replayed integrator sums the
  error between its own plan and the recorded acceleration, which the replayed request never changes. A
  build whose plan differs from the recording for long will show a growing integral term that the road would
  have corrected. That is a difference the gate reports, and it is the open loop, not the build.
- **Results are timed by the engine, not measured.** A result is stamped with the processing time the engine
  assumes for its process, a few milliseconds. The real time a process took on the road is not replayed.
- **Standing still is open loop too.** A build that asks for less braking than the recording while the
  recorded truck stands is modelled as rolling, for up to four seconds. That is the safe reading, and it can
  fail a build whose only change is a weaker hold at standstill. A build that keeps rolling is ahead by what it
  rolled in the last four seconds, and no more; one that has stood still since is where it stood.
- **Four seconds is as far as a difference is followed.** That holds for speed and for ground gained while
  the truck moves. A build that was faster and then slower by as much is as fast as the recorded truck and
  ahead of it by what it gained; four seconds after it gained it, under way, it is taken level with the
  recorded truck again, as a build that stayed faster would be. Only ground gained in the four seconds before
  the recorded stop, or while the truck stands, is kept for as long as the truck stands. What a build stayed
  behind by is dropped after four seconds as well: that takes it level with the recorded truck, never ahead of
  it, and is the safe reading. Harder braking is undone only by a request for more that begins within four
  seconds of it: one that begins later, or runs on past those four seconds, finds the braking dropped, in part
  or in whole, and counts by itself for what is left, for four seconds. A build that braked 0.10 m/s off and
  put 0.10 m/s back on over the second in which the braking is dropped is taken to be 0.05 m/s faster than the
  recorded truck for four seconds, though it never was. That errs towards less room. The other way round
  nothing of the kind is left: a request below the recorded one first takes back what the build had gained,
  dropped or not (see [Required deceleration](#required-deceleration)). What is not taken back that way is the
  ground: a build that was faster for a while, more than four seconds before the stop, is taken level with the
  recorded truck though a truck that kept every difference would be further on by all it gained. The figures
  are left as they are for that. A release does not rest on them where it matters: a gap behind a vehicle that
  is three metres, or what the scenario asks for beyond that, only without the way forward that was let go is
  inconclusive under `--release` (see
  [Room that was only let go](#room-that-was-only-let-go)). One thing that leaves open: a gap that is under
  three metres by the figure already, missed by the baseline as well, is a known miss on the figures alone, and
  what was let go is not put back to ask whether the candidate is further in than the baseline. Only
  `--strict` refuses that.
- **Part of a step is not reckoned.** A request that had been in force for less than a step when the radar saw
  a vehicle, or the driver took over, is counted as not yet in force where it would help the build, and as in
  force for the whole step where it would not.
- **Identification numbers are recognised by shape, and by value once a worker has read the recording.**
  Until a worker has named the car's number, text of the standard 17 characters standing on its own is
  replaced, and so is every longer run of letters and digits that could hold one. That costs other long
  names in a failed worker's log. A number split by other characters is not recognised either way. A number
  written in lower case with no letter after f, run together with other such text, would pass for a digest.
  Once the run knows the car's number, a number of another car run together with other text is not known
  to anyone and is not replaced. A directory name is cleared by shape only, with the rule above for long
  runs of letters and digits; a scenario id that hides a number in a shorter or broken run is not caught
  there.
- **A port that takes the permission back while its readers fill cannot be judged**, unless it is the build
  that made the recording. In those first cycles the port cannot tell a lost signal from a reader that has
  not seen its message yet, and neither can the gate. Giving the permission back would erase a real
  revocation; leaving it away would test a drive without steering. Such a scenario is `INVALID`. This costs
  coverage wherever the port's readers fill in an unlucky order, and the count is in the report.
- **For the build that made the recording, the recording stands in for the port's own judgement in those
  first cycles.** The permission is given back to it on its first complete bus because the recording shows
  the same code held it at that moment on the same frames. That holds for the code and the frames. It would
  not hold for a port whose decision depends on something other than the frames it reads.
- **The permission is given on a sample up to 50 ms old.** The recording says whether it is on at its own
  rate, not in every cycle of the port. A permission switched off and on again between two samples is not
  in the recording at all. A port whose bus is complete before the recording's first sample cannot be
  judged: the scenario is `INVALID`.
- **The end of a window that is not a whole number of steps long.** Up to 10 ms of the window lie after the
  last step of the comparison. Wire frames there are held against the last frame a step saw: a switch among
  them, or a request outside that frame's by more than two builds may differ by, makes the scenario
  `INVALID`. A signal whose first frame ever lies there has no frame before it: until it came nothing was on
  the bus, so a frame in force there is a switch no step saw, and the scenario is `INVALID` as well. Whatever
  else changes in that last stretch (speed, the plan) is measured at no step.
- **A request rate needs the frames.** Frames at 20 Hz or more, and up to four frames in a row missing at
  100 Hz, carry a rate. A longer gap while the angle request is in force leaves the window without a rate
  and without reversals, wherever in the window the gap is: `INVALID` for a `crawl`, and not compared in the
  other kinds. This is checked for the angle request rate only. Other metrics still read a frame that is
  held, within what a series may miss at the edges of a window (0.25 s) and inside it (0.5 s).
- **A window shorter than 0.2 s has no steering rate**, and one of exactly 0.2 s has a rate and no reversals
  to count. A `crawl` scenario that short is `INVALID`.
- **The recording is read for the permission over its first 0.25 s only.** A port that needs longer than that
  of log time to get a complete bus cannot be judged, whatever the recording shows later.
- **Fidelity is known only for recordings a build of the run made.** See
  [A verdict to release on](#a-verdict-to-release-on).
- **What a wire signal does between two steps of the comparison** makes the scenario `INVALID` when no step
  sees it: a switch there and back, or a request outside those around it. It is reported and not judged. A
  request between two steps that stays within what two builds may differ by at their worst frames is taken
  as a frame like its neighbours and is not compared by itself. Only frames in force count as neighbours: the
  field of a frame that is off is no request. So where a request is switched on between two steps and its
  first frame is further from the first frame a step sees than that, the scenario is not judged. A port that
  ramps its request quickly as it starts, in a recording whose frames do not fall evenly on the steps, loses
  scenarios to this.
- **The rest the manifest names is one rest.** A window with two stops is judged on the one `rest_t` names.
  What the driver does after it belongs to no stop the scenario tests.
- **Two runs that write one report.** Runs that share `--work` are kept apart. Two that share `--out` write
  the same `report.json` and `report.md`, and the later pair stays. A program that reads the two files
  while a run writes can get one of each run unless it takes the same lock, and a run killed between the
  two files leaves one of each; `--check-report` shows both.
- **A recording behind a URL** has no digest the runner could take beforehand. The two builds still have to
  have read the same bytes.
- **Recordings from much older builds** replay through today's processes, but the further apart the builds,
  the less a difference says about either. Prefer recordings made by the baseline or a recent build.

## Tests

```
python tools/test_runner.py tools/rivpilot
```

The tests use synthetic signals and a stand-in replay worker. No recording is needed. Each way a scenario
used to pass without being tested has a test that builds it and checks the verdict in every mode: plain,
strict, and each with everything declared.

What is counted in time has tests that move an event between the steps, a millisecond at a time: an outage of
101 ms and one of 100 ms at five phases, on each of the three limits, against a clean baseline and one with a
shorter outage, with everything declared; five seconds in the lane with one message between two steps that is
not valid or says the driver steered, for each source and flag; a creep that starts 5 ms after a step; a
request made after the rest and gone before the second step, for each channel, with the rest and the request
at a dozen phases; a stop the driver took over before the rest, judged in a window that ends before the rest
and in one that holds it. The read of the recording is tested with two builds that decode it differently, in
both orders, with either build as the one that made it, through a whole run that ends `INVALID` and through
ones that end `NOT RUN`. And a run under umask 022 is checked file by file and directory by directory, with
directories and files that were there before it.

Each of these has tests that fail on the gate as it was before: a request sent between the window's last step
and a takeover or rest after it, with the window's end, the moment and the request at different phases; a
vehicle the radar saw once, with a slower sample of the car after the takeover, at eight phases, and the same
with the slower sample before the radar's message, which is not judged; a truck that stands for part of each
step while a build brakes harder, with a second creep that takes it into the gap, and a check that no step
takes a build backwards; two samples of one time, the first of which breaks the lane, for each source and flag,
on a step and between two; an outage with a sample that gives no speed in the middle of it; a command no step
sees, sent after the rest and before the step that first knows of it; an output that cannot be opened and a
tree that changes while its replay runs, for either build or both, with either build as the one that made the
recording and with the two reading it alike or differently; an output that does not open, left kept by an
earlier run and asked for again with `--reuse`; outputs that open and are not series of numbers, of each kind,
for either build or both, fresh and found kept; a comparison that fails on an output; and a worker that says it read part of its recording, or says
nothing of it.

The replay harness has tests of its own, on stand-ins that step the way the engine and the build do: each
cycle gets the newest result made by then and none from after it, at even, uneven and equal times, with
nothing lost or doubled; the integral seed is given once, before the build's step of the recorded cycle only,
refused on stale, missing, invalid or unfit evidence, and followed by the build's own gain, limits and
resets; the steering start is applied once and never after a fault, hands on the wheel, an override, a
pause or steering switched off, in whichever cycle before it they happen; the permission is taken only from
evidence that holds through the whole start, given at most once, before the port's step and only on a sample
the recording has by then, and never given again to a port that took it back, unless that port is the build
that made the recording and the recording shows the permission at that moment. Each
has negative controls in which the build decides otherwise in the very cycle the state is given (it
revokes, resets, lowers its limit, faults or pauses), on stand-ins and on this tree's own controller, and
the build's decision has to be what comes out.

The sandbox is tested twice. On disk only: how it is asked for, what counts as a receipt, and that no worker
is started when `bwrap` is missing, fails, or isolates nothing. And with the real sandbox and the stand-in
worker, which writes only where a sandbox gave it a place of its own: a replay sees empty places with the
limits asked for and no process but its own, concurrent ones do not see each other, nothing reaches the host's
`/dev/shm` or `/tmp`, a replay that filled a place or held nearly all of it for a while is NOT RUN, and a
process that left the worker's session is gone after a normal end, a crash, a timeout, an interrupt, a
termination and a kill of the gate itself. These are skipped on a host
that cannot make the sandbox.

What a release makes of room that was only let go has tests on one stop behind a standing vehicle, in all eight
modes (plain or strict, a release or not, nothing or everything declared): a build that gained ground more
than four seconds before the stop and passes on the figure is inconclusive for a release and passes without
one; a build faster for good that the figure has forgotten likewise; the stop as recorded, a build that only
braked harder, and one with room to spare for what was let go pass for a release; a clearance missed on the
figure fails in all eight and is not made inconclusive, as does the chain of slower, given back, harder and a
roll; a scenario that fails for another reason stays a failure with the gap said beside it. Every metric, limit
and list of each scenario is the same with a release as without. Over forty mixes of differences, a build with
what was let go put back is never slower than a truck that keeps every difference for good, and never behind
it.

The three metres have tests of their own. Seven limits and settings a manifest may hold that ask for less (a
limit of -1 m, one with no least value, an optional one, 2.9 m, 2 m or nothing to stay free, and less to stay
free with a limit below that), set by the scenario and by the manifest: each passes without a release and none
clears one. A scenario that asks for less and a build that let nothing go pass on the figure, as stated above.
On a stop whose gap is the fixture's by construction, to the bit, with a gain whose ground is known in closed
form: exactly three metres with it put back is cleared, one nanometre less is not, under each of those seven as
well. The comparison with the two figures handed to it: three metres and the largest number below, a limit that
asks for more at exactly what it asks for, and figures that are no numbers. A scenario that asks for more than
three metres is held to that.

That the three metres do not depend on how the figure is classed has a test over eight such stops (both builds
at the same gap, from 2.2 m to 3.5 m, three metres with the gain put back and a nanometre under among them),
the candidate with the gain or without, five limits and settings (as it is, two that ask for more, two for
less) and all eight modes, with the verdicts reckoned from the gaps alone: a known miss whose gap is three
metres or more and under them with the gain put back is inconclusive for a release as a pass would be, one
that stays at three metres is not, one with nothing let go is not, and strict fails each of them. A gap under
three metres by the figure that both builds miss stays a known miss with whatever was let go, which is the
limit stated above, and a miss the candidate alone has, or makes worse, fails in every mode. And speed no
longer carried is counted to the moment the hold ends at, with the window's steps on the car's samples and
between them.

A limit on the gap itself has a test beside those on the clearance: 3.300 m by the figure and 3.075 m with the
gain put back is inconclusive for a release under 3.25 m to stay free, a clearance of a quarter of a metre and
3.25 m of gap alike, and passes without one; exactly the limit with the gain put back clears and a nanometre
under does not; a limit on the gap under three metres does not take a release under them.

A stop behind a vehicle that the driver took over has tests with the distance to where the truck stood named
and not: where the radar has lost the vehicle before the takeover it is `INVALID` in all eight modes with
either, for the recording build and for one half a metre further on, and where the radar holds the vehicle
that build fails on the clearance by the radar's range at the takeover. What a step holds in the comparison of
two outputs, and of a replay with its recording, is tested on the planner and on the radar at 20 Hz: a
difference over ten messages that a message not valid follows stands for 55 steps of 1001 and not 50, the
95th percentile is the difference itself, the replay does not reproduce its recording and a second build is a
changed one; the radar's message in force at the moment of rest still has to be valid. And a press of the
brake that is on by the valid sample before the window, with the sample at the window's start not valid, is the
takeover it is with that sample valid or missing; where the sample that is not valid says the press had ended,
when it ended is not known; a sample that is not valid begins no press.

The gap at a takeover is tested with the radar at 10 Hz, its last message 50 ms before the takeover: a build
that asks for 0.36 m/s² more has 2.98471 m left with the distance named and without, and fails on the
clearance in all eight modes; over seven builds, both radar rates and takeovers on a step and between two,
the gap by the figure and the gap with what was let go are the same with the distance named and without;
and a build with 3.2167 m by the figure and 2.9917 m with what was let go put back is cleared for no
release with either. The ranges the steps hold between two messages are tested with 3.455 m at 12.45 s and
3.600 m at 12.55 s: a build with 3.2132 m by the figure and 2.9882 m with what was let go put back at the
step of 12.54 s is cleared for no release with the distance named or without, the same build with both
ranges 0.225 m less fails on the clearance in all eight modes with either, and over ranges that dip and
come back, messages at four parts of a period, takeovers on a step and between two and five builds, the two
gaps and what a gap decides are the same with the distance named and without; the braking needed and the
time to the vehicle with the distance named are what they were. What the manifest names besides is tested
against a reference the tests work out from the radar's own messages (every valid message at its own
moment, the range each step before the takeover holds, the range in force at the takeover, each less what
the build had travelled by then): with `stop_gap_m`, `distance_at_takeover_m`, both or neither, a rest later
in the window or none, takeovers on a step, between two and after the window's last step, and ranges that
dip and come back, the gap by the figure and the gap with what was let go put back are the reference's in
over a hundred combinations, on every side of the three metres; a range that leaves exactly three metres
clears a release and a nanometre less does not, by the figure and with what was let go; the braking figures
of all eight combinations and the gap of a stop the system finished are what they were. The room the manifest
names at a takeover is tested with the radar 5 m further off, over takeovers on a step, between two, just
after one and after the window's last, windows that end before, at and after the step that follows, and
steps half a step off the car's samples: the gap is exactly the sum the manifest names (0.1 m and 2.9 m are
3.0 m and pass in all eight modes; a distance the last digit short, or 2.9 m the last digit short, is under
3.0 m and fails a strict comparison); a takeover at 12.549 s with 0.0825 m left has 4.000255 s to the point
by a sum worked out in the test, whether the window ends at 12.5495 s, 12.55 s or later, and the same
distance named at 12.54 s has 3.9997375 s and fails as it did; 0.225 m let go leave 3.2 m by the figure and
2.975 m put back in every timing, with a release at exactly 3.0 m put back and none at the last digit less;
builds that ask for more or less from 11 s have the gap of a reference worked out in the test, on every
side of the three metres; and the braking figures are those of before, the takeover after the window's last
step apart. A takeover before a rest the manifest names the gap at is tested the same way, the radar 5 m
further off, over seven places of the takeover in and around a step (on it, 1 ms, 5 ms, 9 ms and 9.9 ms
after it, on the next and 5 ms after that) and windows that end at the rest, 5 ms after it and later, and
with steps half a step off: the gap is the gap named and what the truck still travels to the rest, by a
sum worked out in the test; with 3.0010625 m at the takeover the recording's build passes in all eight
modes and a build with 2.7760625 m put back is `INVALID` for release in every one of those timings, where
the step after the takeover had both builds at a known miss; with 2.9990625 m at the takeover it is a known
miss as before; a nanometre over three metres is kept and a nanometre under is not, and a micrometre either
side of three metres put back clears a release or withholds it; builds that ask for more or less from 11 s
have the gap of a reference worked out in the test; a takeover and a rest that both lie after the window's
last step leave that step a step before the takeover; a stop at a light or a sign with the gap named, or
read from the radar at the rest, has the gap at the takeover as well; and the time to the vehicle and the
braking needed are, to the last digit, what the code before gave in all 56 cases. A gap named where no
room is reckoned from it is tested with the radar losing the vehicle 1.6 s and 0.1 s before a takeover, and
before the end of a window the system is still braking in: `INVALID` in all eight modes with the gap named
as without, for the recording's build and for one further along; with a valid range where what is judged
ends, every figure and verdict is the same with the gap named and without; a gap named with the distance
at the takeover, at a rest the manifest names or at the rest the recording has is judged as it was, and so
is a stop the system finished; and a range inside the three metres that the radar showed before it lost
the vehicle is out of bounds beside the `INVALID`. Agreement on a vehicle ahead is tested with the message that is not valid on either
side and on both: a vehicle shown for four valid messages and one that is not, against none, is 25 steps of
1001 apart and not 20, which is over the one in fifty a replay may be apart from its recording, so that
replay is `INVALID` in all eight modes; four valid messages alone are 20 steps and pass, as before. And a
takeover at the window's first moment is tested with the request in force across it, up to it, from it, and
not at all: nothing is judged and the scenario is `INVALID` in all eight modes for the recording build and
for another; with the press beginning 5 ms or 10 ms into the window the stop is the system's where a request
was in force before the press, and a stop taken over later fails on the clearance as it did. The gap a
stop the system finished ends with is tested with a rest and a moving off 3 ms apart inside one step, and
with both anywhere in and around their steps, a window that ends at the moving off and one whose steps lie
half a step off: 3.00013 m each time, kept by the recording's build in all eight modes, and `INVALID` for
release for a build with 2.77513 m once what it let go of is put back; with a millimetre less at the rest
the miss is a known one as before. A second of creeping at 0.0625, 0.125 and 0.25 m/s leaves exactly the
gap at the rest less that, at three metres, 2^-44 m under and the last digit over, wherever the creep and
the steps lie and wherever the window ends; a window that ends 5 ms before the creep does has the gap of
0.995 s of it, and what the truck travels once it has moved off is not taken off; a creep at a speed that
changes with every sample, some of them between two steps, has the gap of a sum worked out in fractions,
where the window ends in the middle of it and where the truck moves off; a build with exactly
three metres once what it let go of is put back is cleared for release and with the last digit less it is
not; a build further along is nearer by what the gate projects for it around the hold's last step, and
fails in every mode inside the three metres; the time to the vehicle and the braking needed are, to the
last digit, what the code before gave in all 32 cases; and a stop the truck stands still after has the gap
it had. Where the hold ends is tested over ten layouts of the rest, the moving off and the window's end:
the radar's message in force at the rest, sent at the rest or 3 ms before it, leaves 3.00113 m each time,
kept by the recording's build in all eight modes and `INVALID` for release for a build with 2.77613 m put
back, and 2 mm less at the rest is a known miss; a nearer message before the rest is the gap as it was
sent, 3.0005 m kept and 2.9995 m missed, and so is one at the rest beside a gap the manifest names; a
build that kept 0.10 m/s, 0.12 m/s or both has, put back, the gap of a closed form worked out in the test
at the moment the truck moves off, cleared for release with 3.0001 m and not with 2.9999 m, over seven
windows and seven layouts; the two gaps are the same to the twelfth place whether the window ends 0.5 ms
after the moving off, at the step after or later, for six builds with the gap named, and from the step
after on with the radar's message at the rest (the shorter window is the thing left as it was, above). A
release is tested to be cleared for one stop in every window or in none: with the radar's message at the
rest showing 2.79 m the build has 2.9988 m in the window that ends 0.5 ms after the moving off and 3.0017 m
from the step after on, and is `INVALID` for a release that is not strict in each; the same with a gap
named beside the message, and with the gap named alone, a rest 1 ms after a step and no moving off, where
windows from the step after on measure 2.99909 m and read by the times have the 3.00199 m of the shorter
ones; three metres by either reading is tested a micrometre either side, a scenario's own stricter limit in
every reading, and a build that let nothing go under `--strict`; over seven builds that are faster and
slower by turns, four layouts of the rest and the moving off (one with the steps half a step off) and gaps
just over and under three metres, each reading is the same number in three windows to the twelfth place,
the reading by the times is that of a reference worked out in the test, and both kinds of release are
cleared in all three windows or in none, and at its moments the stop is one number to the last digit and
that of the reference; a build 0.2 mm past the vehicle in the shorter window and 0.7 mm short of it in
the longer ones fails in the first and is `INVALID` for release in the others, and with 5 mm more it
passes in all; the radar's message on a step and between two is tested at 3.0017 m and 3.001449 m with
the figure at 2.9988 m and 2.999999 m, and a micrometre either side of three metres at its own moment; a
gap named as 0.019999999999999997 m has figures one last digit apart in two windows and one number at
its moments, with that number, the next above and the next below as the gap to stay free; a message
inside a step is the nearest where it is not with what the build has at either end of the step, for a
build that was slower for one step four seconds before and for one that was faster, 2.99997 m and
2.999934 m put back against a reference worked out in the test, where every other reading has three
metres and more put back for the first and is under three metres as the baseline is for the second; a
rest with the moving off in its step has a contact of 0.01 mm that the gap at the moving off has not, and
none with 0.02 mm more named; a message of the radar 1 ms before the rest has 3.000020 m and 2.999980 m
put back in every window, with the gap named or not, swept from the step before to the rest against the
rates the build falls behind at, a micrometre either side of three metres, and with the steps 2 ms and
half a step off; a candidate further in than a baseline that stands, by 0.499964 m under way and
0.500020 m at rest 1 ms before the rest, is `INVALID` for release in every window, with either side of
half a metre at both moments, and passes with nothing gained before it stood or at the car's last sample
before the rest; with a sample of the car not sent before the rest the stretch begins at the last one
sent, and a message one step and three steps into it has the candidate 0.500080 m and 0.500010 m further
in with the truck standing throughout, against figures worked out in the test, either side of half a
metre, and with the steps 2 ms and half a step off; the two ends of what the car's samples leave open
are held against a reference that follows a build beside the truck from its requests alone, at both ends
and every half millisecond between them, with a later rest never less room and no one time of rest
further apart than the two ends across: a candidate 0.499920 m and 0.499964 m further in at the two ends
and 0.500020 m with the truck at rest from the step between is `INVALID` for release in every window, and
passes 0.03 mm short of that; one 0.500004 m further in where the hold ends with the truck standing from
the last sample, and one whose hold runs two steps on with the truck creeping; the rest and the moving
off in one step, where the baseline has 0.05 mm more room under way until the rest and the release is
withheld at 0.500030 m across though no one time of rest has more than 0.499980 m; the steps 2 ms and
5 ms off, two samples not sent, a sample between two steps, and builds of which the faster one is the
other in the next step, each either side of half a metre; the same build twice with no tolerance, which
passes, as does one that differs by less than the 0.1 m/s2, where one step of 0.2 m/s2 at another time
is asked across and `INVALID`; the same build twice at 2.99999 m and 3.00004 m at the two ends, which is
`INVALID` for the three metres with what was let go put back, exactly three metres put back in every
reading, which passes, and the next number under it, which does not; a limit from above and one from
both sides, with the candidate further out at 0.500030 m across and 0.499980 m at any one time of rest;
a build that stands beside a truck at 0.5 m/s with 90 m behind it, whose reading is the same to the bit
with the last sample at a step, 2 ns after it and 5 ms after it; a stop the driver took over, which
has one reading; a limit on the gap from both sides, 0.02 mm wide, that the baseline is under at one end,
over at the other and meets between, with a candidate 1 mm further in or with 1 mm more room, which is
`INVALID` in every window, and passes where the baseline is under it or over it throughout; a build that
is under such a limit at one end and over it at the other, 3.100020 m for a rest between and 3.100000 m
with what was let go put back by the reference, which is `INVALID` against itself and against a baseline
1 mm further in, with the limit at its own two ends to the last digit and one digit inside them, and
passes where it is on one side of the limit throughout or in it at both ends; a build that meets a limit
with nothing let go at one end, 2.999940 m, is over it at the other and meets it for a rest between with
0.000020 m let go, under three metres with that put back, which is `INVALID` against itself and against a
baseline 1 mm further in for every way the limit takes in the two ends but one, the figure with nothing
let go and no other, and is what it was with three metres there or with the limits as they are; 0.05 m/s2 less than the recorded request and 0.05 m/s2 more, both of which are no
difference with no tolerance, where one step of 0.2 m/s2 less is; a request after the hold has ended,
which leaves a release what it is in three windows, where one in the step the hold ends in does not; and
the last two with the limits and the tolerance as they are, on a stop that ends 0.01 mm past the vehicle
or 0.04 mm short of it; and 77 stops,
with the earlier ones, have every figure to the last digit as the code before had it, and every verdict
in all eight modes the same or a release that passed and is `INVALID`, seventeen of them; and
the time to the vehicle and the braking needed are, to the last digit, what the
code before gave in all 120 cases. That nothing after a hold has ended is in the gap it ends with is tested
against a reference worked out in the test from what a build asked for: the two stops above in five windows
each, with the results in all eight modes on both sides of three metres; a build faster or slower for one
step at 9.14 s to 9.19 s; samples of the car after the moving off that say 0.28 m/s, 0.20 m/s or a
standstill, and a request from the step after, none of which changes a figure; eleven builds that are faster
and slower by turns over six layouts of the rest and the moving off and three windows, and four of them with
the steps half a step off; what is taken off where the build moves forward by less, in closed form over the
six layouts, where it stands for the step, and where it stood before the truck came to rest; a hold that
ends with the window 1 ms, 3 ms and 4.5 ms after the rest; that a whole step followed to its end is that
step, to the last digit, with every step before it; and the time to the vehicle and the braking needed, to
the last digit of the code before, in 59 cases. The fixtures that put a takeover between two steps check the
takeover the gate finds against the
moment asked for, to the nanosecond, 0.1 ms after a step and before one included: one of them looked for
its sample with a relative tolerance and tested a takeover at 12.56 s under the name of one at 12.5501 s.

One test replays a real, public recording of a stock truck with both builds set to this tree. It needs a
built tree and the network, so it runs only when asked for:

```
RIVPILOT_GATE_PUBLIC_SEGMENT=1 python -m unittest tools.rivpilot.tests.test_build_gate.TestPublicSegment
```

It checks that frames were sent, read with the DBC and compared (the recording steers through the torque
overlay only and has no acceleration frames), that every process started with the replayed car port's
`CarParams`, that results were collected with their cycles, and that the same recording is not run when the
manifest names another car.
