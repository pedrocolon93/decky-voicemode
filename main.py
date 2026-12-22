"""Decky backend for VoiceMode."""
import asyncio
import os
from typing import Any

import decky  # type: ignore

from voicebridge import agents, speech
from voicebridge.approvals import AdminServer
from voicebridge.buttons import BUTTONS, ComboMatcher, DeckController, valid_combo
from voicebridge.config import Config
from voicebridge.engine import Engine
from voicebridge.env import child_env
from voicebridge.setup import Setup, status

LEARN_SECONDS = 10


class Plugin:
    async def _main(self) -> None:
        self.tasks: set[asyncio.Task] = set()
        self.steam_pressed: set[str] = set()
        self.learn_timer: asyncio.TimerHandle | None = None
        self.config = Config(os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "settings.json"))
        for warning in self.config.load():
            decky.logger.warning(warning)
        self.engine = Engine(self.config, decky.emit, decky.logger)
        self.admin = AdminServer(
            os.path.join(child_env()["XDG_RUNTIME_DIR"], "decky-voicemode.sock"),
            self.engine.approvals, self.engine.admin_asker, decky.logger)
        try:
            await self.admin.start()
        except OSError as e:
            decky.logger.warning("Admin commands are not available: %s", e)
        self.setup = Setup(
            os.path.join(decky.DECKY_PLUGIN_DIR, "scripts"), lambda state: decky.emit("voicemode_setup", state))
        self.matcher = ComboMatcher(self._pressed, self._released)
        self.controller = DeckController(self.matcher.update, decky.logger)
        self._apply_input()
        decky.logger.info("VoiceMode ready")

    async def _unload(self) -> None:
        self.controller.stop()
        await self.setup.cancel()
        await self.engine.close()
        await self.admin.close()
        for task in list(self.tasks):
            task.cancel()

    # Input

    def _spawn(self, work) -> None:
        task = asyncio.create_task(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def _pressed(self) -> None:
        if self.config["trigger_mode"] == "toggle":
            self._spawn(self.engine.toggle())
        else:
            self._spawn(self._hold())

    async def _hold(self) -> None:
        await self.engine.start(hands_free=False)
        # The buttons may have been released while an earlier turn was being interrupted.
        if not self.matcher.active:
            self.engine.stop()

    def _released(self) -> None:
        if self.config["trigger_mode"] == "hold":
            self.engine.stop()

    def _apply_input(self) -> None:
        self.steam_pressed.clear()
        self.matcher.set_combo(self.config["combo"] if self.config["combo_enabled"] else [])
        if self.config["combo_source"] == "deck":
            self.controller.start()
        else:
            self.controller.stop()

    async def steam_button(self, name: str, pressed: bool) -> None:
        """Button events forwarded by the frontend when Steam is the combo source."""
        if self.config["combo_source"] != "steam" or name not in BUTTONS:
            return
        (self.steam_pressed.add if pressed else self.steam_pressed.discard)(name)
        self.matcher.update(frozenset(self.steam_pressed))

    async def learn_combo(self) -> None:
        def finish(combo: list[str]) -> None:
            self.matcher.learn(None)
            if self.learn_timer:
                self.learn_timer.cancel()
                self.learn_timer = None
            error = ""
            if not combo:
                error = "No buttons pressed"
            elif not valid_combo(combo):
                error = "Use two or more buttons, or a single back button"
            else:
                self.config.update({"combo": combo})
                self._apply_input()
            self._spawn(decky.emit("voicemode_learned", self.config["combo"], error))

        if self.learn_timer:
            self.learn_timer.cancel()
        self.matcher.learn(finish)
        self.learn_timer = asyncio.get_running_loop().call_later(LEARN_SECONDS, finish, [])

    # Called by the frontend

    async def get_state(self) -> dict[str, Any]:
        return {"config": self.config.public(), "state": self.engine.snapshot()}

    async def set_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        self.config.update(patch)
        if patch.keys() & {"combo", "combo_enabled", "combo_source", "trigger_mode"}:
            self._apply_input()
        if patch.keys() & {"cwd", "target"}:
            await self.engine.notify()
        return self.config.public()

    async def toggle(self) -> None:
        await self.engine.toggle()

    async def cancel(self) -> None:
        await self.engine.cancel()

    async def answer_approval(self, question: int, allow: bool, password: str = "") -> None:
        self.engine.approvals.answer(question, allow, password)

    async def new_session(self) -> None:
        await self.engine.cancel()
        if self.config["target"] in agents.AGENTS:
            self.config.set_session(self.config["target"], self.config.cwd, None)
        self.engine.history.clear()
        await self.engine.notify()

    async def list_options(self, kind: str) -> list[dict[str, str]]:
        """Choices for a dropdown: an agent's models, or a speech service's models or voices."""
        if kind in agents.AGENTS:
            return await agents.AGENTS[kind].models()
        if kind == "voices" and self.config["tts_provider"] == "local":
            return speech.local_voices()
        if kind == "voices":
            names = await speech.list_voices(self.config.tts())
        else:
            names = await speech.list_models(self.config.stt() if kind == "stt" else self.config.tts(), kind)
        return [{"id": n, "label": n} for n in names]

    async def test_voice(self) -> None:
        if not self.engine.busy:
            await self.engine.say("Hi, this is how I sound.")

    async def setup_status(self) -> dict[str, Any]:
        return {"parts": await status(), "progress": self.setup.state}

    async def setup_install(self, step: str) -> None:
        self.setup.install(step)

    async def setup_sign_in_codex(self) -> None:
        self.setup.sign_in_codex()

    async def setup_cancel(self) -> None:
        await self.setup.cancel()

    async def check(self) -> dict[str, str]:
        """Problems by area; an empty string means that area is fine."""
        async def endpoint(get) -> str | None:
            try:
                return await speech.check(get())
            except ValueError as e:
                return str(e)

        async def agent_problem() -> str | None:
            agent = agents.AGENTS.get(self.config["target"])
            return await agent.check() if agent else None

        agent, stt, tts = await asyncio.gather(
            agent_problem(), endpoint(self.config.stt), endpoint(self.config.tts))
        controller = None
        if self.config["combo_source"] == "deck" and not self.controller.connected:
            controller = "The Deck's built-in controls were not found"
        return {"agent": agent or "", "stt": stt or "", "tts": tts or "", "controller": controller or ""}
