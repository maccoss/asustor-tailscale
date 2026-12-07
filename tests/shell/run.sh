#!/bin/sh
# Shell test suite for the package scripts.
#
# Runs the real bin/tailscale-adm and CONTROL/*.sh against stub tailscaled,
# tailscale, modprobe and mknod commands, in a throwaway directory, without
# root. Works under BusyBox ash (what ADM uses), dash and bash:
#
#     busybox sh tests/shell/run.sh
#     TEST_SH="busybox sh" busybox sh tests/shell/run.sh [name-filter]
#
# TEST_SH is the shell used to run the package scripts (default: sh).
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
TEST_SH=${TEST_SH:-sh}
ORIG_PATH=$PATH

# shellcheck source=tests/shell/lib.sh
. "$HERE/lib.sh"
# shellcheck source=tests/shell/tests.sh
. "$HERE/tests.sh"

run_all "${1:-}"
