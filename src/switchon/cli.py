import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from switchon import config
from switchon.detect import find_projects


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="switchon",
        description="Pick one of your projects and run it, without going into its folder.",
    )
    parser.add_argument(
        "project",
        nargs="?",
        default="",
        help="run this project without opening the list",
    )
    name = parser.parse_args().project
    try:
        folder, command = _choose(name)
    except config.ConfigError as error:
        sys.exit(f"switchon: {error}")
    if missing := missing_program(command, folder):
        sys.exit(f"switchon: {missing} is not installed")
    os.chdir(folder)
    # Replaces this process, so keys, colors and Ctrl+C go straight to the command.
    os.execvp("bash", ["bash", "-c", command])


def _choose(name: str) -> tuple[Path, str]:
    settings = config.load()
    projects = find_projects(settings["roots"], settings["commands"], name)
    if not projects and name:
        sys.exit(f'switchon: no project matches "{name}"')
    if not projects:
        roots = ", ".join(settings["roots"])
        sys.exit(f'switchon: no projects in {roots}. Set "roots" in {config.path()}')
    if name and len(projects) == 1 and projects[0].command:
        return projects[0].path, projects[0].command
    if not sys.stdin.isatty():
        sys.exit("switchon: the list needs a terminal")
    raise NotImplementedError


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
