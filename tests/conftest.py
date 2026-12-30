import contextlib
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SERVER = """
import socket, sys
server = socket.create_server(("127.0.0.1", 0))
print(server.getsockname()[1], flush=True)
sys.stdin.read()
"""


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A throwaway home, so no test reads or writes the real one."""
    home = tmp_path / "home"
    (home / "dev").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    # On WSL, sharing would ask to change the firewall of whoever runs the tests.
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    yield home
    # Kill what the test left on.
    for output in Path("/proc").glob("[0-9]*/fd/1"):
        with contextlib.suppress(OSError):
            if os.readlink(output).startswith(str(home)):
                os.killpg(os.getpgid(int(output.parts[2])), signal.SIGKILL)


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
    """Listen on a free port from a folder."""
    processes = []

    def serve(folder) -> int:
        process = subprocess.Popen(
            [sys.executable, "-c", SERVER],
            cwd=folder,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        processes.append(process)
        return int(process.stdout.readline())

    yield serve
    for process in processes:
        process.communicate()


def python(code: str) -> str:
    return shlex.join([sys.executable, "-c", code])


def wait_until(condition, seconds: float = 10):
    deadline = time.monotonic() + seconds
    while not (result := condition()):
        assert time.monotonic() < deadline, "it never happened"
        time.sleep(0.02)
    return result
