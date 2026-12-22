"""Validated settings, stored as JSON readable only by the user."""
import json
import os
from typing import Any
from urllib.parse import urlsplit

from .buttons import BUTTONS, valid_combo

DEFAULTS: dict[str, Any] = {
    "target": "claude",
    "trigger_mode": "hold",
    "combo_enabled": True,
    "combo_source": "deck",
    "combo": ["L4", "R4"],
    "cwd": "~/voicemode",
    # Access is granted per agent: trusting one does not extend to the others.
    "claude_permission": "read",
    "codex_permission": "read",
    "opencode_permission": "read",
    "claude_model": "",
    "codex_model": "",
    "opencode_model": "",
    "speak": True,
    "cues": True,
    "indicator": True,
    "silence_seconds": 1.5,
    "max_seconds": 120,
    "stt_provider": "local",
    "stt_local_model": "base.en",
    "stt_lan_url": "",
    "stt_cloud_url": "https://api.openai.com/v1",
    "stt_remote_model": "whisper-1",
    "tts_provider": "local",
    "tts_local_voice": "piper_lessac",
    "tts_lan_url": "",
    "tts_cloud_url": "https://api.openai.com/v1",
    "tts_remote_model": "tts-1",
    "tts_remote_voice": "alloy",
    "cloud_api_key": "",
    "orca_cli": "",
    "orca_terminal": "",
}

CHOICES = {
    "target": {"claude", "codex", "opencode", "dictation", "orca"},
    "trigger_mode": {"hold", "toggle"},
    "combo_source": {"deck", "steam"},
    "claude_permission": {"read", "ask", "edit", "full"},
    "codex_permission": {"read", "edit", "full"},
    "opencode_permission": {"read", "edit", "full"},
    "stt_provider": {"local", "lan", "cloud"},
    "tts_provider": {"local", "lan", "cloud"},
}
RANGES = {"silence_seconds": (0.5, 10), "max_seconds": (5, 600)}
SECRET = "cloud_api_key"

LOCAL_STT_URL = "http://127.0.0.1:2022/v1"
LOCAL_TTS_URL = "http://127.0.0.1:8880/v1"


def _check(key: str, value: Any) -> Any:
    if key not in DEFAULTS:
        raise ValueError(f"Unknown setting: {key}")
    default = DEFAULTS[key]
    if key == "combo":
        if not isinstance(value, list) or not valid_combo(value):
            raise ValueError("Use two or more buttons, or a single back button")
        return [b for b in BUTTONS if b in value]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be on or off")
        return value
    if isinstance(default, (int, float)):
        low, high = RANGES[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}")
        return value
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    value = value.strip()
    if key in CHOICES and value not in CHOICES[key]:
        raise ValueError(f"{value!r} is not valid for {key}")
    if key.endswith("_url") and value:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Enter a full address such as http://192.168.1.20:8880/v1")
        if "_cloud_" in key and parts.scheme != "https":
            raise ValueError("Cloud addresses must use https, so your API key stays private")
        value = value.rstrip("/")
    return value


class Config:
    def __init__(self, path: str):
        self.path = path
        self.values = dict(DEFAULTS)
        # Session id per agent and folder, keyed "agent:/folder".
        self.sessions: dict[str, str] = {}

    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    @property
    def cwd(self) -> str:
        return os.path.realpath(os.path.expanduser(self["cwd"] or "~/voicemode"))

    def load(self) -> list[str]:
        """Load from disk. Bad entries fall back to defaults and are returned as warnings."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            settings = data.get("settings", {})
            sessions = data.get("sessions", {})
            items = list(settings.items())
        except FileNotFoundError:
            return []
        except (OSError, ValueError, AttributeError) as e:
            return [f"Could not read settings: {e}"]
        # Version 0.1 only had Claude.
        items = [(f"claude_{k}" if k in ("model", "permission") else k, v) for k, v in items]
        warnings = []
        for key, value in items:
            try:
                self.values[key] = _check(key, value)
            except ValueError as e:
                warnings.append(str(e))
        if isinstance(sessions, dict):
            self.sessions = {
                (f"claude:{k}" if k.startswith("/") else k): str(v) for k, v in sessions.items()
            }
        return warnings

    def update(self, patch: dict[str, Any]) -> None:
        checked = {k: _check(k, v) for k, v in patch.items()}
        self.values.update(checked)
        self.save()

    def session(self, agent: str) -> str | None:
        return self.sessions.get(f"{agent}:{self.cwd}")

    def set_session(self, agent: str, cwd: str, session_id: str | None) -> None:
        key = f"{agent}:{cwd}"
        if self.sessions.get(key) == session_id:
            return
        if session_id:
            self.sessions[key] = session_id
        else:
            self.sessions.pop(key, None)
        self.save()

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"settings": self.values, "sessions": self.sessions}, f, indent=2)
        os.replace(tmp, self.path)

    def public(self) -> dict[str, Any]:
        """Settings for the UI, with the API key replaced by whether one is set."""
        out = {k: v for k, v in self.values.items() if k != SECRET}
        out["has_api_key"] = bool(self.values[SECRET])
        return out

    def _endpoint(self, kind: str) -> tuple[str, str]:
        provider = self[f"{kind}_provider"]
        if provider == "local":
            return (LOCAL_STT_URL if kind == "stt" else LOCAL_TTS_URL), ""
        url = self[f"{kind}_{provider}_url"]
        if not url:
            raise ValueError(f"Set the {provider} address for {kind.upper()} first")
        return url, self[SECRET] if provider == "cloud" else ""

    def stt(self) -> dict[str, str]:
        url, key = self._endpoint("stt")
        local = self["stt_provider"] == "local"
        return {"url": url, "key": key, "model": self["stt_local_model" if local else "stt_remote_model"]}

    def tts(self) -> dict[str, str]:
        url, key = self._endpoint("tts")
        local = self["tts_provider"] == "local"
        return {
            "url": url,
            "key": key,
            "model": "tts-1" if local else self["tts_remote_model"],
            "voice": self["tts_local_voice" if local else "tts_remote_voice"],
        }
