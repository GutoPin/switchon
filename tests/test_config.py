import json

import pytest

from switchon import config


@pytest.fixture
def write(home):
    def write(text: str):
        path = home / ".config/switchon/config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    return write


def test_defaults_without_a_file():
    assert config.load() == {"roots": ["~/dev"], "commands": {}}


def test_missing_keys_get_defaults(write):
    write('{"commands": {"~/dev/shop": "make"}}')
    assert config.load() == {"roots": ["~/dev"], "commands": {"~/dev/shop": "make"}}


def test_xdg_config_home_is_respected(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config.path() == tmp_path / "xdg/switchon/config.json"


def test_saving_creates_the_file(home, make):
    config.save_command(make("shop"), "make serve")

    saved = json.loads((home / ".config/switchon/config.json").read_text())
    assert saved == {"roots": ["~/dev"], "commands": {"~/dev/shop": "make serve"}}


def test_saving_keeps_everything_else(write, make):
    path = write('{"roots": ["~/x"], "theme": 1, "commands": {"~/dev/blog": "a"}}')

    config.save_command(make("shop"), "b")

    assert json.loads(path.read_text()) == {
        "roots": ["~/x"],
        "theme": 1,
        "commands": {"~/dev/blog": "a", "~/dev/shop": "b"},
    }


def test_saving_replaces_the_same_folder_written_another_way(write, home, make):
    path = write(json.dumps({"commands": {f"{home}/dev/shop/": "old"}}))

    config.save_command(make("shop"), "new")

    assert json.loads(path.read_text())["commands"] == {"~/dev/shop": "new"}


def test_saving_through_a_symlink_keeps_the_symlink(home, make):
    real = home / "dotfiles.json"
    real.write_text("{}")
    link = home / ".config/switchon/config.json"
    link.parent.mkdir(parents=True)
    link.symlink_to(real)

    config.save_command(make("shop"), "make")

    assert link.is_symlink()
    assert json.loads(real.read_text())["commands"] == {"~/dev/shop": "make"}


@pytest.mark.parametrize(
    "text",
    [
        "{oops",
        "",
        "[]",
        '{"roots": "~/dev"}',
        '{"roots": [1]}',
        '{"commands": []}',
        '{"commands": {"~/dev/shop": 1}}',
    ],
)
def test_a_bad_file_is_an_error_and_is_never_overwritten(write, make, text):
    path = write(text)

    with pytest.raises(config.ConfigError, match="config.json"):
        config.load()
    with pytest.raises(config.ConfigError, match="config.json"):
        config.save_command(make("shop"), "make")

    assert path.read_text() == text


def test_failing_to_save_is_a_config_error(home, make):
    (home / ".config").write_text("a file where the folder should be")
    with pytest.raises(config.ConfigError):
        config.save_command(make("shop"), "make")
