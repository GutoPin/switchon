"""One log per project. It has no size limit and starts over on each run."""

import codecs
import hashlib
import os
import re
from pathlib import Path

LIMIT = 256 * 1024
CONTROL = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"  # colors and cursor moves
    r"|\x1b\].*?(?:\x07|\x1b\\)"  # titles and links
    r"|\x1b[ -/]*[0-~]?"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]"
)
LINE_START = re.compile(r"\x1b\[[01]?G")
REWRITES = re.compile(r"\r(?!\n)|\x1b\[2K|\x1b\[[01]?G")


def path(folder: Path) -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser()
    unique = hashlib.sha256(os.fsencode(folder)).hexdigest()[:8]
    # Resolved, because /proc shows where the file really is.
    return base.resolve() / "switchon" / f"{folder.name}-{unique}.log"


class Tail:
    """Reads what is added to a log, starting near its end."""

    def __init__(self, log: Path) -> None:
        self.log = log
        self.offset = max(0, log.stat().st_size - LIMIT) if log.exists() else 0
        self.skip_line = self.offset > 0
        self.line_open = False
        self.pending = ""
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def read(self) -> str:
        try:
            with self.log.open("rb") as file:
                if os.fstat(file.fileno()).st_size < self.offset:
                    self.offset = 0  # turned on again from another list
                file.seek(self.offset)
                data = file.read(LIMIT)
        except FileNotFoundError:
            return ""
        self.offset += len(data)
        self.pending += self.decoder.decode(data)
        if self.skip_line:  # it started in the middle of one
            self.pending = self.pending.partition("\n")[2]
            self.skip_line = False
        # An unfinished line can end in half a color code: hold it until output pauses.
        end = self.pending.rfind("\n") + 1 if data else len(self.pending)
        text, self.pending = self.pending[:end], self.pending[end:]
        if self.line_open and REWRITES.match(text):
            text = "\n" + text  # too late to rewrite a line already shown
        shown = clean(text)
        if shown:
            self.line_open = not shown.endswith("\n")
        return shown


def last_lines(log: Path, count: int) -> list[str]:
    """The end of a log, without its blank lines."""
    try:
        with log.open("rb") as file:
            file.seek(max(0, log.stat().st_size - 8192))
            text = file.read().decode(errors="replace")
    except FileNotFoundError:
        return []
    lines = [line.rstrip() for line in clean(text).splitlines()]
    return [line for line in lines if line][-count:]


def clean(text: str) -> str:
    """Remove control codes, which would break the screen."""
    text = LINE_START.sub("\r", re.sub(r"\r+\n", "\n", text))
    text = CONTROL.sub("", text)
    # Progress bars rewrite their line: keep only the last version.
    text = re.sub(r"[^\n]*\r(?=[^\n])", "", text).replace("\r", "")
    return re.sub(r"\n{3,}", "\n\n", text)
