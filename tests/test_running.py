import os
import sys

import pytest

from switchon import running
from switchon.detect import find_projects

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
