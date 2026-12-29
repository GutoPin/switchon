"""Find which projects are on, turn them on and turn them off.

A project is on when a process listens on a port from inside its folder, or when it
was turned on here. In that case a small process, the holder, outlives the list: it
gives the command a terminal, copies what it prints to the log and passes on answers.

shortcut: Linux only and blind to other users' processes (such as ports published by
Docker), look at lsof when macOS support is needed.
"""

import contextlib
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from switchon import logs
from switchon.detect import Project

PROC = Path("/proc")
LISTENING = "0A"
# Run apart from the project's folder (-I), where a file could replace a module.
HOLDER = """
import os, pty, sys
resize = 'stty rows 40 cols 120; exec bash -c "$0"'
code = os.waitstatus_to_exitcode(pty.spawn(["bash", "-c", resize, sys.argv[1]]))
sys.exit(code if code >= 0 else 128 - code)
"""


def update(projects: list[Project]) -> None:
    """Set what is on: the ports, the holder and the process groups of every project."""
    by_folder = {project.path.resolve(): project for project in projects}
    by_log = {str(logs.path(project.path)): project for project in projects}
    for project in projects:
        alive = project.child and project.child.poll() is None
        project.holder = project.child.pid if alive else None
        project.ports, project.groups = [], set()

    processes = _open_files()
    by_terminal = {}
    for pid, files in processes.items():
        # Only its output: a pager reading the log has it open too.
        if project := by_log.get(files.get("1", "")):
            project.holder = project.holder or pid
            by_terminal[_terminal_held_by(pid, files)] = project

    ports = _ports_by_socket()
    for pid, files in processes.items():
        ours = next((by_terminal[f] for f in files.values() if f in by_terminal), None)
        if ours:
            with contextlib.suppress(ProcessLookupError):
                ours.groups.add(os.getpgid(pid))
        if listening := {ports[file] for file in files.values() if file in ports}:
            project = ours or _project_at(_link(PROC / str(pid) / "cwd"), by_folder)
            if project:
                project.ports = sorted({*project.ports, *listening})


def start(project: Project) -> None:
    """Run the command in the background. It stays on when the list is closed."""
    log = logs.path(project.path)
    log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Answers arrive through a pipe that the holder can also write to, so that it stays
    # open when the list is closed.
    read, write = os.pipe()
    answers = os.open(f"/proc/self/fd/{read}", os.O_RDWR)
    try:
        with log.open("wb") as output:
            project.child = subprocess.Popen(
                [sys.executable, "-Ic", HOLDER, project.command],
                cwd=project.path,
                stdin=answers,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                # A log cannot show menus or progress bars, and this asks for none.
                env=os.environ | {"TERM": "dumb"},
            )
    finally:
        for fd in (read, write, answers):
            os.close(fd)


def answer(project: Project, text: str) -> None:
    """Type this and press enter in the terminal of the command.

    shortcut: always with enter, which a program that reads single keys takes as one
    more key. Send keys alone when one of those needs it.
    """
    with contextlib.suppress(OSError):  # it may have just ended
        fd = os.open(PROC / str(project.holder) / "fd/0", os.O_WRONLY)
        try:
            os.write(fd, text.encode() + b"\r")
        finally:
            os.close(fd)


def stop(project: Project, force: bool = False) -> None:
    """End everything it started. Only for projects turned on here."""
    # The holder ends by itself, after copying the last words of the command.
    groups = project.groups
    with contextlib.suppress(ProcessLookupError):
        groups = groups or {os.getpgid(project.holder)}
    for group in groups:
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


def _open_files() -> dict[int, dict[str, str]]:
    """What each readable process has open, by descriptor."""
    processes = {}
    for process in PROC.glob("[0-9]*"):
        # It may have ended, or belong to another user.
        with contextlib.suppress(OSError):
            files = {fd.name: _link(fd) for fd in (process / "fd").iterdir()}
            processes[int(process.name)] = files
    return processes


def _terminal_held_by(pid: int, files: dict[str, str]) -> str:
    for fd, file in files.items():
        if file.endswith("/ptmx"):
            with contextlib.suppress(OSError):
                info = (PROC / str(pid) / "fdinfo" / fd).read_text()
                if index := re.search(r"tty-index:\s*(\d+)", info):
                    return f"/dev/pts/{index[1]}"
    return "no terminal"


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
