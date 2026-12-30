import contextlib
import os
import pty
import select
import shlex
import signal
import subprocess
import sys
import termios
import time

import pytest

from switchon import config

MAIN = [sys.executable, "-c", "from switchon.cli import main; main()"]
DEV = '{"scripts": {"dev": "vite"}}'


@pytest.fixture
def switchon(tmp_path):
    """Run switchon with an npm that only prints how it was called."""
    bin = tmp_path / "bin"
    bin.mkdir()
    (bin / "bash").symlink_to("/usr/bin/bash")
    (bin / "npm").write_text('#!/bin/bash\necho "npm $* in $PWD"\nexit 7\n')
    (bin / "npm").chmod(0o755)

    def switchon(*args: str):
        return subprocess.run(
            [*MAIN, *args],
            env=os.environ | {"PATH": str(bin)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    return switchon


def test_run_by_name(switchon, make):
    make("shop_app", {"package.json": DEV})
    folder = make("shop", {"package.json": DEV})
    result = switchon("shop")
    assert result.stdout == f"npm run dev in {folder}\n"
    assert result.returncode == 7


def test_errors_are_one_line(switchon, make):
    make("shop", {"package.json": DEV, "bun.lock": ""})
    assert switchon("shop").stderr == "switchon: bun is not installed\n"
    assert switchon("nope").stderr == 'switchon: no project matches "nope"\n'


class Terminal:
    """switchon in a pseudo-terminal."""

    def __init__(self):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            termios.tcsetwinsize(0, (24, 100))
            os.execv(MAIN[0], MAIN)
        self.before = termios.tcgetattr(self.fd)
        self.output = ""

    def wait_for(self, text: str):
        deadline = time.monotonic() + 10
        while text not in self.output:
            assert time.monotonic() < deadline, self.output
            if select.select([self.fd], [], [], 0.1)[0]:
                self.output += os.read(self.fd, 65536).decode(errors="replace")
        self.output = self.output.partition(text)[2]

    def press(self, keys: str):
        os.write(self.fd, keys.encode())

    def close(self):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)
        os.close(self.fd)


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    started = []

    def terminal() -> Terminal:
        started.append(Terminal())
        return started[-1]

    yield terminal
    for each in started:
        each.close()


def test_run_here_gets_a_clean_terminal(terminal, make):
    server = "import os, time; print('serving from', os.getcwd()); time.sleep(60)"
    folder = make("shop")
    config.save_command(folder, shlex.join([sys.executable, "-uc", server]))
    screen = terminal()
    screen.wait_for("shop")
    screen.press("\x14")  # ctrl+t
    screen.wait_for(f"serving from {folder}")
    assert termios.tcgetattr(screen.fd) == screen.before
    screen.press("\x03")
    screen.wait_for("KeyboardInterrupt")


def test_projects_stay_on_after_quitting(terminal, make):
    config.save_command(make("blog"), "sleep 60")
    config.save_command(make("shop"), "echo serving; sleep 60")
    first = terminal()
    first.wait_for("shop")
    first.press("shop\r")  # all at once, as when typing before it is ready
    first.wait_for("running")
    first.press("\x1b")
    first.wait_for("still on: shop\r\n")

    second = terminal()
    second.wait_for("running")
    second.press("\r")
    second.wait_for("serving")
