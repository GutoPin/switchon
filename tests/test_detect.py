import os

import pytest

from switchon.detect import detect, find_projects

DEV = '{"scripts": {"dev": "vite", "start": "node ."}}'


@pytest.mark.parametrize(
    ("files", "commands"),
    [
        ({"Makefile": "dev:\n\tgo run .\n", "package.json": DEV}, ["make dev"]),
        ({"package.json": DEV}, ["npm run dev"]),
        ({"package.json": '{"scripts": {"start": "node ."}}'}, ["npm run start"]),
        ({"package.json": DEV, "pnpm-lock.yaml": ""}, ["pnpm run dev"]),
        ({"package.json": DEV, "yarn.lock": ""}, ["yarn run dev"]),
        ({"package.json": DEV, "bun.lock": ""}, ["bun run dev"]),
        ({"package.json": DEV, "bun.lockb": ""}, ["bun run dev"]),
        ({"manage.py": "", "uv.lock": ""}, ["uv run manage.py runserver"]),
        ({"manage.py": ""}, [".venv/bin/python manage.py runserver"]),
        ({"go.mod": "", "main.go": ""}, ["go run ."]),
        (
            {
                "go.mod": "",
                "main.go": "",
                "cmd/worker/main.go": "",
                "cmd/api/main.go": "",
            },
            ["go run .", "go run ./cmd/api", "go run ./cmd/worker"],
        ),
        ({"go.mod": "", "util.go": ""}, []),
        ({"Cargo.toml": "", "src/main.rs": ""}, ["cargo run"]),
        ({"Cargo.toml": "", "src/lib.rs": ""}, []),
        ({"pubspec.yaml": ""}, ["flutter run"]),
        ({"compose.yaml": ""}, ["docker compose up"]),
        ({"docker-compose.yml": ""}, ["docker compose up"]),
        ({"docker-compose.yml": "", "package.json": DEV}, ["npm run dev"]),
        (
            {"package.json": DEV, "go.mod": "", "main.go": ""},
            ["npm run dev", "go run ."],
        ),
        ({"README.md": ""}, []),
    ],
)
def test_commands_from_the_files_in_the_folder(make, files, commands):
    assert detect(make("shop", files)) == commands


def test_package_manager_field_wins_over_the_lockfile(make):
    package = '{"packageManager": "pnpm@10.1.0+sha512.abc", "scripts": {"dev": "vite"}}'
    folder = make("shop", {"package.json": package, "yarn.lock": ""})
    assert detect(folder) == ["pnpm run dev"]


def test_unknown_package_manager_never_reaches_the_shell(make):
    package = '{"packageManager": "evil; rm -rf ~", "scripts": {"dev": "vite"}}'
    assert detect(make("shop", {"package.json": package})) == ["npm run dev"]


@pytest.mark.parametrize(
    "package",
    ["{not json", "", "[]", "null", '{"scripts": ["dev"]}', '{"scripts": null}', "{}"],
)
def test_unusable_package_json_is_ignored(make, package):
    folder = make("shop", {"package.json": package, "go.mod": "", "main.go": ""})
    assert detect(folder) == ["go run ."]


@pytest.mark.parametrize(
    ("makefile", "has_dev"),
    [
        ("build dev: deps\n", True),
        ("dev::\n\ttrue\n", True),
        (".PHONY: dev\n", False),
        ("dev := 1\n", False),
        ("dev ?= a:b\n", False),
        ("dev-server:\n", False),
        ("# dev: later\n", False),
        ("all:\n\tdev: x\n", False),
    ],
)
def test_only_a_real_dev_target_counts(make, makefile, has_dev):
    assert detect(make("shop", {"Makefile": makefile})) == (
        ["make dev"] if has_dev else []
    )


def test_subfolders_count_only_when_the_root_gives_nothing(make):
    subfolders = {"web/package.json": DEV, "api/go.mod": "", "api/main.go": ""}
    assert detect(make("shop", subfolders)) == [
        "cd api && go run .",
        "cd web && npm run dev",
    ]
    assert detect(make("blog", subfolders | {"package.json": DEV})) == ["npm run dev"]


def test_skipped_subfolders(make):
    skipped = [".cache", "node_modules", "dist", "build", "target", "vendor", "venv"]
    assert detect(make("shop", {f"{name}/package.json": DEV for name in skipped})) == []


def test_folder_names_are_quoted(make):
    folder = make("shop", {"my app/package.json": DEV})
    assert detect(folder) == ["cd 'my app' && npm run dev"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_an_unreadable_folder_does_not_break_the_rest(make):
    folder = make("shop", {"web/package.json": DEV})
    locked = make("shop/secret")
    locked.chmod(0)
    try:
        assert detect(folder) == ["cd web && npm run dev"]
        assert detect(locked) == []
    finally:
        locked.chmod(0o700)


def test_find_projects_lists_the_visible_folders_of_each_root(home, make):
    make("shop", {"package.json": DEV})
    make("notes")
    make(".cache")
    (home / "dev" / "todo.txt").write_text("")
    (home / "work" / "vault").mkdir(parents=True)

    projects = find_projects(["~/dev", "~/work", "~/missing"], {})

    assert [(p.name, p.options, p.command) for p in projects] == [
        ("notes", [], None),
        ("shop", ["npm run dev"], "npm run dev"),
        ("vault", [], None),
    ]


def test_saved_command_wins_over_detection(make):
    make("shop", {"package.json": DEV})
    make("vault", {"go.mod": "", "cmd/a/main.go": "", "cmd/b/main.go": ""})

    before = find_projects(["~/dev"], {})
    after = find_projects(
        ["~/dev"], {"~/dev/vault": "go run ./cmd/b", "~/dev/shop/": "make"}
    )

    assert [p.command for p in before] == ["npm run dev", None]
    assert [p.command for p in after] == ["make", "go run ./cmd/b"]
    assert after[1].options == ["go run ./cmd/a", "go run ./cmd/b"]
