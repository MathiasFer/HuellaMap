#!/usr/bin/env bash
# Publish a prevalidated Reports identity to the authenticated EFS pilot mount.
set -euo pipefail
umask 077

mount=/mnt/hm36-cert-issuer
identity="${1:?provide the locally validated PKCS12 file}"
if [[ ! -s "$identity" || -L "$identity" ]]; then
  echo "Missing regular certificate bundle." >&2
  exit 1
fi
if ! mountpoint -q "$mount" || [[ "$(findmnt -n -o FSTYPE --target "$mount")" != nfs4 ]]; then
  echo "The authenticated certificate share must be mounted." >&2
  exit 1
fi
pending="$(mktemp "$mount/.identity.XXXXXXXX")"
trap 'rm -f -- "$pending"' EXIT
install -m 0400 -- "$identity" "$pending"
sync -f "$pending"
mv -fT -- "$pending" "$mount/client.p12"
trap - EXIT
echo "Client identity published atomically."
