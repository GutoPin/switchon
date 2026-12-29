from pathlib import Path

import pytest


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
