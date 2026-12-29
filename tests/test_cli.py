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

from switchon import config, running
from switchon.detect import Project

DEV = '{"scripts": {"dev": "vite"}}'


@pytest.fixture
def switchon(home, tmp_path):
    """Run the real program with a PATH where npm only says how it was called."""
    bin = tmp_path / "bin"
    bin.mkdir()
    (bin / "bash").symlink_to("/usr/bin/bash")
    npm = bin / "npm"
    npm.write_text('#!/bin/bash\necho "${0##*/} $* in $PWD"\nexit 7\n')
    npm.chmod(0o755)

    def run(*args: str):
        return subprocess.run(
            [sys.executable, "-c", "from switchon.cli import main; main()", *args],
            env=os.environ | {"PATH": str(bin)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    return run


def test_a_name_runs_the_project_in_its_folder(switchon, make):
    folder = make("shop", {"package.json": DEV})

    result = switchon("shop")

    assert result.stdout == f"npm run dev in {folder}\n"
    assert result.returncode == 7
    assert os.listdir(folder) == ["package.json"]


def test_part_of_a_name_is_enough(switchon, make):
    folder = make("shop", {"package.json": DEV})
    assert switchon("SHO").stdout == f"npm run dev in {folder}\n"


def test_the_exact_name_wins(switchon, make):
    make("shop_app", {"package.json": DEV})
    folder = make("shop", {"package.json": DEV})
    assert switchon("shop").stdout == f"npm run dev in {folder}\n"


def test_a_saved_command_runs_with_bash(switchon, make, home):
    make("shop", {"package.json": DEV})
    path = home / ".config/switchon/config.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"commands": {"~/dev/shop": "X=1; echo \\"$X ${BASH##*/}\\""}}')
    assert switchon("shop").stdout == "1 bash\n"


def test_the_command_gets_default_signals(switchon, make, home):
    """Python ignores some signals, and an ignored signal survives exec."""
    make("shop")
    path = home / ".config/switchon/config.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"commands": {"~/dev/shop": "trap"}}')
    assert "SIGPIPE" not in switchon("shop").stdout


@pytest.fixture
def broken_config(home):
    path = home / ".config/switchon/config.json"
    path.parent.mkdir(parents=True)
    path.write_text("{oops")


def test_help(switchon, broken_config):
    result = switchon("help")
    assert result.returncode == 0
    assert "switchon update" in result.stdout
    assert "~/.config/switchon/config.json\n" in result.stdout
    assert "~/.local/state/switchon\n" in result.stdout
    assert switchon("--help").stdout == switchon("-h").stdout == result.stdout


@pytest.mark.parametrize("args", [["--nope"], ["shop", "extra"]])
def test_arguments_it_does_not_know(switchon, make, args):
    make("shop", {"package.json": DEV})
    result = switchon(*args)
    assert (result.returncode, result.stdout) == (2, "")
    assert result.stderr == f'switchon: cannot understand "{" ".join(args)}"' + (
        ', see "switchon help"\n'
    )


def test_update_hands_over_to_uv(switchon, broken_config, tmp_path):
    (tmp_path / "bin/uv").symlink_to("npm")
    result = switchon("update")
    assert result.stdout.startswith("uv tool upgrade switchon in ")
    assert result.returncode == 7


def test_update_without_uv(switchon):
    result = switchon("update")
    assert result.returncode == 1
    assert result.stderr == "switchon: uv is not installed\n"


def test_unknown_name(switchon, make):
    make("shop")
    result = switchon("nope")
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == 'switchon: no project matches "nope"\n'


def test_a_program_that_is_not_installed(switchon, make):
    make("shop", {"package.json": DEV, "bun.lock": ""})
    result = switchon("shop")
    assert result.returncode == 1
    assert result.stderr == "switchon: bun is not installed\n"


def test_a_bad_config_is_reported(switchon, home):
    path = home / ".config/switchon/config.json"
    path.parent.mkdir(parents=True)
    path.write_text("{oops")
    result = switchon("shop")
    assert result.returncode == 1
    assert str(path) in result.stderr
    assert "Traceback" not in result.stderr


def test_no_projects_says_where_to_set_the_folders(switchon):
    result = switchon()
    assert result.returncode == 1
    assert "~/dev" in result.stderr
    assert "config.json" in result.stderr


def test_a_question_without_a_terminal_is_an_error(switchon, make):
    make("notes")
    for args in [("notes",), ()]:
        result = switchon(*args)
        assert result.returncode == 1
        assert result.stderr == "switchon: the list needs a terminal\n"


@pytest.fixture
def terminal(monkeypatch):
    """Run the real program in a pseudo-terminal."""
    monkeypatch.setenv("TERM", "xterm-256color")
    started = []

    class Terminal:
        def __init__(self, *args: str):
            self.pid, self.fd = pty.fork()
            if self.pid == 0:
                # As in a real shell, even if the tests run in the background.
                signal.signal(signal.SIGINT, signal.SIG_DFL)
                termios.tcsetwinsize(0, (24, 100))
                run = "from switchon.cli import main; main()"
                os.execv(sys.executable, [sys.executable, "-c", run, *args])
            self.before = termios.tcgetattr(self.fd)
            self.output = ""
            started.append(self)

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
            """Close the window: the system hangs up on whoever is inside."""
            started.remove(self)
            os.close(self.fd)
            os.waitpid(self.pid, 0)

    yield Terminal
    for each in started:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(each.pid, signal.SIGKILL)
        os.waitpid(each.pid, 0)
        os.close(each.fd)


CTRL_T = "\x14"
SERVER = {"Makefile": "dev:\n\t@echo serving from $$PWD; sleep 60\n"}


def test_running_here_hands_over_a_clean_terminal(terminal, make):
    # One process, because make can miss a Ctrl+C that lands while it starts another.
    server = "import os, time; print('serving from', os.getcwd()); time.sleep(60)"
    folder = make("shop")
    config.save_command(folder, shlex.join([sys.executable, "-uc", server]))
    screen = terminal()
    screen.wait_for("shop")
    screen.press(CTRL_T)
    screen.wait_for("\x1b[?1049l")  # the list left the alternate screen
    screen.wait_for(f"serving from {folder}")
    assert termios.tcgetattr(screen.fd) == screen.before
    screen.press("\x03")
    screen.wait_for("KeyboardInterrupt")


def test_projects_stay_on_after_closing_the_list(terminal, home, make):
    folder = make("shop")
    config.save_command(folder, "echo serving a request; sleep 60")
    first = terminal()
    first.wait_for("shop")
    first.press("\r")
    first.wait_for("running")
    first.press("\x1b")
    first.wait_for("still on: shop\r\n")

    second = terminal()
    second.wait_for("running")
    second.press("\r")
    second.wait_for("serving a request")
    second.press("\x18")
    second.wait_for("off")
    second.press("\x1b\x1b")


def test_a_name_that_matches_several_opens_the_list_filtered(terminal, make):
    make("blog", SERVER)
    make("shop-api", SERVER)
    folder = make("shop-web", SERVER)
    screen = terminal("shop")
    screen.wait_for("shop-web")
    screen.press("\x1b[B" + CTRL_T)
    screen.wait_for(f"serving from {folder}")


def test_a_running_project_asks_even_by_name(terminal, make, serve):
    folder = make("shop", SERVER)
    serve(folder)
    screen = terminal("shop")
    screen.wait_for("already on")
    screen.press("y")
    screen.wait_for(f"serving from {folder}")


def test_a_project_that_is_on_without_ports_asks_too(terminal, make):
    project = Project(make("shop"), [], "sleep 60")
    config.save_command(project.path, project.command)
    running.start(project)
    screen = terminal("shop")
    screen.wait_for("already on")


def test_closing_the_terminal_leaves_projects_on(terminal, make):
    project = Project(make("shop"), [], "sleep 60")
    config.save_command(project.path, project.command)
    screen = terminal()
    screen.wait_for("shop")
    screen.press("\r")
    screen.wait_for("running")
    screen.close()
    running.update([project])
    assert project.on


def test_escape_runs_nothing(terminal, make):
    make("shop", SERVER)
    screen = terminal()
    screen.wait_for("shop")
    screen.press("\x1b")
    screen.wait_for("\x1b[?1049l")
    assert termios.tcgetattr(screen.fd) == screen.before
