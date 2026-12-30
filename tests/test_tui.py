import asyncio
import json

import pytest
from conftest import SERVER, python
from textual.widgets import Input, Log, OptionList

from switchon import config, running
from switchon.detect import Project, find_projects
from switchon.tui import SwitchOn

GO = {"go.mod": "", "cmd/api/main.go": "", "cmd/worker/main.go": ""}


@pytest.fixture
def board(home):
    """Open the list, let an async function use it, and return what it chose."""

    def board(session, **commands: str):
        for name, command in commands.items():
            folder = home / "dev" / name
            folder.mkdir()
            config.save_command(folder, command)
        projects = find_projects(["~/dev"], config.load()["commands"])
        running.update(projects)
        app = SwitchOn(projects)

        async def run():
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                await session(app, pilot)

        asyncio.run(run())
        return app.return_value

    return board


def rows(app) -> list[str]:
    options = app.screen.query_one(OptionList).options
    lines = [" ".join(str(option.prompt).split()) for option in options]
    return [line for line in lines if line]


def log_text(app) -> str:
    return "\n".join(app.screen.query_one(Log).lines)


async def until(pilot, condition):
    async with asyncio.timeout(10):
        while not condition():
            await pilot.pause(0.05)


def test_rows(board, make, serve):
    make("api")
    make("blog", {"Cargo.toml": "", "src/main.rs": ""})
    make("vault", GO)
    port = serve(make("shop", {"Makefile": "dev:\n"}))

    async def session(app, pilot):
        assert rows(app) == [
            f"● shop :{port} make dev",
            "○ blog cargo run",
            "○ vault choose one (2)",
            "api no command",
        ]

    board(session)


def test_filter_and_run_here(board, home):
    async def session(app, pilot):
        await pilot.press("H", "o")
        assert rows(app) == ["○ shop make"]
        (row,) = app.screen.query_one(OptionList).render_line(0)
        assert row.style.reverse
        await pilot.press("ctrl+t")

    assert board(session, blog="ls", shop="make") == (home / "dev/shop", "make")


def test_a_choice_is_saved(board, make):
    vault = make("vault", GO)

    async def session(app, pilot):
        await pilot.press("ctrl+t", "down", "enter")

    assert board(session) == (vault, "go run ./cmd/worker")
    saved = json.loads(config.path().read_text())["commands"]
    assert saved == {"~/dev/vault": "go run ./cmd/worker"}


def test_asks_before_a_second_copy(board, make, serve):
    shop = make("shop", {"Makefile": "dev:\n"})
    serve(shop)

    async def no(app, pilot):
        await pilot.press("ctrl+t", "n")

    async def yes(app, pilot):
        await pilot.press("ctrl+t", "y")

    assert board(no) is None
    assert board(yes) == (shop, "make dev")


def test_turn_on_and_stop(board):
    async def session(app, pilot):
        await pilot.press("enter")
        await until(pilot, lambda: rows(app)[0].startswith("● shop :"))
        await pilot.press("ctrl+x")
        await until(pilot, lambda: rows(app)[0].startswith("○ shop"))

    board(session, shop=python(SERVER))


def test_a_failed_command_keeps_its_log(board):
    async def session(app, pilot):
        await pilot.press("enter")
        await until(pilot, lambda: rows(app)[0].startswith("× shop exited 3"))
        await pilot.press("ctrl+l")
        await until(pilot, lambda: "port taken" in log_text(app))

    board(session, shop="echo port taken; exit 3")


def test_restart_starts_a_new_log(board, home):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: "run 1" in log_text(app))
        await pilot.press("ctrl+r")
        await until(pilot, lambda: "run 2" in log_text(app))
        assert "run 1" not in log_text(app)

    count = f"echo x >> {home}/runs; echo run $(wc -l < {home}/runs); sleep 60"
    board(session, shop=count)


def test_answer_from_the_log(board):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: "Continue? " in log_text(app))
        await pilot.press("y", "enter")
        await until(pilot, lambda: "said y" in log_text(app))
        assert app.screen.query_one(Input).value == ""

    board(session, shop="read -p 'Continue? ' it; echo said $it; sleep 60")


def test_share(board, monkeypatch):
    monkeypatch.setattr(running, "network_address", lambda: "127.0.0.1")

    async def session(app, pilot):
        shop = app.projects[0]
        await pilot.press("enter")
        # As if the once-a-second refresh had not seen the ports yet.
        other = Project(shop.path, [], None)
        await until(pilot, lambda: running.update([other]) or len(other.ports) == 2)
        shop.ports = []
        await pilot.press("ctrl+s", "enter")
        await until(pilot, lambda: shop.url)
        await until(pilot, lambda: "shared" in rows(app)[0])
        assert shop.url in str(app.screen.query_one("#detail").content)
        await pilot.press("ctrl+s")
        await until(pilot, lambda: not shop.url)

    two = "[socket.create_server(('127.0.0.1', 0)) for _ in range(2)]"
    board(session, shop=python(f"import socket, time; s = {two}; time.sleep(60)"))
