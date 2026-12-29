import asyncio
import json
import os

import pytest
from conftest import SERVER, python
from textual.content import Content
from textual.widgets import Input, Log, OptionList

from switchon import config, running
from switchon.detect import find_projects
from switchon.tui import ProjectLog, SwitchOn

KEYS = ["enter", "tab", "ctrl+t", "ctrl+l", "ctrl+x", "ctrl+r", "ctrl+o"]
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
                app.titles = labels(app.screen)

        asyncio.run(session())
        return app.return_value, app

    return press


def text(screen) -> list[str]:
    """The rows of the visible list, with runs of spaces squeezed."""
    return [
        " ".join(str(option.prompt).split())
        for rows in screen.query(OptionList)
        for option in rows.options
        if not option.disabled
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
        f"━● shop :{a} :{b} npm run dev",
        "○━ blog npm run dev",
        "○━ vault choose one (2)",
        "○━ api no command",
    ]
    assert "switch ━● on" in app.titles
    assert "1 on 4 projects" in app.titles


def test_running_here_hands_over_the_highlighted_project(press, make):
    make("blog", {"package.json": DEV})
    shop = make("shop", {"Makefile": "dev:\n"})
    assert press("down", "ctrl+t")[0] == (shop, "make dev")


def test_the_highlighted_row_stands_out(make):
    make("blog")
    make("shop")
    app = SwitchOn(find_projects(["~/dev"], {}))

    async def session():
        async with app.run_test() as pilot:
            await pilot.pause()
            rows = app.screen.query_one(OptionList)
            first, second = (rows.render_line(y) for y in (0, 1))
            assert first.text.split()[1] == "blog"
            assert {part.style.bgcolor for part in first}.isdisjoint(
                part.style.bgcolor for part in second
            )

    asyncio.run(session())


def test_typing_filters(press, make):
    make("blog", {"package.json": DEV})
    shop = make("shop", {"package.json": DEV})
    choice, _ = press("H", "o", "ctrl+t")
    assert choice == (shop, "npm run dev")


def test_the_exact_name_is_selected(press, make):
    make("a-shop", {"package.json": DEV})
    shop = make("shop", {"package.json": DEV})
    assert press(name="shop")[1].seen[0].startswith("○━ a-shop")
    assert press("ctrl+t", name="shop")[0] == (shop, "npm run dev")


def test_keys_without_matches_do_nothing(press, make):
    make("shop", {"package.json": DEV})
    choice, app = press("z", *KEYS)
    assert (choice, app.seen) == (None, [])


def test_escape_quits(press, make):
    make("shop", {"package.json": DEV})
    choice, app = press("escape")
    assert choice is None
    assert app._exit


def test_several_options_ask_once(press, make, home):
    vault = make("vault", TWO)

    choice, _ = press("ctrl+t", "down", "enter")

    assert choice == (vault, "go run ./cmd/worker")
    assert saved(home) == {"~/dev/vault": "go run ./cmd/worker"}
    assert press("ctrl+t")[0] == choice


def test_no_options_asks_for_a_command(press, make, home):
    notes = make("notes")
    choice, _ = press("ctrl+t", "enter", "m", "a", "k", "e", "enter")
    assert choice == (notes, "make")
    assert saved(home) == {"~/dev/notes": "make"}


def test_escape_while_choosing_goes_back_without_saving(press, make, home):
    make("vault", TWO)
    choice, app = press("enter", "escape")
    assert (choice, app._exit, saved(home)) == (None, False, {})
    assert app.seen == ["○━ vault choose one (2)"]


def test_tab_changes_the_command_and_stays_in_the_list(press, make, home):
    make("shop", {"package.json": DEV})

    choice, app = press("tab", "tab", "l", "s", "enter")

    assert (choice, app._exit) == (None, False)
    assert app.seen == ["○━ shop ls"]
    assert saved(home) == {"~/dev/shop": "ls"}


def test_changing_a_typed_command_starts_from_it(press, make):
    make("notes")
    press("ctrl+t", "l", "s", "enter")
    _, app = press("tab")
    assert app.typed == ["ls"]


def test_a_running_project_asks_before_a_second_copy(press, make, serve):
    shop = make("shop", {"package.json": DEV})
    port = serve(shop)[0]

    choice, app = press("enter")
    assert choice is None
    assert f":{port}" in " ".join(app.titles)

    assert press("enter", "enter")[0] is None
    assert press("enter", "escape")[1].seen[0].startswith("━● shop")
    assert press("ctrl+t", "y")[0] == (shop, "npm run dev")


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
    assert press()[1].seen == ["○━ [red]shop go run './cmd/[id]'"]
    assert press("tab")[1].seen == ["go run './cmd/[id]'"]


def test_repeated_names_show_their_folder(press, make, home):
    make("shop", {"package.json": DEV})
    (home / "work/shop").mkdir(parents=True)
    _, app = press(roots=("~/dev", "~/work"))
    assert app.seen == ["○━ ~/dev/shop npm run dev", "○━ ~/work/shop no command"]


@pytest.fixture
def board(home):
    """Open the list with these saved commands and drive it from an async function."""

    def board(session, **commands: str):
        for name, command in commands.items():
            folder = home / "dev" / name
            folder.mkdir()
            config.save_command(folder, command)

        async def run():
            app = SwitchOn(find_projects(["~/dev"], config.load()["commands"]))
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                await session(app, pilot)
            return app

        return asyncio.run(run())

    return board


def labels(screen) -> list[str]:
    return [" ".join(str(label.render()).split()) for label in screen.query("Label")]


async def until(pilot, condition, seconds: float = 10):
    deadline = asyncio.get_running_loop().time() + seconds
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "it never happened"
        await pilot.pause(0.05)


def shows(app, words: str) -> bool:
    """Whether a row of the list, or a label of the open screen, has these words."""
    return any(words in line for line in [*text(app.screen), *labels(app.screen)])


def log_text(app) -> str:
    return "\n".join(app.screen.query_one(Log).lines)


def test_enter_turns_on_and_the_list_stays(board):
    async def session(app, pilot):
        assert text(app.screen)[0].startswith("○━ blog")
        await pilot.press("s", "enter")
        await until(pilot, lambda: shows(app, "━● shop"))
        await until(pilot, lambda: shows(app, " :"))
        assert app.projects[1].ports

    app = board(session, blog="ls", shop=python(SERVER))
    assert app.return_value is None


def test_a_project_without_ports_is_shown_as_running(board):
    async def session(app, pilot):
        await pilot.press("enter")
        await pilot.pause()
        assert text(app.screen) == ["━● shop running sleep 60"]
        assert shows(app, "1 on 1 projects")

    board(session, shop="sleep 60")


def test_a_command_that_fails_says_so_and_keeps_its_log(board):
    async def session(app, pilot):
        await pilot.press("enter")
        await until(pilot, lambda: "exited 3" in text(app.screen)[0])
        assert text(app.screen)[0].startswith("○━ shop")
        await pilot.press("ctrl+l")
        await until(pilot, lambda: "port taken" in log_text(app))
        assert shows(app, "exited 3")

    board(session, shop="echo port taken; exit 3")


def test_a_program_that_is_not_installed_is_not_started(board, home):
    async def session(app, pilot):
        await pilot.press("enter")
        await pilot.pause()
        assert [n.message for n in app._notifications] == ["nope-cli is not installed"]
        assert text(app.screen) == ["○━ shop nope-cli"]

    board(session, shop="nope-cli")


def test_enter_on_a_project_that_is_on_follows_its_log(board):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: "line 3" in log_text(app))
        await pilot.press("escape")
        await pilot.pause()
        assert text(app.screen)[0].startswith("━● shop")
        assert app.projects[0].on

    command = "for i in 1 2 3; do echo line $i; sleep 0.3; done; sleep 60"
    board(session, shop=command)


def test_the_log_stays_where_you_scrolled(board):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: "line 200" in log_text(app))
        log = app.screen.query_one(Log)
        await until(pilot, lambda: log.is_vertical_scroll_end)
        await pilot.press("pageup")
        await until(pilot, lambda: not log.is_vertical_scroll_end)
        place = log.scroll_y
        before = len(log.lines)
        await until(pilot, lambda: len(log.lines) > before)
        assert log.scroll_y == place

    board(session, shop="seq -f 'line %g' 200; while sleep 0.3; do echo more; done")


@pytest.mark.parametrize("from_log", [False, True])
def test_stop(board, from_log):
    async def session(app, pilot):
        await pilot.press("enter", *(["enter"] if from_log else []))
        await until(pilot, lambda: app.projects[0].on)
        await pilot.press("ctrl+x")
        await until(pilot, lambda: not app.projects[0].on)
        await pilot.press("escape") if from_log else None
        await pilot.pause()
        assert text(app.screen) == ["○━ shop sleep 60"]

    board(session, shop="sleep 60")


def test_stopping_twice_forces_it(board):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: "ready" in log_text(app))
        await pilot.press("ctrl+x")
        await until(pilot, lambda: shows(app, "stopping"))
        assert app.projects[0].on
        await pilot.press("ctrl+x")
        await until(pilot, lambda: not app.projects[0].on)

    command = "trap '' TERM; echo ready; while true; do sleep 0.1; done"
    board(session, shop=command)


@pytest.mark.parametrize("on", [True, False])
def test_restart(board, on):
    async def session(app, pilot):
        shop = app.projects[0]
        if on:
            await pilot.press("enter")
        first = shop.child
        await pilot.press("ctrl+r")
        await until(pilot, lambda: shop.child and shop.child is not first)
        await until(pilot, lambda: text(app.screen) == ["━● shop running sleep 60"])
        assert not first or first.returncode is not None

    board(session, shop="sleep 60")


def test_the_open_log_starts_again_with_the_project(board, home):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: "run 1" in log_text(app))
        await pilot.press("ctrl+r")
        await until(pilot, lambda: "run 2" in log_text(app))
        assert "run 1" not in log_text(app)

    count = f"echo x >> {home}/runs; echo run $(wc -l < {home}/runs); sleep 60"
    board(session, shop=count)


def test_a_project_started_elsewhere_is_left_alone(board, home, serve):
    async def session(app, pilot):
        listening = await asyncio.to_thread(serve, home / "dev/shop")
        await until(pilot, lambda: app.projects[0].ports == listening)
        for key in ("ctrl+x", "ctrl+r", "ctrl+l"):
            await pilot.press(key)
            await pilot.pause()
        messages = {n.message for n in app._notifications}
        assert messages == {"shop was started in another terminal"}
        assert app.projects[0].ports == listening

    board(session, shop="sleep 60")


def test_open_in_the_browser(board, home, serve, tmp_path, monkeypatch):
    opened = tmp_path / "opened"
    for name in ("explorer.exe", "xdg-open"):
        fake = tmp_path / "bin" / name
        fake.parent.mkdir(exist_ok=True)
        fake.write_text(f'#!/bin/sh\necho "${{0##*/}} $*" > {opened}\n')
        fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}/bin:{os.environ['PATH']}")

    async def session(app, pilot):
        async def opens(program: str, distro: str):
            monkeypatch.setenv("WSL_DISTRO_NAME", distro)
            await pilot.press("ctrl+o")
            page = f"{program} http://localhost:{listening[0]}\n"
            await until(pilot, lambda: opened.exists() and opened.read_text() == page)

        await pilot.press("ctrl+o")
        assert not opened.exists()
        listening = await asyncio.to_thread(serve, home / "dev/shop")
        await until(pilot, lambda: app.projects[0].ports == listening)
        await opens("explorer.exe", distro="Ubuntu")
        await opens("xdg-open", distro="")

    board(session, shop="sleep 60")


def test_closing_the_list_leaves_projects_on(board):
    async def session(app, pilot):
        await pilot.press("enter", "escape")

    app = board(session, shop="sleep 60")
    shop = app.projects[0]
    running.update([shop])
    assert shop.on

    async def again(app, pilot):
        await until(pilot, lambda: text(app.screen) == ["━● shop running sleep 60"])
        await pilot.press("ctrl+x")
        await until(pilot, lambda: not app.projects[0].on)

    board(again)


def test_the_selection_follows_a_project_that_moves(board):
    async def session(app, pilot):
        await pilot.press("down", "down", "enter")
        await until(pilot, lambda: text(app.screen)[0].startswith("━● shop"))
        assert app.screen.current().name == "shop"
        await pilot.press("ctrl+x")
        await until(pilot, lambda: text(app.screen)[-1].startswith("○━ shop"))
        assert app.screen.current().name == "shop"

    board(session, api="ls", blog="ls", shop="sleep 60")


def test_no_log_yet(board):
    async def session(app, pilot):
        await pilot.press("ctrl+l")
        await pilot.pause()
        assert [n.message for n in app._notifications] == ["shop has no log yet"]

    board(session, shop="ls")


def detail(app) -> str:
    panel = app.screen.query_one("#detail")
    return f"{Content.from_markup(panel.border_title).plain}\n{panel.content}"


def test_the_panel_follows_the_output_of_the_selected_project(board, home):
    async def session(app, pilot):
        assert detail(app).startswith("blog  ~/dev/blog\n")
        await pilot.press("down", "enter")
        await until(pilot, lambda: "line 3" in detail(app))
        assert detail(app).startswith("shop  ~/dev/shop\n")
        await pilot.press("down")
        await until(pilot, lambda: detail(app).startswith("blog"))
        assert "line" not in detail(app)

    command = "for i in 1 2 3; do echo line $i; sleep 0.5; done; sleep 60"
    board(session, blog="ls", shop=command)


def test_the_panel_explains_a_project_without_output(press, make):
    make("notes")
    assert "Press tab to type one" in " ".join(press()[1].titles)
    make("notes", TWO)
    assert "go run ./cmd/api go run ./cmd/worker" in " ".join(press()[1].titles)
    assert "No project matches." in press("z")[1].titles


def test_a_command_with_several_lines_takes_one_row(board):
    async def session(app, pilot):
        assert text(app.screen) == ["○━ shop echo a echo b"]
        assert "\n" not in str(app.screen.rows[0])

    board(session, shop="echo a\necho b")


@pytest.mark.parametrize("height", [10, 24, 50])
def test_the_list_fits_any_height(make, height):
    make("shop", {"package.json": DEV})
    app = SwitchOn(find_projects(["~/dev"], {}))

    async def session():
        async with app.run_test(size=(80, height)) as pilot:
            await pilot.pause()
            rows, last = (
                app.screen.query_one("#projects"),
                app.screen.query_one(".keys"),
            )
            assert rows.region.height >= 3
            assert last.region.bottom <= height
            assert app.screen.query_one("#detail").display == (height > 10)

    asyncio.run(session())


def test_looking_while_the_filter_changes(board):
    async def session(app, pilot):
        with app.prevent(Input.Changed):  # it has not arrived yet
            app.screen.query_one(Input).value = "shop"
        app.look()
        assert app.screen.current().name == "shop"

    board(session, blog="ls", shop="ls")


def test_looking_while_a_log_opens(board):
    async def session(app, pilot):
        app.push_screen(ProjectLog(app.projects[0]))
        app.look()
        await pilot.pause()
        assert app.is_running

    board(session, shop="ls")


def test_paging_never_selects_a_gap(board, home):
    names = [f"p{n:02}" for n in range(40)]
    for name in ("notes-a", "notes-b"):
        (home / "dev" / name).mkdir()

    async def session(app, pilot):
        for key in ("down", "enter", *["pagedown"] * 5, *["pageup"] * 5, "up", "up"):
            await pilot.press(key)
            await pilot.pause()
            if key != "enter":
                assert app.screen.current(), key

    board(session, **dict.fromkeys(names, "sleep 60"))


def test_answering_in_the_log(board):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: "Continue? (y/n) " in log_text(app))
        await pilot.press("y", "enter")
        await until(pilot, lambda: "said y" in log_text(app))
        assert app.screen.query_one(Input).value == ""

    question = "read -p 'Continue? (y/n) ' answer; echo said $answer; sleep 60"
    board(session, shop=question)


def test_there_is_nobody_to_answer_when_it_is_off(board):
    async def session(app, pilot):
        await pilot.press("enter", "enter")
        await until(pilot, lambda: shows(app, "exited 0"))
        assert not app.screen.query_one(Input).display
        await pilot.press("a", "enter")

    board(session, shop="echo done")
