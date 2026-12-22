#!/usr/bin/env bash
# Install or update VoiceMode for Decky on a Steam Deck. Started by install-voicemode.desktop.
set -uo pipefail

BASE="${VOICEMODE_BASE:-https://github.com/pedrocolon93/decky-voicemode/releases/latest/download}"
PLUGINS="$HOME/homebrew/plugins"
NAME=decky-voicemode
ZIP="$HOME/Downloads/$NAME.zip"

finish() { # MESSAGE EXIT_CODE
  printf '\n%s\n\n' "$1"
  read -rp "Press Enter to close this window. " _ </dev/tty 2>/dev/null
  exit "$2"
}

main() {
  echo "VoiceMode for Decky"
  echo
  [[ $EUID -ne 0 ]] || finish "Please run this as the normal user, not with sudo." 1
  [[ -d $PLUGINS ]] || finish "Decky Loader is not installed. Get it from https://decky.xyz, then run this again." 1

  tmp="$(mktemp -d)" || finish "Could not create a temporary folder." 1
  trap 'rm -rf "$tmp"' EXIT
  echo "Downloading"
  curl -fsSL --retry 3 -o "$tmp/$NAME.zip" "$BASE/$NAME.zip" &&
    curl -fsSL --retry 3 -o "$tmp/$NAME.zip.sha256" "$BASE/$NAME.zip.sha256" ||
    finish "The download failed. Check your internet connection and try again." 1
  (cd "$tmp" && sha256sum -c --status "$NAME.zip.sha256") ||
    finish "The download was damaged, so nothing was installed. Please try again." 1
  mkdir "$tmp/new" && bsdtar -xf "$tmp/$NAME.zip" -C "$tmp/new" && [[ -f $tmp/new/$NAME/plugin.json ]] ||
    finish "The download could not be opened, so nothing was installed." 1

  # Decky keeps its plugin folder root-owned, so this needs the password. "NP" means none is set.
  if [[ $(passwd -S 2>/dev/null | awk '{print $2}') == NP ]]; then
    mkdir -p "$HOME/Downloads" && cp "$tmp/$NAME.zip" "$ZIP"
    finish "Your Deck has no password set, so finish in Gaming Mode:
  1. Open Decky's settings and turn on Developer mode under General.
  2. Under Developer, choose Install Plugin from ZIP File.
  3. Pick Downloads/$NAME.zip" 0
  fi
  echo "Enter your Deck's password to install (nothing shows while you type)."
  sudo -v || finish "Without the password, nothing was installed." 1
  # Same ownership Decky sets itself. The old version stays until the new one is copied.
  sudo bash -c '
    set -e
    cd "$1"
    rm -rf "$2.new"
    cp -r "$3" "$2.new"
    chown -R "$4" "$2.new"
    chown root:root "$2.new" "$2.new/plugin.json"
    chmod -R 755 "$2.new"
    rm -rf "$2"
    mv "$2.new" "$2"
    systemctl restart plugin_loader
  ' _ "$PLUGINS" "$NAME" "$tmp/new/$NAME" "$(id -un):$(id -gn)" || finish "The installation did not finish." 1

  finish "VoiceMode is installed.
Go to Gaming Mode, press the ... button, open Decky and choose VoiceMode.
Then choose \"Set up speech and agents\" near the bottom." 0
}

main "$@"
