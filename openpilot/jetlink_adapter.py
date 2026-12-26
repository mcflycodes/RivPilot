"""Jetlink: the large driving model on a computer plugged into the comma's USB-C port (github.com/zoompilot/jetlink).

manager imports this to build its process list and runs it as the gadget owner, so its top level imports the
standard library only. Every hook answers as the link off when jetlink fails, so it never takes a process down.
"""
import functools
import os
from importlib import import_module

API = 4              # the jetlink.openpilot API this adapter is written to
OWNER = 'jetlinkd'   # manager's name for the gadget owner


def _adapter_class():
  Stock = import_module("jetlink.openpilot.stock").Stock

  class Adapter(Stock):
    """Stock openpilot, with MADS: lateral-only driving, armed or paused, counts as in control."""
    IN_CONTROL_SERVICES = Stock.IN_CONTROL_SERVICES + ('selfdriveStateSP',)
    ADAPTER_MODULE = 'openpilot.jetlink_adapter'

    @classmethod
    def owner_config(cls):
      # Stock resets PYTHONPATH for the provisioning and fetch workers. Include the submodule there too.
      from dataclasses import replace
      config = super().owner_config()
      path = os.pathsep.join((str(config.cwd), str(config.cwd / 'jetlink_repo')))
      return replace(config, env={**config.env, 'PYTHONPATH': path})

    def engaged(self, sm) -> bool:
      return super().engaged(sm) or sm['selfdriveStateSP'].mads.enabled

    def action_function(self):
      """Apply modeld_v2's Blendful delta to the raw curvature before lateral smoothing."""
      stock = super().action_function()

      def get_action_from_model(model_output, prev_action, lat_action_t, long_action_t, v_ego,
                                lat_smoothing=0.0, blendful=None):
        return stock(model_output, prev_action, lat_action_t, long_action_t, v_ego, lat_smoothing, blendful=blendful)

      return get_action_from_model

  return Adapter


def adapter():
  return _adapter_class()()


def owner_config():
  return _adapter_class().owner_config()


def main():
  if not link_on():
    return
  try:
    owner = _adapter_class()
  except ImportError:
    return
  owner.main()


def link_on() -> bool:
  """The Jetlink setting, read as a file, so it works with no jetlink at all."""
  prefix = os.environ.get('OPENPILOT_PREFIX', '')
  root = os.environ.get('PARAMS_ROOT') or ('/data/params' if os.path.isfile('/AGNOS') else
                                           os.path.expanduser(f'~/.comma{prefix}/params'))
  try:
    with open(os.path.join(root, os.environ.get('OPENPILOT_PREFIX', 'd'), 'JetlinkLink'), 'rb') as f:
      return f.read().strip() in (b'1', b'2', b'3')
  except OSError:
    return False


def _cloudlog():
  from openpilot.common.swaglog import cloudlog
  return cloudlog


class _NoJetlink:
  """The hooks with no usable jetlink checkout: the link off on every one."""
  def __init__(self, why): self._why = why
  def should_run(self, started, params, CP): return False
  def status(self): return None
  def reason(self): return self._why if link_on() else None
  def prepare(self, chestnut): return False
  def attach(self, model, small, cam_w, cam_h): return model
  def handed_over(self, model): return False
  def state(self, model): return 'none'
  def shutdown_step(self, should_shutdown, reason=''): return should_shutdown
  def runtime(self): return None
  def swap_events(self, tick_s): return None


@functools.cache
def hooks():
  """What every hook line calls, one per process. Never raises."""
  try:
    Hooks = import_module("jetlink.openpilot.hooks").Hooks
    return Hooks(API, adapter, link_on=link_on, log=_cloudlog)
  except Exception as e:
    try:
      Off = import_module("jetlink.openpilot.hooks").Off
      return Off(str(e), link_on=link_on)
    except Exception:
      return _NoJetlink(f"jetlink is missing: {e}")


def should_run(started, params, CP) -> bool:
  return hooks().should_run(started, params, CP)


if __name__ == '__main__':
  main()
