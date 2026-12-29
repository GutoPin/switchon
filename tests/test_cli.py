import os
import subprocess
import sys

import pytest

from switchon.cli import missing_program

DEV = '{"scripts": {"dev": "vite"}}'


@pytest.fixture
def switchon(home, tmp_path):
    """Run the real program with a PATH where npm only says where it ran."""
    bin = tmp_path / "bin"
    bin.mkdir()
    (bin / "bash").symlink_to("/usr/bin/bash")
    npm = bin / "npm"
    npm.write_text('#!/bin/bash\necho "npm $* in $PWD"\nexit 7\n')
    npm.chmod(0o755)

    def run(*args: str):
        return subprocess.run(
            [sys.executable, "-c", "from switchon.cli import main; main()", *args],
            env=os.environ | {"PATH": str(bin)},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    return run


def test_a_name_runs_the_project_in_its_folder(switchon, make):
    folder = make("shop", {"package.json": DEV})

    result = switchon("shop")

    assert result.stdout == f"npm run dev in {folder}\n"
    assert result.returncode == 7
    assert os.listdir(folder) == ["package.json"]


def test_part_of_a_name_is_enough(switchon, make):
    folder = make("shop", {"package.json": DEV})
    assert switchon("SHO").stdout == f"npm run dev in {folder}\n"


def test_the_exact_name_wins(switchon, make):
    make("shop_app", {"package.json": DEV})
    folder = make("shop", {"package.json": DEV})
    assert switchon("shop").stdout == f"npm run dev in {folder}\n"


def test_a_saved_command_runs_with_bash(switchon, make, home):
    make("shop", {"package.json": DEV})
    config = home / ".config/switchon/config.json"
    config.parent.mkdir(parents=True)
    config.write_text('{"commands": {"~/dev/shop": "X=1; echo \\"$X ${BASH##*/}\\""}}')
    assert switchon("shop").stdout == "1 bash\n"


def test_unknown_name(switchon, make):
    make("shop")
    result = switchon("nope")
    assert (result.returncode, result.stdout) == (1, "")
    assert result.stderr == 'switchon: no project matches "nope"\n'


def test_a_program_that_is_not_installed(switchon, make):
    make("shop", {"package.json": DEV, "bun.lock": ""})
    result = switchon("shop")
    assert result.returncode == 1
    assert result.stderr == "switchon: bun is not installed\n"


def test_a_bad_config_is_reported(switchon, home):
    config = home / ".config/switchon/config.json"
    config.parent.mkdir(parents=True)
    config.write_text("{oops")
    result = switchon("shop")
    assert result.returncode == 1
    assert str(config) in result.stderr
    assert "Traceback" not in result.stderr


def test_no_projects_says_where_to_set_the_folders(switchon):
    result = switchon()
    assert result.returncode == 1
    assert "~/dev" in result.stderr
    assert "config.json" in result.stderr


def test_a_question_without_a_terminal_is_an_error(switchon, make):
    make("notes")
    for args in [("notes",), ()]:
        result = switchon(*args)
        assert result.returncode == 1
        assert result.stderr == "switchon: the list needs a terminal\n"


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
    assert missing_program(command, folder) == missing
