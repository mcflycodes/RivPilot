"""RivPilot: pandad's launcher only ever talks to the device's own panda, the one on SPI.

Rivian's xnor longitudinal upgrade is a second panda on USB with its own firmware. It must not be health
checked, flashed or recovered by openpilot.
"""
from unittest.mock import Mock, call

from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import pandad


class FakePanda:
  bootstub = False
  spi = True
  opened: list = []
  flashed: list = []
  spi_serials: list = ["internal"]

  def __init__(self, serial=None, cli=True):
    FakePanda.opened.append(serial)
    self.serial = serial

  def __enter__(self):
    return self

  def __exit__(self, *args):
    return False

  @staticmethod
  def spi_list():
    return list(FakePanda.spi_serials)

  @staticmethod
  def usb_list():
    return ["xnor-kit"]

  @staticmethod
  def list():
    return FakePanda.usb_list() + FakePanda.spi_list()

  @staticmethod
  def wait_for_panda(serial, timeout):
    raise AssertionError("must wait for the internal panda by its serial")

  def up_to_date(self):
    return True

  def get_version(self):
    return "test"

  def flash(self):
    FakePanda.flashed.append(self.serial)


class TestInternalPandaOnly(OpenpilotTestCase):
  def setup_method(self):
    FakePanda.opened, FakePanda.flashed, FakePanda.spi_serials = [], [], ["internal"]
    self._fixture("mocker").patch.object(pandad, "Panda", FakePanda)

  def test_ready_checks_the_internal_panda(self):
    assert pandad.panda_ready()
    assert FakePanda.opened == ["internal"]

  def test_not_ready_without_an_internal_panda(self):
    FakePanda.spi_serials = []
    assert not pandad.panda_ready()
    assert FakePanda.opened == []  # the USB panda is never opened in its place

  def test_wait_returns_none_on_timeout(self):
    FakePanda.spi_serials = []
    assert pandad.wait_for_internal_panda(timeout=0.2) is None

  def setup_dfu(self, serials, usb=()):
    mocker = self._fixture("mocker")
    mocker.patch.object(pandad.HARDWARE, "recover_internal_panda")
    mocker.patch.object(pandad.PandaDFU, "spi_list", return_value=serials)
    spi_handle = Mock(spec=pandad.STBootloaderSPIHandle)
    usb_handle = Mock()
    connect = mocker.patch.object(pandad.PandaDFU, "usb_connect", side_effect=lambda s: (None, usb_handle if s in usb else None))
    mocker.patch.object(pandad.PandaDFU, "spi_connect", return_value=(None, spi_handle))
    recover = mocker.patch.object(pandad.PandaDFU, "recover")
    return connect, recover

  def test_flash_goes_to_the_internal_panda(self):
    for usb in ((), ("kit",)):
      connect, recover = self.setup_dfu(["internal"], usb)
      self._fixture("mocker").patch.object(FakePanda, "bootstub", True)
      pandad.flash_panda()
      connect.assert_called_once_with("internal")
      recover.assert_called_once()
    assert FakePanda.flashed == ["internal", "internal"]

  def test_app_flash_rejects_usb_bootstub(self):
    self.setup_dfu(["internal"])
    mocker = self._fixture("mocker")
    mocker.patch.object(FakePanda, "bootstub", True)
    mocker.patch.object(FakePanda, "spi", False)
    with self.assertRaisesRegex(RuntimeError, "SPI bootstub"):
      pandad.flash_panda()
    assert not FakePanda.flashed

  def test_usb_only_times_out(self):
    connect, _ = self.setup_dfu([], ("kit",))
    self._fixture("mocker").patch.object(pandad.time, "monotonic", side_effect=[0, 1, 6])
    with self.assertRaises(TimeoutError):
      pandad.flash_panda()
    connect.assert_not_called()
    assert not FakePanda.flashed

  def test_reject_ambiguous_or_missing_serial(self):
    for serials in (["a", "b"], [None]):
      connect, _ = self.setup_dfu(serials)
      with self.assertRaises(RuntimeError):
        pandad.flash_panda()
      connect.assert_not_called()

  def test_usb_serial_collision(self):
    _, recover = self.setup_dfu(["internal"], ("internal",))
    with self.assertRaises(RuntimeError):
      pandad.flash_panda()
    recover.assert_not_called()
    assert not FakePanda.flashed

  def test_spi_disappears(self):
    _, recover = self.setup_dfu(["internal"])
    recover.side_effect = OSError
    with self.assertRaises(OSError):
      pandad.flash_panda()
    assert not FakePanda.flashed

  def test_verified_runs_reset_failures_even_if_alert_clear_fails(self):
    mocker = self._fixture("mocker")
    mocker.patch.object(pandad.HARDWARE, "reset_internal_panda")
    mocker.patch.object(FakePanda, "spi_list", return_value=[])
    signal = mocker.patch.object(pandad.signal, "signal")
    launch = mocker.patch.object(pandad.subprocess, "Popen")
    mocker.patch.object(pandad, "panda_ready", side_effect=[False, False, True] * 3)
    flash = mocker.patch.object(pandad, "flash_panda", side_effect=[OSError, None] * 3)
    clear = mocker.patch.object(pandad, "set_offroad_alert", side_effect=OSError)
    log = mocker.patch.object(pandad.cloudlog, "exception")

    def wait():
      if launch.call_count == 3:
        signal.call_args.args[1](pandad.signal.SIGINT, None)

    launch.return_value.wait.side_effect = wait
    mocker.patch.object(pandad.time, "sleep", side_effect=[None] * 3)
    pandad.main()
    assert flash.call_count == 6
    assert launch.call_count == 3
    assert clear.call_args_list == [call("Offroad_PandaRecoveryFailed", False)] * 3
    assert log.call_args_list.count(call("pandad.alert_clear_failed")) == 3

  def test_recovery_latches_until_restart(self):
    mocker = self._fixture("mocker")
    mocker.patch.object(pandad.HARDWARE, "reset_internal_panda")
    mocker.patch.object(FakePanda, "spi_list", return_value=[])
    signal = mocker.patch.object(pandad.signal, "signal")
    launch = mocker.patch.object(pandad.subprocess, "Popen")
    ready = mocker.patch.object(pandad, "panda_ready", return_value=False)
    flash = mocker.patch.object(pandad, "flash_panda", side_effect=[OSError, OSError, None])
    error = mocker.patch.object(pandad.cloudlog, "error")
    log = mocker.patch.object(pandad.cloudlog, "exception")
    write = pandad.set_offroad_alert

    def flaky_write(key, show):
      if alert.call_count <= 2:
        raise OSError
      write(key, show)

    alert = mocker.patch.object(pandad, "set_offroad_alert", side_effect=flaky_write)
    params = pandad.Params()

    def interrupt():
      signal.call_args.args[1](pandad.signal.SIGINT, None)

    def sleep(seconds):
      assert seconds > 0
      assert wait.call_count <= 8
      if params.get("Offroad_PandaRecoveryFailed") and wait.call_count >= 7:
        interrupt()

    wait = mocker.patch.object(pandad.time, "sleep", side_effect=sleep)
    pandad.main()
    assert params.get("Offroad_PandaRecoveryFailed")
    error.assert_called_once()
    assert log.call_args_list.count(call("pandad.alert_failed")) == 1
    assert flash.call_count == 3
    launch.assert_not_called()

    ready.return_value = True
    launch.return_value.wait.side_effect = lambda: interrupt() if launch.call_count == 2 else 0
    pandad.main()
    assert not params.get("Offroad_PandaRecoveryFailed")
    assert flash.call_count == 3
    assert launch.call_count == 2
