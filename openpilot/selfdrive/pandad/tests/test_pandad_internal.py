"""RivPilot: pandad's launcher only ever talks to the device's own panda, the one on SPI.

Rivian's xnor longitudinal upgrade is a second panda on USB with its own firmware. It must not be health
checked, flashed or recovered by openpilot.
"""
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.pandad import pandad


class FakePanda:
  opened: list = []
  flashed: list = []
  spi_serials: list = ["internal"]

  def __init__(self, serial=None, cli=True):
    FakePanda.opened.append(serial)
    self.serial = serial
    self.bootstub = False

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

  @staticmethod
  def wait_for_dfu(serial, timeout):
    return True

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

  def test_flash_goes_to_the_internal_panda(self):
    mocker = self._fixture("mocker")
    mocker.patch.object(pandad.HARDWARE, "recover_internal_panda")
    mocker.patch.object(pandad, "PandaDFU")
    pandad.flash_panda()
    assert FakePanda.opened == ["internal"]
    assert FakePanda.flashed == ["internal"]
