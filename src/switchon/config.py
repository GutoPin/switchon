"""The one settings file: which folders to look in and the commands you chose."""

import json
import os
from pathlib import Path


class ConfigError(Exception):
    pass


def path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or "~/.config"
    return Path(base).expanduser() / "switchon/config.json"


def load() -> dict:
    data = {"roots": ["~/dev"], "commands": {}} | _read()
    roots, commands = data["roots"], data["commands"]
    if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
        raise ConfigError(f'{path()}: "roots" must be a list of folders')
    if not isinstance(commands, dict) or not all(
        isinstance(command, str) for command in commands.values()
    ):
        raise ConfigError(f'{path()}: "commands" must map folders to commands')
    return data


def save_command(folder: Path, command: str) -> None:
    """Remember the command for a project. Refuses to touch a file it cannot read."""
    data = load()
    others = {
        key: value
        for key, value in data["commands"].items()
        if Path(key).expanduser() != folder
    }
    data["commands"] = others | {tilde(folder): command}
    # Resolved so that a config symlinked from a dotfiles repo stays a symlink.
    target = path().resolve()
    draft = target.with_suffix(".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        draft.write_text(text, encoding="utf-8")
        os.replace(draft, target)
    except OSError as error:
        raise ConfigError(f"could not save {path()}: {error.strerror}") from error


def tilde(folder: Path) -> str:
    home = Path.home()
    return f"~/{folder.relative_to(home)}" if home in folder.parents else str(folder)


def _read() -> dict:
    try:
        data = json.loads(path().read_bytes())
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise ConfigError(f"could not read {path()}: {error.strerror}") from error
    except ValueError as error:
        raise ConfigError(f"{path()} is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise ConfigError(f"{path()}: expected a JSON object")
    return data
