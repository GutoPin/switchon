import asyncio
import json
import os

import pytest
from textual.widgets import Input, OptionList

from switchon import config, running
from switchon.detect import find_projects
from switchon.tui import SwitchOn

DEV = '{"scripts": {"dev": "vite"}}'
TWO = {"go.mod": "", "cmd/api/main.go": "", "cmd/worker/main.go": ""}


@pytest.fixture
def press(home):
    """Open the list, press keys, and return (what it chose, the app)."""

    def press(*keys: str, name: str = "", ask: str = "", roots=("~/dev",)):
        projects = find_projects(list(roots), config.load()["commands"])
        running.update(projects)
        first = next((p for p in projects if p.name == ask), None)
        app = SwitchOn(projects, name, first)

        async def session():
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                for key in keys:
                    await pilot.press(key)
                    await pilot.pause()
                app.seen = text(app.screen)
                app.typed = [box.value for box in app.screen.query(Input)]
                app.titles = [
                    str(label.render()) for label in app.screen.query("Label")
                ]

        asyncio.run(session())
        return app.return_value, app

    return press


def text(screen) -> list[str]:
    """The rows of the visible list, with runs of spaces squeezed."""
    return [
        " ".join(str(option.prompt).split())
        for rows in screen.query(OptionList)
        for option in rows.options
    ]


def saved(home) -> dict:
    path = home / ".config/switchon/config.json"
    return json.loads(path.read_text())["commands"] if path.exists() else {}


def test_rows_go_from_on_to_without_command(press, make, serve):
    make("blog", {"package.json": DEV})
    make("api", {"README.md": ""})
    make("vault", TWO)
    a, b = serve(make("shop", {"package.json": DEV}))

    _, app = press()

    assert app.seen == [
        f"● shop npm run dev :{a} :{b}",
        "○ blog npm run dev",
        "○ vault choose one (2)",
        "○ api no command",
    ]
    assert "4 projects · 1 on" in app.titles


def test_enter_picks_the_highlighted_project(press, make):
    make("blog", {"package.json": DEV})
    shop = make("shop", {"Makefile": "dev:\n"})
    assert press("down", "enter")[0] == (shop, "make dev")


def test_the_highlighted_row_stands_out(make):
    make("blog")
    make("shop")
    app = SwitchOn(find_projects(["~/dev"], {}))

    async def session():
        async with app.run_test() as pilot:
            await pilot.pause()
            rows = app.screen.query_one(OptionList)
            first, second = (list(rows.render_line(y))[-1].style for y in (0, 1))
            assert first.bgcolor != second.bgcolor

    asyncio.run(session())


def test_typing_filters(press, make):
    make("blog", {"package.json": DEV})
    shop = make("shop", {"package.json": DEV})
    choice, _ = press("H", "o", "enter")
    assert choice == (shop, "npm run dev")


def test_the_exact_name_goes_first(press, make):
    make("a-shop", {"package.json": DEV})
    shop = make("shop", {"package.json": DEV})
    assert press(name="shop")[1].seen[0].startswith("○ shop")
    assert press("enter", name="shop")[0] == (shop, "npm run dev")


def test_enter_without_matches_does_nothing(press, make):
    make("shop", {"package.json": DEV})
    choice, app = press("z", "enter", "tab")
    assert (choice, app.seen) == (None, [])


def test_escape_quits(press, make):
    make("shop", {"package.json": DEV})
    choice, app = press("escape")
    assert choice is None
    assert app._exit


def test_several_options_ask_once(press, make, home):
    vault = make("vault", TWO)

    choice, _ = press("enter", "down", "enter")

    assert choice == (vault, "go run ./cmd/worker")
    assert saved(home) == {"~/dev/vault": "go run ./cmd/worker"}
    assert press("enter")[0] == choice


def test_no_options_asks_for_a_command(press, make, home):
    notes = make("notes")
    choice, _ = press("enter", "enter", "m", "a", "k", "e", "enter")
    assert choice == (notes, "make")
    assert saved(home) == {"~/dev/notes": "make"}


def test_escape_while_choosing_goes_back_without_saving(press, make, home):
    make("vault", TWO)
    choice, app = press("enter", "escape")
    assert (choice, app._exit, saved(home)) == (None, False, {})
    assert app.seen == ["○ vault choose one (2)"]


def test_tab_changes_the_command_and_stays_in_the_list(press, make, home):
    make("shop", {"package.json": DEV})

    choice, app = press("tab", "tab", "l", "s", "enter")

    assert (choice, app._exit) == (None, False)
    assert app.seen == ["○ shop ls"]
    assert saved(home) == {"~/dev/shop": "ls"}


def test_changing_a_typed_command_starts_from_it(press, make):
    make("notes")
    press("enter", "l", "s", "enter")
    _, app = press("tab")
    assert app.typed == ["ls"]


def test_a_running_project_asks_before_a_second_copy(press, make, serve):
    shop = make("shop", {"package.json": DEV})
    port = serve(shop)[0]

    choice, app = press("enter")
    assert choice is None
    assert f":{port}" in " ".join(app.titles)

    assert press("enter", "enter")[0] is None
    assert press("enter", "escape")[1].seen[0].startswith("● shop")
    assert press("enter", "y")[0] == (shop, "npm run dev")


def test_a_server_started_after_opening_the_list_still_asks(press, make, serve):
    shop = make("shop", {"package.json": DEV})
    app = SwitchOn(find_projects(["~/dev"], {}))

    async def session():
        async with app.run_test() as pilot:
            await pilot.pause()
            await asyncio.to_thread(serve, shop)
            await pilot.press("enter")
            await pilot.pause()

    asyncio.run(session())
    assert app.return_value is None


def test_a_question_can_be_asked_right_away(press, make):
    vault = make("vault", TWO)
    make("vault-old", {"package.json": DEV})
    choice, _ = press("enter", name="vault", ask="vault")
    assert choice == (vault, "go run ./cmd/api")


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_a_command_that_cannot_be_saved_does_not_run(press, make, home):
    make("notes")
    (home / ".config").mkdir(mode=0o500)
    choice, app = press("enter", "l", "s", "enter")
    assert (choice, app._exit) == (None, False)
    assert [n.severity for n in app._notifications] == ["error"]


def test_names_and_commands_are_shown_as_they_are(press, make):
    make("[red]shop", {"cmd/[id]/main.go": "", "go.mod": ""})
    assert press()[1].seen == ["○ [red]shop go run './cmd/[id]'"]
    assert press("tab")[1].seen == ["go run './cmd/[id]'"]


def test_repeated_names_show_their_folder(press, make, home):
    make("shop", {"package.json": DEV})
    (home / "work/shop").mkdir(parents=True)
    _, app = press(roots=("~/dev", "~/work"))
    assert app.seen == ["○ ~/dev/shop npm run dev", "○ ~/work/shop no command"]
