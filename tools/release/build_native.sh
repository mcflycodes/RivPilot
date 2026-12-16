#!/usr/bin/env bash
# Build in the populated release tree. With no arguments, build all default targets.
set -e

scons "$@"

if [ -z "${PANDA_DEBUG_BUILD:-}" ]; then
  CERT=/data/pandaextra/certs/release RELEASE=1 scons panda/
fi
