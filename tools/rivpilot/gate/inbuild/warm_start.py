"""Build gate: starts a replayed process with the state a mid-drive window cannot rebuild by itself.

The replay engine launches this module in place of the real one when the worker asks for a warm start. It
runs inside the build under test, so it only uses the standard library and that build.

One rule holds for every hook: it may give a process state from before the replay, and it never replaces
something the build decided. State is written before the build's own step, so that step has the last word:
a reset, a limit or a revocation the build makes in the same cycle stands. Every value comes from the
recording, nothing is tuned, and no output of the build is touched. Each hook says what it did, and the
worker puts that in its notes. A hook whose target the build does not have does nothing and says so.

Hooks, by process:

card
  lateral_permission  The Rivian angle harness port remembers that the driver switched steering assistance
                      on. That happened before the window. A port started mid-drive reads the car's messages
                      one at a time, and until its readers have all filled it judges half a bus. Nothing is
                      given or put back meanwhile. In the first cycle with a complete bus, before the port's
                      step, a port without the permission gets it once, if the recording has said by then,
                      in a sample no older than a few cycles at that moment, that it is on. A sample from
                      after that moment says nothing about it. A port that took it back while filling gets
                      it only when it is also the build that made the recording. In every other case the
                      replay is marked as not started in the recorded state and the scenario is not judged.
  steer_channel       The recording was steering on the angle channel when the replay starts. The port only
                      starts an angle request when the rack reports the channel free, and a rack that is
                      already steering on it never does, so a port started mid-drive would take the torque
                      channel and stay there. Once, during the first second and not before the recorded
                      frame that shows it, when the car's own messages show the rack steering on the angle
                      channel, the port is told before its step that steering was already on. The first
                      second is the recording's: it ends at a log time the worker read from the recording,
                      however few cycles the port has run by then, and after 100 cycles in any case. A fault, a
                      pause, hands on the wheel or an override in any cycle before that, steering or idle,
                      before or after the recorded frame, or steering switched off, ends this for good.
controlsd
  long_integrator     The integral term of the longitudinal PID is state from before the replay. It is given
                      once, before the build's step in the control cycle that follows the last controller
                      state recorded before the window, and only if the replayed controller was regulating
                      before that cycle and the term is one its own limits allow. The build's step then
                      integrates, limits and resets it as it would any term of its own.
plannerd
  camera_can          Not state from before the replay, and not a one-time hook: an input and a clock. The
                      Rivian planner reads the car's CAN by itself, on a socket of its own, for the speed
                      limit its camera shows, and it measures how long a sign has been shown with the
                      clock of the computer it runs on. The worker publishes the recorded CAN messages to
                      the planner as they were recorded: in their order, with their time and validity, up
                      to the model message that starts each planner cycle. The reader's own first drain,
                      which it throws away, is its own. This hook gives the reader the log time of that
                      model message as its clock, in place of the time the replay happens to take, and it
                      writes down what each drain held and each time it gave, so that the worker can
                      check them against the recording. It says that it is in place, and whether the
                      planner made a reader, so that a report with nothing in it is never read as either.
                      Nothing the reader decides is touched or given: no sign, no limit, no qualification.
                      A reader that asks the clock for anything the replay cannot say
                      fails, and that is reported.
"""
import hashlib
import importlib
import json
import os

ENV = "RIVPILOT_GATE_WARM_START"
START_UP_FRAMES = 100

# where the decisions go; the worker names the file
REPORT: list = [None]
DECISIONS: list = []


def owner_only(path, flags):
  """An opener for open(): a report this makes is made for its owner alone, whatever the umask (as the worker's
  own files are; this file is loaded by itself into the replayed processes and imports nothing of the gate)."""
  return os.open(path, flags, 0o600)


def tell(hook, applied, why="", unsettled=False):
  """One line per decision, written at once: the process is killed when the replay ends. unsettled: the
  replay did not start in the state the recording shows, and the gate cannot say that this is the build's doing."""
  decision = {"hook": hook, "applied": bool(applied), "why": why, **({"unsettled": True} if unsettled else {})}
  DECISIONS.append(decision)
  if REPORT[0]:
    with open(REPORT[0], "a", opener=owner_only) as f:
      f.write(json.dumps(decision) + "\n")


def after_init(module_name, class_name, setup):
  try:
    cls = getattr(importlib.import_module(module_name), class_name)
  except (ImportError, AttributeError):
    return False
  original = cls.__init__

  def init(self, *args, **kwargs):
    original(self, *args, **kwargs)
    try:
      setup(self)
    except AttributeError:
      pass

  cls.__init__ = init
  return True


UNSETTLED_START = ("the recording shows steering assistance on, this replay's port does not have it after its start, "
                   + "and nothing shows that only the start caused that")


def last_message_time(parser):
  """Log time (ns) of the newest message the port's reader has taken in, or None when it does not say."""
  try:
    newest = max((max(times.values()) for times in parser.ts_nanos.values() if times), default=0)
    if isinstance(newest, str | bytes | bool):
      return None
    newest = int(newest)
  except (AttributeError, TypeError, ValueError):
    return None
  return newest if newest > 0 else None


def recorded_on(shown, now, max_age):
  """Why the recording does not say, at the log time now, that the permission is on, or None when it does:
  its last sample at or before now is one of the unbroken run of "on" samples the worker found, and recent."""
  if now is None:
    return "the port of this build does not say what time its messages are from"
  seen = [t for t in shown if t <= now]
  if not seen:
    return "the recording had not said that steering assistance was on when the car's messages were complete"
  if now - seen[-1] > max_age:
    return "the recording's last word on steering assistance was not recent when the car's messages were complete"
  return None


def lateral_permission(value):
  """The permission the port held before the replay. value: shown, the log times (ns) of the recording's
  samples that show it on, an unbroken run from the first cycle; max_age, how old the last of them may be
  when it is used (ns); until, the log time (ns) up to which the worker looked at the recording, and so the
  latest moment those samples say anything about; frames, the number of cycles from the start that span
  covers at the port's rate; same_build, whether the build replayed is verifiably the build that made the
  recording.

  A port started mid-drive fills its readers message by message, and what it judges meanwhile it judges on
  half a bus. Nothing is given or put back while that lasts. In the first cycle with a complete bus, before
  the port's step:

  - a port that has the permission is left alone, whatever it did while filling;
  - a port that does not have it gets it once, and only on what the recording has said by that moment: its
    last sample at or before the newest message the port has read shows the permission on and is recent. A
    sample from later is not evidence for now, however soon it follows;
  - a port that took it back while it was filling gets it only when, besides that, it is the build that
    made the recording: the same code read the same frames on a complete bus then and held the permission at
    this very moment, as the recording shows, so the half bus is what made it take it back here. For any
    other build that cannot be shown. It might have taken it back on a complete bus too.

  Two things no build is given the permission over, the recording's own included. A port that was refusing it
  before it had read anything of the car (blocked from its first cycle) was not made to by half a bus: nothing
  it read made it. And a port that holds a cancel when its bus is complete (a cancel, a wait for the stalk to
  go down or back to neutral) would take the permission back in its very next step: given over that, it
  would be a start the port itself does not stand by. A third: a port that held a cancel or such a wait at
  any cycle while it was filling, and let go of it before its bus was complete. It read a request and acted
  on it; whether the same request on a complete bus would have left it with the permission is not shown by
  the recording's build being the one replayed, so that build is given nothing either. What stands is the
  port giving the permission itself afterwards.

  The span ends by the log time of the port's messages, not by a count of its cycles: cycles that come late
  or are dropped do not stretch it. A port whose newest message is from after the span is past what the
  recording was read for, whatever the count says, and whoever made the recording. The recording may show
  the permission off by then.

  Whenever the permission is not given to a port that lacks it, the replay is marked: its start is not the
  recorded one, and nothing judged on it would mean anything. From that cycle on nothing is touched: what the
  port decides on a complete bus stands."""
  hook = "lateral_permission"
  if not value:
    return
  try:
    cls = importlib.import_module("opendbc.car.rivian.harness_carstate").HarnessCarState
    bus = importlib.import_module("opendbc.car").Bus.pt
  except (ImportError, AttributeError):
    tell(hook, False, "this build keeps the permission elsewhere")
    return
  try:
    within, same_build = int(value["frames"]), bool(value.get("same_build"))
    shown, max_age, until = sorted(int(t) for t in value["shown"]), int(value["max_age"]), int(value["until"])
    if within <= 0 or max_age <= 0 or not shown or until < shown[-1]:
      raise ValueError
  except (KeyError, TypeError, ValueError):
    tell(hook, False, UNSETTLED_START + ": the gate did not say what the recording shows, and when", unsettled=True)
    return
  original = cls.update
  state = {"open": True, "frames": 0, "took_back": False, "blocked_at_first": False, "cancelled": False}

  def held(port):
    return bool(port.grant.granted), bool(port.grant.blocked)

  def cancelling(port):
    """The port holds a cancel: one in force, or one it still waits to see undone."""
    return any(bool(getattr(port.grant, name, False)) for name in ("cancel", "require_down", "wait_neutral"))

  def settle(self, can_parsers):
    """Decide once. Returns nothing while the port is still filling."""
    state["frames"] += 1
    if not getattr(self, "angle", True):
      return done(False, "this car has no angle harness")
    try:
      granted, blocked = held(self)
      complete = bool(can_parsers[bus].can_valid)
      holds_cancel = cancelling(self)
    except (AttributeError, KeyError, TypeError):
      return done(False, "this build keeps the permission differently")
    if state["frames"] == 1:
      state["blocked_at_first"] = blocked and not granted
    if holds_cancel:
      # also one the port came with and lets go of in this very step: it is seen here, before the step
      state["cancelled"] = True
    now = last_message_time(can_parsers[bus])
    # past the span the recording was read for, by the time of the port's own messages or by its cycles
    late = (now is not None and now > until) or (not complete and state["frames"] >= within)
    if granted and not blocked and (complete or late):
      # also a port that took it back while filling and has it again: all of that was its own doing
      return done(False, "the port had the permission by itself")
    if late:
      return done(False, UNSETTLED_START + ": the car's messages were not complete while the recording still showed it", unsettled=True)
    if not complete:
      return None
    if state["blocked_at_first"]:
      return done(False, UNSETTLED_START + ": the port was refusing it before it had read anything of the car", unsettled=True)
    if holds_cancel:
      return done(False, UNSETTLED_START + ": the port holds a cancel from before the car's messages were complete", unsettled=True)
    if state["cancelled"]:
      return done(False, UNSETTLED_START + ": the port cancelled before the car's messages were complete, and has not given the permission itself since",
                  unsettled=True)
    if state["took_back"] and not same_build:
      return done(False, UNSETTLED_START + ": the port took it back before the car's messages were complete", unsettled=True)
    # what the recording has said by now, and not what it says later
    not_shown = recorded_on(shown, now, max_age)
    if not_shown is not None:
      return done(False, UNSETTLED_START + ": " + not_shown, unsettled=True)
    # before the port's step: it judges this complete bus with the permission it had, and may take it back
    self.grant.granted, self.grant.blocked = True, False
    return done(True)

  def done(applied, why="", unsettled=False):
    state["open"] = False
    tell(hook, applied, why, unsettled=unsettled)
    return applied

  def update(self, vdm_adas_status, ret, can_parsers, *args, **kwargs):
    if not state["open"]:
      return original(self, vdm_adas_status, ret, can_parsers, *args, **kwargs)
    settle(self, can_parsers)
    try:
      before = held(self)
    except AttributeError:
      before = None
    out = original(self, vdm_adas_status, ret, can_parsers, *args, **kwargs)
    if state["open"] and before is not None:
      # the port's own step, on half a bus: nothing is changed, it is only remembered
      after = held(self)
      if (before[0] and not after[0]) or (after[1] and not before[1]) or bool(getattr(self, "permission_lost", False)):
        state["took_back"] = True
      try:
        # A cancel on half a bus, or a wait one left behind, also in a port that did not have the permission
        # yet and also when it lets go of it before the bus is complete. That is not the permission lost to
        # messages that were missing: it is what the port made of a request it read, and no build is given
        # the permission over it, the build that made the recording included. Only the port's own grant
        # afterwards stands (above: the port had the permission by itself).
        if cancelling(self):
          state["cancelled"] = True
      except AttributeError:
        pass
    return out

  cls.update = update


WAIT = "wait"


def rack_refuses(controller, CS, paused):
  """Why the rack or the port is not simply steering in this cycle, whether steering is asked for or not."""
  if CS.eac_error_code != 0 or getattr(CS, "toi_fault", False):
    return "the rack reported a fault"
  if paused:
    return "the angle channel was paused"
  if getattr(controller, "hands_on", False) or CS.hands_on_level > 1 or CS.out.steeringPressed:
    return "hands are on the wheel"
  return None


def already_steering(controller, CS):
  """None when the car's messages show the rack steering on the angle channel as the recording did, WAIT
  while they do not show it yet, else why this start cannot be told from a fresh one."""
  if not all(hasattr(controller, name) for name in ("lat_active_last", "torque_active")):
    return "the steering controller of this build keeps its state differently"
  if not getattr(controller, "angle_supported", True):
    return "this car has no angle channel"
  if CS.eac_status != 2 or not getattr(CS.out, "canValid", True):
    return WAIT
  can_start = getattr(controller, "_angle_can_start", None)
  if can_start is not None and not can_start(CS):
    return "the wheel is where an angle request cannot start"
  return None


CLOCK_SLACK_NS = 60_000_000_000
START_UP_NS = 1_000_000_000  # the first second, in the recording's time: what START_UP_FRAMES is in cycles of 100 Hz


def steer_channel(value):
  """Once, from the car's own messages, before the port's step. value: at, the log time (ns) of the recorded
  frame that shows steering on the angle channel; until, the log time (ns) the first second of the replay ends
  at. See the module text."""
  if not value:
    return
  try:
    at, until = int(value["at"]), int(value["until"])
    if isinstance(value["at"], bool | float) or isinstance(value["until"], bool | float) or not at <= until <= at + START_UP_NS:
      raise ValueError
  except (KeyError, TypeError, ValueError):
    tell("steer_channel", False, "the worker did not say by when the rack has to be seen steering")
    return
  try:
    cls = importlib.import_module("opendbc.car.rivian.ext_controller").ExternalController
  except (ImportError, AttributeError):
    tell("steer_channel", False, "this build has no such steering controller")
    return
  original = cls.update
  state = {"open": True, "frames": 0, "steered": False}

  def decide(controller, CS, lat_active, now, paused):
    state["frames"] += 1
    # the first second by the recording's time, and by the port's cycles: whichever ends first. (A time that
    # is not the recording's at all is said to be that, below, and is given nothing either.)
    on_its_clock = isinstance(now, int) and not isinstance(now, bool) and abs(now - at) <= CLOCK_SLACK_NS
    if state["frames"] > START_UP_FRAMES or (on_its_clock and now > until):
      return "the rack was not seen steering on the angle channel in the first second"
    try:
      # a fault, a pause, hands or an override count in every cycle up to the decision: while steering is
      # not asked for, and before the recorded moment, too
      refused = rack_refuses(controller, CS, paused)
      if refused is not None:
        return refused
      if not lat_active:
        return "steering was switched off" if state["steered"] else WAIT
      state["steered"] = True
      if not on_its_clock:
        return "the port of this build does not run on the recording's time"
      if now < at:
        return WAIT  # the recording has not shown it yet
      return already_steering(controller, CS)
    except AttributeError:
      return "the car state of this build does not say what the rack is doing"

  def update(self, CS, lat_active, *args, **kwargs):
    if state["open"]:
      now = kwargs.get("now_nanos", args[1] if len(args) > 1 else None)
      paused = kwargs.get("angle_paused", args[2] if len(args) > 2 else False)
      why = decide(self, CS, lat_active, now, paused)
      if why != WAIT:
        state["open"] = False
        if why is None:
          # not a fresh engagement: the port goes on with the channel the rack is on
          self.lat_active_last, self.torque_active = True, False
        tell("steer_channel", why is None, why or "")
    return original(self, CS, lat_active, *args, **kwargs)

  cls.update = update


def cycle_clock(service):
  """Log time of the message that started the control cycle now running, or None when it cannot be read."""
  held = []
  if not after_init("openpilot.selfdrive.controls.controlsd", "Controls", lambda controls: held.append(controls.sm)):
    return None

  def clock():
    try:
      return int(held[-1].logMonoTime[service])
    except (IndexError, KeyError, AttributeError, TypeError, ValueError):
      return None
  return clock


def long_integrator(value):
  """One seed, before the build's step of one cycle. value: i (the recorded term), at and until (log time, ns:
  the cycle is the first one started at or after at, and it has to start by until), trigger (the message
  that starts a control cycle)."""
  hook = "long_integrator"
  try:
    module = importlib.import_module("openpilot.selfdrive.controls.lib.longcontrol")
    cls, regulating = module.LongControl, module.LongCtrlState.pid
  except (ImportError, AttributeError):
    tell(hook, False, "this build has no such controller")
    return
  clock = cycle_clock(value["trigger"])
  if clock is None:
    tell(hook, False, "this build does not say when a control cycle started")
    return
  original = cls.update
  seed, at, until = float(value["i"]), int(value["at"]), int(value["until"])
  open_ = [True]

  def unfit(controller, t):
    if t > until:
      return "no control cycle was replayed at the recorded moment"
    pid = getattr(controller, "pid", None)
    # the state its last step left: a controller that was off or stopping has reset the term itself
    if getattr(controller, "long_control_state", None) != regulating or not hasattr(pid, "i"):
      return "the replayed controller was not regulating before the recorded moment"
    low, high = getattr(pid, "neg_limit", None), getattr(pid, "pos_limit", None)
    if low is None or high is None or not low <= seed <= high:
      return "the recorded term is outside what this build's controller allows"
    return None

  def update(self, *args, **kwargs):
    if open_[0]:
      t = clock()
      if t is not None and t >= at:
        open_[0] = False
        why = unfit(self, t)
        if why is None:
          # before the build's own step: that step integrates it, limits it and resets it as it decides
          self.pid.i = seed
        tell(hook, why is None, why or "")
    return original(self, *args, **kwargs)

  cls.update = update


CAMERA_READER = "openpilot.selfdrive.controls.lib.rivian_speed"


def batch_digest(events):
  """One digest for the messages of a drain, in their order: of the bytes of each."""
  return hashlib.sha256(b"".join(hashlib.sha256(bytes(e)).digest() for e in events)).hexdigest()


def camera_can(value):
  """value: {"report": path}. Lines written there, one at a time:
  {"hook": true} when the hook is in place, before the planner starts;
  {"reader": true or false} when the planner decides whether to make its camera reader;
  [log time of the cycle's model message, "raw" or "events", count, digest] for each drain;
  {"clock": ns} for each time the reader was given, as it was given;
  {"problem": text} for anything that leaves the reader without the recorded input or the replay's clock."""
  def say(line):
    with open(value["report"], "a", opener=owner_only) as f:
      f.write(json.dumps(line) + "\n")

  try:
    module = importlib.import_module(CAMERA_READER)
    real_time, real = module.time, module.messaging
    sub_master, create = real.SubMaster, module.RivianSpeed.create
    drain, drain_raw, sm_update = real.drain_sock, real.drain_sock_raw, sub_master.update
    real_time.monotonic  # noqa: B018
  except (ImportError, AttributeError) as e:
    return say({"problem": f"this build's camera reader is not one the replay can feed: {type(e).__name__}"})
  now = [None]
  fresh = [False]  # a model message has started a cycle that no drain has taken yet

  def update(self, *args, **kwargs):
    out = sm_update(self, *args, **kwargs)
    try:
      if self.updated["modelV2"]:
        now[0], fresh[0] = int(self.logMonoTime["modelV2"]), True
    except (KeyError, TypeError, AttributeError, ValueError):
      pass
    return out

  def taken(kind, got, data):
    # one drain for each model message: a second one in a cycle, or one with no new model message, would be
    # timed by a model message that is not its own
    if not fresh[0]:
      say({"problem": "the camera reader drained without a new model message: its clock would be an old one"})
    fresh[0] = False
    say([now[0], kind, len(got), batch_digest(data)])
    return got

  class Clock:
    @staticmethod
    def monotonic():
      if now[0] is None:
        say({"problem": "the camera reader asked for the time before a model message had started a planner cycle"})
        raise RuntimeError("the replay has no time yet")
      say({"clock": now[0]})
      return now[0] * 1e-9

    def __getattr__(self, name):
      say({"problem": f"the camera reader asks its clock for {name}, which the replay cannot say"})
      raise AttributeError(name)

  class Feed:
    """The messaging module as the reader sees it. Everything is the build's own; the two drains also say what they held."""
    @staticmethod
    def drain_sock_raw(*args, **kwargs):
      got = drain_raw(*args, **kwargs)
      return taken("raw", got, got)

    @staticmethod
    def drain_sock(*args, **kwargs):
      got = drain(*args, **kwargs)
      return taken("events", got, [e.as_builder().to_bytes() for e in got])

    def __getattr__(self, name):
      return getattr(real, name)

  def made(*args, **kwargs):
    reader = create(*args, **kwargs)
    say({"reader": reader is not None})  # said either way: no reader is a decision of the build, and no line is not
    return reader

  module.RivianSpeed.create = staticmethod(made)  # ty: ignore[invalid-assignment]
  sub_master.update = update
  module.time = Clock()  # ty: ignore[invalid-assignment]
  module.messaging = Feed()  # ty: ignore[invalid-assignment]
  say({"hook": True})


HOOKS = {
  "card": {"lateral_permission": lateral_permission, "steer_channel": steer_channel},
  "controlsd": {"long_integrator": long_integrator},
  "plannerd": {"camera_can": camera_can},
}


def main():
  spec = json.loads(os.environ[ENV])
  name = os.environ["PROC_NAME"]
  REPORT[0] = spec.get("report")
  for hook, value in spec["hooks"].get(name, {}).items():
    HOOKS[name][hook](value)
  importlib.import_module(spec["modules"][name]).main()
