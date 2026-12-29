import subprocess
import sys
from pathlib import Path

import pytest

SERVER = """
import socket, sys
sockets = [socket.create_server((host, 0), family=family) for host, family in
           [("127.0.0.1", socket.AF_INET), ("::1", socket.AF_INET6)]]
print(*[s.getsockname()[1] for s in sockets], flush=True)
sys.stdin.read()
"""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A throwaway home, so no test reads or writes the real one."""
    home = tmp_path / "home"
    (home / "dev").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return home


@pytest.fixture
def make(home):
    """Create a project in ~/dev from {relative path: content}."""

    def make(name: str, files: dict[str, str] | None = None) -> Path:
        folder = home / "dev" / name
        folder.mkdir(parents=True, exist_ok=True)
        for relative, content in (files or {}).items():
            path = folder / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        return folder

    return make


@pytest.fixture
def serve():
    """Start a process listening on two free ports from a folder."""
    processes = []

    def serve(folder) -> list[int]:
        process = subprocess.Popen(
            [sys.executable, "-c", SERVER],
            cwd=folder,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        processes.append(process)
        return sorted(int(port) for port in process.stdout.readline().split())

    yield serve
    for process in processes:
        process.communicate()
