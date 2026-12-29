import os
import subprocess
import sys
import time

import pytest
from conftest import SERVER, python, wait_until

from switchon import logs, running
from switchon.detect import Project, find_projects

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs /proc")


def ports(*roots):
    projects = find_projects(list(roots), {})
    running.update(projects)
    return {project.name: project.ports for project in projects}


def test_a_server_started_anywhere_inside_lights_only_its_project(make, serve):
    make("shop")
    make("shop_app")
    listening = serve(make("shop/web/src"))
    assert ports("~/dev") == {"shop": listening, "shop_app": []}


def test_the_light_goes_off(make, serve):
    folder = make("shop")
    projects = find_projects(["~/dev"], {})
    projects[0].ports = [3000]
    running.update(projects)
    assert projects[0].path == folder
    assert projects[0].ports == []


def test_a_symlinked_project(home, make, serve):
    (home / "elsewhere").mkdir()
    (home / "dev/shop").symlink_to(home / "elsewhere")
    listening = serve(home / "elsewhere")
    assert ports("~/dev") == {"shop": listening}


def test_the_innermost_project_wins_when_roots_overlap(make, serve):
    listening = serve(make("work/shop"))
    assert ports("~/dev", "~/dev/work") == {"work": [], "shop": listening}


def test_without_proc_nothing_is_running(make, serve, tmp_path, monkeypatch):
    serve(make("shop"))
    monkeypatch.setattr(running, "PROC", tmp_path / "no-proc")
    assert ports("~/dev") == {"shop": []}


def test_a_file_closed_while_looking_does_not_hide_the_server(make, serve, monkeypatch):
    listening = serve(make("shop"))
    readlink = os.readlink

    def closed(path):
        if str(path).endswith("/fd/0"):
            raise FileNotFoundError(path)
        return readlink(path)

    monkeypatch.setattr(os, "readlink", closed)
    assert ports("~/dev") == {"shop": listening}


@pytest.mark.parametrize(
    ("command", "missing"),
    [
        ("nope-cli run dev", "nope-cli"),
        ("cd 'my app' && nope-cli run", "nope-cli"),
        ("cd web && ls", None),
        ("bin/serve --port 1", None),
        ("bin/nope", "bin/nope"),
        ("source env.sh && nope-cli", None),
        ("PORT=1 nope-cli", None),
        ("(cd web && ls) & ls", None),
    ],
)
def test_missing_program(make, command, missing):
    folder = make("shop", {"bin/serve": "", "web/x": "", "my app/x": ""})
    (folder / "bin/serve").chmod(0o755)
    assert running.missing_program(command, folder) == missing


@pytest.fixture
def turn_on(make):
    """Turn on a project with this command and return it."""

    def turn_on(command: str, name: str = "shop"):
        folder = make(name)
        project = Project(folder, [], command)
        running.start(project)
        return project

    return turn_on


def is_on(project) -> bool:
    running.update([project])
    return project.on


def output(project) -> str:
    return logs.path(project.path).read_text()


def test_turning_on_runs_in_the_folder_and_writes_to_the_log(turn_on):
    project = turn_on("echo from $PWD; echo problem >&2; sleep 60")
    wait_until(lambda: output(project) == f"from {project.path}\nproblem\n")
    assert is_on(project)
    assert project.ports == []
    assert os.listdir(project.path) == []


def test_python_output_reaches_the_log_at_once(turn_on):
    project = turn_on(python("import time; print('ready'); time.sleep(60)"))
    wait_until(lambda: output(project) == "ready\n")


def test_the_input_never_ends(turn_on):
    """Several watchers quit when their input closes."""
    project = turn_on("echo ready; read line; echo ended")
    wait_until(lambda: "ready" in output(project))
    time.sleep(0.3)
    assert output(project) == "ready\n"
    assert is_on(project)


def test_ports_of_a_command_that_moves_elsewhere(turn_on):
    project = turn_on(f"cd / && {python(SERVER)}")
    wait_until(lambda: is_on(project) and len(project.ports) == 2)


def test_it_is_still_on_for_whoever_looks_later(make):
    """Turned on by a process that is gone, as when the list is closed."""
    folder = make("shop")
    code = (
        "import sys; from pathlib import Path; from switchon import running;"
        "from switchon.detect import Project;"
        "running.start(Project(Path(sys.argv[1]), [], 'read line; echo ended'))"
    )
    subprocess.run([sys.executable, "-c", code, str(folder)], check=True)
    project = Project(folder, [], None)
    time.sleep(0.3)
    assert is_on(project)
    assert output(project) == ""
    running.stop(project)
    wait_until(lambda: not is_on(project))


def test_turning_off_ends_everything_it_started(turn_on):
    project = turn_on("sleep 60 & sleep 60")
    assert is_on(project)
    groups = project.groups
    running.stop(project)
    wait_until(lambda: not is_on(project))
    for group in groups:
        with pytest.raises(ProcessLookupError):
            os.killpg(group, 0)


def test_turning_off_by_force(turn_on):
    project = turn_on("trap '' TERM; echo ready; while true; do sleep 0.1; done")
    wait_until(lambda: "ready" in output(project))
    assert is_on(project)
    running.stop(project)
    time.sleep(0.3)
    assert is_on(project)
    running.stop(project, force=True)
    wait_until(lambda: not is_on(project))


def test_reading_the_log_is_not_being_on(turn_on):
    project = turn_on("echo done")
    wait_until(lambda: not is_on(project))
    with logs.path(project.path).open() as log:
        reader = subprocess.Popen(["sleep", "60"], stdin=log)
        try:
            assert not is_on(project)
        finally:
            reader.kill()
            reader.wait()


def test_each_run_starts_a_new_log(turn_on):
    first = turn_on("echo one")
    wait_until(lambda: not is_on(first))
    project = turn_on("echo two")
    wait_until(lambda: output(project) == "two\n")


def test_projects_with_the_same_name_have_their_own_log(home):
    assert logs.path(home / "dev/shop") != logs.path(home / "work/shop")
