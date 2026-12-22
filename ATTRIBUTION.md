# Attribution

RivPilot 1.0 (branch `sp-1.0`) is a trial under development, not a release. It is built from
the projects below, pinned at the commits listed.
Every file keeps its own copyright and license notices, and the git history of each project is
preserved. A pull request that changes a pin, takes a sunnypilot sync or ports code from
another project updates this file in the same change.

RivPilot is not affiliated with, endorsed by or sponsored by Rivian Automotive, comma.ai,
sunnypilot or AdventurePilot. All trademarks belong to their owners.

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.

## Base

| Project | Repository | Commit | License |
|---|---|---|---|
| openpilot 1.0 | [commaai/openpilot](https://github.com/commaai/openpilot) | [`5df3948e31e94c423a7402d06a19d7c3cf64383d`](https://github.com/commaai/openpilot/commit/5df3948e31e94c423a7402d06a19d7c3cf64383d) ("release: openpilot 1.0"), taken in through sunnypilot's sync | MIT, [`LICENSE`](LICENSE) |
| sunnypilot | [sunnypilot/sunnypilot](https://github.com/sunnypilot/sunnypilot) | [`273a337e4017665a383d8dbbc1f2fd9735d769a9`](https://github.com/sunnypilot/sunnypilot/commit/273a337e4017665a383d8dbbc1f2fd9735d769a9) (master, sync #2196; sunnypilot version 2026.003.000) | sunnypilot custom license, [`LICENSE.md`](LICENSE.md); openpilot-derived parts MIT |

## Submodules

The gitlinks in this repository pin these commits; [`.gitmodules`](.gitmodules) names where
they are fetched from.

| Path | Source | Commit | License |
|---|---|---|---|
| `opendbc_repo` | [RivPilot `feat/sp1-turn-torque-opendbc`](https://github.com/mcflycodes/RivPilot/tree/feat/sp1-turn-torque-opendbc), built on [sunnypilot/opendbc `bce48b3348`](https://github.com/sunnypilot/opendbc/commit/bce48b33482ade404091adcf06f5e3d601769bb4) | `346d29a69f4b99c389efc0b175da9a65262a3c88` | MIT (`LICENSE`) and sunnypilot custom license (`LICENSE.md`) |
| `panda` | [sunnyhaibin/panda](https://github.com/sunnyhaibin/panda) | `bb6cef0d604324b515f60f48cf1aba281b3f4e9d` | MIT (`LICENSE`) and sunnypilot custom license (`LICENSE.md`) |
| `msgq_repo` | [sunnypilot/msgq](https://github.com/sunnypilot/msgq) | `5ae2281f6f2af3b3540eacd37c3365db88638b8d` | MIT |
| `rednose_repo` | [commaai/rednose](https://github.com/commaai/rednose) | `b0113ffe5e0cd161275c9216351c75ded5230cdc` | MIT |
| `teleoprtc_repo` | [commaai/teleoprtc](https://github.com/commaai/teleoprtc) | `f19ceb4553d1d9ccd46cc86f47483564814423ec` | MIT |
| `tinygrad_repo` | [sunnypilot/tinygrad](https://github.com/sunnypilot/tinygrad) | `8ece463716190a5ccc93d6a0f3894b97f726eae2` | MIT |
| `openpilot/sunnypilot/neural_network_data` | [sunnypilot/neural-network-data](https://github.com/sunnypilot/neural-network-data) | `03cac2d30e111e0689c0429cb8c1fe6cb5a905af` | MIT |

## AdventurePilot

[AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot) is a sunnypilot fork for
Rivian vehicles and the base of RivPilot's earlier line on `main` (last at
[`9cc2eac2fe0606121834077618ad07de7eb7af32`](https://github.com/AdventurePilotDev/AdventurePilot/commit/9cc2eac2fe0606121834077618ad07de7eb7af32)).
RivPilot 1.0 sits next to AdventurePilot rather than on top of it and does not merge its
history. The 1.0 migration was reviewed against AdventurePilot `dev-src`
[`e056f4d3a5ee2a213ae84bed97ec1eac04a982ca`](https://github.com/AdventurePilotDev/AdventurePilot/commit/e056f4d3a5ee2a213ae84bed97ec1eac04a982ca),
whose `LICENSE.md` is the same sunnypilot custom license. Rivian work that reaches 1.0 from
AdventurePilot, directly or through RivPilot's earlier line, is credited below with its source.

## Ported changes

Each port records the donor repository and commit, the original author, the paths and what was
adapted.

| Change | Donor repository and commit | Author | Paths | Adaptations |
|---|---|---|---|---|
| Settings migration | RivPilot [b5601c78d2](https://github.com/mcflycodes/RivPilot/commit/b5601c78d2049b33af752763d6ebff416f966308) | mcflycodes | `openpilot/common/params_keys.h`, `openpilot/sunnypilot/system/params_migration.py`, manager, MADS and steering settings | Adapted the earlier settings schema to the sunnypilot migration hook and camera controls. |
| comma four panda recovery on SPI, kit left owner-managed (#114) | RivPilot `dev-1.0` [`caa4164f74`](https://github.com/mcflycodes/RivPilot/commit/caa4164f748fae0fb7f63c03c5dc13904c153967) (#113: `519678f875`, `f6e5187c24`, `7feec84be7`) | RivPilot | `openpilot/selfdrive/pandad/pandad.py`, `openpilot/selfdrive/pandad/tests/test_pandad_internal.py`, `openpilot/selfdrive/selfdrived/alerts_offroad.json`, `openpilot/common/params_keys.h` | Adapted to sunnypilot's pandad and panda SPI handles; sunnypilot's automatic kit updater call removed |
| Rivian camera speed ceiling (#116) | RivPilot `dev-1.0` [#112](https://github.com/mcflycodes/RivPilot/pull/112) (`248120536b`, camera commits `f8cf5a249d`, `66ee5a7555`, `8ec7dfeeff`, `9f6f3685da`, `f6841a436a`) and [`26eb17bbb0`](https://github.com/mcflycodes/RivPilot/commit/26eb17bbb0) | mcflycodes | `openpilot/selfdrive/controls/{plannerd.py,lib/{rivian_speed,longitudinal_planner}.py,tests/test_rivian_speed.py}`, `openpilot/selfdrive/ui/{mici,sunnypilot,tests/test_rivian_settings.py}`, `openpilot/sunnypilot/selfdrive/{controls,car}`, `openpilot/common/params_keys.h`, `openpilot/system/manager/process_config.py`, `docs/RIVIAN_SPEED_LIMITS.md` | Added confirmation across differing lower readings, bypassed competing sunnypilot targets and used existing planner messages for the HUD. |
| Gen 1 harness recognition, car state and Panda safety | [RivPilot opendbc 7f194120ab](https://github.com/mcflycodes/RivPilot/commit/7f194120abbd43d100027b0bb430de8acb5cc485) | mcflycodes | `opendbc/car/rivian`, `opendbc/safety`, synthetic tests | Split harness flags across native parameters, use sunnypilot MADS and heartbeat, bind relays to the physical stalk and recover late radar tracks |
| Harness configuration and button scenarios | [AdventurePilot e056f4d3a5](https://github.com/AdventurePilotDev/AdventurePilot/commit/e056f4d3a5ee2a213ae84bed97ec1eac04a982ca) | rawsignal and Geomglot | `car/rivian/interface.py`, `tests/test_harness_configs.py`, `sunnypilot/car/rivian/tests/test_cruise_set_speed.py` | Adapted the parameter split and synthetic harness and button tests to the RivPilot car port |
| Angle output and transport | RivPilot [caa4164f74](https://github.com/mcflycodes/RivPilot/commit/caa4164f74), [7f194120ab](https://github.com/mcflycodes/RivPilot/commit/7f194120ab) and AdventurePilot [e056f4d3a5](https://github.com/AdventurePilotDev/AdventurePilot/commit/e056f4d3a5) | mcflycodes, rawsignal and Geomglot | `car/rivian`, `selfdrive/car`, `selfdrive/pandad` | External steering controller, transport, bounded keepalive and synthetic parity, dropout and standstill tests |
| Independent angle steering | RivPilot [caa4164f74](https://github.com/mcflycodes/RivPilot/commit/caa4164f74) (#110), [7f194120ab](https://github.com/mcflycodes/RivPilot/commit/7f194120ab) and AdventurePilot [66c5399f7c](https://github.com/AdventurePilotDev/AdventurePilot/commit/66c5399f7c) | mcflycodes and Geomglot | `sunnypilot/mads`, `selfdrive/selfdrived`, `car/rivian`, `safety` and steering-only consumers | Native MADS integration, physical stalk confirmation, brake and permission guards, synthetic steering-only and enhanced MADS scenarios |
| Artifact-only ARM trial build, manifest and model checks | RivPilot `dev-1.0` [`6eae8b6bd3`](https://github.com/mcflycodes/RivPilot/commit/6eae8b6bd3ddddedd4efe4bc9335000ed6f27126) (#111) | RivPilot | `.github/workflows/build-prebuilt-arm.yaml`, `tools/rivpilot/{build-trial-arm.sh,check-qcom-models.py,check-models-offroad.py,qcom_pickle_compare.py,trial_manifest.py}`, `tools/rivpilot/tests/`, `docs/RIVPILOT_1_0_TRIAL.md` | Rebuilt on sunnypilot's prebuilt build (`sunnypilot-build-prebuilt.yaml`): its AGNOS image and container environment, its a630 mock; comparison against comma's published pickles replaced by byte comparison with sunnypilot's published builds; model manager runtime checks added |
| Rivian standstill brake hold | [AdventurePilot 6fc3c71386](https://github.com/AdventurePilotDev/AdventurePilot/commit/6fc3c71386289da2eece673c59ab4bac49b58e44) | Geomglot | opendbc `car/rivian/harness_controller.py` and output tests | Applied the sustained acceleration threshold to the angle harness at reported standstill with fresh radar and longitudinal permission. |
| Keep alpha longitudinal through an unrecognized start | AdventurePilot [#13](https://github.com/AdventurePilotDev/AdventurePilot/pull/13), [`8d97d25a68`](https://github.com/AdventurePilotDev/AdventurePilot/commit/8d97d25a68660dfdf603d06a133f04d6b4e23edd) | Geomglot | `openpilot/selfdrive/selfdrived/selfdrived.py`, developer settings, sunnypilot UI state | Preserve the alpha-long preference through missing or mock CarParams, with simulated startup tests for the sp-1.0 car port. |
| Keep cruise preferences through an unrecognized start | AdventurePilot [#13](https://github.com/AdventurePilotDev/AdventurePilot/pull/13), [`35c29b0d41`](https://github.com/AdventurePilotDev/AdventurePilot/commit/35c29b0d41f3b12a7a7e1ecaf5335bc9084dde5d) | Geomglot | `openpilot/sunnypilot/selfdrive/car/interfaces.py`, sunnypilot UI state, Cruise settings and Speed Limit Assist | Adapted the ICBM, Custom ACC, Smart Cruise Control and Speed Limit Mode cleanup guards to the sp-1.0 settings and vehicle recognition. |
| Rivian IndicatorLights checksum and counter | [commaai/opendbc 7ee5b97b6e](https://github.com/commaai/opendbc/commit/7ee5b97b6e8b6d456c2c257bf55ec481d99de42c) (#4157) | ferb-comma | `opendbc/dbc/rivian_primary_actuator.dbc`, `opendbc/car/rivian/tests/test_rivian.py` | Cherry-picked unchanged; checked against Gen 1 R1T frames before porting; tests added. |
| Rivian standstill only at zero speed | [commaai/opendbc 56da2f1807](https://github.com/commaai/opendbc/commit/56da2f180790ceed1ed167da023186d51bb121ec) (#4111) | Adeeb Shihadeh | `opendbc/car/rivian/carstate.py`, `opendbc/car/rivian/tests/test_rivian.py` | Cherry-picked unchanged; standstill consumers checked; tests added. |
| Rivian EPS firmware R1TS_v4.5.1(69) | [commaai/opendbc 39505ed511](https://github.com/commaai/opendbc/commit/39505ed5118fb8626182f29b9cc2c714bb24ecbf) (#4144) | ferb-comma | `opendbc/car/rivian/fingerprints.py`, `opendbc/car/rivian/tests/test_rivian.py` | Rivian fingerprint only; the other brands' additions in that commit are not taken; test added. |
| Sunnylink parked-only settings enforced on the device | AdventurePilot [#27](https://github.com/AdventurePilotDev/AdventurePilot/pull/27) ([`bf452fc611`](https://github.com/AdventurePilotDev/AdventurePilot/commit/bf452fc611773edf4be01c62da0ea3ffbcc8ed48)) and RivPilot `main` [#103](https://github.com/mcflycodes/RivPilot/pull/103) ([`cc4d39422f`](https://github.com/mcflycodes/RivPilot/commit/cc4d39422f2fa99c452dcc2e6e1f12853d1dd119)) | Geomglot and mcflycodes | `openpilot/sunnypilot/sunnylink/{parked_only.py,athena/sunnylinkd.py,backups/manager.py,docs/README.md}`, `openpilot/sunnypilot/sunnylink/{tests/test_parked_only.py,athena/tests/test_sunnylinkd.py}` | Rewritten: rules evaluated on the device against params and capabilities instead of a static list, refusal of the whole request with an error, fail closed on an unknown drive state or unreadable schema, `IsOffroad` and capability inputs blocked remotely, per-write re-check for drive transitions, RivPilot screen locks and maneuver modes added, backup restore covered |
| Rivian lane centering | AdventurePilot [`d296ee3b6e`](https://github.com/AdventurePilotDev/AdventurePilot/commit/d296ee3b6e5aefa97afb1bb1014bde297d03b4fd), [`8d13e81aac`](https://github.com/AdventurePilotDev/AdventurePilot/commit/8d13e81aace5935db2fe7703f5c7bd6735dad875), [`7699a85899`](https://github.com/AdventurePilotDev/AdventurePilot/commit/7699a858997992b600a58618e38203dc22bcb020), [`dd625e31cf`](https://github.com/AdventurePilotDev/AdventurePilot/commit/dd625e31cf415846c31b225e719b0f7f10529671) and [`22eab355d8`](https://github.com/AdventurePilotDev/AdventurePilot/commit/22eab355d8303ec879b596b3006b8c5d63d80553), as carried on RivPilot `main` | Geomglot | `openpilot/sunnypilot/selfdrive/controls/{controlsd_ext.py,lib/{lane_centering,lateral_target}.py,lib/tests/test_lane_centering.py}`, `openpilot/selfdrive/controls/{controlsd.py,tests/test_controlsd_lane_centering.py}`, `openpilot/selfdrive/ui/{mici/layouts/settings/driving.py,sunnypilot/layouts/settings/{steering.py,steering_sub_layouts/lane_centering_settings.py},tests/test_lane_centering_settings.py}`, `openpilot/sunnypilot/sunnylink/{parked_only.py,settings_ui_src/pages/steering.yaml,settings_ui.json}`, `openpilot/common/params_keys.h`, `docs/RIVIAN_LANE_CENTERING.md` | Controller math as ported, with five things made stricter: the hold-off after the driver steers is armed on every frame and lasts the whole second after release, the curve cap bounds the applied correction and holds wherever the bend of the lane is not measured (One-Line Mode, fades), One-Line Mode never applies more than it asks for on that frame (nothing toward its trusted line, no more than the far side leaves room for, no fade, and no more handed to two-line centering than that asks for), a setting that is not a finite number is read as its default, and a frame with unusable path uncertainty is not acted on in either mode. Read on a Rivian only; every setting parked-only on the device and through Sunnylink; applied in the controls extension before the curvature limits; steering maneuver commands pass through; no telemetry message field and no on-screen indicator; off-track compensation not ported; tests converted to this tree's runner with controlsd and panda-chain tests added. |

## Not covered

Driving and monitoring model weights, hosted model and LFS artifacts, vehicle and accessory
firmware, and online services keep their own terms. RivPilot claims no rights to them or to any
trademark.
