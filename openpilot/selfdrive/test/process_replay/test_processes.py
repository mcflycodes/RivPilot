#!/usr/bin/env python3
import argparse
import concurrent.futures
import copy
import hashlib
import os
import sys
import traceback
from collections import defaultdict
from itertools import groupby
from tqdm import tqdm
from typing import Any
from opendbc.car.car_helpers import interface_names, interfaces
from openpilot.common.git import get_commit
from openpilot.tools.lib.openpilotci import get_url
from openpilot.selfdrive.test.process_replay.compare_logs import compare_logs, format_diff
from openpilot.selfdrive.test.process_replay.diff_report import diff_process, diff_report
from openpilot.selfdrive.test.process_replay.process_replay import CONFIGS, PROC_REPLAY_DIR, FAKEDATA, replay_process, \
                                                                   MessageBasedRcvCallback, check_most_messages_valid, get_process_config
from openpilot.tools.lib.filereader import FileReader
from openpilot.tools.lib.logreader import LogReader, save_log
from openpilot.tools.lib.url_file import URLFile

source_segments = [
  ("HYUNDAI", "02c45f73a2e5c6e9|2021-01-01--19-08-22--1"),     # HYUNDAI.HYUNDAI_SONATA
  ("HYUNDAI2", "d545129f3ca90f28|2022-11-07--20-43-08--3"),    # HYUNDAI.HYUNDAI_KIA_EV6 (+ QCOM GPS)
  ("TOYOTA", "0982d79ebb0de295|2021-01-04--17-13-21--13"),     # TOYOTA.TOYOTA_PRIUS
  ("TOYOTA2", "0982d79ebb0de295|2021-01-03--20-03-36--6"),     # TOYOTA.TOYOTA_RAV4
  ("TOYOTA3", "8011d605be1cbb77|000000cc--8e8d8ec716--6"),     # TOYOTA.TOYOTA_COROLLA_TSS2
  ("HONDA", "eb140f119469d9ab|2021-06-12--10-46-24--27"),      # HONDA.HONDA_CIVIC (NIDEC)
  ("HONDA2", "7d2244f34d1bbcda|2021-06-25--12-25-37--26"),     # HONDA.HONDA_ACCORD (BOSCH)
  ("CHRYSLER", "4deb27de11bee626|2021-02-20--11-28-55--8"),    # CHRYSLER.CHRYSLER_PACIFICA_2018_HYBRID
  ("RAM", "17fc16d840fe9d21|2023-04-26--13-28-44--5"),         # CHRYSLER.RAM_1500_5TH_GEN
  ("SUBARU", "341dccd5359e3c97|2022-09-12--10-35-33--3"),      # SUBARU.SUBARU_OUTBACK
  ("GM", "376bf99325883932|2022-10-27--13-41-22--1"),         # GM.CHEVROLET_BOLT_EUV
  ("NISSAN", "35336926920f3571|2021-02-12--18-38-48--46"),     # NISSAN.NISSAN_XTRAIL
  ("VOLKSWAGEN", "de9592456ad7d144|2021-06-29--11-00-15--6"),  # VOLKSWAGEN.VOLKSWAGEN_GOLF
  # FIXME the sensor timings are bad in mazda segment, we're not fully testing it, but it should be replaced
  ("MAZDA", "bd6a637565e91581|2021-10-30--15-14-53--4"),       # MAZDA.MAZDA_CX9_2021
  ("FORD", "54827bf84c38b14f|2023-01-26--21-59-07--4"),        # FORD.FORD_BRONCO_SPORT_MK1
  ("RIVIAN", "bc095dc92e101734|000000db--ee9fe46e57--1"),      # RIVIAN.RIVIAN_R1_GEN1
  ("TESLA", "aebd8f1d4ea16066|000002d8--5850d3ea5c--2"),       # TESLA.TESLA_MODEL_Y

  # Enable when port is tested and dashcamOnly is no longer set
  #("VOLKSWAGEN2", "3cfdec54aa035f3f|2022-07-19--23-45-10--2"),  # VOLKSWAGEN.VOLKSWAGEN_PASSAT_NMS
]

RIVIAN_SEGMENT = "regen5FCAC896BBE|2025-04-08--23-13-35--0"
RIVIAN_RLOG_SHA256 = "2f2574c057b7cb55fbb2e05c99c5f1b1d6d894222422c4b51d4363ad66e6c840"

segments = [
  ("HYUNDAI", "regenAA0FC4ED71E|2025-04-08--22-57-50--0"),
  ("HYUNDAI2", "regenAFB9780D823|2025-04-08--23-00-34--0"),
  ("TOYOTA", "regen218A4DCFAA1|2025-04-08--22-57-51--0"),
  # TODO: get new RAV4 route without enableDsu
  # ("TOYOTA2", "regen107352E20EB|2025-04-08--22-57-46--0"),
  ("TOYOTA3", "regen1455E3B4BDF|2025-04-09--03-26-06--0"),
  ("HONDA", "regenB328FF8BA0A|2025-04-08--22-57-45--0"),
  ("HONDA2", "regen6170C8C9A35|2025-04-08--22-57-46--0"),
  ("CHRYSLER", "regen5B28FC2A437|2025-04-08--23-04-24--0"),
  ("RAM", "regenBF81EA96E08|2025-04-08--23-06-54--0"),
  ("SUBARU", "regen7366F13F6A1|2025-04-08--23-07-07--0"),
  ("GM", "regen1271097D038|2025-04-09--03-26-00--0"),
  ("NISSAN", "regen15D60604EAB|2025-04-08--23-06-59--0"),
  ("VOLKSWAGEN", "regen0F2F06C9539|2025-04-08--23-06-56--0"),
  ("MAZDA", "regenACF84CCF482|2024-08-30--03-21-55--0"),
  ("FORD", "regen755D8CB1E1F|2025-04-08--23-13-43--0"),
  ("RIVIAN", RIVIAN_SEGMENT),
  ("TESLA", "aebd8f1d4ea16066|000002d8--5850d3ea5c--2"),
]

# dashcamOnly makes don't need to be tested until a full port is done
excluded_interfaces = {brand for brand, platforms in interface_names.items()
                       if all(interfaces[platform].get_non_essential_params(platform).dashcamOnly for platform in platforms)} | {"body"}

BASE_URL = "https://raw.githubusercontent.com/sunnypilot/ci-artifacts/refs/heads/process-replay/"
REF_COMMIT_FN = os.path.join(PROC_REPLAY_DIR, "ref_commit")
EXCLUDED_PROCS = {"modeld", "dmonitoringmodeld"}
# Require the complete payload on every step, including any future schema additions.
NEUTRAL_SP = {
  "mads": {"available": False, "enabled": False, "active": False, "state": "disabled"},
  "intelligentCruiseButtonManagement": {"state": "inactive", "sendButton": "none", "vTarget": 0.0},
  "buttonsPressed": 0,
  "buttonsReleaseToggle": 0,
}


def rivian_controls_inputs(messages, produced):
  """Supplement the legacy controlsd recording with only the missing neutral SP stream.

  The producer is checked separately. Its state and events never replace recorded inputs.
  See rivian_producers for the coordinated replay.
  """
  cars = [m for m in messages if m.which() == "carState"]
  triggers = [m for m in messages if m.which() == "selfdriveState"]
  if any(m.which() == "selfdriveStateSP" for m in messages):
    raise ValueError("unexpected recorded selfdriveStateSP")
  if not cars or len(triggers) != len(cars) + 1:
    raise ValueError("incomplete Rivian comparison fixture")

  # Regeneration ran an extra initialization callback before the second carState. Both startup
  # triggers are identical and CAN is still invalid. Keep both polls at that instant, with ONE
  # SP publication for the single carState. Never duplicate a producer step or carry SP forward.
  startup, echo = triggers[:2]
  if (startup.to_dict() != echo.to_dict() or cars[0].valid or cars[0].carState.canValid or
      startup.selfdriveState.state != "disabled" or startup.selfdriveState.enabled or startup.selfdriveState.active):
    raise ValueError("unexpected Rivian startup triggers")

  batches = groupby(produced, key=lambda m: m.logMonoTime)
  previous = 0
  supplements = {}
  for i, (car, trigger, (stamp, batch)) in enumerate(zip(cars, triggers[1:], batches, strict=True)):
    if previous >= car.logMonoTime or stamp != car.logMonoTime + 4_000_000 or stamp != trigger.logMonoTime:
      raise ValueError(f"misaligned Rivian selfdrived step {i}")
    previous = stamp
    outputs = list(batch)
    names = [m.which() for m in outputs]
    if names not in (["selfdriveState", "selfdriveStateSP"], ["selfdriveState", "onroadEvents", "selfdriveStateSP"]):
      raise ValueError(f"missing or duplicate Rivian selfdrived output at {i}: {names}")
    if not trigger.valid or not all(m.valid for m in outputs):
      raise ValueError(f"invalid Rivian selfdrived output at {i}")
    state, sp = outputs[0], outputs[-1]
    payload = sp.selfdriveStateSP
    if not payload._has("mads") or not payload._has("intelligentCruiseButtonManagement"):
      raise ValueError(f"incomplete Rivian selfdriveStateSP at {i}")
    if payload.to_dict(verbose=True) != NEUTRAL_SP:
      raise ValueError(f"unexpected Rivian SP authority at {i}")

    # The historical REPLAY shortcut enabled on retained Panda permission. The current producer
    # must stay disabled for exactly that interval and agree on every subsequent transition.
    old, new = trigger.selfdriveState, state.selfdriveState
    if 99 <= i < 648:
      if not (old.enabled and old.active and old.state == "enabled" and
              not new.enabled and not new.active and new.state == "disabled"):
        raise ValueError(f"unexpected Rivian startup engagement at {i}")
    elif (old.enabled, old.active, old.state) != (new.enabled, new.active, new.state):
      raise ValueError(f"Rivian engagement disagreement at {i}")
    if old.personality != new.personality or old.alertHudVisual != new.alertHudVisual:
      raise ValueError(f"Rivian control input disagreement at {i}")
    if i == 0 and state.to_dict() != echo.to_dict():
      raise ValueError("Rivian startup echo differs from selfdrived")
    supplements[stamp] = sp

  # Insert each real publication before its first poll. Only the startup echo shares a stamp.
  inputs = []
  for m in messages:
    if m.which() == "selfdriveState" and m.logMonoTime in supplements:
      inputs.append(supplements.pop(m.logMonoTime))
    inputs.append(m)
  return inputs


def replay_rivian_controls(cfg, lr):
  messages = list(lr)
  if sum(m.which() == "carState" for m in messages) != 6000:
    raise ValueError("expected 6000 Rivian carState samples")
  producer = get_process_config("selfdrived")
  producer.should_recv_callback = MessageBasedRcvCallback("carState")
  producer.subs.append("selfdriveStateSP")
  produced = replay_process(producer, messages, disable_progress=True)
  inputs = rivian_controls_inputs(messages, produced)
  controls = copy.deepcopy(cfg)
  controls.pubs.append("selfdriveStateSP")
  return replay_process(controls, inputs, disable_progress=True)


def run_test_process(data):
  segment, cfg, args, cur_log_fn, ref_log_path, lr_dat = data
  ref_error = None
  try:
    ref_log_msgs = list(LogReader(ref_log_path))
  except Exception:
    # New routes have no ref yet, still replay and publish new refs.
    ref_log_msgs = []
    ref_error = f"Failed to load reference {ref_log_path}:\n{traceback.format_exc()}"
  rivian_controls = cfg.proc_name == "controlsd" and segment == RIVIAN_SEGMENT
  try:
    if rivian_controls and hashlib.sha256(lr_dat).hexdigest() != RIVIAN_RLOG_SHA256:
      raise ValueError("unexpected Rivian comparison recording")
    lr = LogReader.from_bytes(lr_dat)
    res, log_msgs = test_process(cfg, lr, segment, ref_log_msgs, cur_log_fn, args.ignore_fields, args.ignore_msgs)
  except Exception:
    if args.update_refs or not rivian_controls:
      raise
    # Keep the rest of the comparisons and the full failure in both reports. Never save a partial replay.
    error = (ref_error or "") + traceback.format_exc()
    return (segment, cfg.proc_name, error, error)
  if rivian_controls and not args.update_refs and isinstance(res, str):
    # A validity or comparison error must not appear as a pass in the structured report.
    error = (ref_error or "") + res
    return (segment, cfg.proc_name, error, error)
  # save logs so we can update refs
  save_log(cur_log_fn, log_msgs)
  if ref_error is not None:
    return (segment, cfg.proc_name, ref_error, ref_error)
  try:
    diff_data = diff_process(cfg, ref_log_msgs, log_msgs)
  except Exception:
    diff_data = traceback.format_exc()
    if rivian_controls and not args.update_refs:
      res = diff_data + (f"\nComparison differences: {res}" if res else "")
  return (segment, cfg.proc_name, res, diff_data)


def get_log_data(segment):
  r, n = segment.rsplit("--", 1)
  with FileReader(get_url(r, n, "rlog.zst")) as f:
    return (segment, f.read())


def test_process(cfg, lr, segment, ref_log_msgs, new_log_path, ignore_fields=None, ignore_msgs=None):
  if ignore_fields is None:
    ignore_fields = []
  if ignore_msgs is None:
    ignore_msgs = []

  try:
    if cfg.proc_name == "controlsd" and segment == RIVIAN_SEGMENT:
      log_msgs = replay_rivian_controls(cfg, lr)
    else:
      log_msgs = replay_process(cfg, lr, disable_progress=True)
  except Exception as e:
    raise Exception("failed on segment: " + segment) from e

  if not check_most_messages_valid(log_msgs):
    return f"Route did not have enough valid messages: {new_log_path}", log_msgs

  # skip this check if the segment is using qcom gps
  if cfg.proc_name != 'ubloxd' or any(m.which() in cfg.pubs for m in lr):
    seen_msgs = {m.which() for m in log_msgs}
    expected_msgs = set(cfg.subs)
    if seen_msgs != expected_msgs:
      return f"Expected messages: {expected_msgs}, but got: {seen_msgs}", log_msgs

  try:
    return compare_logs(ref_log_msgs, log_msgs, ignore_fields + cfg.ignore, ignore_msgs, cfg.tolerance), log_msgs
  except Exception as e:
    return str(e), log_msgs


if __name__ == "__main__":
  all_cars = {car for car, _ in segments}
  all_procs = {cfg.proc_name for cfg in CONFIGS if cfg.proc_name not in EXCLUDED_PROCS}

  cpu_count = os.cpu_count() or 1

  parser = argparse.ArgumentParser(description="Regression test to identify changes in a process's output")
  parser.add_argument("--whitelist-procs", type=str, nargs="*", default=all_procs,
                      help="Whitelist given processes from the test (e.g. controlsd)")
  parser.add_argument("--whitelist-cars", type=str, nargs="*", default=all_cars,
                      help="Whitelist given cars from the test (e.g. HONDA)")
  parser.add_argument("--blacklist-procs", type=str, nargs="*", default=[],
                      help="Blacklist given processes from the test (e.g. controlsd)")
  parser.add_argument("--blacklist-cars", type=str, nargs="*", default=[],
                      help="Blacklist given cars from the test (e.g. HONDA)")
  parser.add_argument("--ignore-fields", type=str, nargs="*", default=[],
                      help="Extra fields or msgs to ignore (e.g. driverMonitoringState.events)")
  parser.add_argument("--ignore-msgs", type=str, nargs="*", default=[],
                      help="Msgs to ignore (e.g. carEvents)")
  parser.add_argument("--update-refs", action="store_true",
                      help="Updates reference logs using current commit")
  parser.add_argument("-j", "--jobs", type=int, default=max(cpu_count - 2, 1),
                      help="Max amount of parallel jobs")
  args = parser.parse_args()

  tested_procs = set(args.whitelist_procs) - set(args.blacklist_procs)
  tested_cars = set(args.whitelist_cars) - set(args.blacklist_cars)
  tested_cars = {c.upper() for c in tested_cars}

  full_test = (tested_procs == all_procs) and (tested_cars == all_cars) and all(len(x) == 0 for x in (args.ignore_fields, args.ignore_msgs))
  os.makedirs(os.path.dirname(FAKEDATA), exist_ok=True)

  if args.update_refs:
    assert full_test, "Need to run full test when updating refs"

  try:
    with open(REF_COMMIT_FN) as f:
      ref_commit = f.read().strip()
  except FileNotFoundError:
    ref_commit = URLFile(BASE_URL + "ref_commit", cache=False).read().decode().strip()

  cur_commit = get_commit()
  if not cur_commit:
    raise Exception("Couldn't get current commit")

  print(f"***** testing against commit {ref_commit} *****")

  # check to make sure all car brands are tested
  if full_test:
    untested = (set(interface_names) - set(excluded_interfaces)) - {c.lower() for c in tested_cars}
    assert len(untested) == 0, f"Cars missing routes: {str(untested)}"

  log_paths: defaultdict[str, dict[str, dict[str, str]]] = defaultdict(lambda: defaultdict(dict))
  with concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs) as pool:
    download_segments = [seg for car, seg in segments if car in tested_cars]
    log_data: dict[str, LogReader] = {}
    p1 = pool.map(get_log_data, download_segments)
    for segment, lr in tqdm(p1, desc="Getting Logs", total=len(download_segments)):
      log_data[segment] = lr

    pool_args: Any = []
    for car_brand, segment in segments:
      if car_brand not in tested_cars:
        continue

      for cfg in CONFIGS:
        if cfg.proc_name not in tested_procs:
          continue

        # Limit the other processes to two representative segments.
        if cfg.proc_name not in ('card', 'controlsd', 'lagd', 'plannerd') and car_brand not in ('HYUNDAI', 'TOYOTA'):
          continue

        cur_log_fn = os.path.join(FAKEDATA, f"{segment}_{cfg.proc_name}_{cur_commit}.zst".replace("|", "_"))
        if args.update_refs:  # reference logs will not exist if routes were just regenerated
          route, seg_num = segment.rsplit("--", 1)
          ref_log_path = get_url(route, seg_num, "rlog.zst")
        else:
          ref_log_fn = os.path.join(FAKEDATA, f"{segment}_{cfg.proc_name}_{ref_commit}.zst".replace("|", "_"))
          ref_log_path = ref_log_fn if os.path.exists(ref_log_fn) else BASE_URL + os.path.basename(ref_log_fn)

        pool_args.append((segment, cfg, args, cur_log_fn, ref_log_path, log_data[segment]))

        log_paths[segment][cfg.proc_name]['ref'] = ref_log_path
        log_paths[segment][cfg.proc_name]['new'] = cur_log_fn

    results: Any = defaultdict(dict)
    diffs: list = []
    p2 = pool.map(run_test_process, pool_args)
    for (segment, proc, result, diff_data) in tqdm(p2, desc="Running Tests", total=len(pool_args)):
      results[segment][proc] = result
      diffs.append((segment, proc, diff_data))

  diff_short, diff_long, failed = format_diff(results, log_paths, ref_commit)
  if not args.update_refs:
    with open(os.path.join(PROC_REPLAY_DIR, "diff.txt"), "w") as f:
      f.write(diff_long)
    print(diff_short)

    try:
      diff_report(diffs, segments)
    except Exception:
      print(f"failed to generate diff report:\n{traceback.format_exc()}")

    if failed:
      print("TEST FOUND DIFFS")
    else:
      print("TEST SUCCEEDED")

  else:
    with open(REF_COMMIT_FN, "w") as f:
      f.write(cur_commit)
    print(f"\n\nUpdated reference logs for commit: {cur_commit}")

  # diffs are reported, only errors fail
  errored = any(isinstance(r, str) for seg in results.values() for r in seg.values())
  sys.exit(int(errored))
