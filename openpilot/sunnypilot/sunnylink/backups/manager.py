"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

import base64
import json
import requests
import time
from enum import Enum
from typing import Any

from openpilot.common.git import get_branch
from openpilot.common.params import Params, ParamKeyFlag
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.common.version import get_version

from openpilot.cereal import messaging, custom
from openpilot.sunnypilot.sunnylink.api import SunnylinkApi
from openpilot.sunnypilot.sunnylink.backups.utils import decrypt_compressed_data, encrypt_compressed_data, SnakeCaseEncoder
from openpilot.sunnypilot.selfdrive.controls.lib.lane_centering import PARAM_KEYS as LANE_CENTERING_KEYS
from openpilot.sunnypilot.selfdrive.controls.lib.lane_correction import CHOICE_KEY, HOLD_KEY, RETIRED_KEY, WRITER_WAIT, configuration, selection_lock
from openpilot.sunnypilot.sunnylink.parked_only import DeviceStateSeen, PARKED_EVIDENCE_KEYS, RemoteWriteRefused, backed_up, hold_sent, \
                                                       lane_centering_sent, named_twice, retired_sent, schema_rules, sent_bytes, switch_sent, \
                                                       verified_restore, write_guarded
from openpilot.sunnypilot.sunnylink.utils import get_param_as_byte, decode_param_from_base64_encoded_string


class NamedValues(list):
  """What a backup's configuration is read into: every name and value it holds, in order, as pairs."""


DEVICE_STATE_WAIT = 2.0  # s, the longest a restore waits for a first device state of its own. It is sent twice a second
READINGS_TRIED = 2  # how many times a backup being made asks for one reading of lane centering's whole configuration


class OperationType(Enum):
  BACKUP = "backup"
  RESTORE = "restore"


class BackupManagerSP:
  """Manages device configuration backups to/from sunnylink"""

  def __init__(self):
    self.params = Params()
    self.device_id = self.params.get("SunnylinkDongleId")
    self.api = SunnylinkApi(self.device_id)
    self.pm = messaging.PubMaster(["backupManagerSP"])

    # Status tracking
    self.backup_status = custom.BackupManagerSP.Status.idle
    self.restore_status = custom.BackupManagerSP.Status.idle

    # Unified progress & operation type (only one operation runs at a time)
    self.progress = 0.0
    self.operation: OperationType | None = None

    self.last_error = ""
    self._session = requests.Session()  # reuse session to reduce SSL handshake overhead

  def _report_status(self) -> None:
    """Reports current backup manager state through the messaging system."""
    msg = messaging.new_message('backupManagerSP', valid=True)
    backup_state = msg.backupManagerSP

    backup_state.backupStatus = self.backup_status
    backup_state.restoreStatus = self.restore_status
    # Both progress fields use the unified progress value
    backup_state.backupProgress = self.progress
    backup_state.restoreProgress = self.progress
    backup_state.lastError = self.last_error

    # Optionally, add a field for operation type if supported:
    # backup_state.operationType = self.operation.value if self.operation else "none"

    self.pm.send('backupManagerSP', msg)

  def _update_progress(self, progress: float, op_type: OperationType) -> None:
    """Updates the unified progress and operation type, then reports status."""
    self.progress = progress
    self.operation = op_type
    self._report_status()

  def _collect_config_data(self) -> dict[str, Any]:
    """Collects configuration data to be backed up. Lane centering goes into it as on, with the record of its
    parked choice, only where this device runs it as one at that moment, and then all of it from one reading of
    the store: the switch, the record and its seven own settings as they were held together. The settings are
    collected one at a time below, and another writer may change one and turn lane centering on in between.
    Held off, or on in the switch alone, or beside settings that are not whole, or anything that cannot be told,
    it goes in as off and held, with no record (parked_only.backed_up). Its seven settings go in from that one
    reading in every case, on or off. The reading is made in a writer's turn (lane_correction.Turn), so it is
    never one from the middle of another writer's changes: a backup being put back stores all it holds of lane
    centering in one turn. Where no turn or no reading can be had, the backup holds none of the seven."""
    config_data = {}
    params_to_backup = [k.decode('utf-8') for k in self.params.all_keys(ParamKeyFlag.BACKUP)]
    for param in params_to_backup:
      value = get_param_as_byte(param)
      if value is not None:
        config_data[param] = base64.b64encode(value).decode('utf-8')
    held = None
    for _ in range(READINGS_TRIED):
      try:
        with selection_lock(self.params):
          held = configuration(self.params, WRITER_WAIT)
      except Exception:
        held = None  # what cannot be read is not backed up as a choice
      if held is not None:
        break
    return backed_up(config_data, held)

  def _get_metadata_value(self, metadata_list, key, default_value=None):
    return next((entry.get("value") for entry in metadata_list if entry.get("key") == key), default_value)

  async def create_backup(self) -> bool:
    """Creates and uploads a new backup to sunnylink."""
    try:
      self.backup_status = custom.BackupManagerSP.Status.inProgress
      self._update_progress(0.0, OperationType.BACKUP)

      # Collect configuration data
      config_data = self._collect_config_data()
      self._update_progress(25.0, OperationType.BACKUP)

      # Serialize and encrypt config data
      config_json = json.dumps(config_data)
      encrypted_config = encrypt_compressed_data(config_json, use_aes_256=True)
      self._update_progress(50.0, OperationType.BACKUP)

      backup_info = custom.BackupManagerSP.BackupInfo()
      backup_info.deviceId = self.device_id
      backup_info.config = encrypted_config
      backup_info.isEncrypted = True
      backup_info.createdAt = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
      backup_info.updatedAt = backup_info.createdAt
      backup_info.sunnypilotVersion = self._get_current_version()
      backup_info.backupMetadata = [
        custom.BackupManagerSP.MetadataEntry(key="creator", value="BackupManagerSP"),
        custom.BackupManagerSP.MetadataEntry(key="all_values_encoded", value="True"),
        custom.BackupManagerSP.MetadataEntry(key="AES", value="256")
      ]

      payload = json.loads(json.dumps(backup_info.to_dict(), cls=SnakeCaseEncoder))
      self._update_progress(75.0, OperationType.BACKUP)

      cloudlog.debug(f"Uploading backup with payload: {json.dumps(payload)}")
      # Upload to sunnylink
      result = self.api.api_get(
        f"backup/{self.device_id}",
        method='PUT',
        access_token=self.api.get_token(),
        json=payload,
        session=self._session
      )

      if result:
        self.backup_status = custom.BackupManagerSP.Status.completed
        self._update_progress(100.0, OperationType.BACKUP)
        cloudlog.info("Backup successfully created and uploaded")
      else:
        self.backup_status = custom.BackupManagerSP.Status.failed
        self.last_error = "Failed to upload backup"
        cloudlog.error(result)
        self._report_status()

      return bool(self.backup_status == custom.BackupManagerSP.Status.completed)

    except Exception as e:
      cloudlog.exception(f"Error creating backup: {str(e)}")
      self.backup_status = custom.BackupManagerSP.Status.failed
      self.last_error = str(e)
      self._report_status()
      return False

  async def restore_backup(self, version: int | None = None) -> bool:
    """Restores a backup from sunnylink."""
    try:
      self.restore_status = custom.BackupManagerSP.Status.inProgress
      self._update_progress(0.0, OperationType.RESTORE)

      # Get backup data from API for the specified version
      endpoint = f"backup/{self.device_id}" + f"/{version or ''}" + "?api-version=1"
      backup_data = self.api.api_get(endpoint, access_token=self.api.get_token(), session=self._session)
      if not backup_data:
        raise Exception(f"No backup found for device {self.device_id}")

      self._update_progress(25.0, OperationType.RESTORE)

      data = backup_data.json()
      backup_metadata = data.get("backup_metadata", [])
      encrypted_config = data.get("config", "")
      if not encrypted_config:
        raise Exception("Empty backup configuration")
      self._update_progress(50.0, OperationType.RESTORE)

      # Decrypt config and load data
      use_aes_256 = self._get_metadata_value(backup_metadata, "AES", "128") == "256"
      config_json = decrypt_compressed_data(encrypted_config, use_aes_256)
      if not config_json:
        raise Exception("Failed to decrypt backup configuration")

      # every name and value as the backup holds them, in order: made into a dict, a name held twice would
      # silently keep only its last value
      config_data = json.loads(config_json, object_pairs_hook=NamedValues)
      if not isinstance(config_data, NamedValues):
        raise Exception("Backup configuration is not a set of named values")
      self._update_progress(75.0, OperationType.RESTORE)

      # Apply configuration
      self._apply_config(config_data)

      self.restore_status = custom.BackupManagerSP.Status.completed
      self._update_progress(100.0, OperationType.RESTORE)
      return True

    except Exception as e:
      cloudlog.exception(f"Error restoring backup: {str(e)}")
      self.restore_status = custom.BackupManagerSP.Status.failed
      self.last_error = str(e)
      self._report_status()
      return False

  def _apply_config(self, config_data: dict[str, Any] | list[tuple[str, Any]]) -> None:
    """Applies configuration data from a backup, but only for parameters marked as backupable. `config_data` is
    every name and value the backup holds, as it holds them: as pairs, so that a name it holds twice is seen.

    The backup is judged as it was sent, before anything is made of its values. One that names a setting more than
    once, in whatever case, is refused whole and nothing is put back: the store has one setting for those names,
    and which value was meant cannot be told. That includes the Blendful switch of an earlier build. Lane
    centering's switch and its seven own settings are each taken only as a value of that setting's own type and
    range (parked_only.lane_centering_sent): one that is anything else is not put back, and lane centering is then
    not turned on from this backup."""
    pairs = list(config_data.items()) if isinstance(config_data, dict) else [(pair[0], pair[1]) for pair in config_data]
    if twice := named_twice(param for param, _ in pairs):
      cloudlog.error(f"backup_manager.restore: refused, the backup names a setting more than once: {', '.join(twice)}")
      raise RemoteWriteRefused(f"refused, nothing was restored: the backup names a setting more than once: {', '.join(twice)}")

    backupable_params = [k.decode('utf-8') for k in self.params.all_keys(ParamKeyFlag.BACKUP)]
    backupable_by_lower = {p.lower(): p for p in backupable_params}

    to_restore: dict[str, Any] = {}
    skipped_count = 0
    retired: bool | None = None  # what the backup holds for the Blendful switch of an earlier build
    chosen = False  # whether the backup holds the record that lane centering was turned on while parked, as on
    held = False  # whether the backup holds the hold as anything but off: lane centering did not run where it was made
    malformed: list[str] = []  # which of lane centering's eight the backup holds as no value of that setting
    for param, encoded_value in pairs:
      if param.lower() == RETIRED_KEY.lower():
        # Not a setting of this build: never put back. Read only to judge lane centering in the same backup
        retired = retired_sent(encoded_value)
        skipped_count += 1
        cloudlog.info(f"Skipped restoring param {param}: not a setting of this version")
        continue
      if param.lower() == CHOICE_KEY.lower():
        # Never put back as it is: only turning lane centering on stores it. Read as what the backup says of the choice
        try:
          chosen = switch_sent(sent_bytes(encoded_value)) is True
        except Exception:
          chosen = False
        skipped_count += 1
        continue
      if param.lower() == HOLD_KEY.lower():
        # Never put back either: only a start of this device stores its hold. Read as what the backup says of where
        # it was made, and anything but a spelling of off says lane centering was held off there
        held = hold_sent(encoded_value)
        skipped_count += 1
        continue
      # Find real param name (with correct casing)
      if (real_param := backupable_by_lower.get(param.lower())) is not None:
        # decode every value first, so that only the drive-state check sits between it and its write
        try:
          if real_param in LANE_CENTERING_KEYS:
            to_restore[real_param] = lane_centering_sent(real_param, sent_bytes(encoded_value))
          else:
            to_restore[real_param] = decode_param_from_base64_encoded_string(real_param, encoded_value, params=self.params)
        except Exception as e:
          if real_param in LANE_CENTERING_KEYS:
            malformed.append(real_param)
          cloudlog.error(f"Failed to restore param {param}: {str(e)}")
      else:
        skipped_count += 1
        cloudlog.info(f"Skipped restoring param {param}: not marked for backup in current version")

    # This process only runs offroad, but a restore that overlaps the start of a drive must not change parked-only
    # settings: refuse the whole restore before anything is written, and stop if a drive starts part way.
    restored: list[str] = []
    # Lane centering comes back on only as the whole configuration the backup holds for it, with the record that
    # it was turned on while parked, never beside a Blendful that the same backup holds on, and never from a backup
    # that holds the hold: otherwise its switch is put back off (verified_restore).
    to_restore = verified_restore(to_restore, retired, "backup_manager.restore", chosen, malformed, held)
    # Lane centering's switch and its own settings are put back only on a device state of this restore's own that
    # is valid, fresh and says no drive has started: the stored parked record still reads parked at the start of a
    # drive. A new subscriber has none until the next one is sent, twice a second, so it is waited for first.
    device = None
    if any(key in PARKED_EVIDENCE_KEYS for key in to_restore):
      device = DeviceStateSeen()
      device.wait(DEVICE_STATE_WAIT)
    write_guarded(to_restore, self.params, schema_rules(), "backup_manager.restore", restored, device=device)

    cloudlog.info(f"Restore complete: {len(restored)} params restored, {skipped_count} params skipped")

  def _get_current_version(self) -> custom.BackupManagerSP.Version:
    """Gets current sunnypilot version information."""
    version_obj = custom.BackupManagerSP.Version()
    version_str = get_version()

    version_parts = version_str.split('-')  # For when version is like "1.2.3-456"
    version_nums = version_parts[0].split('.')

    # Extract build number from hyphen format or as 4th version component
    build = 0
    if len(version_parts) > 1 and version_parts[1].isdigit():
      build = int(version_parts[1])
    elif len(version_nums) > 3 and version_nums[3].isdigit():
      build = int(version_nums[3])

    # Set version components with safer defaults
    version_obj.major = int(version_nums[0]) if len(version_nums) > 0 and version_nums[0].isdigit() else 0
    version_obj.minor = int(version_nums[1]) if len(version_nums) > 1 and version_nums[1].isdigit() else 0
    version_obj.patch = int(version_nums[2]) if len(version_nums) > 2 and version_nums[2].isdigit() else 0
    version_obj.build = build
    version_obj.branch = get_branch()

    return version_obj

  async def main_thread(self) -> None:
    """Main thread for backup management."""
    rk = Ratekeeper(1, print_delay_threshold=None)
    reset_progress = False

    while True:
      try:
        if reset_progress:
          self.progress = 100.0
          self.operation = None
          self.restore_status = custom.BackupManagerSP.Status.idle
          self.backup_status = custom.BackupManagerSP.Status.idle

        # Check for backup command
        if self.params.get_bool("BackupManager_CreateBackup"):
          try:
            if await self.create_backup():
              reset_progress = True
          finally:
            self.params.remove("BackupManager_CreateBackup")

        # Check for restore command
        restore_version = self.params.get("BackupManager_RestoreVersion")
        if restore_version:
          try:
            version = int(restore_version) if restore_version.isdigit() else None
            await self.restore_backup(version)
            reset_progress = True
          finally:
            self.params.remove("BackupManager_RestoreVersion")

        self._report_status()
        rk.keep_time()

      except Exception as e:
        cloudlog.exception(f"Error in backup manager main thread: {str(e)}")
        self.last_error = str(e)
        self._report_status()
        rk.keep_time()


def main():
  import asyncio
  asyncio.run(BackupManagerSP().main_thread())


if __name__ == "__main__":
  main()
