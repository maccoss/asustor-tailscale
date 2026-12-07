#!/bin/sh
# ADM runs this at boot ("start"), at shutdown ("stop") and when the app is
# enabled or disabled in App Central. The real work is in bin/tailscale-adm,
# which is also on the PATH for use over SSH.
PKG_DIR=${APKG_PKG_DIR:-/usr/local/AppCentral/tailscale-adm}
exec "$PKG_DIR/bin/tailscale-adm" "$@"
