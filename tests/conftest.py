import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "py_modules"), str(ROOT / "server")]
# Decky provides this module at runtime.
sys.modules.setdefault("decky", types.ModuleType("decky"))
