#!/bin/sh
# Run the shell test suite under every available shell: BusyBox ash (what ADM
# uses), dash and bash. Exits non-zero if any run fails.
HERE=$(cd "$(dirname "$0")" && pwd)
rc=0
ran=0
for shell in "busybox sh" dash bash; do
	command -v "${shell%% *}" >/dev/null 2>&1 || {
		echo "skipping $shell (not installed)"
		continue
	}
	ran=$((ran + 1))
	TEST_SH=$shell $shell "$HERE/run.sh" "$@" || rc=1
done
[ "$ran" -gt 0 ] || { echo "no shells found"; exit 1; }
exit $rc
