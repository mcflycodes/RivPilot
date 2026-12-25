# Rivian lane centering

The driving model plans a path that tends to follow wherever the truck already is in its lane, so
a truck that starts off to one side can stay there. Lane centering closes that loop. It reads the
two lane lines the model sees, works out how far the truck sits from the middle between them, and
adds a small steering correction toward the middle. It is ported from AdventurePilot, where
RivPilot's earlier builds ran it. It runs on a Rivian only, and only where it has been turned on:
the switch is off until you turn it on while parked. Other cars never run it.

It is a correction, not a second steering system. It is added to the model's steering request
before every limit: the planner's lateral jerk and lateral acceleration limits, the car port's own
angle limits and the panda safety checks all bound the sum exactly as they bound the model's
request alone. The correction itself is capped as well. It treats both sides the same: a truck
sitting left is steered right by the same amount a truck sitting right is steered left, and there
is no fixed trim.

## When it acts

Both lines must be clearly seen and the lane must be an ordinary width. It then acts only above a
low speed and only outside a small deadband around the middle. It steps aside, releasing what it
was adding over a fraction of a second, when:

- a turn signal is on or a lane change is under way
- you are steering, and for a full second after you let go, whatever else on this list is true at
  the time. The part of RivPilot that steers also waits that second whenever it starts, including a
  restart in the middle of a drive: it cannot know when you last steered
- either line is faint or uncertain, or the lane is unusually narrow or wide
- the model's own measure of how sure it is of its path cannot be read
- steering assist is not active, or the model's output is not valid
- a steering maneuver test is running

Two more cases are not a fade. Lane centering is added only to a steering request the driving model's
process has said holds nothing beside the model's own steering. On any other request it adds nothing
and drops what it was adding at once. The same happens when the stored settings stop selecting lane
centering in any way but the switch stored as off: a setting that cannot be read, the switch or
the record of its parked choice gone from the store, one of its own settings missing or not usable,
or a leftover of an earlier build's Blendful switch that says on. Only a switch that somebody stored
as off is eased out. A switch that is simply not there any more was turned off by nobody, and is not
treated as if it had been. The steering this leaves still passes through the same limits as any other
change. And lane centering does not come back from such a drop by itself: see
[How the setting is stored and checked](#how-the-setting-is-stored-and-checked).

With One-Line Mode off, one line going faint is on that list like anything else: what was being
added fades out whichever way it points, inside the cap described below. With One-Line Mode on,
that mode takes over instead, and has stricter rules of its own.

On a straight road, when the model is confident and has moved well away from the middle, lane
centering progressively gives way to it, on the view that a large confident departure is
deliberate. A curve is the exception: there the model is given no say, whatever Let the Model Sit
Off Center is set to, because a model well off the middle in a bend is usually cutting the corner.
Centering keeps working there with a tighter cap instead: a sideways push of at most 0.4 m/s².

That cap is on the correction actually being added, not only on what it is building toward. A
correction built up on a straight drops inside it on the first frame of a curve. The cap is lifted
only while both lines are trusted and measure the lane as straight, so it also holds in One-Line
Mode and while a correction is being released, where the bend of the lane is not measured. A drop
this causes goes through the same steering limits as everything else, so the wheel still moves
smoothly.

## How the setting is stored and checked

Lane centering is the only optional feature that adds anything to the model's steering request.

- **On only where it was turned on, parked.** Lane centering runs only where two things are
  stored: its switch exactly on, and beside it a record that the switch was turned on while the
  truck was parked. One thing stores that record: turning lane centering on while parked, from a
  settings screen, from Sunnylink, or by putting back a backup that holds it as a chosen, whole
  configuration (see [Blendful is gone](#blendful-is-gone)). The record is stored straight before
  the switch, and the parked check is asked before each of the two writes. Lane centering comes on
  with the second of them, the switch, and with nothing before it. So where the switch is already
  stored on without the record, or cannot be read, turning lane centering on stores that switch
  off first: the record is never written beside a switch that may be on, where it would turn lane
  centering on before the last parked check. Whatever stops in between, a parked check that
  fails, a write that does not land, or a restart, leaves it off. A switch that is stored
  on without the record is not a choice, however it got there and whatever else is stored beside
  it: lane centering does not run, both screens show it off, and the next start stores it off.
  That is what an update from a build that declared lane centering on by default leaves. The
  switch on and every one of its settings valid cannot be told from a default that nobody chose,
  so they are never taken for a choice. Turning lane centering off takes the record away with the
  switch, and so does a start that stores the switch off. After either, nothing but turning it on
  again while parked makes it a choice: not a default, not a value another build stores, and not a
  switch that is found on again. A build before this one has no such record and deletes it when
  it starts, so going back to an earlier build and forward again leaves lane centering off, even
  where that build kept or stored the switch on.
- **Turned on only as a whole configuration.** Lane centering has seven settings of its own
  beside the switch (see [Settings](#settings)). It can be turned on only while every one of them
  is stored as a value of its own type inside its own range. They are read together with the
  switch, the record and whatever holds lane centering off, at one moment, before anything is
  stored, and all of it is read once more after the switch has landed. Where one of the seven is
  missing or cannot be used, nothing is stored and lane centering stays off, from a screen, from
  Sunnylink and from a backup alike: a start would not keep such a switch on, so it is not turned
  on in the first place. Where the second reading does not find the whole parked choice, because
  something else changed a setting or turned lane centering off in between, the switch is stored
  off again and the record taken away. To put a missing setting right, restart while parked,
  which stores its default, or set it while parked. A setting stored as a value that cannot be
  used has to be set again while parked. Then turn lane centering on.
- **Steered with only as that whole configuration.** Steering reads the seven settings together
  with the switch, the record and whatever holds lane centering off, at the same moment, each
  time it reads its settings. Where the switch is on beside its record and one of the seven is
  missing or stored as a value that cannot be used, lane centering does not run, and both
  screens show it off: it is not steered with on a default in that setting's place, which nobody
  chose it with. And the seven values steering uses are the ones from that very reading, the ones
  that made the configuration whole. It reads none of them a second time, so a value stored
  between two reads cannot be steered with as its default or as the end of its range. While the
  store is busy the settings read last stay in use together with the switch read last, and go
  with it. The next start stores such a switch off. Nothing RivPilot stores leaves the
  seven in that state. It takes a value lost from the store or written into it by something
  else.
- **What was lost does not come back by itself.** Steering reads its settings every three
  seconds. When one of those readings finds that the choice it was steering with is not whole
  any more (the switch or its record gone or unreadable, one of the seven settings missing or
  not usable, a leftover in the way), what lane centering was adding is taken out on the next
  steering frame, with no fade. From then on that drive adds nothing, whatever is stored later:
  the switch or the setting put back is not a choice made while parked. Steering also asks the
  store, once and without waiting for it, to hold lane centering off. Both screens then say to
  restart while parked. The restart stores lane centering off, and it is on again once you turn
  it on while parked. A store that is merely busy is not that: the settings read last stay in
  use as described below, and nothing is lost. Neither is the switch turned off while parked:
  that is eased out, and turned on again while parked it runs again. Until the reading that
  finds it, nothing changes: a value that goes missing just after a reading is steered with
  until the next one, up to three seconds later, or a second more if the store is busy just
  then.
- **Turning it on again stores nothing.** Where lane centering is already on as that whole parked
  choice, asking for it again writes nothing: it is read once more and reported as it reads
  then. So a request that is refused part way, because a drive started, takes nothing away from a
  choice that stands, and a request that had read it as on cannot put back what another one,
  turning it off at the same moment, has just taken away.
- **Its own settings never complete a choice.** One of the seven settings is stored, from a
  screen, from Sunnylink or from a backup, only where that cannot make what is stored read as a
  choice at a later start that is none now. That is the case where the store itself keeps lane
  centering off (the switch off or not stored, no record, or the hold), and where lane centering
  runs as a whole parked choice at that moment, with all seven settings usable before the write.
  In the one state left, lane centering not running with nothing in the store saying so, it is
  first stored off, as the start that found it should have stored it, and the setting is stored
  only once the store was read as keeping it off. That state is told from the store alone, so it
  is the same for every writer, also one that was not launched by the start that held lane
  centering off. If it cannot be stored off, or the store cannot be read, the setting is not
  stored. The parked check stays the last thing before each write.
- **No default turns it on.** Where no value is stored the switch is off, and that does not depend
  on what any build declares as its default. A stored value can go missing without anyone choosing
  that. A build that does not have the setting deletes it when it starts, so an update from such a
  build, or going back to one and forward again, leaves nothing stored. RivPilot then starts with
  lane centering off and stores off, with the archive of earlier settings left unread, and it
  stays off until you turn it on again while parked. An empty value, which a write cut short can
  leave, is stored as off at the next start too. Any other value that is not a plain on or off is
  left as it is: lane centering does not run, both screens show it off, and turning it on while
  parked stores a plain on. Choosing the setting is not the same as steering with it: everything
  under [When it acts](#when-it-acts) still decides, frame by frame, whether anything is added.
- **Only a plain on or off counts.** The setting is on when its stored value is exactly `1` and off
  when it is exactly `0`. A value that is empty, holds anything else, or cannot be read is neither,
  and is never taken for a default or for off: lane centering does not run. A setting that was
  never stored counts as off, and only when the stored values themselves could be opened and that
  setting is simply not among them.
- **Read as the store held it at one moment.** The switch, the record of the parked choice,
  whatever holds lane centering off and the seven settings are read together. While they are read, the settings store is
  held so that no change can land in the middle of the read, whatever is making it: a screen,
  Sunnylink, a backup being put back, or anything else that saves a setting. Steering never waits
  for the store. If a setting is being saved at the moment the value is wanted, the one read last
  stays in use and the store is asked again on every steering frame. That lasts a second from the
  first time the store was found busy, or as many steering frames as fit in a second, whichever
  ends first, and being busy again does not start the wait over. After that lane centering does
  not run until the store has been read. The second is counted on the steering loop's own clock.
  On the road that is a clock that only runs forward, so a loop that stalls does not stretch the
  wait. In a replay it is the time recorded with each frame, so the wait is the same however fast
  the replay runs. The same goes for how often the setting is read again, every three seconds: on
  the road that is counted on the running clock, and in a replay on the recorded time, so a replay
  reads its settings at the same frames however fast it runs. A store that cannot be read for any
  other reason is an answer at once: lane centering does not run.
- **Chosen while parked.** The switch can be changed only while parked, on both device screens and
  through Sunnylink. Nothing in RivPilot can store it on without a parked check: the one step that
  stores it on takes the caller's check as a required part and refuses when there is none, when
  it fails, or when it answers anything but a plain yes. That step is the only time a
  screen stores the setting: a switch does not write its value a second time after the press, so a
  remote change that lands right behind a press is not undone.
- **One writer at a time.** A screen, Sunnylink and a backup being put back take turns at the
  switch, its record and the seven settings, on the device as a whole: whoever turns lane
  centering on or stores one of the settings does it in a turn of its own, and a request or a
  backup stores everything it holds of them in one turn. So what a writer read is still what is
  stored when it writes, and two changes made at the same moment cannot cross. A writer waits up
  to a second for its turn. If it does not get one, it stores nothing of them and says so.
- **Turning it off is never held up, and stands.** Off waits for no turn. Where another writer is
  in the middle of turning lane centering on at that moment, that writer is told, checks before
  each thing it stores and again once its switch is stored, also where it could not read that
  switch back, and stores lane centering off again: off wins over every turn that began
  before it, and that writer reports its own change as not saved. That holds for an off made in
  the very moment the other writer got its turn, too. A Sunnylink request or a backup that turns
  lane centering off stores that first of everything it holds, lane centering's or not, and
  before it waits for a turn for anything else. So neither a drive that starts while the request
  is being stored nor a backup being put back at that moment gets in ahead of the off. Something
  that turns lane centering on afterwards is a later choice. Once off was asked for while parked, lane centering
  is off even if the switch itself could not be stored: the record of the choice is taken away,
  so the switch selects nothing and the next start stores it off. Off is reported as saved only
  where what is stored keeps lane centering off by itself, whatever the other writer goes on to
  store: that writer told and the record gone, or else lane centering held off until a restart,
  which is what happens where the writer could not be told or the record could not be taken
  away. Where none of that could be had, turning it off is reported as not confirmed, never as
  saved.
- **Stored, then shown.** A press is stored away from the screen's drawing, one press at a time in
  the order they were made, so the screen keeps responding while a setting waits its turn or for
  the disk. Right before a screen stores the setting it checks again that the truck is parked: by
  the stored parked flag reading exactly on, and by a device state that arrived within the last
  two seconds and is valid. Without both, nothing is stored. That check is the last thing before
  the write, for a screen and for Sunnylink alike. Whatever a change has to wait for comes before
  it, and the check itself waits for nothing, so a drive that starts during any of that wait is
  seen. Every change is read back from the store afterwards, and only the stored value itself
  counts: a setting that was never stored is not taken for its default here. That leaves three
  outcomes. Read back as written, it is saved. Not there, it is not saved. And where it was handed
  to the store and could not be read back, because the store stayed busy, it is called neither. A
  switch shows what is stored as soon as that can be read, so a change that did not land is not
  shown and one that did is. Sunnylink reports a setting as saved only once it has been read back,
  says so when one could not be confirmed, and tells the page to look again whenever anything was
  or may have been changed. A request it could not store in full says which settings were saved
  and which were not.
- **The same for lane centering's own settings.** Everything on the Customize Lane Centering
  screen (position in the lane, how far the model may sit off center, strength, tolerance, and
  One-Line Mode with its two distances) is stored the same way. The screen locks those controls
  as soon as the device says a drive has started, without waiting to see the ignition, and
  whenever it has no valid device state from the last two seconds to go by. A touch is stored
  away from the screen's drawing, the parked check with the stored parked flag is the last thing
  before the write, and the value is read back. A control shows what is stored, so a change
  that did not land is not shown, and one made from Sunnylink while the screen is open is, and
  is what the next touch steps from. Sunnylink, and a backup being put back, report each of
  these settings as saved only once it has been read back: one that could not be stored stops
  the request there and is named, with what was saved before it, and one that could not be
  read back is called neither saved nor not saved. That holds on every car.
- **The same parked evidence for every writer.** Sunnylink and a backup being put back store the
  switch and these settings only on what the screen needs: a valid device state of their own, no
  more than two seconds old, that says no drive has started. The stored parked flag still reads
  parked at the start of a drive, so it is not enough on its own. Without that evidence a
  request that names one of them is refused whole, and it is asked again right before each
  write. A value that is not a finite number is stored by nobody. The screen shows a stored
  value as its default when that is no number, and as the end of its range when it lies outside
  it. Lane centering does not run beside such a value.
- **What Sunnylink and a backup send is judged as it was sent.** For the switch and its seven
  settings, a value counts only as exactly what that setting can hold: a switch spelled as on or
  as off and nothing else, a number written as a plain number that is finite and inside that
  setting's own range. Empty text, other text, text with anything around it, a number out of
  range, and a value that is not text at all are none of those. Nothing is made of such a value,
  and it is never read as off for want of being on. A Sunnylink request that holds one is refused
  whole. A backup that holds one for a setting does not put that setting back and does not turn
  lane centering on, and one that holds the switch that way puts the switch back off. A request
  or a backup that names any setting twice, in the same spelling or in another mix of capital and
  small letters, is refused whole and nothing of it is stored: which value was meant cannot be
  told. That includes the Blendful switch of an earlier build, so it cannot be named as off in one
  spelling and as on in another. Both are checked where the text that was sent is read, before
  it is made into a list of settings in which a name sent twice would keep only its last value.
  For a Sunnylink request that covers every part of the request, not only its settings.
- **Checked on every steering frame.** The model's process says, with every steering request it
  publishes, what that request holds beside the model's own steering, and names the one message
  it is talking about: by the time that message was made, which no later message has, and by the
  frame and the request in it. Both of RivPilot's model processes add nothing and say so. Lane
  centering is added only to a request it holds exactly that statement for. A request with no
  statement, a statement about a different message, a statement from a build that does not make
  one or does not name the message, one that arrives marked invalid, or one that says the request
  holds Blendful, as a build that had Blendful said of its requests, gets no correction, and what
  lane centering was adding is dropped on that frame. A model process that restarts and sends the
  same frame and the same request again sends a new message: nothing said before covers it. The
  wait after you steer still counts down on such frames. Only the last two statements are kept,
  and one that names no message takes a place like any other, so nothing is kept longer because
  later statements could not be matched to a message. What a statement said is not lost when it
  is dropped to make room: a later statement about that message, or about an older one, counts as
  nothing said. The model's process names its messages in rising order, so nothing it sends is
  affected.

**Can the setting change while it is being read?** Hardly, in normal use. The setting is read
only during a drive, and a screen, Sunnylink and a backup being put back each check that the truck
is parked right before saving, after anything the save had to wait for. A change could reach a
drive only if the drive started between that check and the write that follows it at once. Reading
it as the store held it at one moment does not rely on that. It covers every change saved through
the settings store. A file written into the store's folder by hand is not such a change. The check
on every steering frame holds either way.

### Blendful is gone

Earlier builds also carried Blendful, a feature of the downloadable driving models that nudged the
steering request toward the middle of the lane inside the model's process. RivPilot has standardized
on lane centering and no longer has Blendful: nothing computes it, there is no switch for it on
either screen or in Sunnylink, the on-road display draws nothing for it, a remote request cannot
store it, and a backup does not put it back. This holds on every car and with every driving model,
the Default one and the downloadable ones alike. The message fields that carried its telemetry, and
the value a build with Blendful used to say a request held some of it, are kept so that older
recordings still read. RivPilot never sets them. A replay of a drive recorded with Blendful running
gets no lane centering on those requests, as before.

Taking Blendful away must not turn lane centering on. On a build that had both, a truck with both
stored on ran neither, and one with only Blendful on had not chosen lane centering. So:

- **At every start, before anything else reads a setting.** An earlier build kept its Blendful
  switch in the settings store. RivPilot reads it one last time, with the lane centering switch,
  the record of the parked choice and lane centering's seven own settings, all as the store held
  them at one moment. Lane centering stays on only as the whole configuration that was chosen
  while parked: its switch stored exactly on, the record of the parked choice stored exactly on,
  nothing holding it off, the Blendful switch not there or stored exactly off, and each of the
  seven settings stored as a value of its own type inside its own range. Anything else found with
  the switch on is not that: no record of a parked choice, Blendful on beside it, a Blendful value
  that cannot be read, or a switch whose own settings are missing, unreadable or out of range.
  Lane centering is then stored off and the record is taken away, and it stays off until you turn
  it on while parked. A switch that cannot be read at a start is treated the same, whatever is
  stored beside it: it is not left to come back on by itself once it can be read again. Its seven
  settings are left as they are. Nothing at a start ever turns lane centering on. Only after that
  is the Blendful value deleted with every other stored file RivPilot has no setting for, and the
  default stored for every setting that has no value. With the record gone, neither of those can
  make what is left read as a choice.
- **Where a start cannot store it off.** If the switch has to be stored off and the store will
  not take the write, the switch is removed instead. If that fails too, or the record cannot be
  taken away, lane centering is held off: by a value of its own in the store, which is made
  directly where the store will not write it, and in the environment of every process that start
  launches. While it is held off lane centering does not run and cannot be turned on, from a
  screen, from Sunnylink or from a backup, and both screens say to restart while parked. The
  cleanup of leftovers and the storing of defaults lift nothing, and after them the start tries
  once more to store everything that keeps it off. The hold is lifted only by a later start that
  finds the switch not on and the record gone. If this step of a start fails outright, the same
  is done before the start goes on. Other functions are not affected: the start continues, and
  everything else runs as usual with lane centering off.
- **Where a start can store nothing at all.** Then nothing in the store keeps lane centering off:
  no hold, the switch still on and the record still there. The start tries again before it
  cleans up. While the store still holds nothing, the cleanup leaves the Blendful value and every
  other stored file RivPilot has no setting for where they are, and no default is stored for any
  of lane centering's seven settings that is missing. Those are what show the next start that
  the switch was not a chosen, whole configuration, so they stay until the store holds lane
  centering off: through that start, and through the cleanups RivPilot makes when a drive starts
  and ends. A start that is cut short there, by a crash or a power cut, leaves the next start
  everything this one went by. Every setting the cleanup is meant to clear is still cleared, and
  every other setting still gets its default.
- **While a leftover is still in the store.** If that file is in the store and does not say off,
  lane centering does not run and cannot be turned on, from a screen or from Sunnylink. Both
  screens say to restart the device while parked. The start then settles it as above. In
  ordinary use the file never outlives a start.
- **Sunnylink.** A request that names Blendful stores nothing for it. A request that turns lane
  centering on and also names Blendful as anything but off is refused whole: it asks for both.
- **A backup being put back.** A backup made on an earlier build can hold Blendful. It is never put
  back. Lane centering comes back on from a backup only as a chosen, whole configuration too: the
  switch on, the record of the parked choice in the backup as on, all seven of its own settings in
  the backup as values inside their ranges, and the backup holding no Blendful, or holding it as
  off. It is then turned on the same way a screen turns it on, with the parked check, which stores
  this device's own record. A backup that holds the switch on without all of that puts it back
  off. That includes every backup made before the record existed. A backup that does not hold the
  switch leaves the stored one alone. The record and the hold are never put back from a backup as
  they stand, and Sunnylink cannot write either. Everything a backup holds of lane centering is
  put back in one turn, and it comes on only with exactly the seven settings the backup holds:
  lane centering is stored off before the first of them, they are stored, and it is turned on
  only if each of them is then stored as the backup's value, and stays on only if all seven
  still read that way once the switch has landed. A restore that stops part way, or a device
  that loses power in the middle, leaves lane centering off, not on beside some of the backup's
  settings. If something else turned lane centering off or changed one of the settings in the
  meantime, it is not turned on, and the restore says the switch was not saved. A Sunnylink
  request that turns lane centering on together with some of its settings is stored the same
  way, and one that turns it off stores that before any setting it holds.
- **A backup being made.** A backup holds lane centering as on, with its record, only where the
  truck runs it as a whole parked choice at that moment, and then the switch, the record and all
  seven of its settings go into the backup from one reading of the store. A backup collects the
  settings one at a time, and something else may change one of them and turn lane centering on in
  between: taken from one reading, the backup never holds lane centering on beside a value it was
  not on with. The seven settings go into every backup from that one reading, whether lane
  centering is on or off, and the reading is made in a writer's turn, so it is never taken from
  the middle of another writer's changes. A setting the store does not hold as a value of its
  own type is left out, and where no turn or no reading can be had the backup holds none of
  the seven. Made while lane centering is held off, or while the switch is on without its
  record, beside a leftover that is on or cannot be read, beside a setting of its own that is
  missing or cannot be used, or cannot be read itself, the backup holds the switch as off and no
  record, and says that lane centering was held off. Putting such a backup back turns lane centering off, on this truck after
  any number of restarts and on any other. A backup that says lane centering was held off never
  turns it on, whatever else it holds.

**After updating from an earlier build.** A build before this one stored lane centering on by its
own default, with no one choosing it, and kept no record of a choice. Such a value cannot be told
from a choice, so RivPilot does not guess: the first start on this build stores lane centering
off, on every truck coming from such a build, and leaves its seven settings as they are. Turn it
on once while parked. From then on it is kept through every start, as long as the configuration
stays whole.

**What is left to chance.** A start that can store nothing at all, not the switch, not the record
and not the hold, holds lane centering off only for the processes of that start, through their
environment. If the store then takes writes again before the start is over, the hold is stored
for the starts after it. If it never does during that start, the next start has only what is in
the store to go by, which is everything this start found: the leftover and the missing settings
were left in place. It settles that under the same rules. One thing reads differently then: a
switch that is on beside its record, with all seven settings stored and no leftover, in a store
that could not be read at one start. Nothing in it says it was not chosen, and the next start
that can read it keeps it on.

Three more things follow from the rules above. All of them leave lane centering off or leave a
setting unchanged, and none turns it on.

- A setting of lane centering's own that is missing or stored as a value that cannot be used
  keeps it from running and from being turned on, and neither screen says why. Setting that value
  again while parked puts it right, and so does a restart for one that is missing. Where lane
  centering was on, setting the value stores it off first: turn it on again afterwards.
- A change that has to wait more than a second for another writer's turn is not saved, and says
  so. A backup being put back keeps its turn from the first of lane centering's settings to the
  switch, so a screen touch or a Sunnylink request made in that time can be refused. Off is never
  refused for that.
- A backup or a request that was turning lane centering on when something else turned it off
  reports the switch as not saved, with the settings it stored before that left as stored.
- A setting change is refused while the store cannot be read or stays busy, and after a start
  that could store nothing for as long as the store still takes nothing that keeps lane centering
  off. The screen shows the value that is stored, and Sunnylink reports the setting as not saved.
- Everything here covers what RivPilot's own screens, Sunnylink and backups write. A value put
  into the store by something else is judged at the next start, and by the steering process as
  it reads the switch and its record. A process that was not launched by the start that held
  lane centering off in its environment does not see that hold. It sees what is stored.

Other cars are not affected by lane centering: it never runs there.

## Settings

Steering settings, on a Rivian. All of them can be changed only while parked, on the device and
through Sunnylink.

| Setting | Default | Meaning |
|---|---|---|
| Lane Centering | Off | The whole feature. Off returns steering to the model's request alone. |
| Centering Strength | 0.60 | Share of the computed correction that is applied. |
| Close Enough To Center | 2 cm | Distance from the middle inside which nothing is added. |
| Let the Model Sit Off Center | 1.0 | How far a confident model may override centering on a straight road. 0 never gives way. Has no effect in a curve or in One-Line Mode. |
| Position in Lane | 0 cm | Aim point relative to the middle. Positive is right. |
| One-Line Mode | Off | Where only one line is visible, keep a set distance from it instead. It only ever steers away from that line, and only as far as the other side of the road leaves room. What it adds is taken away at once, not faded, when it stops acting. |
| One-Line Mode distances | 1.5 m | How far One-Line Mode stays from an edge line, and from a center or lane line. |

The tuning defaults match what RivPilot's earlier builds ran. The switch does not: those builds
ran lane centering unless it was turned off, and here it is off until it is turned on. A stored
tuning value that is not a finite number, or lies outside its range, is not steered with: lane
centering does not run beside it. The screen shows such a value as the setting's default, or as
the end of its range.

What carries over from an earlier build depends on which build the truck ran last:

- Updated straight from a RivPilot or AdventurePilot build that had lane centering: the seven
  tuning values are kept as stored. The switch is not kept on. Such a build stored it on as its
  own default and kept no record of a choice, so a switch you turned on cannot be told from one
  nobody chose, and this build does not guess: the first start stores it off, whatever is stored
  beside it. A switch stored off stays off. Turn lane centering on once while parked after
  updating if you want it. From then on it is kept, as described under
  [Blendful is gone](#blendful-is-gone).
- Updated from a build with only Blendful on: lane centering stays off. Nothing replaces Blendful
  for you. Turn lane centering on while parked if you want it.
- Updated from a RivPilot 1.0 build without lane centering, or returned to this build after going
  back to one: nothing carries over. Those builds remove the stored values when they start, so
  this build starts with lane centering off and the tuning at the defaults above, also if you had
  it on before. The values the first migration found are still in
  `/data/params/d.rivpilot-v1.json`, the archive it saved, but nothing is put back from it, and it
  never held anything set on this build. Turn lane centering on again while parked if you want
  it, and set the tuning again.
- Going back to an earlier build is outside what this build controls. A build that had lane
  centering on by default stores on where it finds no value. A build that has Blendful finds no
  Blendful value after this build has started once, because this build deletes it, and stores its
  own default, off. If the Blendful value is put back from somewhere else, a copy of the settings
  made before the update or a backup restored on that build, that build runs Blendful again as it
  did. Check both switches while parked after going back, before you drive.

## Differences from AdventurePilot

- Off until it is turned on, and off again wherever its stored value has gone missing.
  AdventurePilot ran it by default.
- Runs on a Rivian only, and every setting is parked-only. AdventurePilot let strength and
  deadband change while driving.
- No on-screen indicator and no logged telemetry. AdventurePilot published the correction in a
  message field that this base does not have, and adding a field the car process does not know
  stops it. The correction can be worked out afterwards from the logged model output and car state.
- AdventurePilot's separate off-track compensation is not part of this port.
- The command of a steering maneuver test passes through uncorrected.
- The only optional steering correction. AdventurePilot also carried Blendful, and its lane
  centering did not look at it, so the two could be added together.
- The wait after you steer starts and runs down whatever else is holding centering off, and
  lasts the whole second after you let go. In AdventurePilot a press during a turn signal, a lane
  change, a slow stretch or a disengagement did not start it, and it ended a frame early.
- One-Line Mode never adds more than it asks for on that frame. In AdventurePilot only what it
  asked for was limited, and what was added was smoothed toward it. So when the visible line
  changed sides or took over from two-line centering, the old push pointed at the new line for
  about a quarter of a second, and when a road edge or the middle of the lane left less room on
  the far side, the old push carried on toward it for longer. Here the push is cut to what the
  frame permits at once: nothing toward the line, no more than the far side leaves room for, and
  nothing on a frame the mode is not acting, whether its line is still there or not. What One-Line
  Mode adds is never faded out, and only building up is smoothed. When the other line comes back
  and centering between two lines takes over, it keeps no more of that push than it asks for
  itself on that frame, and none of it the other way; from the next frame on it is ordinary
  two-line centering. The steering limits still shape how the wheel moves.
- A frame where the model's path uncertainty cannot be read is not acted on, in One-Line Mode as
  well, which does not otherwise use it. In AdventurePilot two-line centering treated it as a
  model with no confidence, which gave centering its full strength, and One-Line Mode did not
  look at it.
- The curve cap bounds the applied correction and holds wherever the bend is not measured, as
  described above. In AdventurePilot it bounded the target in a measured curve only, so One-Line
  Mode and a fade could carry more.

## Limits

It relies on painted lines. Worn or missing paint, construction zones, splits and merges can leave
it with nothing to act on, and it then does nothing. It also does nothing on a steering request it
has no statement for, which includes every request from a model process built before the statement
existed, and a replay of a drive logged by such a build. It cannot keep the truck in its lane by
itself and it does not change what RivPilot is: a driver assistance system that needs your hands
and attention. See [LIMITATIONS.md](LIMITATIONS.md) and [SAFETY.md](SAFETY.md).
