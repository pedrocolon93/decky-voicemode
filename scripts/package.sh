#!/usr/bin/env bash
# Build out/decky-voicemode.zip, ready for Decky's "Install plugin from ZIP".
set -euo pipefail
cd "$(dirname "$0")/.."
pnpm run build
rm -rf out
stage=out/decky-voicemode
mkdir -p "$stage/dist" "$stage/py_modules" "$stage/server" "$stage/scripts"
cp plugin.json package.json main.py README.md LICENSE "$stage/"
cp dist/index.js "$stage/dist/"
mkdir "$stage/py_modules/voicebridge"
cp py_modules/voicebridge/*.py "$stage/py_modules/voicebridge/"
cp server/speech_server.py server/requirements.txt "$stage/server/"
cp scripts/install-voice.sh scripts/uninstall-voice.sh scripts/install-agents.sh scripts/voicemode-admin "$stage/scripts/"
(cd out && zip -qr -X decky-voicemode.zip decky-voicemode)
echo "Built out/decky-voicemode.zip"
