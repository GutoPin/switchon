import os
import subprocess
import sys
import time
import urllib.request

import pytest
from conftest import python, wait_until

from switchon import logs, running
from switchon.detect import Project, find_projects


@pytest.fixture
def turn_on(make):
    def turn_on(command: str) -> Project:
        project = Project(make("shop"), [], command)
        running.start(project)
        return project

    return turn_on


def is_on(project) -> bool:
    running.update([project])
    return project.on


def output(project) -> str:
    return logs.clean(logs.path(project.path).read_text())


def test_ports_belong_to_the_project_that_contains_the_process(make, serve):
    make("shop_app")
    port = serve(make("shop/web/src"))
    projects = find_projects(["~/dev"], {})
    running.update(projects)
    assert {p.name: p.ports for p in projects} == {"shop": [port], "shop_app": []}


def test_answer(turn_on):
    project = turn_on(python("print('hello', input('Your name? '))"))
    wait_until(lambda: "Your name? " in output(project))
    assert is_on(project)
    running.answer(project, "Ada")
    wait_until(lambda: "hello Ada" in output(project))
    wait_until(lambda: not is_on(project))


def test_stop_ends_background_processes_too(turn_on):
    project = turn_on("trap '' HUP; sleep 60 & sleep 60")
    groups = wait_until(lambda: is_on(project) and project.groups)
    running.stop(project)
    wait_until(lambda: not is_on(project))
    for group in groups:
        with pytest.raises(ProcessLookupError):
            os.killpg(group, 0)


def test_force_stop(turn_on):
    project = turn_on("trap '' TERM; echo ready; while true; do sleep 0.1; done")
    wait_until(lambda: "ready" in output(project))
    assert is_on(project)
    running.stop(project)
    time.sleep(0.3)
    assert is_on(project)
    running.stop(project, force=True)
    wait_until(lambda: not is_on(project))


def test_a_project_outlives_the_process_that_started_it(make):
    folder = make("shop")
    code = (
        "import sys; from pathlib import Path; from switchon import running;"
        "from switchon.detect import Project;"
        "running.start(Project(Path(sys.argv[1]), [], 'read line; echo ended'))"
    )
    subprocess.run([sys.executable, "-c", code, str(folder)], check=True)
    time.sleep(0.3)
    project = Project(folder, [], None)
    assert is_on(project)
    assert output(project) == ""


def test_share(turn_on, monkeypatch):
    monkeypatch.setattr(running, "network_address", lambda: "127.0.0.1")
    page = "echo hello > index.html; exec python3 -m http.server -b 127.0.0.1 0"
    project = turn_on(page)
    wait_until(lambda: is_on(project) and project.ports)
    ports = project.ports

    def get() -> bytes:
        return urllib.request.urlopen(project.url, timeout=5).read()

    running.share(project, ports[0])
    wait_until(lambda: is_on(project) and project.url)
    assert get() == b"hello\n"
    assert project.ports == ports

    running.unshare(project)
    wait_until(lambda: is_on(project) and not project.url)

    running.share(project, ports[0])
    wait_until(lambda: is_on(project) and project.url)
    running.stop(project)
    wait_until(lambda: not is_on(project) and not project.url)


def test_https(turn_on, tmp_path):
    cert = f"openssl req -x509 -newkey rsa:2048 -nodes -subj /CN=x -out {tmp_path}/c"
    server = (
        "import http.server, ssl; tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);"
        f"tls.load_cert_chain('{tmp_path}/c', '{tmp_path}/k');"
        "web = http.server.HTTPServer(('127.0.0.1', 0), None);"
        "web.socket = tls.wrap_socket(web.socket, server_side=True);"
        "web.serve_forever()"
    )
    project = turn_on(f"{cert} -keyout {tmp_path}/k; exec {python(server)}")
    wait_until(lambda: is_on(project) and project.ports)
    assert running.scheme(project.ports[0]) == "https"


@pytest.mark.parametrize("allowed", [True, False])
def test_windows_is_asked_once_to_let_the_network_in(tmp_path, monkeypatch, allowed):
    asked = tmp_path / "asked"
    for name, does in (
        ("netsh.exe", f"exit {0 if allowed else 1}"),
        ("powershell.exe", f'echo "$*" > {asked}.part; mv {asked}.part {asked}'),
    ):
        fake = tmp_path / name
        fake.write_text(f"#!/bin/sh\n{does}\n")
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert not running.ask_firewall()

    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    assert running.ask_firewall() != allowed
    if not allowed:
        wait_until(asked.exists)
        assert "-Verb RunAs" in asked.read_text()
        assert "-LocalPort 4700-4709 -RemoteAddress LocalSubnet" in asked.read_text()


@pytest.mark.parametrize(
    ("command", "missing"),
    [
        ("nope-cli run dev", "nope-cli"),
        ("cd web && nope-cli run", "nope-cli"),
        ("cd web && ls", None),
        ("PORT=1 nope-cli", None),
    ],
)
def test_missing_program(make, command, missing):
    folder = make("shop", {"web/x": ""})
    assert running.missing_program(command, folder) == missing
