#!/usr/bin/env bash
# Copy the plugin to a Steam Deck, and optionally set up local speech there.
#   scripts/deploy.sh deck@HOST            copy the ZIP to ~/Downloads (no sudo)
#   scripts/deploy.sh deck@HOST --voice    also install local speech and VoiceMode (no sudo)
#   scripts/deploy.sh deck@HOST --agents   also install Codex and OpenCode (no sudo)
#   scripts/deploy.sh deck@HOST --sudo     install the plugin directly; asks for the Deck's sudo password
set -euo pipefail
cd "$(dirname "$0")/.."
host="${1:?Usage: scripts/deploy.sh deck@HOST [--voice] [--agents] [--sudo]}"
shift
voice=0 agents=0 direct=0
for arg in "$@"; do
  case "$arg" in
    --voice) voice=1 ;;
    --agents) agents=1 ;;
    --sudo) direct=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done
scripts/package.sh
if (( voice || agents )); then
  ssh "$host" 'mkdir -p ~/.cache/decky-voicemode-setup'
  scp -q -r out/decky-voicemode/server out/decky-voicemode/scripts "$host:.cache/decky-voicemode-setup/"
  if (( voice )); then ssh "$host" 'bash ~/.cache/decky-voicemode-setup/scripts/install-voice.sh'; fi
  if (( agents )); then ssh "$host" 'bash ~/.cache/decky-voicemode-setup/scripts/install-agents.sh'; fi
fi
scp -q out/decky-voicemode.zip "$host:Downloads/decky-voicemode.zip"
if (( direct )); then
  ssh -t "$host" 'sudo bash -c "
    set -e
    rm -rf /home/deck/homebrew/plugins/decky-voicemode
    bsdtar -xf /home/deck/Downloads/decky-voicemode.zip -C /home/deck/homebrew/plugins
    chown -R deck:deck /home/deck/homebrew/plugins/decky-voicemode
    systemctl restart plugin_loader"'
  echo "Installed. Decky has restarted."
else
  echo "Copied to ~/Downloads. On the Deck: Decky > Settings > General > Developer mode on,"
  echo "then Developer > Install Plugin from ZIP File > decky-voicemode.zip"
fi
