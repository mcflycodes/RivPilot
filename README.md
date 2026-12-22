# RivPilot 1.0 (trial)

RivPilot is experimental driver assistance for Gen 1 Rivian R1T and R1S vehicles with a
comma four. RivPilot 1.0 is [sunnypilot](https://github.com/sunnypilot/sunnypilot) 1.0
(master [`273a337e40`](https://github.com/sunnypilot/sunnypilot/commit/273a337e4017665a383d8dbbc1f2fd9735d769a9),
sunnypilot version 2026.003.000), which carries [comma.ai openpilot](https://github.com/commaai/openpilot)
1.0, plus a thin Rivian layer: openpilot → sunnypilot → RivPilot. It sits next to
[AdventurePilot](https://github.com/AdventurePilotDev/AdventurePilot), another sunnypilot
fork for Rivian vehicles, not downstream of it; RivPilot borrows its work with credit where it
helps. Upstream functionality and limitations remain unless a RivPilot change says otherwise.

**This is a trial, not a release.** The `sp-1.0` branch is under development and has no
installable build. Released RivPilot builds come from `main` and are listed on
[GitHub Releases](https://github.com/mcflycodes/RivPilot/releases).

**Safety: RivPilot is not a self-driving system. You are responsible for the vehicle at all
times. Keep your eyes on the road and your hands ready to take control. Expect errors,
unexpected acceleration or braking, and missed hazards.**

RivPilot is not affiliated with, endorsed by or sponsored by Rivian Automotive, comma.ai,
sunnypilot or AdventurePilot. All trademarks belong to their owners.

- [ATTRIBUTION.md](ATTRIBUTION.md): what RivPilot is built from, at which commits, under which licenses.
- [docs/RIVPILOT_SYNC.md](docs/RIVPILOT_SYNC.md): how RivPilot takes a new sunnypilot master.
- [docs/RIVPILOT_BUILD_GATE.md](docs/RIVPILOT_BUILD_GATE.md): the build gate, which replays two builds on recorded drives and compares what each asks of the car.

For a custom parked screen saver, copy a PNG to `/data/media/0/branding/logo.png`.
White or gray pictures work best because the screen saver tints them.
It will appear the next time the screen saver starts. Remove the file to restore the RivPilot text.

## License and acknowledgments

Every component keeps its own license: [openpilot's MIT license](LICENSE),
[sunnypilot's custom license](LICENSE.md) and the license files of each submodule. The custom
license requires explicit written permission for commercial, for-profit or closed-source use.

This software is licensed under a custom license requiring permission for use.

This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.

### Upstream licensing notice

Reproduced verbatim from sunnypilot's `README.md` at
[`273a337e40`](https://github.com/sunnypilot/sunnypilot/blob/273a337e4017665a383d8dbbc1f2fd9735d769a9/README.md):

> sunnypilot is released under the [MIT License](LICENSE). This repository includes original work as well as significant portions of code derived from [openpilot by comma.ai](https://github.com/commaai/openpilot), which is also released under the MIT license with additional disclaimers.
>
> The original openpilot license notice, including comma.ai’s indemnification and alpha software disclaimer, is reproduced below as required:
>
> > openpilot is released under the MIT license. Some parts of the software are released under other licenses as specified.
> >
> > Any user of this software shall indemnify and hold harmless Comma.ai, Inc. and its directors, officers, employees, agents, stockholders, affiliates, subcontractors and customers from and against all allegations, claims, actions, suits, demands, damages, liabilities, obligations, losses, settlements, judgments, costs and expenses (including without limitation attorneys’ fees and costs) which arise out of, relate to or result from any use of this software by user.
> >
> > **THIS IS ALPHA QUALITY SOFTWARE FOR RESEARCH PURPOSES ONLY. THIS IS NOT A PRODUCT.
> > YOU ARE RESPONSIBLE FOR COMPLYING WITH LOCAL LAWS AND REGULATIONS.
> > NO WARRANTY EXPRESSED OR IMPLIED.**
>
> For full license terms, please see the [`LICENSE`](LICENSE) file.

### User data

Also from sunnypilot's `README.md` at the same commit; it applies to RivPilot unchanged:

> By default, sunnypilot uploads the driving data to comma servers. You can also access your data through [comma connect](https://connect.comma.ai/).
>
> sunnypilot is open source software. The user is free to disable data collection if they wish to do so.
>
> sunnypilot logs the road-facing camera, CAN, GPS, IMU, magnetometer, thermal sensors, crashes, and operating system logs.
> The driver-facing camera and microphone are only logged if you explicitly opt-in in settings.
>
> By using this software, you understand that use of this software or its related services will generate certain types of user data, which may be logged and stored at the sole discretion of comma. By accepting this agreement, you grant an irrevocable, perpetual, worldwide right to comma for the use of this data.

Thanks to comma.ai, sunnypilot, AdventurePilot and their contributors for the work RivPilot
is built on.
