import pytest

from switchon.detect import detect, find_projects

DEV = '{"scripts": {"dev": "vite", "start": "node ."}}'
GO = {"go.mod": "", "cmd/api/main.go": "", "cmd/worker/main.go": ""}


@pytest.mark.parametrize(
    ("files", "commands"),
    [
        ({"Makefile": "dev:\n\tgo run .\n", "package.json": DEV}, ["make dev"]),
        ({"Makefile": ".PHONY: dev\ndev := 1\n"}, []),
        ({"package.json": DEV}, ["npm run dev"]),
        ({"package.json": DEV, "pnpm-lock.yaml": ""}, ["pnpm run dev"]),
        ({"package.json": '{"scripts": {"start": "node ."}}'}, ["npm run start"]),
        ({"package.json": "{broken", "go.mod": "", "main.go": ""}, ["go run ."]),
        ({"manage.py": "", "uv.lock": ""}, ["uv run manage.py runserver"]),
        (GO, ["go run ./cmd/api", "go run ./cmd/worker"]),
        ({"Cargo.toml": "", "src/main.rs": ""}, ["cargo run"]),
        ({"pubspec.yaml": ""}, ["flutter run"]),
        ({"compose.yaml": ""}, ["docker compose up"]),
        ({"compose.yaml": "", "package.json": DEV}, ["npm run dev"]),
        ({"my app/package.json": DEV}, ["cd 'my app' && npm run dev"]),
        ({"node_modules/x/package.json": DEV, "README.md": ""}, []),
    ],
)
def test_detect(make, files, commands):
    assert detect(make("shop", files)) == commands


def test_package_manager_is_not_trusted(make):
    package = '{"packageManager": "evil; rm -rf ~", "scripts": {"dev": "vite"}}'
    assert detect(make("shop", {"package.json": package})) == ["npm run dev"]


def test_saved_command_wins(make):
    make("shop", {"package.json": DEV})
    make("vault", GO)
    saved = {"~/dev/shop": "make"}
    projects = find_projects(["~/dev", "~/missing"], saved)
    assert [(p.name, p.command) for p in projects] == [
        ("shop", "make"),
        ("vault", None),
    ]
