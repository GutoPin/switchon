# switchon

[![ci](https://github.com/GutoPin/switchon/actions/workflows/ci.yml/badge.svg)](https://github.com/GutoPin/switchon/actions/workflows/ci.yml)

Turn your local projects on and off from one terminal screen.

![Turning on two projects, sharing one with the network, answering a question from the other](assets/demo.gif)

In a folder full of projects, one starts with `npm run dev`, the next with `cargo run`, and another needs a `cd web` first. switchon reads the files in each folder, works out the command and puts them all in a list. Press enter to turn one on.

Projects keep running after you close the list or the terminal. Open `switchon` again and they are there, with their ports and logs.

## Install

You need Linux or WSL, and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```sh
uv tool install git+https://github.com/GutoPin/switchon
switchon
```

It looks for projects in `~/dev`. If yours are somewhere else, change `roots` in the [configuration](#configuration).

To get the latest version, run `switchon update`.

## Usage

Type to filter the list. The panel below it shows the last lines printed by the selected project.

Green means on, with its port. Yellow is running without a port, or stopping. Red is a command that failed. The colors are the ones in your terminal theme.

| Key | What it does |
| --- | --- |
| `enter` | Turn the project on. If it is already on, open its log |
| `ctrl+x` | Stop it. Press it again to kill it |
| `ctrl+r` | Restart it |
| `ctrl+o` | Open it in the browser |
| `ctrl+s` | Share it with your network. Press it again to stop sharing |
| `ctrl+l` | See the log of the last run, even if it failed |
| `ctrl+t` | Leave the list and run it in this terminal |
| `tab` | Change its command |
| `esc` | Quit. What you turned on stays on |

If a command asks something, open its log, type the answer and press enter. Menus that use the arrow keys do not work there, so run those with `ctrl+t`.

`switchon shop` skips the list and runs that project in the current terminal. Part of the name is enough.

## Sharing

`ctrl+s` gives you an address like `http://192.168.1.20:4700` that other devices on the same Wi-Fi can open, even if the dev server only listens on localhost. Live reload and https work too. It lasts until you press `ctrl+s` again, or stop or restart the project. You can only share projects you turned on from the list.

Anyone on that network can open it, so avoid it on public Wi-Fi.

It always uses a port from 4700 to 4709. If you have a firewall, let those in.

On WSL you need [mirrored networking](https://learn.microsoft.com/windows/wsl/networking#mirrored-mode-networking), which is `networkingMode=mirrored` under `[wsl2]` in `.wslconfig`. The first time you share something, Windows asks for administrator permission to add a firewall rule. The rule is called `switchon` and lets devices on your local network reach those ten ports. The Windows machine itself cannot open the shared address by default, so use `localhost` there.

If the page loads but its data does not, it probably calls `localhost`, which points to the phone itself. Django also needs the address in `ALLOWED_HOSTS`.

## How it finds the command

| The folder has | Command |
| --- | --- |
| `Makefile` with a `dev` target | `make dev` |
| `package.json` with a `dev` or `start` script | `npm run dev`, or the same with pnpm, yarn or bun |
| `manage.py` | `uv run manage.py runserver`, or the Python in `.venv` |
| `go.mod` | `go run .`, and one option for each `cmd/*/main.go` |
| `Cargo.toml` and `src/main.rs` | `cargo run` |
| `pubspec.yaml` | `flutter run` |
| A compose file and none of the above | `docker compose up` |

`make dev` wins over the rest. If the folder has none of these, switchon looks one level down, so a project with `web/` and `api/` gets both as options.

When there are several options it asks once and remembers your choice. When there are none, you type the command. It never writes inside your projects.

## Configuration

`~/.config/switchon/config.json`:

```json
{
  "roots": ["~/dev", "~/work"],
  "commands": {
    "~/dev/vault": "go run ./cmd/api"
  }
}
```

`roots` are the folders that contain your projects. `commands` are the ones you chose or typed, and they win over detection. Each one runs with bash in the project's folder.

## How it knows what is on

It matches the ports in `/proc/net/tcp` with the folder of the process that opened them. That is why it also shows projects you started by hand in another terminal. It will not stop those.

There is no daemon. Each project you turn on gets a small process that holds its terminal and writes its output to `~/.local/state/switchon`.

## Limits

- macOS does not work, because everything above depends on `/proc`.
- Ports published by Docker do not show up. They belong to another user.
- On WSL, projects stop when WSL shuts down.
- A log has no size limit. It starts over each time you turn the project on.
- Answers you type are saved in the log, unless the program hides what you type.

## Development

```sh
git clone https://github.com/GutoPin/switchon
cd switchon
uv run pytest
uv run ruff check
```

## License

[MIT](LICENSE)
