#!/usr/bin/env python3
# simple pandad wrapper that updates the panda first
import os
import signal
import subprocess
import time

from panda import Panda, PandaDFU, STBootloaderSPIHandle
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.hardware import HARDWARE
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert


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
    with Panda(serial, cli=False) as p:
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


def flash_panda() -> None:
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
    if not isinstance(dfu._handle, STBootloaderSPIHandle):
      raise RuntimeError("refusing non-SPI panda DFU")
    dfu.recover()

  serial = wait_for_internal_panda(timeout=5)
  if not serial:
    raise RuntimeError("internal panda did not return")
  with Panda(serial, cli=False) as p:
    if not p.spi or not p.bootstub:
      raise RuntimeError("expected internal panda in SPI bootstub")
    p.flash()
  cloudlog.warning("done flashing panda")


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

  # check health for lost heartbeat
  try:
    for s in Panda.spi_list():  # RivPilot: the internal panda only, see wait_for_internal_panda
      with Panda(s) as p:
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

      HARDWARE.reset_internal_panda()
      if not panda_ready():
        if do_exit:
          return
        try:
          flash_panda()
          if not panda_ready():
            raise RuntimeError("panda not ready after flashing")
        except Exception:
          failures += 1
          raise

      failures = 0
      if do_exit:
        return
      try:
        set_offroad_alert("Offroad_PandaRecoveryFailed", False)
      except Exception:
        cloudlog.exception("pandad.alert_clear_failed")

      # run real pandad
      os.environ['MANAGER_DAEMON'] = 'pandad'
      process = subprocess.Popen(["./pandad"], cwd=os.path.join(BASEDIR, "openpilot/selfdrive/pandad"))
      if do_exit:
        process.send_signal(signal.SIGINT)
      process.wait()
      process = None
    except Exception:
      cloudlog.exception("pandad.uncaught_exception")
      time.sleep(1)


if __name__ == "__main__":
  main()
