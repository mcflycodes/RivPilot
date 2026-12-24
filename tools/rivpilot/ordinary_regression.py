"""Run the explicit Rivian regression groups in separate Python processes, using the repository runner."""
import argparse
import hashlib
import os
import time
import warnings
from collections import Counter
from pathlib import Path

from tools import test_runner

# SHA-256 of sorted, newline-terminated passing case IDs. Review ID changes alongside test changes.
GROUPS = {
  "steering": (750, "8a94509c7764ec2afbcf940c9ca1fe3c288fb278950676acb206b7a98d23d305", [
    "openpilot/sunnypilot/selfdrive/controls/lib/tests/test_lane_centering.py",
    "openpilot/sunnypilot/selfdrive/controls/lib/tests/test_lane_correction.py",
    "openpilot/selfdrive/test/process_replay/test_step_times.py",
    "openpilot/selfdrive/controls/tests/test_controlsd_lane_centering.py",
    "openpilot/sunnypilot/modeld_v2/tests/test_command_statement.py",
  ]),
  "authorization": (270, "130d7017c26790ef9403421f8aa24e6aa47adca932c8231f6425d80effdea685", [
    "openpilot/selfdrive/car/tests/test_rivian_ext.py",
    "openpilot/selfdrive/selfdrived/tests/test_mads_ext.py",
    "openpilot/selfdrive/selfdrived/tests/test_state_machine.py",
    "openpilot/sunnypilot/mads/tests/test_mads_state_machine.py",
    "openpilot/sunnypilot/mads/tests/test_mads_steering_mode.py",
    "openpilot/sunnypilot/selfdrive/controls/lib/tests/test_blinker_pause_lateral.py",
    "opendbc_repo/opendbc/car/rivian/tests/test_enhanced_mads.py",
    "opendbc_repo/opendbc/car/rivian/tests/test_harness.py",
    "opendbc_repo/opendbc/car/rivian/tests/test_output.py",
    "opendbc_repo/opendbc/car/rivian/tests/test_output_scenarios.py",
    "opendbc_repo/opendbc/car/rivian/tests/test_rivian.py",
    "opendbc_repo/opendbc/car/rivian/tests/test_turn_pause.py",
  ]),
  "safety": (1244, "84455c7aeeed6e1c17df3394ce537bab5bf671c02c003705b757b89b4a02ea85", [
    "opendbc_repo/opendbc/safety/tests/test_rivian.py",
  ]),
  "schema": (348, "daf1fa40fb09b39604199c8dd04907b597b4815d337367ef62e9081a23350c93", [
    "openpilot/cereal/messaging/tests/test_messaging.py",
    "openpilot/cereal/messaging/tests/test_pub_sub_master.py",
    "openpilot/cereal/messaging/tests/test_services.py",
  ]),
  "header": (1, "2fa0844897a016013d0a215ff3d1d5ffe5af5b3340edf5ae445add981ee46297", [
    "openpilot/cereal/messaging/tests/test_services.py::TestServices::test_generated_header",
  ]),
}
SAFETY_BASES = {
  "opendbc_repo.opendbc.safety.tests.test_rivian.TestRivianSafetyBase": 81,
  "opendbc_repo.opendbc.safety.tests.test_rivian.TestRivianAngleSafetyBase": 128,
  "opendbc_repo.opendbc.safety.tests.test_rivian.TestRivianMadsSafetyBase": 149,
}
SAFETY_SKIPS = {
  "skipped": (100, "f82bf3717f73d2ce53c469d7c5ccb23ba610312904e0867152d575de4901b54a"),
  "class-skipped": (358, "a0f038fb9f05f6d5f5d23742ed9ec3c68fc1157f8aa1d56443edb0f86944d7be"),
}


def digest(lines: list[str]) -> str:
  return hashlib.sha256("".join(line + "\n" for line in sorted(lines)).encode()).hexdigest()


def reconcile(collected: list[str], records: list[dict], bases: dict[str, int]) -> dict[str, str]:
  # unittest reports a skip from setUpClass once. Expand only the known base classes.
  outcomes = {}
  for record in records:
    name, status = record["id"], record["status"]
    if status not in ("passed", "skipped") or name in outcomes:
      raise ValueError(f"Unexpected or duplicate outcome: {name} {status}")
    outcomes[name] = status
  for cls, count in bases.items():
    members = [name for name in collected if name.rpartition(".")[0] == cls]
    if outcomes.pop(f"setUpClass ({cls})", None) != "skipped" or len(members) != count or outcomes.keys() & set(members):
      raise ValueError(f"Expected a single setup skip covering {count} cases in {cls}")
    outcomes.update(dict.fromkeys(members, "class-skipped"))
  if Counter(collected) != Counter(outcomes.keys()):
    raise ValueError("Collected IDs and outcomes differ")
  return outcomes


def summary(line: str) -> None:
  print(line)
  if path := os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(path, "a") as output:
      print(line, file=output)


def run(group: str, directory: Path) -> None:
  count, expected_hash, targets = GROUPS[group]
  warnings.simplefilter("error")
  start = time.monotonic()
  tests, errors = test_runner.collect(targets, None)
  batches = test_runner.make_batches(tests)
  workers = min(4, len(batches))
  print(f"{group}: collected {len(tests)} cases, {workers} workers", flush=True)
  records = []
  if not errors and workers:
    for batch in test_runner.run_parallel(batches, workers, "error", True):
      records.extend(batch)
  if test_runner.report(records, errors, 10, time.monotonic() - start):
    raise SystemExit(1)

  outcomes = reconcile([test.id() for test in tests], records, SAFETY_BASES if group == "safety" else {})
  rows = [f"{name} {status}" for name, status in sorted(outcomes.items())]
  print(*rows, sep="\n")
  expected = {"passed": (count, expected_hash)}
  if group == "safety":
    expected.update(SAFETY_SKIPS)
  summary(f"{group} collected={len(tests)} workers={workers}")
  for status in sorted(set(outcomes.values()) | expected.keys()):
    ids = [name for name, result in outcomes.items() if result == status]
    actual = len(ids), digest(ids)
    summary(f"  {status}={actual[0]} sha256={actual[1]}")
    if actual != expected.get(status):
      raise ValueError(f"{group} {status} IDs changed, expected {expected.get(status)}")
  (directory / group).write_text("\n".join(rows) + "\n")


def totals(directory: Path) -> None:
  groups = {name: (directory / name).read_text().splitlines() for name in GROUPS}
  header, = groups.pop("header")
  rows = [row for group in groups.values() for row in group]
  if header not in groups["schema"] or len({row.split()[0] for row in rows}) != len(rows):
    raise ValueError("Expected only the generated header case to repeat")
  counts = Counter(row.split()[1] for row in rows)
  summary(f"Unique Python cases={len(rows)} passed={counts['passed']} skipped={counts['skipped']} class-skipped={counts['class-skipped']}")
  summary(f"Sorted ID and outcome SHA-256 (excluding header rerun) {digest(rows)}")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("group", choices=[*GROUPS, "totals"])
  parser.add_argument("directory", type=Path)
  args = parser.parse_args()
  if args.group == "totals":
    totals(args.directory)
  else:
    run(args.group, args.directory)
