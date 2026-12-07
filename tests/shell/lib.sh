# Minimal test harness for the shell tests. Sourced by run.sh.
# shellcheck shell=sh disable=SC2034

TEST_OK=1
fail() {
	echo "    FAIL: $*" >&2
	TEST_OK=0
}
assert_eq() { [ "$1" = "$2" ] || fail "${3:-value}: expected [$2], got [$1]"; }
assert_ne() { [ "$1" != "$2" ] || fail "${3:-value}: expected something other than [$2]"; }
assert_contains() { grep -q -- "$2" "$1" 2>/dev/null || fail "$(basename "$1") does not contain [$2]"; }
assert_not_contains() {
	if grep -q -- "$2" "$1" 2>/dev/null; then fail "$(basename "$1") unexpectedly contains [$2]"; fi
}
assert_exists() { [ -e "$1" ] || fail "missing $1"; }
assert_missing() { [ ! -e "$1" ] || fail "should not exist: $1"; }
assert_alive() {
	_aa_pid=$(cat "$1" 2>/dev/null)
	if [ -z "$_aa_pid" ] || ! kill -0 "$_aa_pid" 2>/dev/null; then fail "process in $(basename "$1") is not running"; fi
}
assert_dead() {
	if [ -n "$1" ] && kill -0 "$1" 2>/dev/null; then fail "pid $1 is still running"; fi
}
# eventually_contains FILE TEXT: like assert_contains, for output written by a
# background process; retries for up to 5 seconds.
eventually_contains() {
	_ec_i=0
	while [ "$_ec_i" -lt 10 ]; do
		grep -q -- "$2" "$1" 2>/dev/null && return 0
		sleep 1
		_ec_i=$((_ec_i + 1))
	done
	fail "$(basename "$1") never contained [$2]"
}
count_lines() { if [ -f "$1" ]; then wc -l <"$1" | tr -d ' '; else echo 0; fi; }

# Lay out a fake ADM install of the package under $T/AppCentral/tailscale-adm.
install_package() {
	mkdir -p "$PKG"
	cp -R "$REPO/package/." "$PKG/"
	rm -f "$PKG/CONTROL/config.json.in"
	cp "$REPO/tests/shell/stubs/tailscaled" "$REPO/tests/shell/stubs/tailscale" "$PKG/bin/"
	chmod 755 "$PKG/bin/"* "$PKG/CONTROL/"*.sh
}

setup() {
	T=$(mktemp -d)
	PKG=$T/AppCentral/tailscale-adm
	mkdir -p "$T/stubbin" "$T/log"
	install_package
	cp "$REPO/tests/shell/stubs/modprobe" "$REPO/tests/shell/stubs/mknod" "$T/stubbin/"
	chmod 755 "$T/stubbin/"*
	unset STUB_FAIL_KERNEL STUB_FAIL STUB_IGNORE_TERM STUB_NEVER_READY STUB_MODPROBE_RC APKG_PKG_STATUS
	APKG_PKG_DIR=$PKG
	TS_ADM_RUN_DIR=$T/run
	TS_ADM_TUN_DEV=$T/dev/net/tun
	TS_ADM_UPGRADE_BACKUP=$T/upgrade-backup
	TS_ADM_START_TIMEOUT=5
	TS_ADM_STOP_TIMEOUT=3
	STUB_LOG=$T/log
	TS_ADM_MODPROBE=$T/stubbin/modprobe
	TS_ADM_MKNOD=$T/stubbin/mknod
	PATH=$T/stubbin:$ORIG_PATH
	export APKG_PKG_DIR TS_ADM_RUN_DIR TS_ADM_TUN_DEV TS_ADM_UPGRADE_BACKUP \
		TS_ADM_START_TIMEOUT TS_ADM_STOP_TIMEOUT STUB_LOG PATH TS_ADM_MODPROBE TS_ADM_MKNOD
	CONF=$PKG/etc/tailscale-adm.conf
	RUN=$T/run
}

teardown() {
	TS_ADM_STOP_TIMEOUT=1 $TEST_SH "$PKG/bin/tailscale-adm" stop >/dev/null 2>&1
	# Kill anything still running from this test's directory.
	for _td_c in /proc/[0-9]*/cmdline; do
		if tr '\000' ' ' 2>/dev/null <"$_td_c" | grep -q -- "$T/"; then
			_td_p=${_td_c#/proc/}
			kill -9 "${_td_p%/cmdline}" 2>/dev/null
		fi
	done
	rm -rf "$T"
}

# ctl ARGS: run the service script under the shell being tested.
ctl() { $TEST_SH "$PKG/bin/tailscale-adm" "$@"; }

# hook NAME: run a CONTROL hook script under the shell being tested.
hook() { $TEST_SH "$PKG/CONTROL/$1"; }

# A real tailscaled on the test machine would make the "no other tailscaled"
# tests meaningless.
host_has_tailscaled() {
	for _hh in /proc/[0-9]*/cmdline; do
		tr '\000' '\n' 2>/dev/null <"$_hh" | head -n 2 | grep -q 'tailscaled$' && return 0
	done
	return 1
}

run_all() {
	_ra_filter=$1
	_ra_pass=0
	_ra_fail=0
	_ra_failed=
	_ra_tests=$(sed -n 's/^\(test_[a-z0-9_]*\)().*/\1/p' "$HERE/tests.sh")
	echo "shell tests with TEST_SH='$TEST_SH' ($(command -v "${TEST_SH%% *}"))"
	for _ra_t in $_ra_tests; do
		case "$_ra_t" in *"$_ra_filter"*) ;; *) continue ;; esac
		setup
		if (
			TEST_OK=1
			"$_ra_t"
			[ "$TEST_OK" = 1 ]
		); then
			_ra_pass=$((_ra_pass + 1))
			echo "  ok    $_ra_t"
		else
			_ra_fail=$((_ra_fail + 1))
			_ra_failed="$_ra_failed $_ra_t"
			echo "  FAIL  $_ra_t"
			if [ -f "$T/out" ]; then sed 's/^/        | /' "$T/out"; fi
		fi
		teardown
	done
	echo "$_ra_pass passed, $_ra_fail failed"
	if [ "$_ra_fail" -gt 0 ]; then
		echo "failed:$_ra_failed"
		return 1
	fi
	return 0
}
