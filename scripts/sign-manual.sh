#!/usr/bin/env bash
set -euo pipefail

KO_PATH="${1:-./fx706_fan.ko}"
KVER="$(uname -r)"
HASH="$(grep -oP 'CONFIG_MODULE_SIG_HASH="\K[^"]+' "/boot/config-${KVER}" 2>/dev/null || echo sha512)"
SIGN_FILE="/usr/src/linux-headers-${KVER}/scripts/sign-file"
MOK_PRIV="/var/lib/shim-signed/mok/MOK.priv"
MOK_DER="/var/lib/shim-signed/mok/MOK.der"

sudo "${SIGN_FILE}" "${HASH}" "${MOK_PRIV}" "${MOK_DER}" "${KO_PATH}"
modinfo "${KO_PATH}" | grep -E "filename|signer|sig_hashalgo|parm"
