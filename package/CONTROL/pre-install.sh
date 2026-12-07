#!/bin/sh
# Runs before ADM copies the package files into place.
#   install: refuse to install next to another running Tailscale.
#   upgrade: ADM replaces the package directory, so save the node identity
#            (state) and the user's settings for post-install.sh to restore.
PKG_NAME=tailscale-adm
PKG_DIR=${APKG_PKG_DIR:-/usr/local/AppCentral/$PKG_NAME}
BACKUP_DIR=${TS_ADM_UPGRADE_BACKUP:-/usr/local/.$PKG_NAME.upgrade}

# Keep in step with foreign_tailscaled in bin/tailscale-adm. Duplicated here
# because on a fresh install bin/ does not exist yet when this runs.
foreign_tailscaled() {
	_ft_own=$(readlink -f "$PKG_DIR" 2>/dev/null || echo "$PKG_DIR")
	for _ft_cmd in /proc/[0-9]*/cmdline; do
		_ft_pid=${_ft_cmd#/proc/}
		_ft_pid=${_ft_pid%/cmdline}
		[ "$_ft_pid" = "$$" ] && continue
		_ft_args=$(tr '\000' '\n' 2>/dev/null <"$_ft_cmd" | head -n 2)
		for _ft_arg in $_ft_args; do
			case "$_ft_arg" in
			-*) continue ;;
			tailscaled | */tailscaled) ;;
			*) continue ;;
			esac
			case "$_ft_arg" in
			"$PKG_DIR"/* | "$_ft_own"/*) continue ;;
			esac
			_ft_real=$(readlink -f "$_ft_arg" 2>/dev/null || echo "$_ft_arg")
			case "$_ft_real" in
			"$PKG_DIR"/* | "$_ft_own"/*) continue ;;
			esac
			echo "$_ft_pid $_ft_arg"
		done
	done
}

case "${APKG_PKG_STATUS:-install}" in
install)
	foreign=$(foreign_tailscaled)
	if [ -n "$foreign" ]; then
		echo "Another Tailscale is already running on this NAS:"
		echo "$foreign"
		echo "Stop and uninstall the other Tailscale app (tailscale-docker or tailscale-native) first."
		exit 1
	fi
	;;
upgrade)
	rm -rf "$BACKUP_DIR"
	mkdir -p "$BACKUP_DIR" || exit 1
	chmod 700 "$BACKUP_DIR"
	if [ -d "$PKG_DIR/var/lib/tailscale" ]; then
		mkdir -p "$BACKUP_DIR/var/lib"
		cp -a "$PKG_DIR/var/lib/tailscale" "$BACKUP_DIR/var/lib/" || exit 1
	fi
	for f in etc/tailscale-adm.conf etc/authkey; do
		if [ -f "$PKG_DIR/$f" ]; then
			mkdir -p "$BACKUP_DIR/etc"
			cp -a "$PKG_DIR/$f" "$BACKUP_DIR/$f" || exit 1
		fi
	done
	echo "Saved Tailscale state and settings to $BACKUP_DIR"
	;;
esac
exit 0
