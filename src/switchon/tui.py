from collections import Counter
from pathlib import Path

from rich.cells import cell_len, set_cell_size
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.screen import ModalScreen, Screen
from textual.widgets import Input, Label, OptionList

from switchon import config, running
from switchon.detect import Project

NAME_WIDTH = 28
COMMAND_WIDTH = 34


class SwitchOn(App[tuple[Path, str]]):
    """Exits with the folder and the command to run, or None."""

    ENABLE_COMMAND_PALETTE = False
    BINDINGS = (Binding("ctrl+c", "quit", priority=True),)
    CSS = """
    #header, #filter { height: 1; padding: 0 1; }
    #header { text-style: bold; }
    #summary { width: 1fr; text-align: right; text-style: dim; }
    #filter { margin-bottom: 1; }
    .hint { padding: 0 1; text-style: dim; }
    Input, Input:focus { border: none; height: 1; padding: 0; background: transparent; }
    OptionList, OptionList:focus {
        border: none;
        padding: 0;
        background: transparent;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #projects { height: 1fr; margin: 0 1 1 1; }
    #projects > .option-list--option-highlighted {
        color: $block-cursor-foreground;
        background: $block-cursor-background;
        text-style: $block-cursor-text-style;
    }
    ModalScreen { align: center middle; }
    #dialog { width: 64; max-width: 100%; height: auto; border: round $primary; padding: 0 1; }
    #dialog > * { margin-bottom: 1; }
    #dialog > .hint { margin: 0; padding: 0; }
    #dialog OptionList { height: auto; max-height: 10; }
    """

    def __init__(
        self, projects: list[Project], name: str = "", ask: Project | None = None
    ) -> None:
        super().__init__()
        self.theme = "ansi-dark"  # the terminal's own colors
        self.projects, self.typed_name, self.ask = projects, name, ask

    def get_default_screen(self) -> Screen:
        return ProjectList(self.projects, self.typed_name, self.ask)


class ProjectList(Screen):
    # Priority, because the filter keeps the focus and would take these keys.
    BINDINGS = (
        Binding("enter", "run_highlighted", priority=True),
        Binding("tab", "change_command", priority=True),
        Binding("escape", "app.quit", priority=True),
        Binding("up", "move('cursor_up')", priority=True),
        Binding("down", "move('cursor_down')", priority=True),
        Binding("pageup", "move('page_up')", priority=True),
        Binding("pagedown", "move('page_down')", priority=True),
    )

    def __init__(self, projects: list[Project], name: str, ask: Project | None) -> None:
        super().__init__()
        self.projects, self.typed_name, self.ask = projects, name, ask
        self.shown: list[Project] = []
        repeated = Counter(project.name for project in projects)
        self.labels = {
            p.path: p.name if repeated[p.name] == 1 else config.tilde(p.path)
            for p in projects
        }

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Label("switchon")
            yield Label(id="summary")
        with Horizontal(id="filter"):
            yield Label("> ")
            yield Input(self.typed_name, select_on_focus=False)
        rows = OptionList(id="projects")
        rows.can_focus = False
        yield rows
        yield Label("enter run   tab change command   esc quit", classes="hint")

    def on_mount(self) -> None:
        self.show_projects()
        if self.ask:
            self.run_project(self.ask)

    def on_input_changed(self) -> None:
        self.show_projects()

    def show_projects(self, highlight: Project | None = None) -> None:
        text = self.query_one(Input).value.casefold()
        self.shown = sorted(
            (p for p in self.projects if text in p.name.casefold()),
            key=lambda p: (
                p.name.casefold() != text,
                not p.ports,
                not (p.command or p.options),
                p.name.casefold(),
            ),
        )
        rows = self.query_one("#projects", OptionList)
        rows.set_options(self.row(project) for project in self.shown)
        if self.shown:
            rows.highlighted = (
                self.shown.index(highlight) if highlight in self.shown else 0
            )
        on = sum(bool(project.ports) for project in self.projects)
        self.query_one("#summary", Label).update(
            f"{len(self.projects)} projects · {on} on"
        )

    def row(self, project: Project) -> Content:
        if project.command:
            command = project.command
        elif project.options:
            command = f"choose one ({len(project.options)})"
        else:
            command = "no command"
        width = min(NAME_WIDTH, max(map(cell_len, self.labels.values())))
        return Content.assemble(
            ("● ", "$success") if project.ports else ("○ ", "dim"),
            fit(self.labels[project.path], width),
            "  ",
            (fit(command, COMMAND_WIDTH), "" if project.command else "dim"),
            "  ",
            ports(project),
        )

    def highlighted(self) -> Project | None:
        index = self.query_one("#projects", OptionList).highlighted
        return None if index is None else self.shown[index]

    def action_move(self, action: str) -> None:
        getattr(self.query_one("#projects", OptionList), f"action_{action}")()

    def action_run_highlighted(self) -> None:
        if project := self.highlighted():
            self.run_project(project)

    def action_change_command(self) -> None:
        if project := self.highlighted():
            self.choose_command(project)

    def run_project(self, project: Project) -> None:
        # Looked up again: it may have been turned on since the list was opened.
        running.update(self.projects)
        self.show_projects(project)

        def go(confirmed: bool | None = True) -> None:
            if confirmed and project.command:
                self.app.exit((project.path, project.command))
            elif confirmed:
                self.choose_command(project, then_run=True)

        if project.ports:
            self.app.push_screen(ConfirmCopy(project), go)
        else:
            go()

    def choose_command(self, project: Project, then_run: bool = False) -> None:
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
            if then_run:
                self.app.exit((project.path, command))

        self.app.push_screen(ChooseCommand(project), save)


class ChooseCommand(ModalScreen[str]):
    BINDINGS = (Binding("escape", "dismiss"),)

    def __init__(self, project: Project) -> None:
        super().__init__()
        self.project = project

    def compose(self) -> ComposeResult:
        options, command = self.project.options, self.project.command
        with Vertical(id="dialog"):
            yield Label(f"Command for {self.project.name}", markup=False)
            if options:
                rows = OptionList(*options, markup=False)
                rows.highlighted = options.index(command) if command in options else 0
                yield rows
            yield Input(
                command if command and command not in options else "",
                placeholder="or type a command" if options else "type a command",
            )
            keys = (
                "enter choose   tab type   esc back"
                if options
                else "enter choose   esc back"
            )
            yield Label(keys, classes="hint")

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
            yield Label(
                f"{self.project.name} is already on at {ports(self.project)}",
                markup=False,
            )
            yield Label("y run another copy   esc back", classes="hint")


def ports(project: Project) -> str:
    return " ".join(f":{port}" for port in project.ports)


def fit(text: str, width: int) -> str:
    """Pad or cut to a number of terminal cells."""
    if cell_len(text) > width:
        return set_cell_size(text, width - 1) + "…"
    return set_cell_size(text, width)
