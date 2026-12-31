#!/usr/bin/env python3
# simple pandad wrapper that updates the panda first
import os
import usb1
import time
import signal
import subprocess

from panda import Panda, PandaDFU, PandaProtocolMismatch, McuType, FW_PATH, STBootloaderSPIHandle
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.hardware import HARDWARE
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert


def get_expected_signature() -> bytes:
  fn = os.path.join(FW_PATH, McuType.H7.config.app_fn)
  return Panda.get_signature_from_firmware(fn)

def flash_panda(panda_serial: str):
  panda = Panda(panda_serial)

  # skip flashing if the detected panda is not supported
  if panda.get_type() not in Panda.SUPPORTED_DEVICES:
    cloudlog.warning(f"Panda {panda_serial} is not supported (hw_type: {panda.get_type()}), skipping flash...")
    panda.close()
    return

  fw_signature = get_expected_signature()
  internal_panda = panda.is_internal()

  panda_version = "bootstub" if panda.bootstub else panda.get_version()
  panda_signature = b"" if panda.bootstub else panda.get_signature()
  cloudlog.warning(f"Panda {panda_serial} connected, version: {panda_version}, signature {panda_signature.hex()[:16]}, expected {fw_signature.hex()[:16]}")

  if panda.bootstub or panda_signature != fw_signature:
    cloudlog.info("Panda firmware out of date, update required")
    panda.flash()
    cloudlog.info("Done flashing")

  if panda.bootstub:
    bootstub_version = panda.get_version()
    cloudlog.info(f"Flashed firmware not booting, flashing development bootloader. {bootstub_version=}, {internal_panda=}")
    if internal_panda:
      HARDWARE.recover_internal_panda()
    panda.recover(reset=(not internal_panda))
    cloudlog.info("Done flashing bootstub")

  if panda.bootstub:
    cloudlog.info("Panda still not booting, exiting")
    raise AssertionError

  panda_signature = panda.get_signature()
  if panda_signature != fw_signature:
    cloudlog.info("Version mismatch after flashing, exiting")
    raise AssertionError

  panda.close()


def check_panda_support(panda_serials: list[str]) -> list[str]:
  spi_serials = set(Panda.spi_list())
  for serial in panda_serials:
    if serial in spi_serials:
      return [serial]

  for serial in panda_serials:
    panda = Panda(serial)
    is_internal = panda.is_internal()
    panda.close()
    if is_internal:
      return [serial]

  return []


class InternalPanda(Panda):
  # Panda.connect configures the device before returning, so skip its USB probe even on serial collisions.
  @classmethod
  def usb_connect(cls, serial, claim=True, no_error=False):
    return None, None, None, False


def wait_for_internal_panda(timeout: float) -> str | None:
  """RivPilot: the serial of the device's own panda, which is the one on SPI.

  Rivian's xnor longitudinal upgrade is a second panda on USB running its own firmware. Asking for any panda
  finds that one first, and it must never be checked against, or flashed with, the firmware we ship."""
  t_start = time.monotonic()
  while True:
    serials = Panda.spi_list()
    if serials:
      return serials[0]
    if time.monotonic() - t_start > timeout:
      return None
    time.sleep(0.1)


def panda_ready() -> bool:
  """Is the panda up and running the firmware we ship?"""
  try:
    # a healthy panda answers on SPI within ~200ms of reset
    serial = wait_for_internal_panda(timeout=1)
    if serial is None:
      cloudlog.warning("no panda found")
      return False
    with InternalPanda(serial, cli=False) as p:
      if not p.spi:
        return False
      if p.bootstub:
        cloudlog.warning(f"panda stuck in bootstub, version {p.get_version()}")
        return False
      if not p.up_to_date():
        cloudlog.warning(f"panda firmware out of date, version {p.get_version()}")
        return False
      return True
  except Exception:
    # e.g. SPI protocol mismatch with old firmware
    cloudlog.exception("pandad.panda_check_failed")
    return False


def flash_internal_panda() -> None:
  """Reflash bootstub + app from the ST bootloader. Works from any state the panda can be in."""
  cloudlog.warning("flashing panda")
  HARDWARE.recover_internal_panda()
  deadline = time.monotonic() + 5
  while time.monotonic() < deadline:
    serials = PandaDFU.spi_list()
    if serials:
      break
    time.sleep(0.1)
  else:
    raise TimeoutError("internal panda didn't enter DFU")
  if len(serials) != 1 or not serials[0]:
    raise RuntimeError("expected one internal panda DFU serial")

  with PandaDFU(serials[0]) as dfu:
    # PandaDFU tries USB first even with a serial. Reject collisions before erase.
    if not isinstance(dfu._handle, STBootloaderSPIHandle) or dfu.get_mcu_type() != McuType.H7:
      raise RuntimeError("expected internal H7 in SPI DFU")
    dfu.recover()

  serial = wait_for_internal_panda(timeout=5)
  if not serial:
    raise RuntimeError("internal panda did not return")
  with InternalPanda(serial, cli=False) as p:
    if not p.spi or not p.bootstub:
      raise RuntimeError("expected internal panda in SPI bootstub")
    p.flash(reconnect=False)
  cloudlog.warning("done flashing panda")


def prepare_supported_panda(count: int) -> bool:
  # Preserve sunnypilot recovery on platforms that can use USB pandas.
  if count % 2 == 1:
    HARDWARE.reset_internal_panda()
  else:
    HARDWARE.recover_internal_panda()

  for serial in PandaDFU.list():
    with PandaDFU(serial) as dfu:
      # Only H7 pandas are supported. An F4 in DFU can be the longitudinal kit.
      if dfu.get_mcu_type() != McuType.H7:
        continue
      cloudlog.info(f"Panda in DFU mode found, flashing recovery {serial}")
      dfu.recover()
    time.sleep(1)

  serials = Panda.list()
  if not serials:
    return False
  supported = check_panda_support(serials)
  assert len(supported) == 1
  flash_panda(supported[0])
  return True


def main() -> None:
  # signal pandad to close the relay and exit
  def signal_handler(signum, frame):
    cloudlog.info(f"Caught signal {signum}, exiting")
    nonlocal do_exit
    do_exit = True
    if process is not None:
      process.send_signal(signal.SIGINT)

  process = None
  do_exit = False
  signal.signal(signal.SIGINT, signal_handler)

  internal_only = HARDWARE.get_device_type() == "mici"
  # check health for lost heartbeat
  try:
    for s in (Panda.spi_list() if internal_only else Panda.list()):
      with (InternalPanda(s, cli=False) if internal_only else Panda(s)) as p:
        health = p.health()
        if p.is_internal() and health["heartbeat_lost"]:
          Params().put_bool("PandaHeartbeatLost", True, block=True)
          cloudlog.event("heartbeat lost", deviceState=health)
  except Exception:
    cloudlog.exception("pandad.uncaught_exception")

  failures = 0
  count = 0
  while not do_exit:
    if failures >= 3:
      cloudlog.error("Internal panda recovery failed three times. Reboot to retry.")
      alerted = False
      logged_failure = False
      while not do_exit:
        if not alerted:
          try:
            set_offroad_alert("Offroad_PandaRecoveryFailed", True)
            alerted = True
          except Exception:
            if not logged_failure:
              cloudlog.exception("pandad.alert_failed")
              logged_failure = True
        time.sleep(1)
      return

    try:
      cloudlog.event("pandad.flash_and_connect", count=count)
      count += 1

      if internal_only:
        try:
          HARDWARE.reset_internal_panda()
          if not panda_ready():
            if do_exit:
              return
            flash_internal_panda()
            if not panda_ready():
              raise RuntimeError("panda not ready after flashing")
        except Exception:
          failures += 1
          raise

        failures = 0
        try:
          set_offroad_alert("Offroad_PandaRecoveryFailed", False)
        except Exception:
          cloudlog.exception("pandad.alert_clear_failed")
      elif not prepare_supported_panda(count):
        continue

      if do_exit:
        return
      # run real pandad
      os.environ['MANAGER_DAEMON'] = 'pandad'
      process = subprocess.Popen(["./pandad"], cwd=os.path.join(BASEDIR, "openpilot/selfdrive/pandad"))
      if do_exit:
        process.send_signal(signal.SIGINT)
      process.wait()
      process = None
    except usb1.USBError:
      cloudlog.exception("Panda USB exception while setting up")
    except PandaProtocolMismatch:
      cloudlog.exception("pandad.protocol_mismatch")
    except Exception:
      cloudlog.exception("pandad.uncaught_exception")
      if internal_only:
        time.sleep(1)


if __name__ == "__main__":
  main()
