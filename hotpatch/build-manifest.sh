#!/bin/bash
# SPDX-FileCopyrightText: 2026 Piotr Krysik
# SPDX-License-Identifier: GPL-3.0-only
# build-manifest.sh - resolve the addresses of one firmware image and build the hotpatch modules for it: the
# output directory is what hotpatch-apply installs (/usr/lib/hotpatch/<name>/).
#
# Usage:
#   build-manifest.sh --split SPLIT_DIR --ref REF.elf --set ftm_common_get_aclr=0xVA [--set NAME=0xVA ...]
#                     --out OUT_DIR [--tools HEXAGON_DIR] [--allow-missing] [-- name]
#
#   SPLIT_DIR   the firmware as the phone loads it: modem.mdt + modem.bNN (the stock image: copied from the phone;
#               a build of our own: what firmware/build.sh leaves in WORKDIR/out/pil)
#   REF.elf     a build of the same SDK with a symbol table, for the byte-signature resolution (one is enough)
#   --set       see resolve_addrs.py: the cave (dead code that takes the thread's entry and the programs' scratch,
#               at least 3 KiB - found by static analysis of the image, README.md), and addresses found in Ghidra
#   --tools     the Hexagon tools directory (default: ../firmware's build unpacks 6.4.06.a under the work directory)
#   -- name     the directory name of the output (default: the last component of OUT_DIR): hotpatch-apply reports it
#               as the firmware's profile
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
HEX=${HEXAGON_TOOLS:-${TMPDIR:-/tmp}/modem-fw-build/hexagon/HEXAGON_Tools/6.4.06.a}  # firmware/build.sh unpacks it there
SPLITS=(); REFS=(); SET=(); OUT=; ALLOW=()
while [ $# -gt 0 ]; do
  case "$1" in
    --split) SPLITS+=("$2"); shift 2 ;;
    --ref) REFS+=("$2"); shift 2 ;;
    --set) SET+=("$2"); shift 2 ;;
    --out) OUT=$2; shift 2 ;;
    --tools) HEX=$2; shift 2 ;;
    --allow-missing) ALLOW+=(--allow-missing); shift ;;
    --) break ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [ ${#SPLITS[@]} -ne 1 ] || [ ${#REFS[@]} -lt 1 ] || [ -z "$OUT" ]; then sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; fi
SPLIT=${SPLITS[0]}
[ -x "$HEX/gnu/bin/hexagon-gcc" ] || { echo "Hexagon tools not found in $HEX (HEXAGON_TOOLS=... or --tools)" >&2; exit 1; }
[ -f "$SPLIT/modem.mdt" ] || { echo "no modem.mdt in $SPLIT" >&2; exit 1; }
ARGS=()
for s in "${SET[@]}"; do ARGS+=(--set "$s"); done
for r in "${REFS[@]}"; do ARGS+=(--ref "$r"); done
mkdir -p "$OUT"
echo "[1/2] resolving the addresses of $SPLIT (reference ${REFS[0]})"
python3 "$HERE/resolve_addrs.py" --tools "$HEX" --target "$SPLIT" "${ARGS[@]}" "${ALLOW[@]}" \
  --out "$OUT/ftm_thread.json"
echo "[2/2] building the hotpatch modules"
python3 "$HERE/build.py" --tools "$HEX" --manifest "$OUT/ftm_thread.json" --out "$OUT"
echo "install directory: $OUT  (hotpatch-apply: /usr/lib/hotpatch/<name>/)"
