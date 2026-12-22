# Design

Voice control for Claude Code from Gaming Mode, all in userland.

## Facts checked on the Deck (2026-12-21)

| Finding | Consequence |
|---|---|
| Decky Loader v4.0.0; plugins run as `deck` unless flagged `root` | No root flag needed; PipeWire works directly |
| `~/homebrew/plugins` is root-owned | Install with Decky's "Install plugin from ZIP" (no sudo) |
| `SteamClient.Input.RegisterForControllerStateChanges` no longer exists | Combo detection reads the Deck's HID reports; `RegisterForControllerInputMessages` is the alternative source |
| `/dev/hidraw*` (28DE:1205) is readable by `deck` | Works without Steam's JS API or root |
| No compiler or cmake | VoiceMode's own Whisper installer (source build) cannot run; prebuilt wheels are used instead |
| `pw-record -` writes a `.snd` header | Always pass `--raw` |
| `/usr/bin/orca` is the GNOME screen reader | The Orca CLI path must be set explicitly |

## Approaches

1. **Plugin owns the turn (chosen).** Record, transcribe, run `claude -p --resume`, speak.
   Deterministic, cancellable, and nothing stays in memory between turns.
2. **VoiceMode MCP `converse` drives the turn.** Claude decides when to listen, so
   push-to-talk cannot work. VoiceMode is still installed for terminal sessions and
   shares the same speech endpoints.
3. **Long-lived `claude` process.** Saves a little start-up time per turn, but holds memory
   while a game runs and needs recovery after suspend.

## Flow

    combo / QAM -> pw-record -> STT endpoint -> agent CLI (JSON events) -> TTS endpoint -> pw-play
                                             \-> dictation (Steam keyboard text)
                                             \-> Orca terminal (send only)

States: `idle, recording, transcribing, thinking, speaking`. Pressing the trigger while
busy interrupts the current turn. Replies are spoken sentence by sentence as they stream.

## Agents

Each agent is a command that reads the prompt on stdin and prints JSON events (`agents.py`). Sessions are
stored per agent and folder.

| | Permission levels come from | If the rules are not applied |
|---|---|---|
| Claude Code | `--permission-mode`, allowed tools | Prompts are denied |
| Codex | Its sandbox (read-only, workspace-write) | The sandbox is a required flag |
| OpenCode | An injected `voicemode` agent, starting from deny | It exits: agent not found |

OpenCode allows everything by default and normally uses a shared background server, which would not see
the injected rules, so it is always run with `--standalone`.

## Speech

`server/speech_server.py` is a small OpenAI-compatible server (faster-whisper, Kokoro, Piper)
listening on 127.0.0.1:2022 (STT) and :8880 (TTS), VoiceMode's default ports. Models load on
demand and unload when idle, to give memory back to games. STT and TTS are each set
independently to local, LAN or cloud.

## Setup from the panel

`setup.py` runs the same install scripts that are used over SSH, one step at a time. The scripts are quiet
while downloading, so progress is estimated from how much their folders have grown. Codex sign-in uses its
device code, which can be entered on a phone. Claude Code's sign-in needs a code pasted back into a
terminal, so it stays in Desktop Mode.

## Safety

- Voice input is error-prone, so the default permission level only allows reading and searching. "Edit files" and "Full access" are explicit choices.
- Nobody can answer a permission prompt, so anything that would prompt is denied.
- The API key is stored in a 0600 file, never returned to the UI, and only sent to the cloud
  endpoint, which must use HTTPS. Redirects are refused.
- Audio is held in memory and never written to disk by the plugin.
