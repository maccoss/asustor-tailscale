#!/bin/sh
# Runs after ADM has copied the package files into place.
#   upgrade: restore the state and settings saved by pre-install.sh, so the
#            NAS keeps its Tailscale identity and does not need a new login.
PKG_NAME=tailscale-adm
PKG_DIR=${APKG_PKG_DIR:-/usr/local/AppCentral/$PKG_NAME}
BACKUP_DIR=${TS_ADM_UPGRADE_BACKUP:-/usr/local/.$PKG_NAME.upgrade}

if [ "${APKG_PKG_STATUS:-install}" = upgrade ] && [ -d "$BACKUP_DIR" ]; then
	if [ -d "$BACKUP_DIR/var/lib/tailscale" ]; then
		rm -rf "$PKG_DIR/var/lib/tailscale"
		mkdir -p "$PKG_DIR/var/lib"
		cp -a "$BACKUP_DIR/var/lib/tailscale" "$PKG_DIR/var/lib/" || exit 1
	fi
	for f in etc/tailscale-adm.conf etc/authkey; do
		if [ -f "$BACKUP_DIR/$f" ]; then
			mkdir -p "$PKG_DIR/etc"
			cp -a "$BACKUP_DIR/$f" "$PKG_DIR/$f" || exit 1
		fi
	done
	rm -rf "$BACKUP_DIR"
	echo "Restored Tailscale state and settings"
fi

mkdir -p "$PKG_DIR/var/lib/tailscale" "$PKG_DIR/var/log"
chmod 700 "$PKG_DIR/var/lib/tailscale"
if [ -f "$PKG_DIR/etc/authkey" ]; then
	chmod 600 "$PKG_DIR/etc/authkey"
fi
exit 0
