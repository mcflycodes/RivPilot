#!/usr/bin/env bash
# Binds a prebuilt build to the one commit the gates passed on. Used by .github/workflows/build-prebuilt-arm.yaml;
# runnable anywhere.
#
#   publish-guard.sh sha  <value>                   exit 0 only if <value> is a full 40-hex commit id
#   publish-guard.sh same <gated> <value>...        exit 0 only if every value is a full commit id equal to <gated>
#   publish-guard.sh selftest                       exercises both forms; exit 0 only if every check behaves
#
# Nothing here consults git: the values are the SHA the dispatcher gated, the SHA the checkout recorded, and the
# SHA the gate step ran on, and the publish step refuses unless all three are one and the same commit.
set -euo pipefail

is_sha() { [[ "${1:-}" =~ ^[0-9a-f]{40}$ ]]; }

case "${1:-}" in
  sha)
    is_sha "${2:-}" || { echo "publish-guard: not a full 40-hex commit id: '${2:-}'" >&2; exit 1; }
    ;;
  same)
    gated=${2:-}
    is_sha "$gated" || { echo "publish-guard: gated commit is not a full 40-hex commit id: '$gated'" >&2; exit 1; }
    [ "$#" -ge 3 ] || { echo "publish-guard: nothing to compare with the gated commit" >&2; exit 1; }
    shift 2
    for value in "$@"; do
      is_sha "$value" || { echo "publish-guard: not a full 40-hex commit id: '$value'" >&2; exit 1; }
      [ "$value" = "$gated" ] || { echo "publish-guard: REFUSED: $value is not the gated commit $gated" >&2; exit 1; }
    done
    echo "publish-guard: every commit is the gated one: $gated"
    ;;
  selftest)
    self=$(readlink -f "$0")
    a=0123456789abcdef0123456789abcdef01234567
    b=fedcba9876543210fedcba9876543210fedcba98
    fail=0
    expect() {  # expect <want-status> <description> <args...>
      local want=$1 what=$2; shift 2
      if "$self" "$@" >/dev/null 2>&1; then got=0; else got=1; fi
      if [ "$got" = "$want" ]; then echo "ok   $what"; else echo "FAIL $what (exit $got, want $want)"; fail=1; fi
    }
    expect 0 "a full sha is accepted" sha "$a"
    expect 1 "an empty sha is refused" sha ""
    expect 1 "a short sha is refused" sha "${a:0:12}"
    expect 1 "a branch name is refused" sha rivpilot
    expect 1 "upper-case hex is refused" sha "${a^^}"
    expect 0 "equal commits pass" same "$a" "$a" "$a"
    expect 1 "a differing commit is refused" same "$a" "$a" "$b"
    expect 1 "a missing comparison is refused" same "$a"
    expect 1 "an empty comparison is refused" same "$a" ""
    expect 1 "a short comparison is refused" same "$a" "${a:0:7}"
    expect 1 "an unknown command is refused" nonsense
    exit "$fail"
    ;;
  *)
    echo "usage: $0 sha <value> | same <gated> <value>... | selftest" >&2
    exit 1
    ;;
esac
