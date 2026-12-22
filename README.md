# decky-voicemode

Talk to Claude Code, Codex or OpenCode from Steam Deck Gaming Mode. Hold two back buttons, speak, let go, and hear
the answer without leaving your game.

It's a fantastic way to control the Deck itself, too: with full access turned on, the agent can run
commands, change settings and manage files while you play.

![Animation: hold the L4 and R4 back buttons, ask how much space is left, and Claude wakes up on screen and answers.](docs/demo.gif)

[![Install on Steam Deck](https://img.shields.io/badge/Install%20on%20Steam%20Deck-download-1A9FFF?style=for-the-badge&logo=steamdeck&logoColor=white)](https://github.com/pedrocolon93/decky-voicemode/releases/latest/download/install-voicemode.desktop)

**Easy install:** on your Deck, in Desktop Mode, download the installer above and double-click it. You need
[Decky Loader](https://decky.xyz) first. [Other ways to install](#install)

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/pedrocolon93)

- **Trigger:** a button shortcut (default L4 + R4) or Talk in the Quick Access Menu.
- **Speech:** on the Deck, on another computer on your network, or in the cloud. Listening and
  speaking are set separately.
- **Agents:** Claude Code, Codex and OpenCode. Each keeps one ongoing conversation per folder and is
  read-only unless you allow more. Answers are a sentence or two, since you hear them.
- **You approve admin commands:** a pop-up shows the exact command and asks for your password.
- **Other targets:** dictate into the focused text field, or send text to an Orca terminal.
- **No system changes:** everything lives under `/home/deck`. Only the double-click installer asks for
  your password, because Decky protects its plugin folder.

## Install

You need [Decky Loader](https://decky.xyz) first. Pick one:

- **Desktop Mode:** [download the installer](https://github.com/pedrocolon93/decky-voicemode/releases/latest/download/install-voicemode.desktop),
  double-click it and enter your Deck's password. Run it again to update.
- **Gaming Mode, no password:** turn on Developer mode in Decky's settings under General. Then, under
  Developer, paste this into Install Plugin from URL:

      https://github.com/pedrocolon93/decky-voicemode/releases/latest/download/decky-voicemode.zip

Then set it up:

1. Open VoiceMode in the Quick Access Menu and choose **Set up speech and agents**, near the bottom.
   Install speech and at least one agent. None of it needs the sudo password.
2. Sign in. Codex shows a code to enter on your phone. For Claude Code, open Konsole in Desktop Mode,
   run `claude` and follow the prompts. OpenCode has free models that need no account.

### From a computer

To build it yourself, with Node, pnpm and SSH access to the Deck:

    pnpm install
    scripts/deploy.sh deck@DECK_ADDRESS

This copies a ZIP to the Deck's Downloads folder for Decky's Install Plugin from ZIP File. Add `--voice` for speech and
[VoiceMode](https://github.com/mbailey/voicemode) for terminal sessions, and `--agents` for Codex and
OpenCode. `--sudo` installs the plugin directly, asks for the Deck's sudo password and restarts Decky.

## Use

| | |
|---|---|
| Hold the shortcut | Records until you let go |
| Talk in the menu, or "Press to start and stop" | Records until you pause or press again |
| Press while it is working or speaking | Interrupts, and listens again |

A small notification stays in the corner from when you start talking until the reply ends, showing what
the agent is doing. Steam holds other notifications back until then. To turn it off, use **Show progress over games**.

Game sound from the speakers can stop the pause from being noticed. Holding the shortcut avoids that.

### Choosing a model

The model list comes from the agent itself, so it shows what your account can use. Claude Code cannot
list models, so its names (Fable, Opus, Sonnet, Haiku) each mean the latest version. OpenCode's free
models are run by other companies, which receive what you say and the files the agent reads.

### What the agent can do

Speech recognition makes mistakes, so an agent starts out only able to look. The level is set
separately for each agent.

| Setting | Allows |
|---|---|
| Read files and search (default) | Reading, searching files and the web |
| Ask me for anything else (Claude only) | Reading and searching freely. For anything else, a pop-up shows what it wants to do |
| Also edit files | Reading and searching, plus changing files in the chosen folder |
| Do anything | Every command, plus connected accounts such as email, without asking. Admin commands still ask |

Below "Do anything", Codex can still run commands, inside a sandbox that blocks changes outside what the
level allows. There it also ignores `~/.codex/config.toml`, including any MCP servers there.

The starting folder is `~/voicemode`, which is empty. Choose a project folder to work on it.

### Admin commands

At "Ask me for anything else" and "Do anything", say something like "restart Bluetooth". The agent
says it needs your OK, and a pop-up shows the exact command. Enter your Deck's password to allow it once.

- The password goes straight to `sudo` for that command. It is not saved, and the agent is not given it.
- If you don't answer within two minutes, or you interrupt, the answer is no.
- If a game covers the pop-up, open VoiceMode in the Quick Access Menu and choose **Review and answer**.
- An approved command runs to the end, even if you interrupt the agent.
- System updates can undo changes to SteamOS itself, such as packages installed with `pacman`.

### Voices

Choose one under Speech; it plays a sample. On the Deck there are 28 natural Kokoro voices, and Lessac,
which starts speaking soonest.

### Speech on another computer

Any server with OpenAI's `/v1/audio/transcriptions` and `/v1/audio/speech` works. It must return
24 kHz mono 16-bit audio for `response_format: pcm`, as OpenAI and Kokoro-FastAPI do. The server
must listen on the network, not only on `127.0.0.1`.

## Develop

    pnpm run typecheck && pnpm run build
    pnpm test                      # needs pytest
    scripts/package.sh             # out/decky-voicemode.zip
    scripts/check_speech.py        # speech round trip against a running server

| Path | |
|---|---|
| `src/` | Quick Access Menu panel |
| `main.py`, `py_modules/voicebridge/` | Backend; standard library only |
| `server/` | Local speech server and its locked dependencies |
| `scripts/` | Packaging, deployment, Deck setup and removal |
| `installer/` | Double-click installer, published with each release |
| `docs/design.md` | Decisions, and what was checked on the Deck |

Logs on the Deck: `~/homebrew/logs/decky-voicemode/` and
`journalctl --user -u decky-voicemode-speech`. Neither contains what you say.

To release a version, set it in `package.json` and push a matching tag, such as `v0.2.0`.

To remove the speech setup, run `scripts/uninstall-voice.sh` on the Deck. Remove the plugin from
Decky's plugin list.

## Credits

The idea is [Pedro Colon](https://github.com/pedrocolon93)'s. The code, tests and documentation were
written by an AI agent, Claude, working with Pedro in Claude Code. For that reason, and because it is
built around AI agents, this plugin does not qualify for the official Decky store.

If you enjoy it, you can [buy Pedro a coffee](https://buymeacoffee.com/pedrocolon93).

## License

[MIT](LICENSE). Speech models, speech packages and agents are downloaded during setup rather than
included here, and have their own licenses.
