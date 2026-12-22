# Offline JetLink bench

Bench tooling for one question: could a big driving model served by [JetLink](https://github.com/zoompilot/jetlink)
from an Apple silicon Mac keep up with a comma, and what would it output on recorded drives?

It answers that with no truck and no comma. Nothing here is part of RivPilot's driving software: RivPilot has no
JetLink integration, no process imports this package, and it changes no setting. It is a set of scripts you run by
hand on a development machine or a Mac. Tests (`TestIsolation`) fail if the driving software ever refers to it, if
it runs anything at import, or if a weight file, recording or result turns up anywhere under `tools/rivpilot`.

## What is pinned

`pins.json` holds every identity the tooling was written and checked against:

| | Pin |
|---|---|
| JetLink | `v0.11.2`, commit `c4261f1b3191`, link protocol 3, MIT |
| JetLink release files | SHA-256 of the macOS DMG and the Linux x86_64 server tarball |
| Big models | Lebowski, Fairy Tale v1.1, Springbok: comma commit, ONNX SHA-256 and size, as JetLink's model index lists them |
| Baselines | the Cheddar model and GWM V9: SHA-256 and size of the reference files |
| Timing rules | 20 Hz, 50 ms budget, 46 ms late threshold, three settling and twenty proving frames after a join, five late in a row or more than twenty in ten seconds, 0.2 s lost link |

JetLink itself is never copied into this repository, and never imported from wherever Python happens to find one.
Every use of it, the loopback stand-in included, goes through one check: `--jetlink-dir` must name a checkout, it
must be the top of a git checkout at the pinned commit, and every file under its `jetlink/` package must be, byte
for byte, the file that commit names: nothing changed, added, missing or reached through a link. The files are
hashed by this tool; `git status` is not asked, because an index flag can hide an edit from it. The modules must
then load from inside the checkout, and the version and protocol must be the pinned ones. A `jetlink` already
imported from anywhere else is refused. Bytecode caches are not checked and are not used: for the import, Python's
cache is pointed at an empty private directory, so only the verified sources run and nothing is written into the
checkout.

```sh
python -m tools.rivpilot.jetlink_bench fetch-upstream ~/jetlink-v0.11.2
python -m tools.rivpilot.jetlink_bench pins --jetlink-dir ~/jetlink-v0.11.2 --check springbok=/path/to/big_driving_supercombo.onnx
```

Every run that names `--model` hashes the model file first and stops if it is not the pinned one. `--allow-unpinned`
runs a file the tool has no hash for, and the result carries the hash it measured.

## Results are private

Reports, output vectors and packs come from private recordings or a private host. The tool will not write one
inside the checkout, creates every file readable by its owner only (directories it makes are made closed to
others, never opened and then closed), and never replaces an existing file: a new run needs a new path, so earlier evidence stays as it was. JSON is
strict: a number that is not finite is written as `null`.

Each report and outputs file records what made it: the checkout's commit and whether it had local changes, a hash
of this package's files, a run id and start time, the model files' hashes and how they are known, the identity of
the inputs, and the verdict on the run. An outputs file is not written without all of it, nor from a copy of this
tool that is not a git checkout and so cannot name its revision.

An outputs file also keeps the times of its frames (when each was due, sent and answered, relative to the start
of the run) and the account those times give: the rate, the thresholds, the cadence kept and, at a comma's rate,
the handovers. The account is worked out again from the times whenever the file is read, by `compare` as by anything
else, and a file whose account is not what its times give is not compared. A frame's times are also held to each
other, as the whole microseconds the loop took them in: a frame is sent inside its slot and after the frame before
it was done with, and its time from the slot to the reply is its time from the slot to the send and from the send
to the reply. A time moved by a microsecond is a file that is not read; kept as floats, less than that is no
difference. The rows are the run's slots from the first, a skipped slot too: a file with a slot left out is not
read. And the account is read only under the pinned policy: every threshold but the rate the run asked for has to
be the pin's. A file judged by any other says which threshold and what the pin is, and is refused; its times are
not judged again under this policy. A file written under one pin is therefore not read under a later one: read it
with the revision that wrote it.

What a file says of its own cadence and handovers is passed on only when its contents bear it out. A file whose
timing is refused has, in a comparison's report, a timing account that is all null with the reason, and no cadence
or handover claim, whichever side of the comparison it is on. A cadence run is not written without
them. `compare` carries the account into its own report, with an `evidence` block that says, for a program to read,
what the file can be evidence of: its format, whether it has a timing account, whether a cadence claim or a
handover claim can be made from it and what that claim is, and whether it names the log it was made beside. A
parity carries both files' accounts (`parity.timing.a` and `.b`) and says whether both have one: the cadence one
side kept is not the comparison's.

A parity that does not pass says which of two things happened, in `outcome`. `refused`: the comparison was not
made, `frames_compared` is 0, there are no figures, and the reasons are in `refusals`. `disagreed`: it was made,
every slice was measured, the figures are in `slices`, and what is outside the gate is in `disagreements`. The
command prints `REJECTED:` for the first and `DISAGREED:` with the figures for the second. Both exit 1; a pass is
`identical` or `agreed`. A refused parity says nothing of sameness: `identical` and `values_equal` are null. Two
runs whose backends state different checkpoints, sizes or kinds of graph for the model are refused, pinned or not.
Two runs of a real model with no pin, in one file, are compared only when both state its checkpoint and its size: a
side that states neither would agree with anything. An ONNX file that carries no checkpoint cannot be compared
unpinned for that reason; pin it. The stand-in is this tool's own, states neither, and is compared as before.

**Files of the previous format (5)** kept no times and named no log. They are still read for what they do show:
parity of their outputs. In a comparison's report their timing account is there with every field null and the
reason, the cadence and handover claims are marked unavailable, and they are not compared with a log (see
"Replaying recorded drives"). Nothing is written into an old file and none needs to be made again for parity.
The rule is the format's and not a field's: a format 5 file that has since been given a timing account, the times of
its frames or a log to name is not what was written. One that carries times or an account of them is not read at
all; one that names a log is refused by the comparison.

**Records of a pinned model are held to the pin's layout.** A pin declares where in its model's output the plan, the
action, the lead and the hidden state lie. A record under a pinned name, of either format read, must carry exactly
those slices, that hidden range and that output width: one laid out otherwise would have its values read as things
they are not, and two such records would agree with each other. It is refused in parity, against a log and by
the bench's own report. Formats older than 5 are not read at all, so nothing is claimed of them here; read them with
the revision that wrote them.

Everything a request can be refused for here is refused before a backend is made: the pack is opened and its
hashes checked, the frame count, `--warmup` and `--state-check` are held to each other, the rate and the length of
the run are checked, and the result paths are checked, all before a link is dialed. The result paths are checked
against each other as they resolve: `--out` and `--save-outputs` that name one file, by any spelling or through a
link, or of which one would be a directory holding the other, are refused. So is a path that can be seen not to
be writable: under a directory closed to writing, or with a name too long for the partial name
(`.NAME.PID.partial`) a file is first written under. That is what is true when the run begins. If a write fails
after the run all the same, the results already printed stand, each file not written is named after `NOT WRITTEN:`,
and the command exits 2. Paths are compared as the file system resolves them, and then by what they are. The
checkout is known by its directory's identity, not its spelling: a result path that reaches the checkout under a
name in another case, as a volume that does not tell upper case from lower allows (the default on a Mac), is inside
it and is refused, before anything is asked and before anything is written. Two results of one run whose paths
stand in the same existing directory and differ only in the case of the names beneath it (`--out Run.json
--save-outputs run.json`) are refused on every volume, since which kind of volume a directory is on is not asked.
This has been tested against a simulated volume only (the file system's answers stood in for, on Linux); it has
not been run on a Mac.

A model file given here is read here first, whichever backend it is for: the single-graph reference, the split
pair, or the link, where it is read before any server is reached. It must be a driving model the pinned JetLink can
describe, and with `--pack` on the link its frames and packed inputs must be the pack's. Reading a model file needs
tinygrad or the `onnx` package on the host that runs the bench, on every backend: JetLink's own metadata parser,
which this uses, reads the file with one or the other, and numpy alone does not do it. A link run of a model the
server already holds, asked for by `--sha256` with no file, reads no file and needs neither.

What identifies a model is held where it is first known. A model file whose checkpoint is `synthetic`, the name
reserved for this tool's stand-in, is refused when it is read: on the link that is before any server is reached, so
nothing is asked for or sent. Under a pinned name, the file's or the server's checkpoint, output width, kind of graph
and size must each be stated and be the pin's: a server asked for a pinned model by hash alone that leaves one
unstated is refused as one that states it otherwise is, before the state check or any frame.

The reserved name is one rule wherever a checkpoint is given: in a single model file, in either file of a split
pair (refused before a graph is loaded), in a server's spec, and in a saved record, where a split pair's two
checkpoints are a list and the name is looked for in it. And a server states its model's checkpoint as a text,
pinned or not: a saved record of a server without one is refused as incomplete, so a server that states none is
refused before the state check or any frame, and a model file that states none is not asked of a server at all
(the CPU reference still runs it). A server's hello need not state its release or its link protocol, as before: one
that does is held to the pin.

The stand-in's size is its own as its hash and its names are: a record of the loopback stand-in, like the live
handshake with it, gives the synthetic model's one size and no other.

A frame that got no reply is saved with the time it was sent and how long the bench waited, which is what makes it
a lost link (out for the lost-link time, 200 ms, or longer) or a shorter timeout. The bench writes both for every
such frame. A saved file in which one lacks either is not read as if the wait had been the lost-link time: its
timing account is refused, and its cadence, handover and hold claims are unavailable, in the report of a
comparison that is refused as in any other.

An answer for another frame is held the same way. Whether the link's client refuses it or hands it back, the bench
keeps when it came back, and a frame so answered at the lost-link time or later is a lost link, as a frame with no
reply is: a comma's client had given the link up by then. A saved stale frame without its send time and that time
has its timing account refused. A reply that is the frame's own is judged as before.

Every one of these thresholds is decided on whole microseconds, the unit the loop takes its times in and the unit a
saved file's times are held to: two floats that are one microsecond stand on one side of a threshold, in a run and
in a file read back. A frame with no valid answer (no reply, or another frame's) is lost from the 200 000th
microsecond itself; a frame's own reply back in that microsecond is late and not lost, and is lost in the next.
The stand-in holds its own answer to the wait the same way: one that takes the wait itself is answered, and one a
microsecond longer is not. `--hold` (seconds) and `--synthetic-latency-ms` are each read from the digits as written
into whole microseconds, a time between two going to the nearer and an exact half to the even one, so `0.0010075`
seconds and `1.0075` milliseconds are one time. A wait under a microsecond, and a time of more than 2^63
nanoseconds, are refused before anything is run.

A saved record that says its run passed has at least one frame answered in time, as the run's verdict required
when it was made: a record of late replies alone that says it passed is refused. Late replies in a run that
passed are outputs like any other, and are kept and compared.

On the link, the server's own account of the model is held to the same before any frame is sent, the state check's
included, whether a file was given or the model was asked for by hash alone, pinned or not: its layout must be
readable as what it names (slices of the widths this tool reads, none over another or over the hidden range), and
the frames and packed inputs to be sent must be the ones it says its model takes.

A model's output slices sit in its file as a pickle, and a pickle read by pickle can have anything called. No file's
slices are unpickled here, on any path. One reader walks the bytes and understands only what a map of text names to
slices of whole numbers is written with (pickle protocols 2 to 5); it looks nothing up and calls nothing, its input
is bounded, and any other form is refused. A file whose slices are written otherwise cannot be run here at all.

Each pinned model's slices are declared in `pins.json`, and under a pinned name the declaration is the layout: what
the file gives, or what a server gives, must come to exactly it. A pinned model may write a bound from the end of
the output (`pad` in two of them does), and the declaration says where that is; a model with no pin has only what it
gives, and a bound from the end is refused there as before. Every pinned file on hand was read this way and equals
its declaration. No real server's account of a pinned model has been seen: if one states its slices in a way that
does not come to the declaration, the run is refused.

Before a layout is used it is held to what its names mean, as a saved record is: a plan or an action of a width this
tool reads, no slice it reads laid over another or over the hidden range, every span inside the output. On the link,
when a file was given, the server's account of the model (frames, packed inputs, output width, hidden range, slices,
checkpoint, kind of graph) must be the file's as read here before a frame is sent. A model asked for by hash alone
(`--sha256 --nbytes`) has no file to read, and the server's spec is the only word on it; under a pinned name with no
file the server's slices are still held to the pin's. A split pair's driving output is asked of each graph by name.

A result is written first beside its name as `.NAME.PID.partial`. If something already has that name the result is
refused before anything is asked.

A count of frames (`--n`, `--warmup`, `--state-check`) past what a sequence can number is refused before a backend
is made. An unpaced run has no other bound on its length: a count that can be numbered and is far more than any
run needs is not refused, and would be made. Making a link backend reaches
a server, and asks it for an engine; a request that was never going to run asks a server for nothing. Only whether
the pack's frames are the shape a real model takes waits for the backend, which alone can say; the stand-in's shape
is this tool's own, and a pack of another shape is refused for it here.

The inputs are identified three times over, because a run does not always send what it was asked to:

- **asked for**: one hash over every frame id, packed float and camera byte of the frames requested, for a pack and
  for synthetic frames alike, with which of the two they are and the identity of the whole source;
- **attempted**: the same over the frames the bench handed to the backend. A paced run on a slow host skips the
  slots a late reply covers (replies of 116 ms leave more than half the frames unsent), and a link that fails ends a
  run early;
- **sent**: the same over the frames the backend took whole. Trying to send a frame is not sending it. A send that
  failed before anything was written is counted as not sent, and one that failed while writing, or cannot say where
  it failed, as unknown: part of that frame may have reached the host, and nothing here can tell. A frame that went
  out and whose answer could not be read is sent, and counted as a receive failure;
- **answered**: the same over the frames that got the model's valid output.

The counts are beside them and add up: attempted is sent, unknown and not sent together; asked for is attempted,
skipped and never reached together. `compare` only uses outputs whose identities are all one: every frame asked for
was attempted, sent and answered.

How the model files are known is one of three things, and a result says which:

- **files hashed by this tool before the run**: the CPU reference, which loads the file it hashed;
- **hash asked of a server and reported back by it**: the link. The bench names a model by hash and the server
  says it has it. Which weights the server then computes with is the server's word, whether or not the file was
  uploaded from here. Nothing in this tool verifies a server;
- **synthetic stand-in**: no real model ran.

Numbers on the command line must be finite and in range: `nan` and `inf` are refused by name, since they slip
through ordinary range tests. A number can pass those and still give nothing usable: a rate of 1e-309 Hz is finite
and positive, and its frame period is not. What is derived from an argument is checked as well as the argument.

## Two kinds of run

**Cadence** (`--rate 20`, the default). One frame per 50 ms slot, as modeld sends them, scored by JetLink's rules.
This is the only kind of run that says whether a host keeps up.

The handover rules are a comma's, and a comma runs its model at one rate: the pinned 20 Hz. A run paced at any
other rate still has slots and reports replies against them, but it is not asked what a comma would have done: it
reports no handovers and no verdict on holding the big model, and `--require-hold` is refused for it. Replies of
15 ms at 100 Hz say nothing about a comma either way.

Whether a comma would have held the big model is said only where the run shows it: no, if a handover was seen; yes,
if none was and at least one frame got a valid reply. A run in which every slot was skipped, or whose few frames
all went without a valid reply inside the frames that never hand back, saw no handover and ran no model:
`would_hold_big_model` is null for it in the summary and the saved timing account, a comparison's `hold_claim` is
marked unavailable, the bench says so, and `--require-hold` rejects it.

- The deadline runs from the frame's slot, not from when the bench sent it: a frame sent 20 ms late that takes 30 ms
  has missed the 46 ms a comma waits. Reported apart: send to reply (the host's time), slot to reply (what the
  deadline is held to), and the send slip (the bench's own lateness).
- Missed deadlines: late replies, replies over the 50 ms budget, and slots that passed while the loop was waiting.
- Stale replies (an answer for another frame, or the previous output again for a new input), not-finite outputs and
  link failures.
- The handovers a comma would have made to the small model, by JetLink's rules at the pinned commit (see "Handover
  rules" below): `behind`, `lost` and `bad_output`, each with the rule that fired and the model's frame number.
- **Lost link is not any timeout.** JetLink's client abandons a link when a frame has been out 0.2 s with no answer.
  `--hold` is how long the bench waits; set shorter than 0.2 s, a wait that expires is a timeout and a held frame,
  counted separately, not a lost link. It is for a backend that can be waited on, the link and the synthetic one:
  the reference computes in this process and answers when it has, so `--hold` with it is refused, not ignored.
- A paced run has to end. A rate at which the frames asked for would take more than a day (86400 s) is refused:
  it is a bound on a slip of the hand (`--rate 1e-9`), and no result is held to it.

**Throughput** (`--rate 0`). Each frame is sent as soon as the last is answered. Use it to get the model's output
for every frame. It tests no deadline: it reports no late frames, no missed deadlines and no handovers, and a fast
throughput run does not show that a 20 Hz cadence can be kept (a host can behave differently with pauses between
frames). `--require-hold` is refused on a throughput run.

A run is rejected, with a non-zero exit, when it is empty, ends before the frames asked for (a link failure or a
reply for the wrong frame ends it), has even one frame with no valid answer (a stale reply, no reply in the time
the bench waited, an output that is not finite, a reply that is not the model's output vector), has no frame
answered in time, or fails the state check.
`--require-hold` adds: a comma would have handed back. "No handover" over four frames is not evidence, which is why
the run's completeness is judged first. This is stricter than JetLink's handover rules, which tolerate a few held
frames: those rules decide when a comma falls back, not whether a test run is whole. Late replies, and the slots a
late reply covers, are not rejected by themselves; they are what a cadence run measures.

No reply is an answer on the backend's word. The bench itself holds every reply to the model's layout (a float32
vector of the model's width), to being finite whether or not the backend flagged it, and to naming the frame that
was sent, in a timed run whether or not outputs are saved and in the state check. JetLink's client checks a
reply's frame and size, not its values, so a server that sent a NaN as a good reply would otherwise pass. Only a
valid answer moves anything on: the reset that was due, the output the next reply is compared with for staleness,
the outputs kept.

### Handover rules

These are `JetlinkModelState`'s at the pinned commit, and they depend on how long the model has been driving. Its
frames are numbered from 1 at each join.

- A frame is **held** when its reply is not back 46 ms into the frame and there is an output to publish again in
  its place. Until the first reply after a join there is none, so a comma waits for that frame, up to the client's
  0.2 s. A slow first frame is therefore not a held frame. modeld's camera client keeps only the newest frame, so
  of the camera frames that arrive during the wait the older are dropped and the newest is run when the wait ends,
  as the model's second frame. The paced loop does the same: a slot that has wholly passed during the wait is
  skipped and is not a frame of the model; the slot under way when the reply comes is sent late and is. After a
  first reply of 190 ms, slots 1 and 2 are dropped, slot 3 is frame 2, and frames 4 to 20 are slots 5 to 21.
  Which skipped slots belong to that wait is a matter of time: a slot is dropped only when it had wholly passed
  by the instant the first reply was back. A skipped slot that ended after that instant is a frame, held, whatever
  made the bench skip it. A first reply in 10 ms followed by a gap in the bench's own scheduler of four slots is
  four held frames, the third of them the model's fourth frame, which hands back.
- **Frames 1 to 3** never hand back, held or not. Their holds still count toward the rules for later frames.
- **Frames 4 to 20**: any held frame hands back at once (`behind`, rule `proving`). This is the second in which
  the fork keeps engagement off, and a host has to get through it without holding once.
- **From frame 21**: five held frames in a row (`in_a_row`), or more than twenty within ten seconds (`window`).
  The ten seconds are counted in whole slots, 200 at 20 Hz, so the same pattern of held frames gives the same
  handovers wherever in a run it begins. The window ends where JetLink's ends: a held frame exactly ten seconds
  back still counts, one slot further back does not.
- An output that is not finite hands back on any frame (`bad_output`), and so does a lost link (`lost`).
- After a handover everything starts again, as for the model that rejoins: frame 1, nothing to hold, three
  settling frames, the proving frames.

A run in which no reply was timed after the warmup is rejected: its report would give no times at all.

### The cadence asked for and the pinned policy

A cadence run answers two questions, and reports them apart.

- **The pinned policy.** The statuses (`ok`, `late`), `missed_deadlines`, `over_budget` and `over_late_threshold`
  hold every reply to the pinned thresholds, 46 ms late and a 50 ms budget from the slot. Those are a comma's at
  20 Hz and are applied as they are at any `--rate`; the handover rules and `--require-hold` are asked only at
  20 Hz.
- **The cadence asked for.** `cadence` in the summary counts the run against its own slots: a frame is kept when
  its valid reply is back by the time its slot ends (a reply back at the very instant the next slot begins is in
  time, and that slot is sent on time). It gives the replies that came after their own slot, the slots not sent
  and the frames with no valid reply, and their sum as the frames missed. `cadence_kept` beside the verdict says
  whether none were.

At 20 Hz the two differ by the 4 ms between the late threshold and the slot. At other rates they are different
things: at 100 Hz a reply 15 ms from its slot is `ok` by the policy and has missed its 10 ms slot, so a run can
show no late frame and keep none of its cadence. Missing the cadence asked for does not reject a run, any more
than late replies do: it is what the run measured.

`--warmup` changes none of this: it leaves frames out of the time distributions, never out of the handover rules,
so a held frame in the first second fails `--require-hold` whatever the warmup.

What the bench cannot reproduce of a comma on a real link, and how it scores instead:

- **One frame a slot, on the bench's clock.** A comma times a frame from the start of its warp and runs when a
  camera frame arrives; the bench times from the slot. A frame sent late in its slot, as the one after a slow
  first reply is, has less than its 46 ms left and is usually scored as held, where a comma would give it the
  whole of its time. That frame is a settling frame, so it never hands back by itself, but its hold counts toward
  the later rules.
- **The bench never has two frames out.** Once a comma holds a frame it goes on to the next slot, sends that frame
  while the last is still unanswered (or, with the host busy, holds without sending) and reads the late reply when
  it comes. The bench waits for each reply, and scores every slot that passes meanwhile as a held frame. It cannot
  say whether a host would have answered those frames in time, so a single slow reply costs more held frames here
  than it might on a comma.
- **A slot the bench's own scheduler lost** (its sleep to a slot ran past the whole of it) is scored as a held
  frame once the model has an output. Upstream counts the frames modeld runs, and has nothing to say of a slot in
  which modeld itself did not run; the bench cannot show that the host would have kept a frame it never sent, so
  the run does not get the benefit. A run that hands back this way says so in each skipped frame's note ("the
  sleep to this slot ran past the whole of it"), which tells a busy bench host from a slow model.
- **Replies the bench itself finds unusable** (stale, malformed, no reply in a `--hold` shorter than 0.2 s) are
  scored as held frames. A comma's client fails the link on a reply for the wrong frame or of the wrong size, and
  cannot see an old output repeated for a new input. Any of these rejects the run in any case.
- **After a handover a comma drives on its small model** for a second or more before the big model rejoins, with a
  new hello and a history reset. The bench goes straight on and sends no reset, so handovers after the first say
  what a model rejoining at once would have met; the first is the one to read.
- **The frame before the run.** With `--state-check` the host has already run frames when the timed run starts, so
  its first frame is not a cold host's. A first frame that carries a real warm-up (a Mac's first CoreML frame) is
  waited for, as above.
- **Not reproduced at all:** modeld's own hand-back when it has dropped too many camera frames behind the big model,
  the USB transports, frames sent as datagrams, and the image sent ahead of its request.

The verdict is written into the report and into the outputs file. Outputs of a rejected run are still saved, for
diagnosis, and say they were rejected; `compare` will not use them.

`--warmup` counts frames by position: the first N frames of the run are left out of every distribution of times
(send to reply, slot to reply, the send slip and the server's own time), answered or not. They are never left out
of a count: statuses, missed deadlines, replies over the budget or the late threshold, handovers and the verdict
are over every frame, so a late reply inside the warmup is late in each of them. It must leave some frames to
time. The report says how many times that removed and how many were kept, since a frame with no reply has no
time to leave out. `compare` has two warmups of its own, also by position: `--parity-warmup` (default 0) for
parity, and `--warmup` (default 100) for the comparison with the log, where the replay starts with an empty history
and the car did not.

### State check

`--state-check N` runs seven passes over the same N frames before the timed run: a reset must reproduce the first
pass within `--state-tolerance`; a pass without a reset must differ (the backend kept the history); and the last
frame alone after a reset must differ from the last frame with history behind it.

That last test alone can be passed by a reset that never happened: a backend that answers the lone frame with
whatever it sent last gives an output that differs from the first pass's and looks like history at work. So the
lone frame must also differ from the output just before it, must come out the same when the reset and the frame
are sent again, and a reset followed by the first frame must give the first pass's first output, the one answer
known to follow a fresh start. "Differ" means by more than three
times the larger of the tolerance and the difference actually measured between the two reset passes. Without that
margin a backend that keeps no state but answers with a little noise would pass on the noise. On a CPU the
tolerance stays at zero; a GPU or the Neural Engine needs a small one.

A reset belongs to its frame. If the frame is rejected the reset has not happened, and the run keeps asking for it
until a frame is accepted.

## Backends

| `--backend` | What runs | Needs |
|---|---|---|
| `synthetic` | a small deterministic recurrent model with scripted reply times and faults | numpy |
| `reference` | the model's ONNX on onnxruntime's CPU provider, staged as JetLink's server stages it | numpy, onnx, onnxruntime, the JetLink checkout |
| `link` | a real JetLink server over TCP, through JetLink's own client | numpy, the JetLink checkout |

The reference is the yardstick for outputs, not for speed: no CPU runs a big model inside 50 ms.

The reference commits a frame's new model state in one step and only when the whole frame is good. For a stateful
graph every tensor that is fed back is checked for NaN and inf, not only the output vector. For a queued graph,
JetLink's staging pushes the frame into its queues before the model runs, so the queues are copied first and put
back if the frame is rejected or the runtime fails. A rejected frame leaves the run as if it had never come.

An option given where it would not be used is refused before anything runs, so that a command can be read back as
what ran. That holds for the options that name a model, and for the settings that have a default: `--seed` is for
a run without `--pack`, `--threads` for the reference, `--host` and `--port` for the link, `--synthetic-latency-ms`
for the synthetic backend, `--state-tolerance` for `--state-check`, and in `compare`, `--warmup` for `--pack`,
`--parity-warmup` and `--min-frames` for `--against`. An empty path or name is refused on every command: it is not
read as the option left out.

## Tests

```sh
python tools/test_runner.py tools/rivpilot                  # deterministic, no network, no JetLink checkout
JETLINK_DIR=~/jetlink-v0.11.2 python tools/test_runner.py tools/rivpilot   # also JetLink's real client over a socket
```

The first form is what CI runs. Paced runs use a fake clock, so they take no time and give the same numbers every
run. The second form adds the loopback tests: JetLink's unmodified client talks over a real TCP socket to a stand-in
server (`loopback.py`) that serves the synthetic model and can answer late, not at all, for the wrong frame, with the
previous output, with a not-finite status, or drop the connection. The loopback proves the bench and the client agree
on the wire and that each fault is detected. It runs no real model and says nothing about a Mac.

To try it by hand (results go outside the checkout):

```sh
python -m tools.rivpilot.jetlink_bench loopback --jetlink-dir ~/jetlink-v0.11.2 --latency-ms 30 &
python -m tools.rivpilot.jetlink_bench bench --backend link --jetlink-dir ~/jetlink-v0.11.2 \
  --stand-in --n 1200 --state-check 24 --out ~/jetlink-results/loopback.json
```

The stand-in serves one model, the synthetic one, under that model's own hash, and says in its hello that it is a
stand-in. Asked for any other model it refuses; it never answers under a hash it does not compute with, and the
bench refuses a stand-in that claims one. `--stand-in` asks for the synthetic model. A result made this way is
marked as a stand-in's throughout and cannot be mistaken for a run of Springbok or any real model.

`--stand-in` is the only way to ask for it. The synthetic model's name and hash are reserved: naming that hash
with `--allow-unpinned --sha256` is refused, since the result would call a stand-in's answers a server's. The
bench also holds a server's account of itself together. A server says what it is three times (the backend in its
hello, the checkpoint and the model hash in its spec); each is read on its own, all three must agree on whether
this is the stand-in, and they must agree with what was asked. Where a hello states the server's release or link
protocol, they must be the pinned ones; a hello that states neither is recorded as such, not assumed to match.
The hello is read first: what it alone shows to be wrong (no backend named, a release or protocol other than the
pinned ones, the stand-in where a real server was asked for or the other way round) is refused before the model is
asked for, since asking can upload the file and build an engine on a server that is not the one meant. A server
that says it is the stand-in must also lay its outputs out as the stand-in does; a saved record under the
stand-in's name is held to the same width, slices and hidden range, and no record of a server, the stand-in's
included, may call the server's account of itself verified.
Like the synthetic backend, the stand-in moves its model on only for a frame it answers as itself: a frame it
drops, flags or answers wrongly changes nothing, the frame's reset included.

## Standalone bench on a Mac

This exercises the Mac's real backend (CoreML on the Neural Engine and GPU) with no comma and no truck. **It has
not been run**: no Mac was available when this was written, and neither route below has been tried. The steps come
from JetLink's documentation at the pinned commit. Treat them as untested until someone runs them and records the
result.

Hardware and software, either route:

- an Apple silicon Mac on macOS 15 or later, 16 GB memory recommended, on mains power and kept awake;
- free disk: about 3 GB per prepared 766 MB model and 7 GB for Lebowski, plus four times the model's size while it is
  prepared;
- Python 3.12 with numpy and either tinygrad or the `onnx` package (the model file given with `--onnx` is read on
  the Mac before the server is asked, and JetLink's metadata parser needs one of the two), a checkout of this
  repository, and the pinned JetLink checkout (`fetch-upstream`; the bench imports JetLink's Python client from it
  on either route);
- no other heavy user of the Neural Engine or GPU while measuring.

There are two ways to get a JetLink server listening on TCP. They are separate: use one.

### Route A: the released app (DMG)

1. Download `Jetlink-0.11.2-macOS.dmg` from JetLink's releases and hold it to the pin before opening it:
   `shasum -a 256 Jetlink-0.11.2-macOS.dmg` must print the `release_assets` hash in `pins.json`.
2. Drag **Jetlink** to **Applications**. If it is running, quit it.
3. Start it listening on TCP for this launch only (the app has no setting for it):

   ```sh
   /Applications/Jetlink.app/Contents/MacOS/Jetlink -developerTransport tcp -tcpPort 5599
   ```

   In this mode the app listens on every network interface, with no authentication, and does not serve USB. Do it
   only on a trusted network or with the Mac's firewall blocking incoming connections, and quit the app afterwards.
   Enable **Prevent sleep while server is running** in the app.

### Route B: the server built from source

1. Needs Xcode 26. Build from the same pinned checkout:

   ```sh
   swift build -c release --package-path ~/jetlink-v0.11.2/JetlinkKit --product jetlink-server
   ```

   Building writes only under `JetlinkKit/`, which the checkout check does not cover; nothing under `jetlink/` may
   change.
2. Quit the Jetlink app if it is open (one server at a time), then serve on loopback only:

   ```sh
   caffeinate -i ~/jetlink-v0.11.2/JetlinkKit/.build/release/jetlink-server --listen --host 127.0.0.1
   ```

   Add `--device coreml` for the GPU-only path.

### Then, either route

In a second terminal, from this repository. The model is hashed, uploaded if the server lacks it, prepared (tens of
seconds the first time) and state-checked; then a cadence run of five minutes:

```sh
python3 -m tools.rivpilot.jetlink_bench bench --backend link --jetlink-dir ~/jetlink-v0.11.2 \
  --model springbok --onnx /path/to/springbok.onnx --rate 20 --n 6000 --require-hold \
  --state-check 24 --state-tolerance 0.05 --out ~/jetlink-results/springbok-mac.json
```

Repeat for `fairy-tale-v1.1` and `lebowski`. Record the Mac model, macOS version, which route, and whether it was
on mains. `--state-tolerance 0.05` is a starting point for the Neural Engine, not a measured value: the state check
prints the difference it saw, and the tolerance should be set from that, not from whether the check passes.

To replay a recorded stretch through the same backend, copy an input pack to the Mac and make a throughput run with
`--rate 0 --pack /path/to/pack --save-outputs ~/jetlink-results/springbok-mac.npz`. Then hold the Mac's outputs to
the CPU reference's for the same pack:

```sh
python3 -m tools.rivpilot.jetlink_bench compare ~/jetlink-results/springbok-mac.npz --against /path/to/springbok-reference.npz
```

The result file names the backend, device and runtime the server reported in its hello. That line, not the command
used, is the only evidence of what ran, and it is the server's own statement: the result marks the server as
unverified and the model hash as reported by it. Agreement with the CPU reference on the same pack is what gives
the claim weight, since a server computing with other weights would not agree. `compare` reports whether the
weights were verified by this tool on both sides; for a Mac run against the reference they are not.

What a Mac loopback run does not cover: the USB link, the cable, the comma's send path and its camera loop. JetLink's
published loopback numbers put TCP loopback about 1.4 ms above the server's own time; over USB 3 the comma saw several
milliseconds more. A pass here is necessary for a drive, not sufficient.

## Replaying recorded drives

`make-pack` turns a recorded segment (rlog, road video, wide road video) into an input pack: the warped camera pair
and the packed inputs for every frame the car's model ran, plus what that model logged. Give it consecutive segments
of one drive to get one unbroken pack, and `--skip-frames` and `--max-frames` to cut it to the stretch of interest
with some seconds of lead-in. Run it from a checkout with the submodules present; it needs pycapnp, zstandard and av.

That the segments are one drive in order is checked as far as the logs allow: segment numbers must follow on,
frame ids must rise, and elapsed frame count must keep step with the log clock over the whole pack, which two
drives spliced together do not. Where the directories are named `<route>--<number>`, they must all name one route
and the segment numbers their logs hold. This shows one unbroken stretch. It does not show which drive it is: no
identifier inside the logs is read, so that rests on where the directories came from, and the pack's notes list
the checks that were made. The pack records how many camera frames had no model run (frame-id gaps), how many model runs had no recorded
frame, and how many runs reported dropped frames. A hole longer than a second stops the pack from being written,
and `bench` refuses a pack that is not continuous.

```sh
python -m tools.rivpilot.jetlink_bench make-pack /path/to/segment --out /private/packs/a --label a
python -m tools.rivpilot.jetlink_bench bench --backend reference --jetlink-dir ~/jetlink-v0.11.2 \
  --model cheddar --onnx /private/models/cheddar.onnx --pack /private/packs/a --rate 0 \
  --save-outputs /private/runs/a.cheddar.npz --out /private/runs/a.cheddar.json
python -m tools.rivpilot.jetlink_bench compare /private/runs/a.cheddar.npz --pack /private/packs/a
```

Replaying the model that drove and comparing with its own log measures the replay path itself. Do that first: it
bounds how much of any difference between two models is the path's own. Then replay the big models on the same pack
and compare their plans.

`compare` only compares what belongs together. An outputs file says which inputs it answers; parity is refused
unless both files carry their full provenance, come from runs that were accepted, answer the same inputs with the
same model files and the same output layout, cover the same frames in the same order, and answered every frame
validly (a late reply counts, a missing, stale, skipped, malformed or not-finite one does not). A field that is
absent on both sides does not count as agreeing.

Provenance has to add up, not only be present:

- a model is named by all of its files and no others: one ONNX, or a vision and a policy (GWM V9 needs both), or
  the synthetic stand-in. A run under a pinned model's name must carry exactly that model's pinned hashes, and
  the other way round: a pinned model's files are that model, whatever the run calls itself, and `bench` will not
  run them as an unpinned model. The stand-in's name goes with its hash. Two runs that name their model
  differently are not compared;
- how the files are known must be what the backend's own record shows: a local runtime that loaded the hashed
  file, a server marked as unverified whose reported hash is the one asked for, or the stand-in, which is claimed
  whole or not at all. A saved record of a server is held to what the live handshake was held to: it has to carry
  the whole of what the server said (its backend, the hash and size, the checkpoint, whether it stated its release
  and protocol), and that has to hang together. The stand-in's backend name, its checkpoint and its hash are
  reserved in a saved record as on the wire: one of them is all of them;
- a run under a pinned model's name is held to more than the hashes: the checkpoint the backend read or the server
  reported, the width of the output and the kind of graph must be the pinned model's. A server can report a pinned
  hash and describe another model; that is refused when the link is made, before a report is written, and in a
  saved record, by the one check (`pins.identity_problems`). A model that is not pinned has nothing to be held to;
- a saved record of a server names the client that made it, which is only ever the pinned one, and the backend the
  server said it runs on, as the pinned server's hello always does; a pinned single-file model's size is part of
  what its name is held to, live and saved;
- no slice that is read or compared lies over the hidden range, which every backend returns as zeros (only
  `hidden_state` and `pad`, which are never read, may), and the slices read by name (`plan`, `action`,
  `lead_prob`) share their values with no other slice: an action laid inside the hidden range would be read as a
  request of zero, and one laid inside the plan would be the plan's numbers read twice;
- a model's slices are spans of its output as the model gives them: a bound past the output, a negative bound or
  a step is refused, and is not first brought inside the output and then found to be inside it;
- a slice that is read has a width a known layout gives it: a plan is 495 values, or 990 with its deviations, an
  action 2, or 4 with its. The values are read from the front of the slice; a slice of any other width does not
  say which of its values those are, and is refused;
- what is read out of a named slice is inside it: a plan slice holds at least a plan, an action slice at least the
  two values of an action, and neither runs past the output. This is part of what any record says of its layout,
  so two runs that agree on a slice too narrow are not compared, and such outputs are not written;
- a pack's two action times (lateral, longitudinal) are times on the plan, above 0 and at most 10 s, in every row:
  a pack is not written with others, and one that holds them is refused when it is opened, before any frame is sent;
- the arrays are the ones this tool writes: float32 outputs with a row a frame, int64 frame ids, a status each.
  Outputs of any other type are refused before anything is measured, since the test of identity is on float32
  bytes and two float64 values a hair apart are the same float32;
- the layout's slices are whole-number spans inside the output;
- the code is named by its revision, whether it had local changes, and when the run started;
- the inputs' counts must agree with each other and with the run, and only a pack is called a recording;
- a verdict that says a run passed and lists a rejection is no verdict.

Parity makes one claim of sameness: `identical`, every compared value the same bit for bit, which is tested on
the bytes: a zero of the other sign is equal in value (`values_equal`) and is not identical. Short of that, a slice
passes only when both measures JetLink's own parity script uses hold for it: a correlation of at least 0.999 where
the slice moves enough to have one, and a largest error within 10% of its largest value. Upstream accepts either.
Correlation alone cannot see scale: an output ten times too large correlates perfectly. The fitted gain of one side
on the other is reported for each slice. This is still a coarse gate, pooled over each slice where upstream tests
every column: it can show two backends disagree, and a pass means it found no disagreement of that size, which the
result says in its `claim`. It is not a statement that a Mac computes what the CPU does.

A pack has two identities. One is of what a backend is sent: the frame ids, the packed inputs and the camera
frames. The other is of what the car logged for those frames (`logged_sha256` in `pack.json`: every logged field
by name, type, shape and bytes). Two packs can share the first and differ in the second, so a run made from a pack
records both when it is made, and `bench` prints them, each called what it is: the `source` (the whole pack), what
was `asked for` (the frames of it requested, as a set) and what was `sent` (the frames a backend took), then the
log beside the source. The three input hashes are the same frames only in a whole run of a whole pack. A comparison with a log is made only with the pack whose
log the run recorded, and reports the hashes on both sides (`logged_binding`); against any other log no figure is
given. A run whose record names no log, as every outputs file of format 5 is, is bound to none and is not compared
with one: the comparison would rest on the pack still holding what it held then. A pack made before the log had
its own identity is still opened; its log is identified from arrays the pack's own hash covers, and the report
says the identity was not recorded when the pack was built.

Comparison with the log is refused unless the run answers exactly that pack, all of it; synthetic frames are never
compared with a log. The pack is read and its files hashed, and the identity the run gives for the frames it was
asked for is made again from the pack's own frames: the pack's name in the run's record is not enough. A run of
the first frames of a pack is known for what it is, and is still not compared, since the comparison needs every
frame. A pack's packed inputs must be finite float32, twelve a frame, or the pack cannot be opened. The result says whether the inputs were recorded or
synthetic and how each side knew its model files. Outputs files older than format 5, and packs that do not record
their identity, lack some of this and are refused: make them again, or read them with the revision that wrote them.

Each logged metric reports how many values it compared and how many were absent from the log (a lead the car's
model did not report, for one). Absent values are left out, but nothing compared is not agreement: if a required
metric (the plan's position, velocity and acceleration, and the requested acceleration) has no value at all to
compare, the comparison is invalid. So is one against a log whose fields are not the shape they are written in,
or a pack whose action times are not times on the plan (above zero, at most its ten seconds); `make-pack` refuses
such an action time too, judged as the float32 it would store (1e-50 is above zero and is stored as zero). The
lead is optional on both sides; where the model and the log both have one, the log's must be the model's shape.

GWM V9 is a split vision and policy pair: `--model gwm-v9 --vision ... --policy ...`. JetLink does not serve that
layout, so it is a reference-only baseline.

### Choosing stretches

A comparison of models means little on stretches chosen after looking at how the models did on them. Stretches
picked from an earlier study of the same models are not held out, and should not be called that. To hold a set
out, fix it before any model is replayed on it, from criteria that do not involve a model's output, and keep the
stretches from overlapping in time: two windows cut from the same seconds are one sample counted twice. The
tooling cannot check this; whoever chooses the stretches has to.

## Limits

- **Open loop.** A replay shows what a model would have output for the frames the car saw. It cannot show what the
  car would then have done, or what the model would have seen next.
- **Recorded video, not sensor frames.** The model saw the camera frame; the replay sees the lossy recording of it.
- **Rebuilt inputs.** Turn desires are not logged and stay zero, which matters most in turns. Lane-change desires are
  rebuilt from the logged lane-change state: the model is sent a pulse on the first frame of a lane change, and the
  pack sends it on the first frame it keeps that the log shows in the starting state. A lane change that starts in
  frames left out of the pack (`--skip-frames`, or model runs with no recorded camera frame) therefore has its
  pulse on the first kept frame after, later than the car's model had it, and one that both starts and leaves the
  starting state inside frames left out has no pulse at all. Action times follow this tree's rules, which older
  builds did not share; `--lat-action-t` and `--long-action-t` override them.
- **Times in whole microseconds.** The loop takes every time as whole microseconds since the run began and
  compares those, so a reply of exactly 46 ms is on time and one ending exactly on a slot leaves that slot to be
  sent, whatever the clock read when the run started. Each slot is placed on its own (slot *i* at the nearest
  microsecond to *i* / rate), so a period that is not a whole number of microseconds, as at 30 Hz, does not drift.
  A rate above a million hertz has slots closer than the clock counts and is refused.
- **A sleep that overruns.** The loop sleeps until a slot and reads the clock again on waking. Woken inside the
  slot, it sends the frame, late from the slot. Woken after the whole slot has passed, it skips that slot and
  sends the one under way: a comma would run its model on the newest camera frame, not on one already replaced.
- **Number types.** Outputs, packed inputs and frame ids are held in memory and on disk as float32, float32 and
  int64 in the byte order of the machine that wrote them, and arrays of any other type are refused, not converted.
  Identities are hashes over little-endian bytes, so they are the same on any machine. Logged values in a pack keep
  the float type the log gave them and are compared as float64.
- **Handover rules on an idealised link.** The rules are JetLink's, first frames included, but the bench is not a
  comma on a cable: see "Handover rules" for what it scores differently.
- **Empty history at the start.** A replay begins with no history; comparisons leave out the first 100 frames.
- **CPU arithmetic.** The reference computes in onnxruntime on a CPU. A Mac's CoreML engine computes parts in fp16
  and will differ slightly; `compare --against` reports by how much.
- **Parity gate is coarser than upstream's.** `compare` pools each output slice; JetLink's `scripts/verify_parity.py`
  tests every column. Use upstream's script to qualify a backend.
- **Pacing.** The loop sends one frame at a time. A comma sends the next frame while a late one is outstanding; here
  the covered slots are recorded as skipped. Both count as missed deadlines.
- **The upstream checkout check** trusts the local git binary and the checkout's object store to say what the
  pinned commit contains, and covers the `jetlink/` package only, not the rest of the checkout.
- **A server is taken at its word.** See "Results are private" above: nothing here can show which weights a server
  computes with, or that it is the software it says it is.
- **Packaging.** RivPilot's release build copies tracked files, with a short exclusion list that does not name this
  package, so these files would be present in a release build. They are inert there: nothing starts or imports
  them, importing them runs nothing, and they hold no weights, recordings or results (all tested). They are not
  needed on a device, and excluding them from the release is a change to release tooling that this work did not make.
- **Not covered at all:** USB, the comma's own JetLink code (RivPilot has none), model download and pick handling,
  heat over a long drive, and anything about how the truck would drive.

## Provenance

Written for RivPilot; no file here is copied from JetLink or from another project. JetLink (MIT) is used only by
importing a verified checkout. Its timing constants, the wire format the stand-in server speaks, and the pass rule
of its parity script are restated here from its documentation and code at the pinned commit, with the source named
where each is used. The input rebuild restates rules of this repository's own modeld (the nearest-pixel warp, the
desire pulse, the action times, the acceleration read from a plan and its smoothing) so that it can run without the
driving stack; those are openpilot's (MIT), and `segment.py` and `compare.py` name the functions they follow.
