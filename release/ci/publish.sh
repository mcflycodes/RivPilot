#!/usr/bin/env bash
# RivPilot publication must pass the source-CI, provenance and environment approval gates.
printf '%s\n' 'Legacy publisher disabled. Use build-prebuilt-arm.yaml and promote-release.yaml; see docs/RELEASING.md.' >&2
exit 1
