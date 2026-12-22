#!/usr/bin/env bash
# Install local speech and VoiceMode on the Steam Deck. Run as deck; never needs sudo.
# Everything lives under $HOME, so SteamOS updates leave it alone. Safe to run again.
set -euo pipefail

UV_VERSION=0.14.0
UV_SHA=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9
VOICEMODE_VERSION=9.3.0
ROOT="$HOME/.local/share/decky-voicemode"
BIN="$HOME/.local/bin"
SRC="$(cd "$(dirname "$0")/.." && pwd)/server"
UNIT="$HOME/.config/systemd/user/decky-voicemode-speech.service"
WITH_VOICEMODE=1

for arg in "$@"; do
  case "$arg" in
    --no-voicemode) WITH_VOICEMODE=0 ;;
    *) echo "Usage: $0 [--no-voicemode]" >&2; exit 2 ;;
  esac
done
[[ $EUID -ne 0 ]] || { echo "Run this as deck, not root." >&2; exit 1; }
[[ $(uname -sm) == "Linux x86_64" ]] || { echo "This installs on the Steam Deck." >&2; exit 1; }

export PATH="$BIN:$PATH"
export UV_PYTHON_INSTALL_DIR="$ROOT/python" UV_NO_PROGRESS=1
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
mkdir -p "$ROOT/models" "$BIN" "$(dirname "$UNIT")"
TMP="$(mktemp -d "$ROOT/tmp.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT

# fetch URL DEST SHA256
fetch() {
  if [[ -f $2 ]] && echo "$3  $2" | sha256sum -c --status; then return; fi
  local part
  part="$(mktemp "$TMP/dl.XXXXXX")"
  curl -fsSL --retry 3 -o "$part" "$1"
  echo "$3  $part" | sha256sum -c --status || { echo "Checksum mismatch: $1" >&2; return 1; }
  mkdir -p "$(dirname "$2")"
  chmod 644 "$part"
  mv "$part" "$2"
}

if ! command -v uv >/dev/null; then
  echo "Installing uv $UV_VERSION"
  fetch "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz" "$TMP/uv.tar.gz" "$UV_SHA"
  mkdir "$TMP/uv"
  tar -xzf "$TMP/uv.tar.gz" -C "$TMP/uv" --strip-components=1
  install -m 755 "$TMP/uv/uv" "$TMP/uv/uvx" "$BIN/"
fi

echo "Downloading speech models and packages (about 1.1 GB the first time)"
HF=https://huggingface.co
KOKORO=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1
PIPER=$HF/rhasspy/piper-voices/resolve/97f2183611472245675bc257b5849a85ad0e853e/en/en_US/lessac/medium/en_US-lessac-medium.onnx

whisper() { # NAME REVISION SHA256
  local base="$HF/Systran/faster-whisper-$1/resolve/$2" dir="$ROOT/models/whisper-$1" f
  mkdir -p "$dir"
  for f in config.json tokenizer.json vocabulary.txt; do
    if [[ ! -s $dir/$f ]]; then
      curl -fsSL --retry 3 -o "$TMP/$1-$f" "$base/$f"
      mv "$TMP/$1-$f" "$dir/$f"
    fi
  done
  fetch "$base/model.bin" "$dir/model.bin" "$3"
}
packages() {
  [[ -x $ROOT/venv/bin/python ]] || uv venv -q --python 3.13 "$ROOT/venv"
  uv pip sync -q --python "$ROOT/venv/bin/python" --require-hashes "$SRC/requirements.txt"
}
piper() {
  if [[ ! -s $ROOT/models/piper-lessac.onnx.json ]]; then
    curl -fsSL --retry 3 -o "$TMP/piper.json" "$PIPER.json"
    mv "$TMP/piper.json" "$ROOT/models/piper-lessac.onnx.json"
  fi
  fetch "$PIPER" "$ROOT/models/piper-lessac.onnx" 5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f
}

pids=()
packages & pids+=($!)
whisper base.en 3d3d5dee26484f91867d81cb899cfcf72b96be6c 2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef & pids+=($!)
whisper small.en d1d751a5f8271d482d14ca55d9e2deeebbae577f 62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a & pids+=($!)
piper & pids+=($!)
fetch "$KOKORO/kokoro-v1.0.onnx" "$ROOT/models/kokoro.onnx" beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a & pids+=($!)
fetch "$KOKORO/voices-v1.0.bin" "$ROOT/models/kokoro-voices.bin" bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d & pids+=($!)
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
(( failed == 0 )) || { echo "A download failed. Run this again to continue." >&2; exit 1; }

install -m 644 "$SRC/speech_server.py" "$ROOT/speech_server.py"
cat > "$UNIT" <<UNIT
[Unit]
Description=Local speech for VoiceMode

[Service]
ExecStart=$ROOT/venv/bin/python -I $ROOT/speech_server.py --models $ROOT/models
Restart=on-failure
RestartSec=5
Nice=5
MemoryMax=3G

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable -q decky-voicemode-speech.service
systemctl --user restart decky-voicemode-speech.service

ok=0
for _ in {1..30}; do
  if curl -fs http://127.0.0.1:2022/health >/dev/null && curl -fs http://127.0.0.1:8880/health >/dev/null; then ok=1; break; fi
  sleep 0.5
done
(( ok )) || { journalctl --user -u decky-voicemode-speech -n 20 --no-pager; echo "The speech service did not start." >&2; exit 1; }
echo "Speech service is running."

if (( WITH_VOICEMODE )); then
  echo "Installing VoiceMode $VOICEMODE_VERSION"
  uv tool install -q --python 3.13 "voice-mode==$VOICEMODE_VERSION"
  mkdir -p "$HOME/.voicemode"
  if [[ ! -e $HOME/.voicemode/voicemode.env ]]; then
    cat > "$HOME/.voicemode/voicemode.env" <<ENV
VOICEMODE_STT_BASE_URLS=http://127.0.0.1:2022/v1
VOICEMODE_TTS_BASE_URLS=http://127.0.0.1:8880/v1
VOICEMODE_VOICES=piper_lessac,af_sky
ENV
  fi
  if command -v claude >/dev/null && ! claude mcp get voicemode >/dev/null 2>&1; then
    claude mcp add --scope user voicemode -- "$BIN/voice-mode"
  fi
fi
echo "Done."
