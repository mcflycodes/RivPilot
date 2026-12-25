# sunnylink Settings UI Guide

> One YAML file per page. Edit, run the compiler, commit. The sunnylink frontend updates automatically.

## What you edit (and what's generated)

| File | What | When to edit |
|------|------|-------------|
| `settings_ui_src/pages/<page>.yaml` | One YAML per page (panel). Contains panel metadata + sections + items + sub_panels inline. | Adding/changing/removing a setting. |
| `settings_ui_src/pages/vehicle.yaml` | Per-brand settings page (`kind: vehicle`). Each brand is a section. | Adding/changing a vehicle-specific setting. |
| `settings_ui_src/_macros.yaml` | Named rule fragments referenced via `{$ref: "#/macros/<name>"}`. | Adding a reusable rule (e.g. a new platform gate). |
| **`settings_ui.json`** | **Generated from src tree by `compile_settings_ui.py`. Do not edit by hand.** | Never. Compiler emits it; frontend reads it. |

Pages today: `steering, cruise, display, visuals, toggles, device, software, developer, models, vehicle` (10).

Run `python sunnypilot/sunnylink/tools/compile_settings_ui.py` after edits. Add `--check` in CI to fail on out-of-sync `settings_ui.json`.

Display metadata (titles, descriptions, options, min/max/step/unit) is inline on each item. There is no separate metadata file.

## Page file shape

A page YAML contains the whole panel: metadata at the top, then `sections`. Each section has its own `items` and (optionally) `sub_panels`. Sub-panels are nested inside the section they belong to. Items appear in the order written in the file.

```yaml
# yaml-language-server: $schema=../_schemas/page.schema.json
id: steering
label: Steering
icon: steering_wheel
order: 1
remote_configurable: true
description: Lateral control, lane changes, and steering behavior

sections:
  - id: mads
    title: Modular Assistive Driving System (MADS)
    items:
      - key: Mads
        widget: toggle
        title: Enable Modular Assistive Driving System (MADS)
        description: |
          Enable the beloved MADS feature. Disable toggle to revert back
          to stock sunnypilot engagement/disengagement.
        enablement:
          - {$ref: "#/macros/offroad"}

    sub_panels:
      - id: mads_settings
        label: MADS Settings
        trigger_key: Mads
        trigger_condition: {type: param, key: Mads, equals: true}
        items:
          - key: MadsMainCruiseAllowed
            widget: toggle
            title: Toggle with Main Cruise
            description: |
              Note: For vehicles without LFA/LKAS button, disabling this will
              prevent lateral control engagement.
            enablement:
              - {$ref: "#/macros/offroad"}
              - {$ref: "#/macros/mads_full_platforms"}
```

The vehicle page has the same shape but declares `kind: vehicle`; each section's `id` becomes a brand key under `vehicle_settings` in the compiled JSON.

## Macros (named rule fragments)

`_macros.yaml` declares reusable rule lists. Reference them from any rules array via `{$ref: "#/macros/<name>"}`.

```yaml
macros:
  offroad: [{type: offroad_only}]
  longitudinal: [{type: capability, field: has_longitudinal_control, equals: true}]
  mads_full_platforms:
    - type: not
      condition:
        type: any
        conditions:
          - {type: capability, field: brand, equals: rivian}
          - type: all
            conditions:
              - {type: capability, field: brand, equals: tesla}
              - type: not
                condition: {type: capability, field: tesla_has_vehicle_bus, equals: true}
```

In an item:

```yaml
enablement:
  - {$ref: "#/macros/offroad"}
  - {$ref: "#/macros/mads_full_platforms"}
```

The compiler splices a list-context `$ref` into its parent list. Macros may reference other macros up to depth 3; cycles are an error.

## Compiler workflow

```
1. common/params_keys.h               — add/remove the C++ param key
2. settings_ui_src/pages/<page>.yaml  — add/edit/remove the item in the right section
3. python sunnypilot/sunnylink/tools/compile_settings_ui.py
4. python sunnypilot/sunnylink/tools/validate_settings_ui.py  (or: --check on the compiler)
5. uv run python -m pytest sunnypilot/sunnylink/tests/   # run regression + compiler tests
6. commit
```

CI runs `compile_settings_ui.py --check` to fail on hand-edited `settings_ui.json`.

## Compiled output reference (schema contract)

The tables below describe the **compiled** `settings_ui.json` schema — what the frontend consumes at runtime. JSON snippets show the wire shape; in the src tree you author YAML that compiles to the same shape. Use these as a contract reference for valid fields, their meanings, and rule types.

## Quick reference: widget types

| Widget | Use for | Fields needed |
|--------|---------|---------------|
| `toggle` | On/off boolean | `title` |
| `multiple_button` | 2-4 discrete options | `title` + `options` array |
| `option` | Numeric range or dropdown | `title` + `min/max/step` or `options` |
| `info` | Read-only display | `title` |

## Quick reference: item fields

| Field | Required | Description |
|-------|----------|-------------|
| `key` | Yes | Param key name (must exist in `params_keys.h`) |
| `widget` | Yes | `toggle`, `option`, `multiple_button`, `button`, `info` |
| `title` | Yes | Display name shown to the user |
| `description` | No | Inline explanatory text below the title. May be empty when only `details` is used. |
| `details` | No | Extended help text shown in a modal when the user taps an "i" button on the row. Independent of `description`: either, both, or neither may be present. |
| `options` | For selectors | Array of `{"value": 0, "label": "Off"}` objects (see per-option enablement below) |
| `min`, `max`, `step` | For sliders | Numeric range constraints |
| `unit` | No | Unit label. Static: `"seconds"`. Dynamic: `{"metric": "km/h", "imperial": "mph"}` (resolved by IsMetric) |
| `visibility` | No | Rules for show/hide. Settings are never hidden, always dimmed with UNAVAILABLE badge when rules fail |
| `enablement` | No | Rules for enabled/disabled (all must pass). Dimmed with badge when rules fail |
| `blocked` | No | `true` for device-only settings that cannot be modified remotely. Frontend shows as read-only |
| `title_param_suffix` | No | Dynamic title suffix. Example: `{"param": "IsMetric", "values": {"0": "mph", "1": "km/h"}}` |
| `sub_items` | No | Nested child items |
| `needs_onroad_cycle` | No | `true` if changing this param triggers a system restart. Frontend shows a "Restart" badge. See [REFERENCE.md - Remote Onroad Cycle](REFERENCE.md#remote-onroad-cycle) |

## Quick reference: rule types

| Rule | Example | Use for |
|------|---------|---------|
| `offroad_only` | `{"type": "offroad_only"}` | Grey out while driving |
| `not_engaged` | `{"type": "not_engaged"}` | Grey out only while engaged (started + selfdrive/MADS active) |
| `capability` | `{"type": "capability", "field": "has_longitudinal_control", "equals": true}` | Car-dependent visibility |
| `param` | `{"type": "param", "key": "Mads", "equals": true}` | Show/enable based on another setting |
| `param_compare` | `{"type": "param_compare", "key": "SpeedLimitMode", "op": ">", "value": 0}` | Numeric comparison |
| `not` | `{"type": "not", "condition": {...}}` | Negate a rule |
| `any` | `{"type": "any", "conditions": [...]}` | OR logic |
| `all` | `{"type": "all", "conditions": [...]}` | AND logic (for nesting inside `any`/`not`) |
| `$ref` | `{"$ref": "#/macros/offroad"}` | Reference a named rule fragment in `_macros.yaml` |

**Visibility design**: Settings are always visible. When visibility rules fail, the setting is dimmed with an UNAVAILABLE badge, so users know it exists but is not applicable.

**Enablement rules**: Grayed out (disabled) when rules fail. Frontend shows a contextual badge explaining why.

**Capability fields** (referenced in rules): `has_longitudinal_control`, `has_icbm`, `icbm_available`, `torque_allowed`, `brand`, `pcm_cruise`, `alpha_long_available`, `steer_control_type`, `has_bsm`, `is_release`, `is_sp_release`, `is_development`, `tesla_has_vehicle_bus`, `has_stop_and_go`, `stock_longitudinal`, `toyota_enhanced_bsm_available`

---

## How to

### Pick a writability rule (offroad / not_engaged / param-based)

| Use this | When | Why |
|---|---|---|
| `offroad_only` | Param can only be safely changed when the car is parked. Most user-facing toggles. | Strictest. Frontend shows "device is driving" badge and disables the row. The device also refuses remote writes to it while driving (see [Parked-only enforcement on the device](#parked-only-enforcement-on-the-device)). |
| `not_engaged` | Param can be changed while the car is started but only when sunnypilot/MADS is **not** actively driving. | Less strict than offroad. Matches Raylib `engaged = started AND (selfdriveState.enabled OR mads.enabled)`. Use for items the device must apply mid-drive (e.g. test maneuvers, longitudinal stock-vs-OP toggle). |
| `param`-based | Behavior depends on another setting's value (parent toggle, mode selector, etc.). | Composes with `not`/`any`/`all` for arbitrary logic. |
| `capability`-based | Behavior depends on the connected car or device (brand, longitudinal, hardware). | Resolved on the device from `CarParams` / hardware. See [`capabilities.py`](../capabilities.py) for the full field list. |
| (no rule) | Param is always writable, no gating. | Rare. Prefer at least `offroad_only` unless the param is genuinely safe to flip mid-drive. |

Default for new toggles: `enablement: [{$ref: "#/macros/offroad"}]`. Drop down to `not_engaged` only if you've confirmed mid-drive write is safe in the controls/UI code path.

### Parked-only enforcement on the device

The page grays out parked-only rows, but a stale page, a queued write or a crafted request can still reach the
device. [`parked_only.py`](../parked_only.py) enforces the same rule on the device for `saveParams` and for backup
restore:

- A setting is parked-only when `offroad_only` appears anywhere in its enablement rules or in those of an
  enclosing section, sub-panel or parent item (and on any of its options). The list comes from `settings_ui.json`,
  so a new `offroad_only` setting is covered as soon as the schema is recompiled.
- `RIVPILOT_PARKED_RULES` adds, in the same rule language, settings that are not parked-only in the schema but
  must not change while driving: the Rivian follow distance, profile speeds, stop gap and profile speed offset
  (locked on every car; only the Rivian planner reads them), the camera speed mode and offset (`SpeedLimitMode`,
  `SpeedLimitOffsetType`, `SpeedLimitValueOffset`, locked unless this drive's `CarParams` names a recognized car
  that is not a Rivian; `CarParams` is cleared at drive start, so they stay locked until the car is identified),
  the two maneuver test modes, and every lane centering setting (locked on every car, so the lock does not
  depend on the car being identified). The Sunnylink page is unchanged.
- RivPilot has no Blendful (see [RIVIAN_LANE_CENTERING.md](../../../../docs/RIVIAN_LANE_CENTERING.md)). The
  settings store has no `Blendful` setting, the page does not show one, and nothing is ever stored for it.
  `saveParams` drops the key from a request that still names it, from a page that has not reloaded, and writes
  the rest. A request that turns `LaneCenteringEnabled` on and names `Blendful` as anything but off is refused
  whole, before anything is written: it asks for both. `Blendful` is matched whatever its case, and only base64
  text of a spelling of off says off (`parked_only.retired_sent`).
- A request or a backup that names a setting more than once, in the same spelling or another case, is refused
  whole before anything is written (`parked_only.named_twice`): `saveParams` answers
  `refused, nothing was saved: the request names a setting more than once: ...`, and a restore
  `refused, nothing was restored: ...`. A backup's configuration is read as every name and value it holds
  (`json.loads(..., object_pairs_hook=NamedValues)`), so a name it holds twice is seen and the last one does not
  silently win. A `saveParams` request is checked the same way where its text is decoded (`rpc.loads`), before
  any object in it is a dict that keeps only the last value of a name: the names any object of the message
  holds twice, at any depth and in any case, stay with the decoded message (`rpc.Message.named_twice`), and
  `saveParams` is registered with `dispatcher.refuse_named_twice`, so such a call is answered
  `refused, nothing was saved: the request names more than once: ...` (JSON-RPC `-32600`) before the method
  runs. Every other method is called as before.
- `LaneCenteringEnabled` and lane centering's seven own settings are judged as the bytes that were sent, before
  anything is made of them (`parked_only.lane_centering_sent`): base64 text from end to end; a switch exactly a
  spelling of on (`true`, `1`, `yes`) or of off (`false`, `0`, `no`), in any case, with nothing around it; a
  number written as a plain decimal number that is finite and inside that setting's own range
  (`lane_centering.tuning_usable`). The general decoding takes every text that is no spelling of on for off, and
  any number at all. A `saveParams` request that holds one of the eight as anything else is refused whole with
  `refused, nothing was saved: <key> was sent as something that is no value of that setting`. A backup that holds
  one that way does not put that setting back and does not turn lane centering on, and one that holds the switch
  that way puts the switch back off.
- `LaneCenteringEnabled` is stored on by `lane_correction.turn_on` alone, for `saveParams`, for a backup
  restore and for the device's screens, on every car: under a lock file beside the params store's own, with
  what an earlier build's Blendful switch left in the store read as not there or off, the drive state checked
  after that and last of all, and the value read back. `turn_on` takes the caller's parked check as a required
  argument and stores nothing without one that answers exactly `True`. It stores `LaneCenteringParkedChoice`,
  the record that the switch was turned on while parked, straight before the switch, and asks the check before
  each of the two writes. Lane centering is selected only by the switch and that record together, so a switch
  stored on by anything else is no choice. `LaneCenteringParkedChoice` and `LaneCenteringHeldOff` (the hold a
  start leaves where it could not store the switch off) are in `BLOCKED_PARAMS`, and `write_guarded` drops them
  for every caller (`parked_only.DEVICE_KEPT_KEYS`). While a leftover is in the store and does not say off, or
  while lane centering is held off, the request is answered `not saved`: the next start settles it and stores
  lane centering off, and it can be turned on after that. The switch is written after everything else in the
  request. It is turned off by `lane_correction.turn_off`, which is held up by nothing but the drive state and
  takes the record away with the switch. A screen stores the setting nowhere else: the switch widget's own
  write after a press is dropped (`selfdrive/ui/sunnypilot/lane_correction.py`), so it cannot land behind a
  remote change. A write that cannot get its turn within a second saves nothing from that key on and says so.
- Everything a request or a backup holds of `LaneCenteringEnabled` and the seven settings is stored in one
  turn (`lane_correction.Turn`, the lock file above), from the first of them to the last: `write_guarded` takes
  it and hands it to `store_value`, `turn_on` and `turn_off` (`within=`). Where the request turns the switch on
  and holds settings, the switch is stored off before the first of them (where it does not already read as off),
  and `turn_on` is told their values (`intended`): it stores nothing unless each is stored as that value, and
  leaves lane centering on only if all seven still read as they did once the switch has landed. A request that
  stops part way therefore leaves the switch off. Where the request turns the switch off, that is stored before
  everything else the request holds, of lane centering or not, and before any turn is waited for: no other write
  of the request stands between the parked check it was sent under and the off. `write_guarded` takes a turn for
  it only where one is free that instant, and otherwise lets `turn_off` tell the writer that has it. Only the settings the request
  holds beside off wait for a turn. With no turn to be had within a second, nothing of them is stored but off.
- `turn_off` waits for no turn. Where another writer has it, the switch is stored off and one byte is added to
  the lock file; the writer whose turn it is reads the file's length before it asks for the lock, again before
  it stores the record and before it stores the switch, and again once the switch is stored, whether or not it
  could be read back (`Turn.turned_off_since`), stores the switch off again and answers `not saved`.
  `turn_off` answers saved only where the store keeps lane centering off without that writer's help: the byte
  added and `LaneCenteringParkedChoice` read as gone, or `LaneCenteringHeldOff` stored, which it stores wherever
  the byte could not be added or the record could not be taken away. Where none of that could be had the off
  is answered `not confirmed`.
- controlsd stores one thing: `LaneCenteringHeldOff`, by a write it does not wait for, when a settings refresh
  finds the parked choice it was steering with no longer whole (the switch or the record gone, one of the seven
  settings missing or not usable). It adds nothing for the rest of that drive, and a request that turns lane
  centering on is answered `not saved` until a start has settled the hold.
- A backup restore never puts `Blendful` back. It turns `LaneCenteringEnabled` on only as a chosen, whole
  configuration: the backup holds the switch on, `LaneCenteringParkedChoice` as on, each of lane centering's
  seven own settings as a value inside its range, none of the eight as something that is no value of it, and no
  `Blendful`, or `Blendful` as off (`parked_only.verified_restore`). It is then turned on by `turn_on`, with the
  restore's own parked check, which stores this device's own record: the backup's record is read and never put
  back as it stands. A backup that holds the switch on without all of that puts it back off, and everything
  else it holds is put back as it is. That includes every backup made before the record existed: all eight
  values valid are no choice by themselves. A backup that holds `LaneCenteringHeldOff` as anything but a
  spelling of off puts the switch back off as well (`parked_only.hold_sent`), and the hold itself is never put
  back.
- A backup being made holds `LaneCenteringEnabled` and `LaneCenteringParkedChoice` as on only where one reading
  of the store selects lane centering: the switch on beside its record, no hold, no leftover that is on or
  unreadable, and all seven settings usable (`parked_only.backed_up`). Otherwise it holds no record and the switch
  as off, and where the switch
  does not plainly read as off, lane centering is held off, or the store could not be read, it also holds
  `LaneCenteringHeldOff` as on. That key has no `BACKUP` flag: it is added only there. The seven settings are in
  the backup from that same reading in every case, each one the store holds as a value of its own type, and
  never as they were collected one at a time. The reading is made in a turn, tried twice; without one the
  backup holds none of the seven.
- Lane centering's own settings (everything it reads but `LaneCenteringEnabled`) are stored by
  `lane_correction.store_value`, for `saveParams` and for a backup restore, on every car: the drive state is
  checked last of all and straight before the write, and the setting is reported saved only once it has been read
  back from the store as the bytes written. One that did not land, or whose value is not of the setting's type,
  stops the request there with `not saved: <key> could not be stored; saved: ...; not saved from <key> on`. It is
  not passed over with the request answered as saved. One that was written and could not be read back is reported
  as `not confirmed`, as for the switch, and `ParamsVersion` is bumped so the page looks again.
  They also need the writer's own device state (`write_guarded(..., device=...)`): valid, no older than
  `lane_correction.PARKED_FRESH` and saying no drive has started, as on the device's screen. `IsOffroad` still
  reads parked at the start of a drive. `sunnylinkd` keeps the last valid `deviceState` its long-poll loop received
  with the time it arrived (`device_state()`); a backup restore subscribes for the length of the restore
  (`DeviceStateSeen`) and waits up to two seconds for a first one. Without that evidence a request that names
  one of them is refused whole, before anything is written, and it is asked again last of all before each write.
  A number that is not finite is not stored.
- While the device is onroad, such a write is allowed only if its rules pass without `offroad_only`, evaluated
  against current params and the capabilities `getParamsMetadata` sends. Example: the torque override values may
  change while driving when live torque override is on. A rule the device cannot evaluate (`not_engaged`, an unknown
  rule type, a missing param, capability or car brand) refuses the write.
- Onroad means `deviceState.started` (as sunnylinkd last saw it) or `IsOffroad` not true. A missing or unreadable
  `IsOffroad` counts as onroad. `IsOffroad`, the `CarParams*` keys and the other device-generated capability inputs
  cannot be written remotely. If `settings_ui.json` cannot be read, or has no panels or no parked-only settings,
  every remote write is refused while onroad.
- A refused request writes nothing and returns a JSON-RPC error naming the refused params. Every value is decoded
  first; then each param's drive-state check is followed directly by its write. If a drive starts part way, the
  request stops there and the error lists what was already saved. `ParamsVersion` advances, under a lock, whenever
  something was written.
- Remaining window: the device does not coordinate with the manager, so a drive can still start between one param's
  check and its write (one blocking write, a few milliseconds). Such a write lands as the drive's processes start
  and is read at their start-up, like a write made just before the drive.

`not_engaged` is not enforced on the device: engagement is not known to `sunnylinkd`.

### Use `details` for safety notes / extended help

Inline `description` shows under the title. For longer caveats, safety notes, or "learn more" content, use `details` — the frontend renders an info button that opens a modal. Either field may be present alone or both together.

```yaml
- key: AutoLaneChangeTimer
  widget: option
  title: Auto Lane Change by Blinker
  description: |-
    Set a timer to delay the auto lane change operation when the blinker is used.
    No nudge on the steering wheel is required to auto lane change if a timer is set.
    Default is Nudge.
  details: |-
    Please use caution when using this feature. Only use the blinker when traffic
    and road conditions permit.
  options: [...]
```

For an item that is intentionally minimal inline (no inline body, only the modal):

```yaml
- key: SomeAdvancedToggle
  widget: toggle
  title: Some Advanced Feature
  details: |-
    Long-form rationale, caveats, links, etc. — kept entirely behind the info button.
```

### Add a toggle

1. Register in `common/params_keys.h`:
   ```cpp
   {"MyToggle", {PERSISTENT | BACKUP, BOOL}},
   ```

2. Open `settings_ui_src/pages/<page>.yaml`. Add the item to the right section:
   ```yaml
   - key: MyToggle
     widget: toggle
     title: My Feature
     description: What this feature does.
     enablement:
       - {$ref: "#/macros/offroad"}
   ```

   If changing the param requires an onroad cycle to take effect, add `needs_onroad_cycle: true`.

3. Compile + validate + test:
   ```
   python sunnypilot/sunnylink/tools/compile_settings_ui.py
   python sunnypilot/sunnylink/tools/validate_settings_ui.py
   uv run python -m pytest sunnypilot/sunnylink/tests/
   ```

### Add a multi-button option

```yaml
- key: MySelector
  widget: multiple_button
  title: Mode
  options:
    - {value: 0, label: Off}
    - {value: 1, label: On}
    - {value: 2, label: Auto}
```

### Add a slider or range

```yaml
- key: MyRange
  widget: option
  title: Follow Distance
  description: Time gap to lead vehicle.
  min: 0.5
  max: 3.0
  step: 0.1
  unit: seconds
```

### Add a slider with metric/imperial units

```yaml
- key: MinSpeed
  widget: option
  title: Minimum Speed
  min: 0
  max: 100
  step: 5
  unit: {metric: km/h, imperial: mph}
```

Frontend resolves the unit string based on the device's `IsMetric` param. Static units (e.g. `seconds`, `m/s²`) stay plain strings.

### Add a dynamic title suffix

```yaml
- key: FollowDistance
  widget: option
  title: Follow Distance
  title_param_suffix:
    param: IsMetric
    values: {'0': mph, '1': km/h}
  min: 0.5
  max: 3.0
  step: 0.1
```

Renders as "Follow Distance: mph" / "Follow Distance: km/h".

### Add a device-only read-only setting

```yaml
- key: OnroadCyclePendingRemote
  widget: info
  title: Pending Remote Cycle
  blocked: true
```

Frontend treats `blocked: true` items as read-only.

### Add a dropdown option

```yaml
- key: MyDropdown
  widget: option
  title: Recording Quality
  options:
    - {value: 0, label: Low (720p)}
    - {value: 1, label: Medium (1080p)}
    - {value: 2, label: High (4K)}
```

### Per-option enablement rules

```yaml
- key: MadsSteeringMode
  widget: multiple_button
  title: Steering Mode on Brake Pedal
  options:
    - value: 0
      label: Remain Active
      enablement:
        - {$ref: "#/macros/mads_full_platforms"}
    - value: 1
      label: Pause
      enablement:
        - {$ref: "#/macros/mads_full_platforms"}
    - value: 2
      label: Disengage
  enablement:
    - {$ref: "#/macros/offroad"}
```

When an option's enablement fails, that option is grayed out but still visible.

### Show only when another setting is on

```yaml
- key: ChildSetting
  widget: toggle
  title: Child Feature
  visibility:
    - {type: param, key: ParentToggle, equals: true}
```

(With the "dim instead of hide" design, this setting is dimmed, not hidden, when the rule fails.)

### Show only for specific brands

```yaml
- key: LongFeature
  widget: toggle
  title: Longitudinal Feature
  visibility:
    - {$ref: "#/macros/longitudinal"}
```

### Combine multiple conditions

The `enablement` array is implicit-AND: every entry must pass. Use `any` for OR, `all` for nested AND, `not` for negation. Wrap repeated combinations in a macro so future you doesn't re-derive the logic.

**AND across two params** (writable only when both Mads is on AND ICBM is enabled):
```yaml
enablement:
  - {type: param, key: Mads, equals: true}
  - {type: param, key: IntelligentCruiseButtonManagement, equals: true}
```

**OR across two params** (writable when either is on):
```yaml
enablement:
  - type: any
    conditions:
      - {type: param, key: SmartCruiseControlVision, equals: true}
      - {type: param, key: SmartCruiseControlMap, equals: true}
```

**Mixed: capability AND param** (only on longitudinal cars when ShowAdvancedControls is on):
```yaml
enablement:
  - {$ref: "#/macros/longitudinal"}
  - {$ref: "#/macros/advanced_only"}
```

**Three-way: offroad AND torque-allowed AND not-NNLC** (real example: `EnforceTorqueControl`):
```yaml
enablement:
  - {$ref: "#/macros/offroad"}
  - {type: capability, field: torque_allowed, equals: true}
  - {type: param, key: NeuralNetworkLateralControl, equals: false}
```

**Negation across multiple platforms** (everything except Rivian + Tesla-no-bus):
```yaml
enablement:
  - {$ref: "#/macros/offroad"}
  - {$ref: "#/macros/mads_full_platforms"}   # macro encapsulates the not(any(rivian, all(tesla, not(bus)))) logic
```

If the same multi-condition block appears in 2+ items, **promote it to a macro** in `_macros.yaml`. Re-run `python sunnypilot/sunnylink/tools/apply_macros.py` to substitute existing inlined matches automatically.

### Mutual exclusion

```yaml
- key: FeatureAlpha
  widget: toggle
  title: Feature Alpha
  enablement:
    - {type: param, key: FeatureBeta, equals: false}

- key: FeatureBeta
  widget: toggle
  title: Feature Beta
  enablement:
    - {type: param, key: FeatureAlpha, equals: false}
```

### Add a section

In the page YAML, add an entry to the `sections` list:
```yaml
sections:
  - id: my_section
    title: My Section
    description: Optional subtitle
    enablement:
      - {$ref: "#/macros/longitudinal"}
    items:
      - {key: ..., widget: toggle, title: ...}
```

Sections support `visibility`, `enablement`, and `attestation_required`. When section-level rules fail, all items within are dimmed.

### Add a sub-panel

Sub-panels nest inside the section they belong to:
```yaml
sections:
  - id: parent_section
    title: Parent
    items: [...]
    sub_panels:
      - id: my_sub
        label: Advanced Settings
        trigger_key: ParentParam
        trigger_condition: {type: param, key: ParentParam, equals: true}
        items:
          - {key: ..., widget: toggle, title: ...}
```

### Add vehicle-brand settings

Edit `pages/vehicle.yaml`. Each section is a brand:
```yaml
id: vehicle
kind: vehicle
sections:
  - id: rivian
    title: Rivian Settings
    description: ''
    items:
      - key: RivianFeature
        widget: toggle
        title: Rivian One Pedal
        enablement:
          - {$ref: "#/macros/offroad"}
```

`kind: vehicle` tells the compiler to emit this page as `vehicle_settings.<brand>` in the wire JSON.

### Add a feature with toggles, sub-panel, and macro

Example: "Smart Wipers" with a master toggle, intensity selector, and sub-panel for advanced tuning, gated to torque-steering Hyundais on offroad.

1. **Param keys** — register all 4 in `common/params_keys.h`.

2. **Decide on a macro** — if "torque Hyundai" gating is reused, add to `_macros.yaml`:
   ```yaml
   torque_hyundai:
     - {$ref: "#/macros/offroad"}
     - {type: capability, field: brand, equals: hyundai}
     - {type: capability, field: torque_allowed, equals: true}
   ```

3. **Edit the relevant page** — `pages/visuals.yaml` (or wherever the feature lives). Add a new section + sub_panel:
   ```yaml
   sections:
     - id: smart_wipers
       title: Smart Wipers
       description: Camera-driven wiper control (Hyundai/Kia, torque only)
       items:
         - key: SmartWipersEnabled
           widget: toggle
           title: Enable Smart Wipers
           enablement:
             - {$ref: "#/macros/torque_hyundai"}
         - key: SmartWipersIntensity
           widget: multiple_button
           title: Sensitivity
           options:
             - {value: 0, label: Low}
             - {value: 1, label: Medium}
             - {value: 2, label: High}
           visibility:
             - {type: param, key: SmartWipersEnabled, equals: true}
           enablement:
             - {$ref: "#/macros/torque_hyundai"}
       sub_panels:
         - id: smart_wipers_tuning
           label: Smart Wipers Tuning
           trigger_key: SmartWipersEnabled
           trigger_condition: {type: param, key: SmartWipersEnabled, equals: true}
           items:
             - key: SmartWipersHysteresis
               widget: option
               title: Hysteresis (frames)
               min: 1
               max: 30
               step: 1
               enablement:
                 - {$ref: "#/macros/offroad"}
                 - {$ref: "#/macros/advanced_only"}
   ```

4. **Compile / validate / test**:
   ```
   python sunnypilot/sunnylink/tools/compile_settings_ui.py
   python sunnypilot/sunnylink/tools/validate_settings_ui.py
   uv run python -m pytest sunnypilot/sunnylink/tests/
   ```

   `apply_macros.py` is automatic for newly-added items only if you wrote the rule list inline; for greenfield items, you'd write `$ref` directly.

### Change a toggle's behavior

1. Find the item in `pages/<page>.yaml`.
2. Edit `visibility`/`enablement`/`options[].enablement` directly. Use macros where possible.
3. **Add a regression test** in `sunnypilot/sunnylink/tests/test_settings_changes.py` that asserts the new gate exists. Use existing tests (e.g. `TestMadsBrandGates`, `TestNotEngagedReplacement`) as templates: lookup item by key, assert `_references_capability_field(rules, "...")` or `_flatten_rule_types(rules)` contains/excludes a type. This freezes the new behavior so a future edit won't silently revert it.
4. Compile + run the full suite. Per-bug test should pass; structural tests should remain green.

### Change a widget type or options

Editing `widget:` from `toggle` to `multiple_button` is a frontend behavior change. Whenever you change widget shape:
- The param's underlying type (bool / int / string) must match what the new widget writes. `toggle` writes bool; `multiple_button`/`option` write int/string. Update `params_keys.h` if the type changes.
- Add an `options:` list when switching to `multiple_button` or `option`.
- Old values stored on devices may not be valid for the new widget. Consider a migration in `sunnypilot/system/updated/` if users have stale values.

### Deprecate or remove a setting

1. Remove the item from `pages/<page>.yaml`.
2. Remove the param key from `common/params_keys.h` **only after** confirming nothing in `selfdrive/`, `sunnypilot/`, or any controls code reads it.
3. If the param has been on user devices, drop it via a migration (see `sunnypilot/system/updated/`) so stale values don't linger.
4. Compile + validate + test. The validator's "no duplicate keys" + structural checks will fail if anything still references the removed key.

### Move a setting to another page

Cut the item block from one page YAML, paste into the target page's section. Compile + validate. The "no duplicate keys" check catches forgotten copies.

### Change display text

Edit `title:` or `description:` in the page YAML and recompile to regenerate `settings_ui.json`.

### Reorder sections, sub-panels, and items

Reorder them within their parent list in the YAML. The compiler preserves authored order — no `order:` field required at the section/sub_panel/item level (panel-level `order:` controls which page comes first in the side nav).

---

### Capability labels and tooltips

The schema response includes `capability_labels`, which map capability field names to descriptions. The frontend uses these to show contextual tooltips when a capability rule prevents a setting from being used.

The device defines these labels in `capabilities.py:CAPABILITY_LABELS`. Examples:

- `has_longitudinal_control` → "sunnypilot longitudinal control"
- `torque_allowed` → "torque steering (not available for angle or curvature steering vehicles)"
- `brand` → "Vehicle brand"

### Centralized param enforcement

The device-side UI enforces capability constraints in `selfdrive/ui/sunnypilot/ui_state.py:_enforce_constraints()`, which removes incompatible params based on car capabilities. This is the single source of truth for such constraints.

Settings layouts should not duplicate these params.remove() calls. Instead, rely on schema rules and centralized enforcement to prevent duplicate logic and ensure consistency.

Example constraints in `_enforce_constraints()`:
- Angle steering cars: remove `EnforceTorqueControl` and `NeuralNetworkLateralControl`
- No CarParams: remove all car-dependent params
- No ICBM: remove `IntelligentCruiseButtonManagement`
