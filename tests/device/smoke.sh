#!/bin/sh
# On-NAS smoke test for the installed tailscale-adm package.
#
# Checks what only real hardware can: the kernel TUN device, the tailscale0
# interface, ADM's boot registration and the connection to Tailscale.
# Copy it to the NAS and run it as root over SSH:
#
#     scp tests/device/smoke.sh admin@NAS:/tmp/
#     ssh admin@NAS 'sudo sh /tmp/smoke.sh'
#
# Exit status: 0 if every check passed (warnings allowed), 1 otherwise.

PKG_DIR=${APKG_PKG_DIR:-/usr/local/AppCentral/tailscale-adm}
RUN_DIR=/var/run/tailscale
PASS=0
WARN=0
FAIL=0

ok() {
	PASS=$((PASS + 1))
	echo "  ok    $*"
}
warn() {
	WARN=$((WARN + 1))
	echo "  WARN  $*"
}
bad() {
	FAIL=$((FAIL + 1))
	echo "  FAIL  $*"
}
# check DESCRIPTION COMMAND...: pass or fail on the command's exit status.
check() {
	_desc=$1
	shift
	if "$@" >/dev/null 2>&1; then ok "$_desc"; else bad "$_desc"; fi
}

echo "tailscale-adm smoke test on $(hostname) ($(uname -m), kernel $(uname -r))"
if [ "$(id -u)" != 0 ]; then
	echo "run this as root (sudo sh $0)"
	exit 1
fi

if [ -r "$PKG_DIR/etc/tailscale-adm.conf" ]; then
	# shellcheck source=/dev/null
	. "$PKG_DIR/etc/tailscale-adm.conf"
fi
TS_WEB_PORT=${TS_WEB_PORT:-8390}

echo "== installation"
check "package installed in $PKG_DIR" test -x "$PKG_DIR/bin/tailscale-adm"
check "tailscale on PATH" command -v tailscale
check "tailscale-adm on PATH" command -v tailscale-adm
check "binaries run on this CPU" "$PKG_DIR/bin/tailscale" version
registered=no
for f in /usr/local/etc/init.d/*tailscale-adm*; do
	[ -e "$f" ] && registered=yes
done
if [ "$registered" = yes ]; then
	ok "boot script registered with ADM"
else
	warn "no tailscale-adm entry in /usr/local/etc/init.d (is the app enabled in App Central?)"
fi

echo "== daemon"
check "tailscaled running" "$PKG_DIR/bin/tailscale-adm" status
if "$PKG_DIR/bin/tailscale-adm" diag 2>/dev/null | grep -q "other tailscaled: none"; then
	ok "no other Tailscale running"
else
	bad "another tailscaled is running (tailscale-docker or tailscale-native?)"
fi
mode=$(cat "$RUN_DIR/tun-mode" 2>/dev/null)
if [ "$mode" = kernel ]; then
	ok "kernel TUN networking"
	check "tailscale0 interface exists" ip link show tailscale0
else
	warn "running in ${mode:-unknown} networking; programs on the NAS cannot reach the tailnet"
fi

echo "== web UI"
if wget -q -O - "http://127.0.0.1:$TS_WEB_PORT/api/data" 2>/dev/null | grep -q '"Status"'; then
	ok "web UI answers on port $TS_WEB_PORT"
else
	bad "web UI does not answer on port $TS_WEB_PORT"
fi

echo "== tailnet"
state=$(tailscale status --json 2>/dev/null | sed -n 's/.*"BackendState": *"\([A-Za-z]*\)".*/\1/p' | head -n 1)
case "$state" in
Running)
	ok "logged in (BackendState Running)"
	ip4=$(tailscale ip -4 2>/dev/null)
	if [ -n "$ip4" ]; then ok "Tailscale address $ip4"; else bad "no Tailscale IPv4 address"; fi
	if tailscale netcheck >/tmp/ts-netcheck.$$ 2>&1; then
		ok "netcheck: $(grep -i 'Nearest DERP' /tmp/ts-netcheck.$$ | sed 's/^[ *]*//')"
		grep -q 'UDP: true' /tmp/ts-netcheck.$$ || warn "UDP blocked; traffic will be relayed (slower)"
	else
		bad "tailscale netcheck failed"
	fi
	rm -f /tmp/ts-netcheck.$$
	;;
NeedsLogin)
	warn "not logged in yet"
	"$PKG_DIR/bin/tailscale-adm" status | grep "to log in" | sed 's/^/        /'
	;;
*) bad "unexpected BackendState '${state:-none}'" ;;
esac

echo
echo "$PASS passed, $WARN warnings, $FAIL failed"
[ "$FAIL" -eq 0 ]
