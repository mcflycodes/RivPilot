# Contributing to RivPilot

This is a personal experimental project. Issues are welcome; pull requests are considered,
with no promise of support, acceptance or response time. Use the issue templates and keep
reports reproducible. Read the [code of conduct](CODE_OF_CONDUCT.md).

Target `main` with a focused PR. Explain the problem, resulting behavior and verification.
Do not include credentials, identifying vehicle information or private driving data.
Share route references only voluntarily and after reviewing what they reveal. Report
vulnerabilities privately using [SECURITY.md](SECURITY.md), not public issues.

Run the [setup commands](README.md#building-and-testing-from-source), then:

```bash
uv run --no-sync --with pytest==9.2.0 --with pycryptodome python tools/rivpilot/gates.py
tools/rivpilot/test-tools.sh
tools/rivpilot/check-spelling.sh
```

CI also runs actionlint and dependency review. The gate verifies its test inventory and
harness manifest: do not weaken them to obtain a pass. For an intentional reviewed harness
change, regenerate with the documented `--write-harness-manifest` option in
[the gate guide](tools/rivpilot/README.md), and include the manifest diff in the PR.

Safety-relevant changes, including panda safety, controls, speed limits and driver monitoring,
need tests for intended behavior, failure modes and regressions, plus explicit safety-impact
review. Tests are necessary but cannot replace device validation and careful road assessment.
Do not run device experiments without the vehicle owner's authorization and a safe parked setup.

Keep upstream edits small and follow upstream component conventions. Fixes that apply only
to unchanged upstream code should go to the relevant upstream project under its contribution
policy. Do not claim to represent this fork when contacting upstream. Preserve every license
notice and required acknowledgment. See [release policy](docs/RELEASING.md) for deployment.
