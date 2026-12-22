"""Controller buttons: Steam Deck HID decoding and combo matching."""
import asyncio
import glob
import logging
import os
from typing import Callable, Iterable

# Bit positions in the 64-bit little-endian button field at byte 8 of the Deck's input report.
BUTTONS = {
    "L4": 41, "R4": 42, "L5": 15, "R5": 16,
    "L1": 3, "R1": 2, "L2": 1, "R2": 0,
    "L3": 22, "R3": 26,
    "A": 7, "B": 5, "X": 6, "Y": 4,
    "Up": 8, "Down": 11, "Left": 10, "Right": 9,
    "View": 12, "Menu": 14, "Steam": 13, "QAM": 50,
}
BACK_BUTTONS = {"L4", "R4", "L5", "R5"}
REPORT_HEADER = b"\x01\x00\x09"
DECK_HID_ID = "000028DE:00001205"


def valid_combo(combo: Iterable[str]) -> bool:
    names = set(combo)
    if not names or not names <= BUTTONS.keys():
        return False
    return len(names) > 1 or names <= BACK_BUTTONS


def decode_report(report: bytes) -> frozenset[str] | None:
    """Return pressed buttons, or None if this is not an input report."""
    if len(report) < 16 or report[:3] != REPORT_HEADER:
        return None
    bits = int.from_bytes(report[8:16], "little")
    return frozenset(name for name, bit in BUTTONS.items() if bits >> bit & 1)


class ComboMatcher:
    """Turns button state into press and release events for one combo, or learns a new one."""

    def __init__(self, on_press: Callable[[], None], on_release: Callable[[], None]):
        self.combo: frozenset[str] = frozenset()
        self.active = False
        self._on_press = on_press
        self._on_release = on_release
        self._learning: Callable[[list[str]], None] | None = None
        self._learned: set[str] = set()

    def set_combo(self, combo: Iterable[str]) -> None:
        self.combo = frozenset(combo)
        self.release()

    def release(self) -> None:
        if self.active:
            self.active = False
            self._on_release()

    def learn(self, callback: Callable[[list[str]], None] | None) -> None:
        self.release()
        self._learning = callback
        self._learned = set()

    def update(self, pressed: frozenset[str]) -> None:
        if self._learning:
            self._learned |= pressed
            if self._learned and not pressed:
                callback, self._learning = self._learning, None
                callback([b for b in BUTTONS if b in self._learned])
            return
        matched = bool(self.combo) and self.combo <= pressed
        if matched and not self.active:
            self.active = True
            self._on_press()
        elif not matched:
            self.release()


def find_deck_devices(sysfs: str = "/sys/class/hidraw") -> list[str]:
    found = []
    for uevent in sorted(glob.glob(f"{sysfs}/*/device/uevent")):
        try:
            with open(uevent, encoding="utf-8") as f:
                if DECK_HID_ID in f.read().upper():
                    found.append("/dev/" + uevent.split("/")[-3])
        except OSError:
            continue
    return found


class DeckController:
    """Listens to the built-in controller. Reading hidraw does not take input from Steam."""

    RETRY_SECONDS = 5

    def __init__(self, on_buttons: Callable[[frozenset[str]], None], log: logging.Logger,
                 find: Callable[[], list[str]] = find_deck_devices):
        self._on_buttons = on_buttons
        self._log = log
        self._find = find
        self._fds: set[int] = set()
        self._last: dict[int, bytes] = {}
        self._task: asyncio.Task | None = None

    @property
    def connected(self) -> bool:
        return bool(self._fds)

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._keep_open())

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        for fd in list(self._fds):
            self._close(fd)

    async def _keep_open(self) -> None:
        # The device can disappear and return around suspend, so keep checking.
        while True:
            if not self._fds:
                for path in self._find():
                    self._open(path)
            await asyncio.sleep(self.RETRY_SECONDS)

    def _open(self, path: str) -> None:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError as e:
            self._log.warning("Cannot open %s: %s", path, e)
            return
        self._fds.add(fd)
        asyncio.get_running_loop().add_reader(fd, self._read, fd)

    def _close(self, fd: int) -> None:
        asyncio.get_running_loop().remove_reader(fd)
        self._fds.discard(fd)
        self._last.pop(fd, None)
        os.close(fd)

    def _read(self, fd: int) -> None:
        try:
            report = os.read(fd, 64)
        except BlockingIOError:
            return
        except OSError as e:
            self._log.info("Controller disconnected: %s", e)
            report = b""
        if not report:
            self._close(fd)
            self._on_buttons(frozenset())
            return
        # Reports arrive about 250 times a second; only decode when a button changed.
        state = report[8:16]
        if report[:3] != REPORT_HEADER or self._last.get(fd) == state:
            return
        self._last[fd] = state
        pressed = decode_report(report)
        if pressed is not None:
            self._on_buttons(pressed)
