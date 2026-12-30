#!/bin/sh
# Cross-builds the Windows installer on Linux without Wine.
set -e
cd "$(dirname "$0")"
rm -rf dist
npx electron-builder --win dir --x64
NSISDIR=${NSISDIR:-$(dirname "$(dirname "$(find "$HOME/.cache/electron-builder" -path "*linux/makensis" | head -1)")")}
export NSISDIR
"$NSISDIR/linux/makensis" -V2 installer.nsi
