#!/usr/bin/env bash
# Remove what install-voice.sh added. Keeps uv and ~/.voicemode, which other tools may use.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH" XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
systemctl --user disable --now decky-voicemode-speech.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/decky-voicemode-speech.service"
systemctl --user daemon-reload
if command -v claude >/dev/null; then claude mcp remove --scope user voicemode 2>/dev/null || true; fi
if command -v uv >/dev/null; then uv tool uninstall voice-mode 2>/dev/null || true; fi
rm -rf "$HOME/.local/share/decky-voicemode"
echo "Removed. Uninstall the plugin itself from Decky's plugin list."
