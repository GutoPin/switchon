import os
import subprocess
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from rich.cells import cell_len, set_cell_size
from rich.terminal_theme import TerminalTheme
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.screen import ModalScreen, Screen
from textual.theme import Theme
from textual.widgets import Input, Label, Log, OptionList
from textual.widgets.option_list import Option

from switchon import config, logs, running
from switchon.detect import Project

NAME_WIDTH = 28
STATE_WIDTH = 14

SWITCH = """\
           ▀ ▄        ▄
█▀▀▀ █   █ █ █▀▀ █▀▀▀ █▀▀█
▀▀▀█ █ █ █ █ █   █    █  █
▀▀▀▀ ▀▀▀▀▀ ▀ ▀▀▀ ▀▀▀▀ ▀  ▀"""
ON = """\

█▀▀█ █▀▀▄
█  █ █  █
▀▀▀▀ ▀  ▀"""

THEME = Theme(
    name="switchon",
    background="#0a0a0a",
    surface="#141414",
    panel="#1e1e1e",
    foreground="#eeeeee",
    primary="#fab283",
    accent="#9d7cd8",
    success="#7fd88f",
    warning="#f5a742",
    error="#e06c75",
    variables={"muted": "#8a8a8a", "faint": "#606060"},
)

# What Textual paints links, numbers and paths with in a log.
ANSI = TerminalTheme(
    (10, 10, 10),
    (238, 238, 238),
    [
        (30, 30, 30),
        (224, 108, 117),
        (127, 216, 143),
        (245, 167, 66),
        (92, 156, 245),
        (157, 124, 216),
        (86, 182, 194),
        (238, 238, 238),
    ],
)


class SwitchOn(App[tuple[Path, str]]):
    """Exits with a folder and the command to run in this terminal, or None."""

    ENABLE_COMMAND_PALETTE = False
    BINDINGS = (Binding("ctrl+c", "quit", priority=True),)
    CSS = """
    * {
        scrollbar-color: $panel;
        scrollbar-background: $background;
        scrollbar-corner-color: $background;
    }
    Screen { align-horizontal: center; padding: 1 2; }
    Label { text-wrap: nowrap; text-overflow: ellipsis; }
    Input, Input:focus { border: none; height: 1; padding: 0; background: transparent; }
    Input > .input--placeholder { color: $faint; }
    OptionList, OptionList:focus {
        border: none;
        padding: 0;
        background: transparent;
        background-tint: transparent;
        text-wrap: nowrap;
        text-overflow: ellipsis;
        scrollbar-size-vertical: 1;
    }
    OptionList > .option-list--option-highlighted,
    OptionList:focus > .option-list--option-highlighted {
        color: $background;
        background: $primary;
        text-style: bold;
    }
    .page { max-width: 100; height: 1fr; }
    .box { height: auto; border-left: heavy $primary; padding: 1 2; background: $panel; }
    .end { width: 1fr; text-align: right; }
    .keys { margin-top: 1; padding: 0 1; }

    #logo { height: 4; margin: 1 0 2 0; align-horizontal: center; }
    #switch { color: $faint; margin-right: 1; }
    #on { color: $foreground; }
    #summary { margin-top: 1; }
    #projects { height: 1fr; margin-top: 1; }
    #detail {
        width: 1fr;
        height: 9;
        margin-top: 1;
        padding: 0 2;
        border-left: heavy $faint;
        background: $surface;
    }
    .-short #logo, .-tiny #logo, .-tiny #detail { display: none; }
    .-short .box, .-tiny .box { padding: 0 2; }
    .-short #summary, .-tiny #summary { margin-top: 0; }
    .-short #detail { height: 5; }

    Log { height: 1fr; margin-top: 1; padding: 0 1; background: transparent; }

    ModalScreen { align: center middle; background: $background 70%; }
    #dialog { width: 64; max-width: 100%; height: auto; padding: 1 3; background: $surface; }
    #dialog Horizontal { height: 1; }
    #dialog OptionList { height: auto; max-height: 10; margin: 1 0; }
    #dialog OptionList:blur > .option-list--option-highlighted {
        color: $foreground;
        background: $panel;
    }
    #dialog Input { width: 1fr; }
    #dialog .keys { padding: 0; }
    """

    def __init__(
        self, projects: list[Project], name: str = "", ask: Project | None = None
    ) -> None:
        super().__init__()
        self.register_theme(THEME)
        self.theme = THEME.name
        self.ansi_theme_dark = ANSI
        self.projects, self.typed_name, self.ask = projects, name, ask

    def get_default_screen(self) -> Screen:
        return ProjectList(self.typed_name, self.ask)

    def on_mount(self) -> None:
        self.set_interval(1, self.look)

    def look(self) -> None:
        """Find out what is on now and show it."""
        running.update(self.projects)
        for project in self.projects:
            if not project.groups:
                self.settle(project)
        for screen in self.screen_stack:
            if isinstance(screen, ProjectScreen) and screen.is_mounted:
                screen.show_state()

    def settle(self, project: Project) -> None:
        """Follow up on a project that may have just ended."""
        child, ending = project.child, project.ending
        project.child, project.ending = None, ""
        if ending == "restarting":
            self.turn_on(project)
        elif child and not ending:
            project.exit_code = child.returncode

    def turn_on(self, project: Project) -> None:
        project.exit_code = None
        if missing := running.missing_program(project.command, project.path):
            self.say(f"{missing} is not installed")
            return
        try:
            running.start(project)
        except OSError as error:
            self.say(f"could not turn on {project.name}: {error}")
        self.look()

    def turn_off(self, project: Project, ending: str = "stopping") -> None:
        # Asking again means that the polite way did not work.
        running.stop(project, force=bool(project.ending))
        project.ending = ending
        self.look()

    def say(self, message: str) -> None:
        self.notify(message, severity="warning", markup=False)


class ProjectScreen(Screen):
    """A screen with a current project, and the keys that act on it."""

    app: SwitchOn
    # Priority, because the filter keeps the focus and would take these keys.
    BINDINGS = (
        Binding("ctrl+x", "stop", priority=True),
        Binding("ctrl+r", "restart", priority=True),
        Binding("ctrl+o", "open", priority=True),
    )

    def current(self) -> Project | None:
        raise NotImplementedError

    def show_state(self) -> None:
        raise NotImplementedError

    def put(self, selector: str, content: Content | str) -> None:
        """Change a label, without painting the screen again when it is the same."""
        label = self.query_one(selector, Label)
        if label.content != content:
            label.update(content)

    def is_ours(self, project: Project) -> bool:
        if project.on and not project.groups:
            self.app.say(f"{project.name} was started in another terminal")
            return False
        return True

    def action_stop(self) -> None:
        project = self.current()
        if project and project.on and self.is_ours(project):
            self.app.turn_off(project)

    def action_restart(self) -> None:
        project = self.current()
        if not project or not project.command or not self.is_ours(project):
            return
        if project.on:
            self.app.turn_off(project, "restarting")
        else:
            self.app.turn_on(project)

    def action_open(self) -> None:
        project = self.current()
        if not project or not project.ports:
            return
        browser = "explorer.exe" if os.environ.get("WSL_DISTRO_NAME") else "xdg-open"
        try:
            # Not waited on: explorer.exe exits with 1 even when it opened the page.
            subprocess.Popen(
                [browser, f"http://localhost:{project.ports[0]}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self.app.say(f"could not open a browser: {browser} is not installed")


class ProjectList(ProjectScreen):
    VERTICAL_BREAKPOINTS: ClassVar = [(0, "-tiny"), (16, "-short"), (34, "-tall")]
    BINDINGS = (
        Binding("enter", "enter", priority=True),
        Binding("ctrl+t", "run_here", priority=True),
        Binding("ctrl+l", "log", priority=True),
        Binding("tab", "change_command", priority=True),
        Binding("escape", "app.quit", priority=True),
        Binding("up", "move('cursor_up')", priority=True),
        Binding("down", "move('cursor_down')", priority=True),
        Binding("pageup", "move('page_up')", priority=True),
        Binding("pagedown", "move('page_down')", priority=True),
    )

    def __init__(self, name: str, ask: Project | None) -> None:
        super().__init__()
        self.typed_name, self.ask = name, ask
        # What is in each line of the list: a project, or None for a heading.
        self.lines: list[Project | None] = []
        self.rows: list[Content] = []
        self.marked: int | None = None
        repeated = Counter(project.name for project in self.app.projects)
        self.labels = {
            p.path: p.name if repeated[p.name] == 1 else config.tilde(p.path)
            for p in self.app.projects
        }
        self.name_width = min(NAME_WIDTH, max(map(cell_len, self.labels.values())))

    def compose(self) -> ComposeResult:
        with Vertical(classes="page"):
            with Horizontal(id="logo"):
                yield Label(SWITCH, id="switch")
                yield Label(ON, id="on")
            with Vertical(classes="box"):
                yield Input(
                    self.typed_name,
                    placeholder="Type to filter your projects",
                    select_on_focus=False,
                )
                yield Label(id="summary")
            rows = OptionList(id="projects")
            rows.can_focus = False
            yield rows
            yield Label(id="detail")
            yield Label(classes="keys")

    def on_mount(self) -> None:
        self.show_projects()
        if self.ask:
            self.run_project(self.ask, here=True)

    def on_input_changed(self) -> None:
        self.show_projects()

    def on_option_list_option_highlighted(self) -> None:
        self.show_current()

    def on_resize(self) -> None:
        self.call_after_refresh(self.show_current)

    def show_state(self) -> None:
        self.show_projects(self.current())

    def show_projects(self, highlight: Project | None = None) -> None:
        text = self.query_one(Input).value.casefold()
        projects = self.app.projects
        exact = (p for p in projects if p.name.casefold() == text)
        highlight = highlight or next(exact, None)
        groups: dict[str, list[Project]] = {"On": [], "Projects": [], "No command": []}
        for project in sorted(projects, key=lambda p: p.name.casefold()):
            if text not in project.name.casefold():
                continue
            runnable = project.command or project.options
            group = "On" if project.on else "Projects" if runnable else "No command"
            groups[group].append(project)

        self.lines, rows = [], []
        for group, members in groups.items():
            if members:
                gap = "\n" if rows else ""
                rows.append(Content.styled(f"{gap} {group}", "bold $accent"))
                self.lines += [None, *members]
                rows += map(self.row, members)
        options = self.query_one("#projects", OptionList)
        if rows != self.rows:  # setting them again would lose the scroll position
            self.rows, self.marked = rows, None
            options.set_options(
                Option(row, disabled=not project)
                for row, project in zip(rows, self.lines, strict=True)
            )
        if rows:
            # The first line is a heading.
            found = highlight and highlight in self.lines
            options.highlighted = self.lines.index(highlight) if found else 1
        on = sum(project.on for project in projects)
        self.put(
            "#summary",
            Content.assemble(
                (f"{on} on", "$primary" if on else "$muted"),
                (f"  {len(projects)} projects", "$muted"),
            ),
        )
        self.show_current()

    def show_current(self) -> None:
        """Mark the selected row, and show its details and what can be done with it."""
        options = self.query_one("#projects", OptionList)
        index = options.highlighted
        if index != self.marked:
            if self.marked is not None:
                options.replace_option_prompt_at_index(
                    self.marked, self.rows[self.marked]
                )
            if index is not None:  # in one color, to be readable over the bar
                options.replace_option_prompt_at_index(
                    index, Content(self.rows[index].plain)
                )
            self.marked = index

        project = self.current()
        if not project:
            self.put("#detail", Content.styled("No project matches.", "$muted"))
            self.put(".keys", keys("esc quit"))
            return
        self.put("#detail", self.detail(project))
        if project.groups:
            actions = ["enter logs", "ctrl+x stop", "ctrl+r restart"]
        elif project.on:
            actions = ["enter run a copy", "tab command"]
        else:
            actions = ["enter turn on", "ctrl+t run here", "tab command"]
            if logs.path(project.path).exists():
                actions.append("ctrl+l log")
        if project.ports:
            actions.append("ctrl+o open")
        self.put(".keys", keys(*actions, "esc quit"))

    def detail(self, project: Project) -> Content:
        room = max(1, self.query_one("#detail").content_size.height - 1)
        output = logs.last_lines(logs.path(project.path), room)
        if project.on and not project.groups:
            lines = ["Started in another terminal, its output is there."]
        elif output:
            lines = output
        elif project.command:
            lines = ["Its output will be here once you turn it on."]
        elif project.options:
            lines = project.options[:room]
        else:
            lines = ["No command found. Press tab to type one."]
        return Content.assemble(
            (project.name, "bold"),
            (f"  {config.tilde(project.path)}\n", "$faint"),
            ("\n".join(lines), "$muted"),
        )

    def row(self, project: Project) -> Content:
        name, command = "", "$muted"
        if project.on:
            light, name, state_style = ("● ", "$success"), "bold", "$success"
        elif project.exit_code:
            light, state_style = ("✗ ", "$error"), "$error"
        else:
            light, state_style = ("○ ", "$faint"), "$muted"
        if project.command:
            text = " ".join(project.command.split())
        elif project.options:
            text = f"choose one ({len(project.options)})"
        else:
            text, name, command = "no command", "$faint", "$faint"
        return Content.assemble(
            " ",
            light,
            (fit(self.labels[project.path], self.name_width), name),
            "  ",
            (fit(state(project), STATE_WIDTH), state_style),
            "  ",
            (text, command),
        )

    def current(self) -> Project | None:
        index = self.query_one("#projects", OptionList).highlighted
        return None if index is None else self.lines[index]

    def action_move(self, action: str) -> None:
        options = self.query_one("#projects", OptionList)
        getattr(options, f"action_{action}")()
        if options.highlighted is None:  # a page up that ended in the first heading
            options.action_first()

    def action_enter(self) -> None:
        project = self.current()
        if project and project.groups:
            self.app.push_screen(ProjectLog(project))
        elif project:
            self.run_project(project)

    def action_run_here(self) -> None:
        if project := self.current():
            self.run_project(project, here=True)

    def action_log(self) -> None:
        project = self.current()
        if not project or not self.is_ours(project):
            return
        if logs.path(project.path).exists():
            self.app.push_screen(ProjectLog(project))
        else:
            self.app.say(f"{project.name} has no log yet")

    def action_change_command(self) -> None:
        if project := self.current():
            self.choose_command(project)

    def run_project(self, project: Project, here: bool = False) -> None:
        """Turn it on and stay, or leave the list and run it in this terminal."""
        self.app.look()  # it may have been turned on elsewhere a moment ago

        def go() -> None:
            if not project.command:
                self.choose_command(project, then=go)
            elif here:
                self.app.exit((project.path, project.command))
            else:
                self.app.turn_on(project)

        if project.on:
            self.app.push_screen(
                ConfirmCopy(project), lambda yes: go() if yes else None
            )
        else:
            go()

    def choose_command(
        self, project: Project, then: Callable[[], None] | None = None
    ) -> None:
        def save(command: str | None) -> None:
            if not command:
                return
            try:
                config.save_command(project.path, command)
            except config.ConfigError as error:
                self.app.notify(str(error), severity="error", markup=False)
                return
            project.command = command
            self.show_projects(project)
            if then:
                then()

        self.app.push_screen(ChooseCommand(project), save)


class ProjectLog(ProjectScreen):
    BINDINGS = (Binding("escape", "dismiss"),)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.run = project.child
        self.tail = logs.Tail(logs.path(project.path))

    def compose(self) -> ComposeResult:
        with Horizontal(classes="box"):
            yield Label(
                Content.assemble(
                    (self.project.name, "bold"),
                    (f"  {self.project.command or ''}", "$muted"),
                )
            )
            yield Label(id="state", classes="end")
        yield Log(highlight=True, max_lines=10_000)
        yield Label(classes="keys")

    def on_mount(self) -> None:
        self.show_state()
        self.follow()
        self.set_interval(0.2, self.follow)

    def current(self) -> Project:
        return self.project

    def follow(self) -> None:
        log = self.query_one(Log)
        if self.project.child and self.project.child is not self.run:
            self.run = self.project.child
            self.tail = logs.Tail(logs.path(self.project.path))
            log.clear()
        if text := self.tail.read():
            # Stays where it is if you scrolled up to read something.
            log.write(text, scroll_end=log.is_vertical_scroll_end)

    def show_state(self) -> None:
        light = ("● ", "$success") if self.project.on else ("○ ", "$faint")
        self.put("#state", Content.assemble(light, state(self.project) or "off"))
        actions = ["ctrl+r turn on"]
        if self.project.on:
            actions = ["ctrl+x stop", "ctrl+r restart"]
        if self.project.ports:
            actions.append("ctrl+o open")
        self.put(".keys", keys(*actions, "esc back"))


class ChooseCommand(ModalScreen[str]):
    BINDINGS = (Binding("escape", "dismiss"),)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project

    def compose(self) -> ComposeResult:
        options, command = self.project.options, self.project.command
        with Vertical(id="dialog"):
            yield from title(f"Command for {self.project.name}")
            if options:
                rows = OptionList(*options, markup=False)
                rows.highlighted = options.index(command) if command in options else 0
                yield rows
            with Horizontal():
                yield Label(Content.styled("> ", "$muted"))
                yield Input(
                    command if command and command not in options else "",
                    placeholder="or type a command" if options else "type a command",
                )
            actions = ["enter choose", "tab type"] if options else ["enter choose"]
            yield Label(keys(*actions), classes="keys")

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self.project.options[event.option_index])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if command := event.value.strip():
            self.dismiss(command)


class ConfirmCopy(ModalScreen[bool]):
    BINDINGS = (Binding("y", "dismiss(True)"), Binding("escape,n", "dismiss(False)"))

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield from title(f"{self.project.name} is already on")
            yield Label(Content.styled(state(self.project), "$success"))
            yield Label(keys("y run another copy"), classes="keys")


def title(text: str) -> ComposeResult:
    with Horizontal():
        yield Label(Content.styled(text, "bold"))
        yield Label(Content.styled("esc", "$muted"), classes="end")


def keys(*actions: str) -> Content:
    """The first word of each action is its key."""
    parts = []
    for action in actions:
        key, _, does = action.partition(" ")
        parts += [(key, "$foreground"), (f" {does}   ", "$muted")]
    return Content.assemble(*parts)


def state(project: Project) -> str:
    if not project.on:
        return "" if project.exit_code is None else f"exited {project.exit_code}"
    where = " ".join(f":{port}" for port in project.ports) or "running"
    return f"{where} {project.ending}".rstrip()


def fit(text: str, width: int) -> str:
    """Pad or cut to a number of terminal cells."""
    if cell_len(text) > width:
        return set_cell_size(text, width - 1) + "…"
    return set_cell_size(text, width)
