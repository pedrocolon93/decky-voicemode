"""Environment for child processes.

Decky Loader is a PyInstaller binary: its LD_LIBRARY_PATH points at bundled libraries
that break system programs, so it has to be undone before spawning anything.
"""
import os


def child_env() -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("DECKY_", "PYTHON", "_PYI", "_MEI"))
    }
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    env.pop("LD_LIBRARY_PATH", None)
    if original:
        env["LD_LIBRARY_PATH"] = original
    runtime = env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
    local_bin = os.path.expanduser("~/.local/bin")
    path = env.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
    if local_bin not in path.split(":"):
        path = f"{local_bin}:{path}"
    env["PATH"] = path
    return env
