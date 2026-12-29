"""Find which projects are on, turn them on and turn them off.

A project is on when a process listens on a port from inside its folder, or when it
was turned on here and some process still writes to its log.

shortcut: Linux only and blind to other users' processes (such as ports published by
Docker), look at lsof when macOS support is needed.
"""

import contextlib
import os
import re
import signal
import subprocess
from pathlib import Path

from switchon import logs
from switchon.detect import Project

PROC = Path("/proc")
LISTENING = "0A"


def update(projects: list[Project]) -> None:
    """Set the ports and process groups of every project."""
    by_folder = {project.path.resolve(): project for project in projects}
    by_log = {str(logs.path(project.path)): project for project in projects}
    for project in projects:
        project.ports, project.groups = [], set()
        if project.child and project.child.poll() is None:
            project.groups.add(project.child.pid)

    ports = _ports_by_socket()
    for process in PROC.glob("[0-9]*"):
        try:
            links = {fd.name: _link(fd) for fd in (process / "fd").iterdir()}
        except OSError:  # it ended, or belongs to another user
            continue
        # Only its output: a pager reading the log has it open too.
        ours = by_log.get(links.get("1", "")) or by_log.get(links.get("2", ""))
        if ours:
            with contextlib.suppress(ProcessLookupError):
                ours.groups.add(os.getpgid(int(process.name)))
        if listening := {ports[link] for link in links.values() if link in ports}:
            project = ours or _project_at(_link(process / "cwd"), by_folder)
            if project:
                project.ports = sorted({*project.ports, *listening})


def start(project: Project) -> None:
    """Run the command in the background. It stays on when the list is closed."""
    log = logs.path(project.path)
    log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Some watchers quit when their input closes, and /dev/null counts as closed. A
    # pipe that the command itself can write to never does.
    read, write = os.pipe()
    endless = os.open(f"/proc/self/fd/{read}", os.O_RDWR)
    try:
        with log.open("wb") as output:
            project.child = subprocess.Popen(
                ["bash", "-c", project.command],
                cwd=project.path,
                stdin=endless,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                # Without a terminal, Python would hold back its output.
                env=os.environ | {"PYTHONUNBUFFERED": "1"},
            )
    finally:
        for fd in (read, write, endless):
            os.close(fd)


def stop(project: Project, force: bool = False) -> None:
    """End everything it started. Only for projects turned on here."""
    for group in project.groups:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(group, signal.SIGKILL if force else signal.SIGTERM)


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


def _project_at(folder: str, by_folder: dict[Path, Project]) -> Project | None:
    """The innermost project that contains this folder."""
    path = Path(folder)
    return next((by_folder[p] for p in (path, *path.parents) if p in by_folder), None)


def _link(path: Path) -> str:
    """Where a link in /proc points, or nothing if it went away while we looked."""
    try:
        return os.readlink(path)
    except OSError:
        return ""


def _ports_by_socket() -> dict[str, int]:
    """Listening ports by the name their socket has in /proc/<pid>/fd."""
    ports = {}
    for table in ("net/tcp", "net/tcp6"):
        try:
            rows = (PROC / table).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            fields = row.split()
            if fields[3] == LISTENING:
                port = int(fields[1].rpartition(":")[2], 16)
                ports[f"socket:[{fields[9]}]"] = port
    return ports
