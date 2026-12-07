# Shell tests for bin/tailscale-adm and the CONTROL hook scripts.
# Each test_* function runs in a subshell after setup() and before teardown().
# shellcheck shell=sh disable=SC2154,SC2034

start_ok() {
	if ! ctl start >"$T/out" 2>&1; then
		fail "start failed"
	fi
}

# --- starting --------------------------------------------------------------

test_start_falls_back_to_userspace_without_tun() {
	start_ok
	assert_alive "$RUN/tailscaled.pid"
	assert_contains "$T/log/tailscaled.calls" "--tun=userspace-networking"
	assert_contains "$T/log/tailscaled.calls" "--port=41641"
	assert_contains "$T/log/tailscaled.calls" "--statedir=$PKG/var/lib/tailscale"
	assert_contains "$T/log/tailscaled.calls" "--socket=$RUN/tailscaled.sock"
	assert_eq "$(cat "$RUN/tun-mode")" userspace "tun mode"
	assert_contains "$T/log/modprobe.calls" "modprobe tun"
	assert_contains "$T/out" "using userspace networking"
}

test_start_uses_kernel_tun_when_available() {
	TS_ADM_TUN_DEV=/dev/null # any character device will do
	export TS_ADM_TUN_DEV
	start_ok
	assert_alive "$RUN/tailscaled.pid"
	assert_not_contains "$T/log/tailscaled.calls" "userspace"
	assert_eq "$(cat "$RUN/tun-mode")" kernel "tun mode"
}

test_start_tries_to_create_tun_device() {
	start_ok
	assert_contains "$T/log/mknod.calls" "mknod $T/dev/net/tun c 10 200"
	assert_exists "$T/dev/net"
}

test_kernel_mode_without_tun_refuses_to_start() {
	echo "TS_TUN_MODE=kernel" >>"$CONF"
	if ctl start >"$T/out" 2>&1; then fail "start should have failed"; fi
	assert_contains "$T/out" "is not available"
	assert_missing "$T/log/tailscaled.calls"
	assert_missing "$RUN/tailscaled.pid"
}

test_userspace_mode_skips_tun_setup() {
	echo "TS_TUN_MODE=userspace" >>"$CONF"
	start_ok
	assert_missing "$T/log/modprobe.calls"
	assert_contains "$T/log/tailscaled.calls" "--tun=userspace-networking"
}

test_auto_mode_retries_userspace_when_kernel_start_fails() {
	TS_ADM_TUN_DEV=/dev/null STUB_FAIL_KERNEL=1
	export TS_ADM_TUN_DEV STUB_FAIL_KERNEL
	start_ok
	assert_alive "$RUN/tailscaled.pid"
	assert_eq "$(cat "$RUN/tun-mode")" userspace "tun mode"
	assert_eq "$(count_lines "$T/log/tailscaled.calls")" 2 "tailscaled launches"
	assert_contains "$T/out" "retrying with userspace networking"
}

test_start_reports_daemon_failure() {
	STUB_FAIL=1
	export STUB_FAIL
	if ctl start >"$T/out" 2>&1; then fail "start should have failed"; fi
	assert_contains "$T/out" "tailscaled failed to start"
	assert_contains "$T/out" "failing on purpose" # shows the daemon log
	assert_missing "$RUN/tailscaled.pid"
}

test_start_continues_when_daemon_is_slow() {
	STUB_NEVER_READY=1 TS_ADM_START_TIMEOUT=2
	export STUB_NEVER_READY TS_ADM_START_TIMEOUT
	start_ok
	assert_alive "$RUN/tailscaled.pid"
	assert_contains "$T/out" "not answering yet"
}

test_start_is_idempotent() {
	start_ok
	pid1=$(cat "$RUN/tailscaled.pid")
	start_ok
	assert_eq "$(cat "$RUN/tailscaled.pid")" "$pid1" "pid after second start"
	assert_contains "$T/out" "already running"
	assert_eq "$(count_lines "$T/log/tailscaled.calls")" 1 "tailscaled launches"
}

test_stale_pidfile_is_ignored() {
	mkdir -p "$RUN"
	sleep 60 &
	sleeper=$!
	echo "$sleeper" >"$RUN/tailscaled.pid"
	start_ok
	assert_ne "$(cat "$RUN/tailscaled.pid")" "$sleeper" "daemon pid"
	assert_alive "$RUN/tailscaled.pid"
	kill "$sleeper" 2>/dev/null
}

test_missing_binaries_fail_cleanly() {
	rm -f "$PKG/bin/tailscaled"
	if ctl start >"$T/out" 2>&1; then fail "start should have failed"; fi
	assert_contains "$T/out" "binaries are missing"
}

test_web_ui_started_on_default_port() {
	start_ok
	assert_alive "$RUN/web.pid"
	eventually_contains "$T/log/tailscale.calls" "web --listen 0.0.0.0:8390"
}

test_web_ui_disabled_with_port_zero() {
	echo "TS_WEB_PORT=0" >>"$CONF"
	start_ok
	assert_missing "$RUN/web.pid"
	assert_not_contains "$T/log/tailscale.calls" "web --listen"
}

test_config_file_overrides() {
	cat >>"$CONF" <<-'EOF'
		TS_PORT=12345
		TS_WEB_PORT=9999
		TS_WEB_ADDR=127.0.0.1
		TS_FIREWALL_MODE=iptables
		TS_DAEMON_ARGS="--verbose=2"
	EOF
	start_ok
	assert_contains "$T/log/tailscaled.calls" "--port=12345"
	assert_contains "$T/log/tailscaled.calls" "--verbose=2"
	assert_contains "$T/log/tailscaled.env" "TS_DEBUG_FIREWALL_MODE=iptables"
	eventually_contains "$T/log/tailscale.calls" "web --listen 127.0.0.1:9999"
}

test_firewall_mode_unset_by_default() {
	start_ok
	assert_contains "$T/log/tailscaled.env" "TS_DEBUG_FIREWALL_MODE=$"
}

test_state_dir_is_private() {
	start_ok
	assert_eq "$(stat -c %a "$PKG/var/lib/tailscale")" 700 "state dir mode"
}

test_log_is_rotated_when_large() {
	mkdir -p "$PKG/var/log"
	dd if=/dev/zero of="$PKG/var/log/tailscaled.log" bs=1024 count=3 2>/dev/null
	echo "TS_LOG_MAX_KB=2" >>"$CONF"
	start_ok
	assert_exists "$PKG/var/log/tailscaled.log.1"
	assert_eq "$(wc -c <"$PKG/var/log/tailscaled.log.1" | tr -d ' ')" 3072 "rotated size"
}

# --- auth keys -------------------------------------------------------------

test_auth_key_logs_in_when_logged_out() {
	printf 'tskey-auth-test\n' >"$PKG/etc/authkey"
	start_ok
	eventually_contains "$T/log/tailscale.calls" "login --auth-key=file:$PKG/etc/authkey"
	# The key itself must never appear on a command line.
	assert_not_contains "$T/log/tailscale.calls" "tskey-auth-test"
}

test_auth_key_ignored_when_already_logged_in() {
	printf 'tskey-auth-test\n' >"$PKG/etc/authkey"
	echo Running >"$T/log/backend_state"
	start_ok
	sleep 1
	assert_not_contains "$T/log/tailscale.calls" "login"
}

test_login_url_requested_when_logged_out() {
	# Without this, the web UI's Log In button hangs on a never-logged-in node.
	start_ok
	eventually_contains "$T/log/tailscale.calls" "login --timeout=3600s"
	assert_alive "$RUN/login.pid"
	eventually_contains "$PKG/var/log/login.log" "To authenticate, visit"
}

test_login_request_not_repeated_on_second_start() {
	start_ok
	eventually_contains "$T/log/tailscale.calls" "login --timeout"
	start_ok
	sleep 1
	assert_eq "$(grep -c '^login' "$T/log/tailscale.calls")" 1 "login requests"
}

test_status_shows_pending_login_url() {
	start_ok
	echo "https://login.example/a/abc123" >"$T/log/auth_url"
	ctl status >"$T/out" 2>&1
	assert_contains "$T/out" "to log in, open: https://login.example/a/abc123"
}

test_login_command_runs_interactive_login() {
	start_ok
	echo Running >"$T/log/backend_state" # so the background request is skipped
	ctl login --auth-key=file:/dev/null >"$T/out" 2>&1 || fail "login failed"
	assert_contains "$T/log/tailscale.calls" "login --auth-key=file:/dev/null"
}

test_login_command_needs_running_daemon() {
	if ctl login >"$T/out" 2>&1; then fail "login should fail when stopped"; fi
	assert_contains "$T/out" "not running"
}

# --- stopping and status ---------------------------------------------------

test_stop_terminates_daemon_and_web_ui() {
	start_ok
	eventually_contains "$T/log/tailscale.calls" "login --timeout"
	dpid=$(cat "$RUN/tailscaled.pid")
	wpid=$(cat "$RUN/web.pid")
	lpid=$(cat "$RUN/login.pid")
	ctl stop >"$T/out" 2>&1 || fail "stop failed"
	sleep 1
	assert_dead "$dpid"
	assert_dead "$wpid"
	assert_dead "$lpid"
	assert_missing "$RUN/login.pid"
	assert_missing "$RUN/tailscaled.pid"
	assert_missing "$RUN/web.pid"
	assert_missing "$RUN/tailscaled.sock"
	assert_not_contains "$T/log/tailscaled.calls" "cleanup"
}

test_stop_when_not_running_succeeds() {
	ctl stop >"$T/out" 2>&1 || fail "stop should succeed when nothing runs"
}

test_stop_kills_unresponsive_daemon_and_cleans_up() {
	STUB_IGNORE_TERM=1 TS_ADM_STOP_TIMEOUT=2
	export STUB_IGNORE_TERM TS_ADM_STOP_TIMEOUT
	start_ok
	dpid=$(cat "$RUN/tailscaled.pid")
	ctl stop >"$T/out" 2>&1
	sleep 1
	assert_dead "$dpid"
	assert_contains "$T/out" "killed it"
	assert_contains "$T/log/tailscaled.calls" "cleanup"
}

test_status_exit_codes() {
	ctl status >"$T/out" 2>&1
	assert_eq "$?" 3 "status exit code when stopped"
	start_ok
	ctl status >"$T/out" 2>&1
	assert_eq "$?" 0 "status exit code when running"
	assert_contains "$T/out" "userspace networking"
	assert_contains "$T/out" "backend: NeedsLogin"
}

test_restart_replaces_daemon() {
	start_ok
	pid1=$(cat "$RUN/tailscaled.pid")
	ctl restart >"$T/out" 2>&1 || fail "restart failed"
	assert_alive "$RUN/tailscaled.pid"
	assert_ne "$(cat "$RUN/tailscaled.pid")" "$pid1" "pid after restart"
	assert_dead "$pid1"
}

test_diag_reports_state() {
	start_ok
	ctl diag >"$T/out" 2>&1 || fail "diag failed"
	assert_contains "$T/out" "tailscaled is running"
	assert_contains "$T/out" "1.0.0-stub"
	assert_contains "$T/out" "other tailscaled: none"
}

test_usage_error() {
	ctl bogus >"$T/out" 2>&1
	assert_eq "$?" 2 "exit code for unknown command"
	assert_contains "$T/out" "Usage:"
}

test_start_stop_hook_delegates() {
	$TEST_SH "$PKG/CONTROL/start-stop.sh" start >"$T/out" 2>&1 || fail "start-stop.sh start failed"
	assert_alive "$RUN/tailscaled.pid"
	$TEST_SH "$PKG/CONTROL/start-stop.sh" stop >"$T/out" 2>&1 || fail "start-stop.sh stop failed"
	assert_missing "$RUN/tailscaled.pid"
}

# --- another Tailscale on the same NAS ---------------------------------------

start_foreign_tailscaled() {
	mkdir -p "$T/other"
	cp "$REPO/tests/shell/stubs/tailscaled" "$T/other/tailscaled"
	chmod 755 "$T/other/tailscaled"
	"$T/other/tailscaled" --socket="$T/other/sock" >/dev/null 2>&1 &
	sleep 1
}

test_start_refuses_when_another_tailscaled_runs() {
	start_foreign_tailscaled
	if ctl start >"$T/out" 2>&1; then fail "start should have failed"; fi
	assert_contains "$T/out" "another tailscaled is already running"
	assert_contains "$T/out" "$T/other/tailscaled"
}

test_pre_install_refuses_when_another_tailscaled_runs() {
	start_foreign_tailscaled
	APKG_PKG_STATUS=install
	export APKG_PKG_STATUS
	if hook pre-install.sh >"$T/out" 2>&1; then fail "pre-install should have failed"; fi
	assert_contains "$T/out" "uninstall the other Tailscale app"
}

test_pre_install_accepts_clean_system() {
	if host_has_tailscaled; then
		echo "    (skipped: this machine runs a real tailscaled)"
		return 0
	fi
	APKG_PKG_STATUS=install
	export APKG_PKG_STATUS
	hook pre-install.sh >"$T/out" 2>&1 || fail "pre-install failed"
}

test_own_daemon_is_not_foreign() {
	start_ok
	APKG_PKG_STATUS=install
	export APKG_PKG_STATUS
	if host_has_tailscaled; then return 0; fi
	hook pre-install.sh >"$T/out" 2>&1 || fail "our own daemon was treated as another Tailscale"
}

# --- install, upgrade, uninstall --------------------------------------------

test_fresh_install_creates_directories() {
	rm -rf "${PKG:?}/var"
	APKG_PKG_STATUS=install
	export APKG_PKG_STATUS
	hook post-install.sh >"$T/out" 2>&1 || fail "post-install failed"
	assert_exists "$PKG/var/lib/tailscale"
	assert_exists "$PKG/var/log"
	assert_eq "$(stat -c %a "$PKG/var/lib/tailscale")" 700 "state dir mode"
}

test_upgrade_keeps_identity_and_settings() {
	start_ok
	echo "node-identity" >"$PKG/var/lib/tailscale/tailscaled.state"
	echo "TS_PORT=5555" >>"$CONF"
	printf 'tskey-auth-test\n' >"$PKG/etc/authkey"

	APKG_PKG_STATUS=upgrade
	export APKG_PKG_STATUS
	hook pre-install.sh >"$T/out" 2>&1 || fail "pre-install failed"
	hook pre-uninstall.sh >>"$T/out" 2>&1 || fail "pre-uninstall failed"
	assert_missing "$RUN/tailscaled.pid"
	# ADM replaces the package directory with the new version.
	rm -rf "$PKG"
	install_package
	hook post-install.sh >>"$T/out" 2>&1 || fail "post-install failed"

	assert_eq "$(cat "$PKG/var/lib/tailscale/tailscaled.state" 2>/dev/null)" "node-identity" "restored state"
	assert_contains "$CONF" "TS_PORT=5555"
	assert_eq "$(stat -c %a "$PKG/etc/authkey" 2>/dev/null)" 600 "auth key mode"
	assert_missing "$TS_ADM_UPGRADE_BACKUP"
	start_ok
	assert_contains "$T/log/tailscaled.calls" "--port=5555"
}

test_upgrade_without_backup_still_installs() {
	rm -rf "$TS_ADM_UPGRADE_BACKUP"
	APKG_PKG_STATUS=upgrade
	export APKG_PKG_STATUS
	hook post-install.sh >"$T/out" 2>&1 || fail "post-install failed"
	assert_exists "$PKG/var/lib/tailscale"
}

test_pre_uninstall_stops_daemon() {
	start_ok
	dpid=$(cat "$RUN/tailscaled.pid")
	APKG_PKG_STATUS=uninstall
	export APKG_PKG_STATUS
	hook pre-uninstall.sh >"$T/out" 2>&1 || fail "pre-uninstall failed"
	sleep 1
	assert_dead "$dpid"
}

test_post_uninstall_cleans_up() {
	mkdir -p "$TS_ADM_UPGRADE_BACKUP" "$RUN"
	: >"$RUN/tailscaled.sock"
	APKG_PKG_STATUS=uninstall
	export APKG_PKG_STATUS
	hook post-uninstall.sh >"$T/out" 2>&1 || fail "post-uninstall failed"
	assert_missing "$TS_ADM_UPGRADE_BACKUP"
	assert_missing "$RUN"
}

# --- script hygiene ---------------------------------------------------------

test_scripts_parse_and_use_sh() {
	for f in "$REPO"/package/CONTROL/*.sh "$REPO/package/bin/tailscale-adm"; do
		$TEST_SH -n "$f" 2>"$T/out" || fail "$f does not parse"
		assert_eq "$(head -n 1 "$f")" "#!/bin/sh" "shebang of $(basename "$f")"
		if grep -q "$(printf '\r')" "$f"; then fail "$f has CRLF line endings"; fi
	done
}
