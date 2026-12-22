# decky-voicemode

A Steam Deck **Decky Loader** plugin + userland voice bridge that lets you drive **Claude Code** (and optionally Orca) hands-free via **2-way voice (STT + TTS)** directly from SteamOS Gaming Mode using a controller shortcut or Quick Access Menu (`...`), piggybacking on **VoiceMode** (`mbailey/voicemode`) and SteamOS's built-in PipeWire audio stack.

## Goal

- Trigger voice input from anywhere in Steam Deck Gaming Mode via Decky Loader (Quick Access Menu toggle + configurable Steam Input / `SteamClient.Input` push-to-talk controller combo, e.g. back paddles `L4`/`R4` or `L1+R1`).
- Capture audio via PipeWire (`pw-record` / `libportaudio.so.2`), transcribe via local **Whisper** STT (or optional LAN/cloud OpenAI-compatible endpoint such as a paired Mac/GPU box), send to **Claude Code** (`claude` CLI or `voicemode` MCP session), and play spoken responses back via **Kokoro TTS** (or Piper/cloud TTS) over PipeWire (`pw-play` / `paplay`)—without leaving a running game.
- Stay **100% userland under `/home/deck`** (no `steamos-readonly disable`, survives SteamOS A/B updates).

## Target Steam Deck Environment (Verified)

- **Host:** `deck@192.168.68.132` (key-based SSH auth works from this Mac)
- **OS:** SteamOS 3.9.5 (`holo`, immutable rootfs)
- **Decky Loader:** Installed and running (`plugin_loader.service`, plugins live in `/home/deck/homebrew/plugins/`)
- **Already installed on Deck:**
  - `claude` CLI `v2.1.322` (`/home/deck/.local/bin/claude`)
  - PipeWire / PulseAudio / ALSA tools: `/usr/bin/pw-record`, `/usr/bin/arecord`, `/usr/bin/pw-play`, `/usr/bin/paplay`
  - Internal mic source: `alsa_loopback_device.alsa_input.pci-0000_04_00.5-platform-nau8821-max.HiFi__Internal_Mic__source`
  - Shared libs: `libportaudio.so.2`, `libvulkan_radeon.so`, `libvulkan.so.1`
  - Input/UI: `/dev/uinput`, `/usr/bin/xdotool`
  - Apps: `/home/deck/Applications/Orca.AppImage`
- **Not yet installed on Deck (install in userland under `/home/deck`):** `uv`, `voicemode` (`mbailey/voicemode`), local Whisper/Kokoro services (or optional LAN endpoint configuration).

## Planned Architecture

1. **Voice Backend (Option 1 — VoiceMode / OpenAI-compatible local or LAN STT+TTS):**
   - Install `uv` + `voicemode` (`mbailey/voicemode`) under `/home/deck` on the Steam Deck, configuring local Whisper STT (`:2022/v1`) and Kokoro TTS (`:8880/v1`)—with settings in the Decky UI to point to either local on-Deck endpoints, LAN endpoints (Mac/GPU host), or cloud APIs.
   - Register `voicemode` MCP with Claude Code (`claude mcp add --scope user voicemode -- uvx --refresh voice-mode`) and support driving persistent Claude Code sessions (e.g. via `claude -p --resume` / `tmux` / `voicemode`).
2. **Decky Loader Plugin (`decky-voicemode`):**
   - **Frontend (React / `@decky/ui`):** Quick Access Menu controls (Push-to-Talk / Toggle Listen, active Claude session/working directory selector, transcript & response history preview, STT/TTS endpoint settings, controller combo binding via `SteamClient.Input`).
   - **Backend (Python Decky `main.py`):** Captures mic audio via PipeWire (`pw-record` running as user `deck` with `XDG_RUNTIME_DIR=/run/user/1000`), calls STT endpoint, dispatches prompt to Claude Code session, synthesizes/streams TTS reply back via `pw-play`, and pushes live state updates to the Decky UI.
3. **Deployment & Testing on Steam Deck:**
   - Build Decky plugin bundle (`dist/index.js`, `main.py`, `plugin.json`, `package.json`) on this Mac and deploy/test over SSH against `deck@192.168.68.132`.
