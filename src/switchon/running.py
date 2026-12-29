"""Find which projects are on: a process listening on a port from inside the folder.

shortcut: Linux only and blind to other users' processes (such as ports published by
Docker), look at lsof when macOS support is needed.
"""

import os
from pathlib import Path

from switchon.detect import Project

PROC = Path("/proc")
LISTENING = "0A"


def update(projects: list[Project]) -> None:
    """Set the ports of every project."""
    by_folder = {project.path.resolve(): project for project in projects}
    for project in projects:
        project.ports = []
    for folder, port in _listening():
        for parent in (folder, *folder.parents):
            if project := by_folder.get(parent):
                project.ports = sorted({*project.ports, port})
                break


def _listening() -> list[tuple[Path, int]]:
    ports = _ports_by_socket()
    found = []
    for process in PROC.glob("[0-9]*"):
        try:
            sockets = {_link(fd) for fd in (process / "fd").iterdir()} & ports.keys()
        except OSError:  # it ended, or belongs to another user
            continue
        if sockets and (folder := _link(process / "cwd")):
            found += [(Path(folder), ports[socket]) for socket in sockets]
    return found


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
