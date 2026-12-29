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

ON, OFF = "━●", "○━"

THEME = Theme(
    name="switchon",
    background="#0c0c0c",
    surface="#161616",
    panel="#2a2a2a",
    foreground="#ededed",
    primary="#ffc857",
    error="#ff7a6b",
    variables={"muted": "#949494", "faint": "#6e6e6e"},
)
# What Textual paints links, numbers and paths with in a log.
ANSI = TerminalTheme(
    (12, 12, 12),
    (237, 237, 237),
    [
        (42, 42, 42),
        (255, 122, 107),
        (168, 204, 140),
        (255, 200, 87),
        (138, 180, 248),
        (200, 180, 160),
        (255, 200, 87),
        (237, 237, 237),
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
    Screen { padding: 1 2; }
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
        color: $foreground;
        background: $panel;
        text-style: none;
    }
    .header { height: 1; padding: 0 1; }
    .end { width: 1fr; text-align: right; }
    .keys { margin-top: 1; padding: 0 1; }

    #filter { width: 1fr; margin: 0 3; }
    #projects { height: 1fr; margin-top: 1; }
    #detail {
        width: 1fr;
        height: 11;
        margin-top: 1;
        padding: 0 1;
        color: $muted;
        border-top: solid $panel;
        border-title-color: $foreground;
        border-title-style: bold;
    }
    .-short #detail { height: 6; }
    .-tiny #detail { display: none; }

    Log { height: 1fr; margin-top: 1; padding: 0 1; background: transparent; }
    #answer { margin-top: 1; padding: 0 1; }

    ModalScreen { align: center middle; background: $background 70%; }
    #dialog { width: 64; max-width: 100%; height: auto; padding: 1 3; background: $surface; }
    #dialog Horizontal { height: 1; }
    #dialog OptionList { height: auto; max-height: 10; margin: 1 0; }
    #dialog OptionList:blur > .option-list--option-highlighted { background: $surface; }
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
            if not project.holder:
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
        if project.on and not project.holder:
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
        # What is in each line of the list: a project, or None for a gap.
        self.lines: list[Project | None] = []
        self.rows: list[Content] = []
        repeated = Counter(project.name for project in self.app.projects)
        self.labels = {
            p.path: p.name if repeated[p.name] == 1 else config.tilde(p.path)
            for p in self.app.projects
        }
        self.name_width = min(NAME_WIDTH, max(map(cell_len, self.labels.values())))

    def compose(self) -> ComposeResult:
        with Horizontal(classes="header"):
            yield Label(id="name")
            yield Input(
                self.typed_name,
                placeholder="type to filter",
                select_on_focus=False,
                id="filter",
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
        on, off, empty = [], [], []
        for project in sorted(projects, key=lambda p: p.name.casefold()):
            if text in project.name.casefold():
                runnable = project.command or project.options
                group = on if project.on else off if runnable else empty
                group.append(project)

        self.lines = []
        for group in (on, off, empty):
            self.lines += [None, *group] if self.lines and group else group
        rows = [self.row(line) if line else Content(" ") for line in self.lines]
        options = self.query_one("#projects", OptionList)
        if rows != self.rows:  # setting them again would lose the scroll position
            self.rows = rows
            options.set_options(
                Option(row, disabled=not line)
                for row, line in zip(rows, self.lines, strict=True)
            )
        if rows:
            found = highlight and highlight in self.lines
            options.highlighted = self.lines.index(highlight) if found else 0

        lit = sum(project.on for project in projects)
        style = "bold $primary" if lit else "$faint"
        self.put(
            "#name",
            Content.assemble(("switch ", "bold"), (f"{ON if lit else OFF} on", style)),
        )
        self.put(
            "#summary",
            Content.assemble(
                (f"{lit} on", style), (f"  {len(projects)} projects", "$muted")
            ),
        )
        self.show_current()

    def show_current(self) -> None:
        """Show the details of the selected project and what can be done with it."""
        project = self.current()
        if not project:
            self.query_one("#detail").border_title = None
            self.put("#detail", "No project matches.")
            self.put(".keys", keys("esc quit"))
            return
        folder = (f" {config.tilde(project.path)}", "not bold $faint")
        title = Content.assemble(project.name, " ", folder)
        self.query_one("#detail").border_title = title
        self.put("#detail", self.detail(project))
        if project.holder:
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
        room = max(1, self.query_one("#detail").content_size.height)
        output = logs.last_lines(logs.path(project.path), room)
        if project.on and not project.holder:
            lines = ["Started in another terminal, its output is there."]
        elif output:
            lines = output
        elif project.command:
            lines = ["Its output will be here once you turn it on."]
        elif project.options:
            lines = project.options[:room]
        else:
            lines = ["No command found. Press tab to type one."]
        return Content("\n".join(lines))

    def row(self, project: Project) -> Content:
        switch, name, command = (f"{OFF} ", "$faint"), "", "$muted"
        state_style = "$muted"
        if project.on:
            switch, name, state_style = (f"{ON} ", "$primary"), "bold", "$primary"
        elif project.exit_code:
            switch, state_style = (f"{OFF} ", "$error"), "$error"
        if project.command:
            text = " ".join(project.command.split())
        elif project.options:
            text = f"choose one ({len(project.options)})"
        else:
            text, name, command = "no command", "$faint", "$faint"
        return Content.assemble(
            " ",
            switch,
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
        getattr(self.query_one("#projects", OptionList), f"action_{action}")()

    def action_enter(self) -> None:
        project = self.current()
        if project and project.holder:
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
    BINDINGS = (
        Binding("escape", "dismiss"),
        Binding("up", "scroll('scroll_up')", priority=True),
        Binding("down", "scroll('scroll_down')", priority=True),
        Binding("pageup", "scroll('page_up')", priority=True),
        Binding("pagedown", "scroll('page_down')", priority=True),
    )

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project
        self.run = project.child
        self.tail = logs.Tail(logs.path(project.path))

    def compose(self) -> ComposeResult:
        with Horizontal(classes="header"):
            yield Label(
                Content.assemble(
                    (self.project.name, "bold"),
                    (f"  {self.project.command or ''}", "$muted"),
                )
            )
            yield Label(id="state", classes="end")
        log = Log(highlight=True, max_lines=10_000)
        log.can_focus = False
        yield log
        yield Input(placeholder="type an answer, enter sends it", id="answer")
        yield Label(classes="keys")

    def on_mount(self) -> None:
        self.show_state()
        self.follow()
        self.set_interval(0.2, self.follow)

    def current(self) -> Project:
        return self.project

    def action_scroll(self, action: str) -> None:
        getattr(self.query_one(Log), f"action_{action}")()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        running.answer(self.project, event.value)
        event.input.clear()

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
        switch = (f"{ON} ", "$primary") if self.project.on else (f"{OFF} ", "$faint")
        self.put("#state", Content.assemble(switch, state(self.project) or "off"))
        answer = self.query_one("#answer")
        if answer.display != bool(self.project.holder):
            answer.display = bool(self.project.holder)
            answer.focus()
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
            yield Label(Content.styled(state(self.project), "$primary"))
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
