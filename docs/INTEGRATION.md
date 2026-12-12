> **Upstream documentation:** This page is inherited reference material, not
> RivPilot's support, compatibility, release or contribution policy. References to
> "we", "our", services, contacts and external sites describe the upstream project.
> They do not promise support for RivPilot or establish validation of this fork.
> For RivPilot, use the [project README](../README.md),
> [contribution guide](../CONTRIBUTING.md) and [security policy](../SECURITY.md).
> Upstream safety standards, test claims and vehicle lists are not a certification
> or compatibility guarantee for RivPilot. Follow the project disclaimer.

# Integration with Stock Features

In all supported cars:
* Stock Lane Keep Assist (LKA) and stock ALC are replaced by openpilot ALC, which only functions when openpilot is engaged by the user.
* Stock LDW is replaced by openpilot LDW.

Additionally, on specific supported cars (see ACC column in [supported cars](CARS.md)):
* Stock ACC is replaced by openpilot ACC.
* openpilot FCW operates in addition to stock FCW.

openpilot should preserve all other vehicle's stock features, including, but not limited to: FCW, Automatic Emergency Braking (AEB), auto high-beam, blind spot warning, and side collision warning.
