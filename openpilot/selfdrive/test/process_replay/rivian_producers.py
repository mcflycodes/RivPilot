"""Opt-in Rivian admission proof. Run with python -m openpilot.selfdrive.test.process_replay.rivian_producers
in a private replay namespace with the process replay CI cache populated. No reference logs are read or written.
"""
import hashlib
import heapq
import multiprocessing
import os
from contextlib import ExitStack
from itertools import count, islice
from pathlib import Path
from unittest.mock import patch

from openpilot.cereal import log, messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.hardware import PC
from openpilot.common.params import Params
from openpilot.selfdrive.test.process_replay.migration import migrate_all
from openpilot.selfdrive.test.process_replay.process_replay import (MessageBasedRcvCallback, ProcessContainer, generate_environ_config,
                                                                  generate_params_config, get_process_config)
from openpilot.selfdrive.test.process_replay.test_processes import get_log_data, segments
from openpilot.system.manager.process import PythonProcess
from openpilot.tools.lib.logreader import LogReader

SHA256 = "2f2574c057b7cb55fbb2e05c99c5f1b1d6d894222422c4b51d4363ad66e6c840"
# Pin the fuzzy match actually emitted for this fixture. A different selection is a different replay.
MODEL = Path("openpilot/sunnypilot/neural_network_data/neural_network_lateral_control/KIA_K5_2021.json")
MODEL_SHA256 = "9f57a16bb0a8f83494ef4eba11dd79e33d88aa1dbf0b4ea45bb511d1fceb3046"
MS = 1_000_000


def require(condition, reason):
  if not condition:
    raise ValueError(reason)


def fingerprint(rc, pm, messages, _):
  # Use only the segment's CAN for the initial recv, drain and fingerprint. No bootstrap pandaStates.
  params = Params()
  for i, msg in enumerate(islice((m for m in messages if m.which() == "can"), 300)):
    rc.send_sync(pm, "can", msg.as_builder())
    rc.wait_for_next_recv(i > 0)
    if params.get("CarParams") is not None:
      return
  raise ValueError("card did not fingerprint")


class RecordedClock:
  """Advance the messaging clock only while all three producers are waiting on their next trigger.

  SubMaster computes frequency and liveness normally from actual socket reads. Using the host clock
  here measures CPU contention or replay speed instead of the recorded intervals.
  """
  def __init__(self):
    self.ns = multiprocessing.Value("q", 0)

  def monotonic(self):
    return self.ns.value * 1e-9


class RecordedLauncher:
  def __init__(self, launcher, clock):
    self.launcher = launcher
    self.clock = clock

  def __call__(self, *args):
    with patch.object(messaging, "time", self.clock):
      self.launcher(*args)


def start(stack, messages, params, env, clock):
  card, state, controls = (get_process_config(name) for name in ("card", "selfdrived", "controlsd"))
  card.init_callback = fingerprint
  card.pubs += ["carControlSP", "longitudinalPlanSP"]
  card.subs += ["carStateSP", "carParamsSP"]
  state.pubs += ["userBookmark", "lateralManeuverPlan", "modelDataV2SP", "longitudinalPlanSP"]
  state.subs += ["selfdriveStateSP", "onroadEventsSP"]
  controls.pubs += ["lateralDelay", "lateralManeuverPlan", "radarState", "selfdriveStateSP"]
  controls.subs += ["carControlSP"]

  containers = []
  for cfg in (card, state, controls):
    cfg.simulation = False
    if cfg is not card:
      if cfg.main_pub is None:
        raise ValueError(f"missing trigger for {cfg.proc_name}")
      cfg.init_callback = None  # no second fingerprint
      cfg.should_recv_callback = MessageBasedRcvCallback(cfg.main_pub)
    c = ProcessContainer(cfg)
    if not isinstance(c.process, PythonProcess):
      raise TypeError(cfg.proc_name)
    c.process.launcher = RecordedLauncher(c.process.launcher, clock)
    stack.callback(c.stop)
    c.start(params, env, messages, None, None, False)
    containers.append(c)
    with c.prefix:
      if c.rc is None:
        raise RuntimeError("missing replay context")
      c.rc.all_recv_called_events[0].wait(cfg.timeout)
      p = Params()
      require(p.get("Mads") is None, "unexpected MADS setting")
      require(p.get("DisengageOnAccelerator") == params["DisengageOnAccelerator"], "accelerator setting mismatch")
      for key in ("CarParams", "CarParamsSP"):
        if cfg is card:
          params[key] = p.get(key)
          require(params[key], f"missing {key}")
        else:
          require(p.get(key) == params[key], f"{cfg.proc_name} {key} mismatch")
  return containers


def replay(messages, disengage, missing=None):
  cp = next(m.carParams for m in messages if m.which() == "carParams")
  params = generate_params_config(messages, cp, custom_params={"DisengageOnAccelerator": disengage})
  with ExitStack() as stack:
    clock = RecordedClock()
    containers = start(stack, messages, params, generate_environ_config(cp), clock)
    pubs = {s for c in containers for s in c.pubs}
    outputs = {s for c in containers for s in c.subs}
    # A trigger must follow all siblings at the same timestamp, including both SP streams.
    triggers = {c.cfg.main_pub for c in containers}
    queue = []
    serial = count()

    def enqueue(m):
      if m.which() in pubs and m.which() != missing:
        heapq.heappush(queue, (m.logMonoTime, m.which() in triggers, next(serial), m))

    for m in messages:
      if m.which() not in outputs:
        enqueue(m)

    trace = []
    while queue:
      stamp, trigger, _, msg = heapq.heappop(queue)
      if trigger:
        require(stamp > clock.ns.value, "non-monotone trigger")
        clock.ns.value = stamp
      for c in containers:
        if msg.which() not in c.pubs:
          continue
        require(not c.run_step(msg, None), "deferred output")
        if msg.which() == c.cfg.main_pub:
          if c.rc is None:
            raise RuntimeError("missing replay context")
          c.rc.all_recv_called_events[0].wait(c.cfg.timeout)
          batch = c.get_output_msgs(stamp)
          check_step(msg, batch)
          trace.append((msg, batch))
          for out in batch:
            enqueue(out)
    return trace


def edges(packets):
  """Decode rivian_primary_actuator.dbc directly, independently of card's parser and button events."""
  stalk = counter = status = None
  last_stalk = last_status = press = 0
  for msg in packets:
    t = msg.logMonoTime
    for frame in msg.can:
      if frame.src == 0 and frame.address == 0x162:  # VDM_AdasSts
        request, sequence = frame.dat[7] & 7, frame.dat[1] & 15
        contiguous = counter is not None and sequence == (counter + 1) % 15 and 0 < t - last_stalk <= 50 * MS
        if not contiguous or request not in (0, 3, 4):
          press = 0
        elif stalk == 0 and request in (3, 4) and status == 0:
          require(msg.valid, "invalid press")
          press = t
        stalk, counter, last_stalk = request, sequence, t
      if frame.src == 2 and frame.address == 0x100:  # ACM_Status
        current = frame.dat[2] >> 5
        if status == 0 and current == 1:
          require(msg.valid and 0 < t - last_status < 50 * MS, "invalid stock rise")
          require(press and 0 < t - press < 500 * MS, "missing prior press")
          yield press, t
          press = 0
        status, last_status = current, t


# Required on every step, independently of replay's config and of the other producers.
STAGES = {
  "can": (4, {"carState", "carStateSP", "carOutput"}),
  "carState": (4, {"selfdriveState", "selfdriveStateSP"}),
  "selfdriveState": (1, {"controlsState", "carControl", "carControlSP"}),
}


def check_step(trigger, batch):
  delay, required = STAGES[trigger.which()]
  by_name = {m.which(): m for m in batch}
  require(len(by_name) == len(batch) and required <= by_name.keys(), f"missing or duplicate output for {trigger.which()}")
  require(all(m.logMonoTime == trigger.logMonoTime + delay * MS for m in batch), "deferred output")
  return by_name


def cycles(packets, trace):
  stages = {k: [] for k in STAGES}
  previous = 0
  for trigger, batch in trace:
    require(trigger.logMonoTime > previous, "out-of-order trigger")
    previous = trigger.logMonoTime
    stages[trigger.which()].append((trigger, check_step(trigger, batch)))
  for packet, (can, card), (cs, state), (ss, controls) in zip(packets, *stages.values(), strict=True):
    require(can is packet and cs is card["carState"] and ss is state["selfdriveState"], "trigger substitution")
    yield card | state | controls


def active_tx(row):
  # ACM_lkaHbaCmd, bus 0. Inspect the actual card output after the command has gone back around.
  return "sendcan" in row and any(f.src == 0 and f.address == 0x120 and f.dat[3] & 0x10 for f in row["sendcan"].sendcan)


def idle(row):
  ss, cc = row["selfdriveState"].selfdriveState, row["carControl"].carControl
  require(not (ss.enabled or ss.active or cc.enabled or cc.latActive or cc.longActive or active_tx(row)), "unexpected engagement")


def digest_bytes(m):
  msg = m.as_builder()
  if m.which() == "carState":
    msg.carState.cumLagMs = 0  # the same host scheduling diagnostic ignored by process replay
  elif m.which() == "carParamsSP":
    nn = msg.carParamsSP.neuralNetworkLateralControl
    path = Path(nn.model.path)
    require(nn.model.path == str(Path(BASEDIR) / MODEL) and path.resolve(strict=True) == path, "unexpected model path")
    require(nn.model.name == path.stem and nn.fuzzyFingerprint, "unexpected model identity")
    require(hashlib.sha256(path.read_bytes()).hexdigest() == MODEL_SHA256, "unexpected model content")
    nn.model.path = str(path.relative_to(BASEDIR))
    # Copy again to discard the original Text allocation (including its checkout-dependent size).
    msg = msg.as_reader().as_builder()
  return msg.to_bytes()


def verify(packets, trace, pandas):
  (press, rise), = edges(packets)
  rows = list(cycles(packets, trace))
  index = next(i for i, m in enumerate(packets) if m.logMonoTime == rise)
  startup = [r for r in rows[:index] if r["carState"].valid and r["carState"].carState.cruiseState.enabled and "sendcan" in r]
  require(startup and not rows[index - 1]["carState"].carState.cruiseState.enabled, "missing startup or off interval")
  # The recording begins with both stock ACC and Panda permission high. Check the actual
  # initialization cycle, where replay would ordinarily shortcut the state machine.
  initialized = next(r["onroadEvents"] for r in rows if "onroadEvents" in r and
                     not any(e.name == "selfdriveInitializing" for e in r["onroadEvents"].onroadEvents))
  now = initialized.logMonoTime - 4 * MS
  panda = next(m for m in reversed(pandas) if m.logMonoTime <= now)
  require(panda.valid and panda.pandaStates[0].controlsAllowed and now - panda.logMonoTime < 250 * MS and
          now < startup[0]["carState"].logMonoTime, "missing startup permission")
  for row in rows[:index]:
    idle(row)
    require(row["carState"].carState.blockPcmEnable, "early admission")
  entry = rows[index]
  cs, ss, cc = entry["carState"], entry["selfdriveState"], entry["carControl"]
  require(cs.carState.cruiseState.enabled and not cs.carState.blockPcmEnable, "no card admission")
  require(any(e.name == "pcmEnable" for e in entry["onroadEvents"].onroadEvents), "missing pcmEnable")
  require(ss.selfdriveState.enabled and ss.selfdriveState.active and cc.carControl.enabled and cc.carControl.latActive, "no positive")
  require(not active_tx(entry) and active_tx(rows[index + 1]) and rows[index + 1]["sendcan"].valid and
          cc.logMonoTime < packets[index + 1].logMonoTime, "wrong feedback order")

  digest = hashlib.sha256()
  for row in rows:
    for name in ("selfdriveStateSP", "carControlSP"):
      mads = getattr(row[name], name).mads
      require(not (mads.available or mads.enabled or mads.active), "unexpected MADS")
    state, command = row["selfdriveState"].selfdriveState, row["carControl"].carControl
    if state.enabled or state.active or command.enabled or command.latActive or command.longActive or active_tx(row):
      require(all(m.valid for m in row.values()), "invalid engagement")
    for _, m in sorted(row.items()):
      digest.update(digest_bytes(m))
  print(f"{len(rows)} cycles, {len(startup)} startup ACC cycles, press {press}, rise {rise},",
        f"card {cs.logMonoTime}, selfdrived {ss.logMonoTime}, controlsd {cc.logMonoTime},",
        f"sendcan {rows[index + 1]['sendcan'].logMonoTime}, SHA256 {digest.hexdigest()}")
  return digest.digest()


def fixture():
  segment = dict(segments)["RIVIAN"]
  require(segment == "regen5FCAC896BBE|2025-04-08--23-13-35--0", "unexpected Rivian segment")
  _, data = get_log_data(segment)
  require(hashlib.sha256(data).hexdigest() == SHA256, "unexpected CI input")
  raw = list(LogReader.from_bytes(data))
  settings = [p.value for m in raw if m.which() == "initData" for p in m.initData.params.entries if p.key == "DisengageOnAccelerator"]
  require(settings == [b"0"], "unexpected accelerator setting")

  def can_bytes(log):
    return [m.as_builder().to_bytes() for m in log if m.which() == "can"]

  def permissions(log):
    return [(m.logMonoTime, m.valid, [p.controlsAllowed for p in m.pandaStates]) for m in log if m.which() == "pandaStates"]

  # Snapshot before migration so even an in-place change cannot alter both sides of the comparison.
  packets = can_bytes(raw)
  original = permissions(raw)
  messages = migrate_all(raw, panda_states=True)  # clears the obsolete Panda gas bit
  require(packets == can_bytes(messages), "CAN changed during migration")
  require(original and original[0][1] and original[0][2] == [True] and original == permissions(messages), "Panda permission change")
  return messages, settings[0] == b"1"


def refuses(reason, check, *args):
  try:
    check(*args)
  except ValueError as e:
    if str(e) != reason:
      raise
  else:
    raise ValueError(f"accepted {reason}")


def check_model_digest(raw):
  before = raw.as_builder().to_bytes()
  expected = raw.as_builder()
  expected.carParamsSP.neuralNetworkLateralControl.model.path = str(MODEL)
  encoded = digest_bytes(raw)
  with log.Event.from_bytes(encoded) as canonical:
    require(canonical.to_dict() == expected.to_dict(), "changed more than checkout prefix")
  require(raw.as_builder().to_bytes() == before, "modified raw carParamsSP")

  changed = raw.as_builder()
  changed.carParamsSP.flags ^= 1
  require(digest_bytes(changed.as_reader()) != encoded, "ignored carParamsSP flags")

  altered = raw.as_builder()
  nn = altered.carParamsSP.neuralNetworkLateralControl
  path = Path(nn.model.path)
  for wrong in (MODEL, path.parent.parent / path.name, path.parent / ".." / path.parent.name / path.name, path.with_name("MOCK.json")):
    nn.model.path = str(wrong)
    refuses("unexpected model path", digest_bytes, altered.as_reader())
  nn.model.path = str(path)
  nn.model.name = "MOCK"
  refuses("unexpected model identity", digest_bytes, altered.as_reader())
  nn.model.name = MODEL.stem
  nn.fuzzyFingerprint = False
  refuses("unexpected model identity", digest_bytes, altered.as_reader())
  with patch.object(Path, "read_bytes", return_value=b"altered"):
    refuses("unexpected model content", digest_bytes, raw)
  print("Rejected changes to model path, identity and content")


def negative_controls(messages, disengage, packets, trace):
  # Exercise the verifier on genuine results. Never feed a substituted command back to a process.
  (press, rise), = edges(packets)
  rows = list(cycles(packets, trace))
  check_model_digest(next(r["carParamsSP"] for r in rows if "carParamsSP" in r))
  positive = next(r for r in rows if r["selfdriveState"].selfdriveState.enabled)
  refuses("out-of-order trigger", list, cycles(packets, [trace[1], trace[0], *trace[2:]]))
  refuses("unexpected engagement", idle, rows[0] | {"selfdriveState": positive["selfdriveState"]})
  for name in STAGES:
    (first, batch), (second, _) = islice((step for step in trace if step[0].which() == name), 2)
    refuses("deferred output", check_step, second, batch)
    for service in STAGES[name][1]:
      refuses(f"missing or duplicate output for {name}", check_step, first, [m for m in batch if m.which() != service])
  print("Rejected startup shortcut, deferred steps and missing per-cycle outputs")

  # Suppress delivery only. Run through the same rise plus a second of feedback.
  window = [m for m in messages if m.logMonoTime <= rise + 1000 * MS]
  for missing in ("selfdriveStateSP", "carControlSP", "press", "stale radar"):
    inputs = [m for m in window if not (missing == "press" and m.which() == "can" and m.logMonoTime == press)]
    if missing == "stale radar":
      # Let the recorded 10 Hz Panda stream continue unchanged. A previously live 20 Hz dependency
      # must age out on its own, through the real SubMaster and selfdrived communication checks.
      inputs = [m for m in inputs if m.which() != "radarState" or m.logMonoTime < press - 1000 * MS]
    can = [m for m in inputs if m.which() == "can"]
    if missing == "press":
      refuses("missing prior press", list, edges(can))
    negative = replay(inputs, disengage, missing)
    rows = list(cycles(can, negative))
    for row in rows:
      idle(row)
    if missing == "stale radar":
      events = [r["onroadEvents"] for r in rows if "onroadEvents" in r and r["onroadEvents"].logMonoTime < press]
      require(any(e.name == "commIssue" for e in events[-1].onroadEvents), "lost radar did not expire")
    print(f"No engagement in negative control ({missing})")


def main():
  require(PC and "LOG_ROOT" not in os.environ, "use a private replay environment")
  messages, disengage = fixture()
  packets = [m for m in messages if m.which() == "can"]
  require(len(packets) == 6000, "incomplete recording")
  first = replay(messages, disengage)
  pandas = [m for m in messages if m.which() == "pandaStates"]
  digest = verify(packets, first, pandas)
  require(verify(packets, replay(messages, disengage), pandas) == digest, "non-deterministic outputs")
  negative_controls(messages, disengage, packets, first)


if __name__ == "__main__":
  # Import the producer modules afresh with each container's own REPLAY flag and prefix.
  multiprocessing.set_start_method("spawn")
  main()
