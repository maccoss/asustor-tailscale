#!/bin/sh
# Runs after uninstalling (ADM has already removed the package directory).
PKG_NAME=tailscale-adm
BACKUP_DIR=${TS_ADM_UPGRADE_BACKUP:-/usr/local/.$PKG_NAME.upgrade}
RUN_DIR=${TS_ADM_RUN_DIR:-/var/run/tailscale}

if [ "${APKG_PKG_STATUS:-uninstall}" = uninstall ]; then
	rm -rf "$BACKUP_DIR"
	rm -f "$RUN_DIR/tailscaled.sock" "$RUN_DIR/tailscaled.pid" "$RUN_DIR/web.pid" "$RUN_DIR/tun-mode"
	rmdir "$RUN_DIR" 2>/dev/null
fi
exit 0
