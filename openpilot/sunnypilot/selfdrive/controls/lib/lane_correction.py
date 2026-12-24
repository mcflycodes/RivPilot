"""
RivPilot: Blendful and lane centering are never in the same Rivian steering command.

Two optional features nudge the steering command toward the middle of the lane. Blendful adds its correction
inside the model process (sunnypilot/modeld_v2), to the command that process publishes. Lane centering adds its
own in controlsd, to the command it reads. Each used to read only its own setting, on its own timer, so a
Rivian with both on got both in the same steering frame, added together.

Two things keep them apart. Neither is a record one process leaves for another to act on later.

The settings. On a Rivian one of the two runs only when it is stored on and the other is stored off. Both on,
or a value that cannot be read, selects neither, and the drive runs on the model's own steering. Each process
reads both settings itself and nothing rewrites either one: both choices stay as the driver stored them.

The command. Settings are read at different moments by two processes, so they cannot be what keeps one
steering frame clean. The model process says, for every command it publishes, whether it has ever run Blendful.
It says so in modelDataV2SP, sent before the modelV2 that carries the command, and names the command by frame
id, frame timestamp and the curvature itself. controlsd adds lane centering only to a command it holds exactly
that statement for, saying none. Any other command gets no correction on that frame, and what lane centering
was adding is dropped at once, not faded: nothing said, a statement about a different command, an older build's
message, or Blendful. Once a model process has run Blendful it says so for the rest of its life. The command
is smoothed against the one before it and held at a standstill, so a share of an old correction has no frame
on which it is certainly gone.

A statement is about one command and is never read as leave to do anything later. controlsd keeps the last two
it received only because the two messages arrive separately: the command it reads may be the one before the
newest statement.

Cars other than a Rivian are as before. Lane centering never runs there and Blendful follows its own setting.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import struct
from collections import deque

from openpilot.cereal import custom

BLENDFUL_KEY = "Blendful"
CENTERING_KEY = "LaneCenteringEnabled"
KEYS = (BLENDFUL_KEY, CENTERING_KEY)

NONE = "none"
BLENDFUL = "blendful"
CENTERING = "centering"

LaneCorrection = custom.ModelDataV2SP.Command.LaneCorrection
PROOFS_KEPT = 2


# ***** the settings *****

def other(key: str) -> str:
  return CENTERING_KEY if key == BLENDFUL_KEY else BLENDFUL_KEY


def selected(blendful, centering) -> str:
  """Which correction two setting values select. Anything but one plain True and one plain False is neither."""
  if blendful is True and centering is False:
    return BLENDFUL
  if centering is True and blendful is False:
    return CENTERING
  return NONE


def stored(params) -> tuple[bool | None, bool | None]:
  """The two settings as the store has them (Blendful, lane centering), an unset one as its declared default.
  One that cannot be read is None, which selects nothing."""
  values = []
  for key in KEYS:
    try:
      value = params.get(key, return_default=True)
    except Exception:
      value = None
    values.append(value if isinstance(value, bool) else None)
  return values[0], values[1]


def selection(params) -> str:
  return selected(*stored(params))


def in_conflict(params) -> bool:
  """Both stored on: neither runs on a Rivian until one of them is turned off."""
  blendful, centering = stored(params)
  return blendful is True and centering is True


def centering_selected(params) -> bool:
  """controlsd, each time it refreshes its settings: lane centering is the one the settings select."""
  return selection(params) == CENTERING


def blendful_selected(params, brand: str) -> bool:
  """The model process, each time it refreshes its settings. On a Rivian Blendful runs only when the settings
  select it. Other cars follow the Blendful setting alone, as before."""
  if brand != 'rivian':
    return bool(params.get_bool(BLENDFUL_KEY))
  return selection(params) == BLENDFUL


def may_turn_on(params, key: str) -> bool:
  """A settings screen or a remote write on a Rivian: one of the two may be turned on only while the other is
  stored off. Nothing turns the other off for the driver. Turning either off is always allowed."""
  try:
    return params.get(other(key), return_default=True) is False
  except Exception:
    return False


# ***** the model process *****

class CommandHistory:
  """Whether this model process has ever run Blendful. Never cleared: only a new process starts clean."""
  def __init__(self):
    self.blendful = False

  def note(self, enabled: bool, correction: float) -> None:
    """Once per model frame, after the command is computed: the Blendful switch that frame ran with, and what
    Blendful added. A correction that is not exactly zero counts whatever the switch says, a NaN included."""
    if enabled or correction != 0.0:
      self.blendful = True


def stamp_command(sp, model_v2, blendful_history: bool) -> None:
  """Say in modelDataV2SP what the command in this modelV2 holds, naming the command. Nothing that identifies
  the command may change in modelV2 after this."""
  command = sp.command
  command.frameId = model_v2.frameId
  command.timestampEof = model_v2.timestampEof
  command.desiredCurvature = model_v2.action.desiredCurvature
  command.laneCorrection = LaneCorrection.blendful if blendful_history else LaneCorrection.none


def publish_command(pm, model_v2_send, sp_send, blendful_history: bool) -> None:
  """Both model processes publish the command through here. The statement goes out first, so that whichever
  command controlsd reads, the statement about it is already there to be read. It is logged no later than its
  command for the same reason: a replay feeds messages in log time order."""
  stamp_command(sp_send.modelDataV2SP, model_v2_send.modelV2, blendful_history)
  if sp_send.logMonoTime >= model_v2_send.logMonoTime:
    sp_send.logMonoTime = max(model_v2_send.logMonoTime - 1, 0)
  pm.send('modelDataV2SP', sp_send)
  pm.send('modelV2', model_v2_send)


# ***** controlsd *****

class CommandProofs:
  """The statements controlsd has received, each about one command."""
  def __init__(self):
    # frame id, frame timestamp, the command's curvature as the 32 bits it was sent in, what it holds
    self._proofs: deque[tuple[int, int, bytes, int]] = deque(maxlen=PROOFS_KEPT)

  def add(self, sp) -> None:
    """A modelDataV2SP as received. The same one read again changes nothing. Two that name the same command and
    disagree leave that command unknown."""
    try:
      command = sp.command
      proof = (int(command.frameId), int(command.timestampEof), _bits(command.desiredCurvature), int(command.laneCorrection.raw))
    except Exception:
      return
    for i, kept in enumerate(self._proofs):
      if kept[:2] == proof[:2]:
        if kept != proof:
          self._proofs[i] = (proof[0], proof[1], proof[2], int(LaneCorrection.unknown))
        return
    self._proofs.append(proof)

  def free_of_blendful(self, model_v2) -> bool:
    """True only for a command a received statement names exactly and says holds nothing of Blendful."""
    try:
      frame_id, timestamp, curvature = int(model_v2.frameId), int(model_v2.timestampEof), _bits(model_v2.action.desiredCurvature)
    except Exception:
      return False
    for kept in self._proofs:
      if kept[0] == frame_id and kept[1] == timestamp:
        return bool(kept[2] == curvature and kept[3] == int(LaneCorrection.none))
    return False


def _bits(curvature: float) -> bytes:
  return struct.pack('<f', curvature)
