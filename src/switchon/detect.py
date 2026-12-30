"""Work out how to run a project from the files in its folder. Only reads."""

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from subprocess import Popen

LOCKFILES = {
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "bun.lock": "bun",
    "bun.lockb": "bun",
    "package-lock.json": "npm",
}
COMPOSE_FILES = (
    "compose.yaml",
    "compose.yml",
    "docker-compose.yaml",
    "docker-compose.yml",
)
SKIPPED_FOLDERS = {"node_modules", "dist", "build", "target", "vendor", "venv"}


@dataclass(eq=False)
class Project:
    path: Path
    options: list[str]
    command: str | None
    ports: list[int] = field(default_factory=list)
    # Only for projects turned on from the list:
    holder: int | None = None  # the process that keeps its terminal and its log
    groups: set[int] = field(default_factory=set)
    url: str = ""  # where the network finds it, while it is shared
    relay: int | None = None  # the process that shares it
    child: Popen | None = None
    ending: str = ""  # "stopping" or "restarting", until it is off
    exit_code: int | None = None

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def on(self) -> bool:
        return bool(self.ports or self.holder)


def find_projects(
    roots: list[str], commands: dict[str, str], name: str = ""
) -> list[Project]:
    """The visible folders of each root, with the saved command or the detected one.

    With a name, only the folders called that or, if there are none, containing it.
    """
    saved = {Path(folder).expanduser(): command for folder, command in commands.items()}
    folders = [
        path for root in roots for path in _visible_folders(Path(root).expanduser())
    ]
    # Filtered before detecting: one project on a slow disk would delay all the others.
    wanted = name.casefold()
    folders = [p for p in folders if p.name.casefold() == wanted] or [
        p for p in folders if wanted in p.name.casefold()
    ]
    projects = []
    for path in dict.fromkeys(folders):
        options = detect(path)
        only = options[0] if len(options) == 1 else None
        projects.append(Project(path, options, saved.get(path, only)))
    return projects


def detect(folder: Path) -> list[str]:
    """The commands that can run this project, relative to its folder."""
    return _commands_in(folder) or [
        f"cd {shlex.quote(sub.name)} && {command}"
        for sub in _visible_folders(folder)
        if sub.name not in SKIPPED_FOLDERS
        for command in _commands_in(sub)
    ]


def _visible_folders(folder: Path) -> list[Path]:
    try:
        return sorted(
            p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".")
        )
    except OSError:
        return []


def _commands_in(folder: Path) -> list[str]:
    try:
        return _apply_rules(folder)
    except OSError:
        return []


def _apply_rules(folder: Path) -> list[str]:
    if _has_dev_target(folder / "Makefile"):
        return ["make dev"]

    commands = []
    if script := _node_script(folder):
        commands.append(script)
    if (folder / "manage.py").is_file():
        python = "uv run" if (folder / "uv.lock").is_file() else ".venv/bin/python"
        commands.append(f"{python} manage.py runserver")
    if (folder / "go.mod").is_file():
        if (folder / "main.go").is_file():
            commands.append("go run .")
        for main in sorted(folder.glob("cmd/*/main.go")):
            commands.append(f"go run {shlex.quote(f'./cmd/{main.parent.name}')}")
    if (folder / "Cargo.toml").is_file() and (folder / "src/main.rs").is_file():
        commands.append("cargo run")
    if (folder / "pubspec.yaml").is_file():
        commands.append("flutter run")
    if not commands and any((folder / name).is_file() for name in COMPOSE_FILES):
        commands.append("docker compose up")
    return commands


def _has_dev_target(makefile: Path) -> bool:
    if not makefile.is_file():
        return False
    for line in makefile.read_text(errors="replace").splitlines():
        targets, colon, rest = line.partition(":")
        if not colon or line.startswith("\t") or re.search("[#=]", targets):
            continue
        # "dev := x" and "dev ::= x" assign variables.
        if "dev" in targets.split() and not rest.startswith(("=", ":=")):
            return True
    return False


def _node_script(folder: Path) -> str | None:
    package_json = folder / "package.json"
    if not package_json.is_file():
        return None
    try:
        package = json.loads(package_json.read_bytes())
    except ValueError:
        return None
    scripts = package.get("scripts") if isinstance(package, dict) else None
    if not isinstance(scripts, dict):
        return None
    for script in ("dev", "start"):
        if script in scripts:
            return f"{_node_manager(folder, package)} run {script}"
    return None


def _node_manager(folder: Path, package: dict) -> str:
    # The result goes into a shell command, so only known names are accepted.
    declared = str(package.get("packageManager")).partition("@")[0]
    if declared in LOCKFILES.values():
        return declared
    for lockfile, manager in LOCKFILES.items():
        if (folder / lockfile).is_file():
            return manager
    return "npm"
