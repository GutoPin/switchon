import json

import pytest

from switchon import config


def test_saving_keeps_the_rest(make):
    config.save_command(make("blog"), "a")
    data = json.loads(config.path().read_text()) | {"roots": ["~/x"], "other": 1}
    config.path().write_text(json.dumps(data))

    config.save_command(make("shop"), "b")

    assert json.loads(config.path().read_text()) == {
        "roots": ["~/x"],
        "commands": {"~/dev/blog": "a", "~/dev/shop": "b"},
        "other": 1,
    }


@pytest.mark.parametrize("text", ["{broken", "[]", '{"roots": "~/dev"}'])
def test_a_broken_file_is_not_overwritten(make, text):
    config.path().parent.mkdir(parents=True)
    config.path().write_text(text)
    with pytest.raises(config.ConfigError):
        config.save_command(make("shop"), "make")
    assert config.path().read_text() == text
