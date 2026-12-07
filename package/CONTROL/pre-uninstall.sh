#!/bin/sh
# Runs before uninstalling and before upgrading: stop the daemon so that it
# removes its routes and firewall rules while its binaries still exist.
PKG_DIR=${APKG_PKG_DIR:-/usr/local/AppCentral/tailscale-adm}
if [ -x "$PKG_DIR/bin/tailscale-adm" ]; then
	"$PKG_DIR/bin/tailscale-adm" stop
fi
exit 0
