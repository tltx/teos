#!/bin/sh
# Build TEOS.PCE on Linux or macOS (build.cmd is the Windows original).
#
# Needs PCEAS, the assembler from HuC (https://github.com/jbrandwood/huc).
# The release was built with HuC at commit 0230c17:
#
#   git clone https://github.com/jbrandwood/huc && cd huc
#   git checkout 0230c17 && make -C src/mkit/as
#
# then put src/mkit/as/pceas on your PATH, or set PCEAS=/path/to/pceas.
set -e
cd "$(dirname "$0")"
PCE_INCLUDE="$PWD" "${PCEAS:-pceas}" -raw -m -l 2 -S teos.s
mv teos.pce TEOS.PCE
echo "built TEOS.PCE"
md5sum TEOS.PCE 2>/dev/null || md5 TEOS.PCE
