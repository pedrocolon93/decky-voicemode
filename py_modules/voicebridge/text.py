"""Turn streamed Markdown into sentences worth speaking."""
import re

_FENCE = re.compile(r"^\s*(```|~~~)")
_END = re.compile(r"(?<=[.!?:])[\"')\]*_]*\s+(?=\S)")
MIN_CHARS = 40
MAX_CHARS = 600


def clean(text: str) -> str:
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", text)
    text = re.sub(r"^\s*>\s?", "", text)
    if re.fullmatch(r"[\s|:\-*_=]+", text):
        return ""
    text = text.replace("|", ", ")
    text = re.sub(r"\*\*|__|`", "", text)
    text = re.sub(r"(?<!\w)[*_]|[*_](?!\w)", "", text)
    return re.sub(r"\s+", " ", text).strip(" ,")


class Speakable:
    """Feed text deltas in, get speakable chunks out. Code blocks are not read aloud."""

    def __init__(self) -> None:
        self._line = ""
        self._pending = ""
        self._in_code = False

    def feed(self, delta: str) -> list[str]:
        self._line += delta
        out: list[str] = []
        while "\n" in self._line:
            line, self._line = self._line.split("\n", 1)
            out += self._take_line(line)
        # Speak finished sentences of a long paragraph without waiting for its newline.
        if not self._in_code and not self._line.lstrip().startswith(("`", "~", "|")):
            pieces = _END.split(self._line)
            if len(pieces) > 1:
                ready = self._line[: len(self._line) - len(pieces[-1])]
                if ready.count("`") % 2 == 0:
                    self._line = pieces[-1]
                    out += self._add(ready)
        return out

    def flush(self) -> list[str]:
        line, self._line = self._line, ""
        out = self._take_line(line) if line else []
        if self._pending:
            out.append(self._pending)
            self._pending = ""
        self._in_code = False
        return out

    def _take_line(self, line: str) -> list[str]:
        if _FENCE.match(line):
            self._in_code = not self._in_code
            return self._add("I've put the code on screen.") if self._in_code else []
        return [] if self._in_code else self._add(line)

    def _add(self, raw: str) -> list[str]:
        text = clean(raw)
        if not text:
            return []
        if text[-1] not in ".!?:,;":
            text += "."
        self._pending = f"{self._pending} {text}".strip()
        out = []
        while len(self._pending) > MAX_CHARS:
            cut = self._pending.rfind(" ", 0, MAX_CHARS)
            cut = cut if cut > 0 else MAX_CHARS
            out.append(self._pending[:cut])
            self._pending = self._pending[cut:].strip()
        if len(self._pending) >= MIN_CHARS:
            out.append(self._pending)
            self._pending = ""
        return out
