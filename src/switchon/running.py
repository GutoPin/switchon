"""Find which projects are on, turn them on and turn them off.

A project is on when a process inside its folder listens on a port, or when it was
turned on here. Those run under a holder: a small process that gives the command a
terminal, writes its output to the log, passes on answers and outlives the list.

Reads /proc, so it is Linux only and cannot see other users' processes, such as ports
published by Docker.
"""

import contextlib
import os
import re
import signal
import socket
import ssl
import subprocess
import sys
from pathlib import Path

from switchon import logs
from switchon.detect import Project

PROC = Path("/proc")
LISTENING = "0A"
# A fixed range, so that one firewall rule is enough.
SHARED_PORTS = range(4700, 4710)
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
    by_url = {str(_url_file(project)): project for project in projects}
    for project in projects:
        alive = project.child and project.child.poll() is None
        project.holder = project.child.pid if alive else None
        project.ports, project.groups = [], set()
        project.url, project.relay = "", None

    processes = _open_files()
    by_terminal = {}
    for pid, files in processes.items():
        # Only its output: a pager reading the log has it open too.
        if project := by_log.get(files.get("1", "")):
            project.holder = project.holder or pid
            by_terminal[_terminal_held_by(pid, files)] = project
        if project := by_url.get(files.get("1", "")):
            project.url, project.relay = _url_file(project).read_text(), pid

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
    for project in projects:
        if not project.holder:
            project.url = ""  # the relay can outlive it by a second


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
    """Type a line in the command's terminal.

    Programs that read single keys get the enter as one more key.
    """
    with contextlib.suppress(OSError):  # it may have just ended
        fd = os.open(PROC / str(project.holder) / "fd/0", os.O_WRONLY)
        try:
            os.write(fd, text.encode() + b"\r")
        finally:
            os.close(fd)


def stop(project: Project, force: bool = False) -> None:
    """End everything it started. Only for projects turned on here."""
    # The holder is left alone: it exits after logging the last output.
    groups = project.groups
    with contextlib.suppress(ProcessLookupError):
        groups = groups or {os.getpgid(project.holder)}
    for group in groups:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(group, signal.SIGKILL if force else signal.SIGTERM)


def share(project: Project, port: int) -> None:
    """Open one of its ports to the network, until it is turned off."""
    address = network_address()
    for shared in SHARED_PORTS:
        with contextlib.suppress(OSError):
            server = socket.create_server((address, shared))
            break
    else:
        raise OSError(f"ports {SHARED_PORTS[0]} to {SHARED_PORTS[-1]} are taken")
    with server, _url_file(project).open("w") as output:
        output.write(f"{scheme(port)}://{address}:{shared}")
        output.flush()
        args = (server.fileno(), port, project.holder)
        subprocess.Popen(
            [sys.executable, "-Im", "switchon.relay", *map(str, args)],
            cwd="/",  # its port is not one of the project's
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.DEVNULL,
            pass_fds=[server.fileno()],
            start_new_session=True,
        )


def unshare(project: Project) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(project.relay, signal.SIGTERM)


def ask_firewall() -> bool:
    """On WSL, ask Windows for a firewall rule if there is none. True if it asked."""
    if not os.environ.get("WSL_DISTRO_NAME"):
        return False
    rule = (
        "New-NetFirewallRule -DisplayName switchon -Direction Inbound -Protocol TCP "
        f"-LocalPort {SHARED_PORTS[0]}-{SHARED_PORTS[-1]} -RemoteAddress LocalSubnet "
        "-Action Allow"
    )
    as_admin = (
        "Start-Process powershell -Verb RunAs -WindowStyle Hidden "
        f"-ArgumentList '-NoProfile -Command {rule}'"
    )
    quiet = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    find = ["netsh.exe", "advfirewall", "firewall", "show", "rule", "name=switchon"]
    try:
        if subprocess.run(find, check=False, **quiet).returncode == 0:
            return False
        ask = ["powershell.exe", "-NoProfile", "-Command", as_admin]
        subprocess.Popen(ask, start_new_session=True, **quiet)
    except OSError:  # Windows programs are not reachable from this WSL
        return False
    return True


def scheme(port: int) -> str:
    """Whether a local port speaks http or https."""
    tls = ssl.create_default_context()
    tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
    for host in ("127.0.0.1", "::1"):
        with (
            contextlib.suppress(OSError),
            socket.create_connection((host, port), timeout=1) as plain,
            tls.wrap_socket(plain),
        ):
            return "https"
    return "http"


def network_address() -> str:
    """This computer's address on the local network."""
    if os.environ.get("WSL_DISTRO_NAME"):
        ask = ["bash", "-c", "wslinfo --networking-mode"]
        mode = subprocess.run(ask, capture_output=True, text=True, check=False)
        if mode.stdout.strip() != "mirrored":
            raise OSError("WSL is not on your network, see Sharing in the README")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # sends nothing, only picks a route
        return probe.getsockname()[0]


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


def _url_file(project: Project) -> Path:
    return logs.path(project.path).with_suffix(".url")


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
