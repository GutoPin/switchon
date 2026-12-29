import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

from switchon import config, running
from switchon.detect import find_projects

HELP = """\
usage:
  switchon           open the list of projects
  switchon <name>    run a project; part of its name is enough
  switchon update    install the latest version
  switchon help      show this help

in the list, type to filter:
  enter   run the project
  tab     change its command
  esc     quit

Project folders and saved commands are in {config}
"""


def main() -> None:
    match sys.argv[1:]:
        case ["help" | "-h" | "--help"]:
            print(HELP.format(config=config.tilde(config.path())), end="")
        case ["update"]:
            # Upgrades from wherever it was installed: GitHub or a local folder.
            _become("uv", "tool", "upgrade", "switchon")
        case []:
            _run("")
        case [name] if not name.startswith("-"):
            _run(name)
        case unknown:
            print(
                f'switchon: cannot understand "{" ".join(unknown)}", see "switchon help"',
                file=sys.stderr,
            )
            sys.exit(2)


def _run(name: str) -> None:
    try:
        folder, command = _choose(name)
    except config.ConfigError as error:
        sys.exit(f"switchon: {error}")
    if missing := missing_program(command, folder):
        sys.exit(f"switchon: {missing} is not installed")
    os.chdir(folder)
    _become("bash", "-c", command)


def _become(*command: str) -> NoReturn:
    """Replace this process, so keys, colors and Ctrl+C go straight to the command."""
    # Python ignores these, and the command would inherit that.
    for ignored in (signal.SIGPIPE, signal.SIGXFSZ):
        signal.signal(ignored, signal.SIG_DFL)
    try:
        os.execvp(command[0], command)
    except FileNotFoundError:
        sys.exit(f"switchon: {command[0]} is not installed")


def _choose(name: str) -> tuple[Path, str]:
    settings = config.load()
    projects = find_projects(settings["roots"], settings["commands"], name)
    if not projects and name:
        sys.exit(f'switchon: no project matches "{name}"')
    if not projects:
        roots = ", ".join(settings["roots"])
        sys.exit(f'switchon: no projects in {roots}. Set "roots" in {config.path()}')
    running.update(projects)
    only = projects[0] if name and len(projects) == 1 else None
    if only and only.command and not only.ports:
        return only.path, only.command

    if not sys.stdin.isatty():
        sys.exit("switchon: the list needs a terminal")
    # Imported late: it takes longer than everything else a direct run does.
    from switchon.tui import SwitchOn

    if name:
        projects = find_projects(settings["roots"], settings["commands"])
        running.update(projects)
    ask = next((p for p in projects if only and p.path == only.path), None)
    # Leaving the list without choosing is not an error.
    return SwitchOn(projects, name, ask).run() or sys.exit()


def missing_program(command: str, folder: Path) -> str | None:
    """The program a command starts with, if it is not installed.

    Commands that start with anything fancier are left for bash to judge.
    """
    match = re.match(
        r"(?:(cd (?:'[^']*'|[\w./-]+)) && )?([\w./+-]+)(?=\s|$)", command.strip()
    )
    if not match:
        return None
    enter, program = match.groups()
    # bash's own "type" also knows builtins such as "source".
    check = f'{enter or ":"} || exit 0; type -- "$0"'
    found = subprocess.run(
        ["bash", "-c", check, program], cwd=folder, capture_output=True, check=False
    )
    return program if found.returncode else None
