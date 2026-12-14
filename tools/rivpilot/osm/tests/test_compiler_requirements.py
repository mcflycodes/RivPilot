from pathlib import Path
import tomllib


def test_prebuilt_osmium_wheel_matches_lock():
  requirements_path = Path(__file__).resolve().parents[1] / "compiler-requirements.txt"
  lock_path = requirements_path.parents[3] / "uv.lock"
  lock = tomllib.loads(lock_path.read_text())
  osmium = next(package for package in lock["package"] if package["name"] == "osmium")
  requirements = [line.split() for line in requirements_path.read_text().splitlines() if line.startswith("osmium==")]
  assert len(requirements) == 1, "The prebuilt compiler must pin one osmium wheel"
  pin, wheel_hash = requirements[0]
  assert pin == f"osmium=={osmium['version']}"

  arm_wheel_hashes = {
    f"--hash={wheel['hash']}" for wheel in osmium["wheels"]
    if "-cp312-cp312-manylinux" in wheel["url"] and wheel["url"].endswith("_aarch64.whl")
  }
  assert wheel_hash in arm_wheel_hashes, "The prebuilt compiler must use a locked CPython 3.12 aarch64 wheel hash"
