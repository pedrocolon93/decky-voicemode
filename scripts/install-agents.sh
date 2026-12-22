#!/usr/bin/env bash
# Install Claude Code, Codex and OpenCode on the Steam Deck. Run as deck; never needs sudo.
# Leaves alone any copy that is already installed. Usage: install-agents.sh [claude] [codex] [opencode]
set -euo pipefail

CODEX_VERSION=0.179.0
CODEX_SHA=415bdd1152999b6d54c36986fb8f0b6fcf0ed6dfd1fdeab6f3137273cf1eb3cf
OPENCODE_VERSION=2.6.6
OPENCODE_SHA=66c939505a2f03124afbe472501be419ab12c41458563ae09932c8bc6aa5072e
BIN="$HOME/.local/bin"
ROOT="$HOME/.local/share/decky-voicemode-agents"
CACHE="$HOME/.cache/decky-voicemode-setup/dl"

[[ $EUID -ne 0 ]] || { echo "Run this as deck, not root." >&2; exit 1; }
[[ $(uname -sm) == "Linux x86_64" ]] || { echo "This installs on the Steam Deck." >&2; exit 1; }
export PATH="$BIN:$PATH"
mkdir -p "$BIN" "$ROOT" "$CACHE"

# add NAME URL SHA256 PATH_TO_PROGRAM
add() {
  if command -v "$1" >/dev/null; then echo "$1 is already installed"; return; fi
  local archive="$CACHE/$1.tgz" stage
  if ! echo "$3  $archive" | sha256sum -c --status 2>/dev/null; then
    echo "Downloading $1"
    curl -fsSL --retry 3 -o "$archive" "$2"
    echo "$3  $archive" | sha256sum -c --status || { echo "Checksum mismatch: $1" >&2; return 1; }
  fi
  echo "Unpacking $1"
  stage="$(mktemp -d "$ROOT/tmp.XXXXXX")"
  tar -xzf "$archive" -C "$stage" --no-same-owner
  chmod 755 "$stage"
  rm -rf "${ROOT:?}/$1"
  mv "$stage" "$ROOT/$1"
  ln -s "$ROOT/$1/$4" "$BIN/$1"
  rm -f "$archive"
  echo "Installed $("$BIN/$1" --version)"
}

# Claude Code's own installer checks its download and keeps it up to date.
add_claude() {
  if command -v claude >/dev/null; then echo "claude is already installed"; return; fi
  echo "Installing Claude Code"
  local installer="$CACHE/claude-install.sh"
  curl -fsSL --retry 3 -o "$installer" https://claude.ai/install.sh
  bash "$installer"
  rm -f "$installer"
  [[ -x $BIN/claude ]] || { echo "Claude Code did not install" >&2; return 1; }
}

(( $# )) || set -- codex opencode
for agent in "$@"; do
  case "$agent" in
    claude) add_claude ;;
    codex) add codex "https://github.com/openai/codex/releases/download/rust-v$CODEX_VERSION/codex-package-x86_64-unknown-linux-musl.tar.gz" "$CODEX_SHA" bin/codex ;;
    opencode) add opencode "https://github.com/anomalyco/opencode/releases/download/v$OPENCODE_VERSION/opencode-linux-x64.tar.gz" "$OPENCODE_SHA" opencode ;;
    *) echo "Unknown agent: $agent" >&2; exit 2 ;;
  esac
done
