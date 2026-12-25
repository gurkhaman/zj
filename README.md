# zj

`zj` is a project-centric [Zellij](https://zellij.dev/) session picker. It combines
directories from [zoxide](https://github.com/ajeetdsouza/zoxide) with live and saved
Zellij sessions, then presents them in [fzf](https://github.com/junegunn/fzf). Live
sessions appear first initially; typing a query lets fzf rank the matches normally.

Use it to jump to a live session or create a non-serializing session for a project.
Saved sessions are shown only so they can be deleted; `zj` does not resurrect them.

## Requirements

- Python 3.10 or newer
- [Zellij](https://zellij.dev/documentation/installation)
- [zoxide](https://github.com/ajeetdsouza/zoxide#installation)
- [fzf](https://github.com/junegunn/fzf#installation)
- [fd](https://github.com/sharkdp/fd#installation), only for `zj --all`

On macOS with Homebrew:

```sh
brew install zellij zoxide fzf fd
```

Make sure zoxide is initialized in your shell so it can learn the directories you
visit. See the [zoxide setup instructions](https://github.com/ajeetdsouza/zoxide#step-2-add-zoxide-to-your-shell).

## Installation

Install directly from GitHub with [uv](https://docs.astral.sh/uv/guides/tools/):

```sh
uv tool install git+https://github.com/gurkhaman/zj.git
```

Or install from a local clone:

```sh
git clone https://github.com/gurkhaman/zj.git
cd zj
uv tool install .
```

If the installed `zj` command is not on your `PATH`, run `uv tool update-shell` and
restart your shell.

Without uv, you can symlink the executable into a directory on your `PATH`:

```sh
mkdir -p ~/.local/bin
ln -s "$PWD/zj.py" ~/.local/bin/zj
```

If `~/.local/bin` is not already on your `PATH`, add it in your shell configuration.
For example, in `~/.zshrc`:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

## Usage

```text
zj                     Pick from zoxide projects and all Zellij sessions
zj --all               Also include directories found by fd under your home directory
zj --sessions          Show only live and saved Zellij sessions
zj ~/research/recc     Open a directory directly
zj recc                Resolve and open a zoxide query
zj exact-live-session-name  Open an exact live Zellij session name
```

`--all` includes hidden directories but excludes `.git`, `Library`, `node_modules`,
`.Trash`, `.cache`, and `.npm`. Searching the entire home directory can be slow or
noisy on large development machines; the default zoxide-backed mode is recommended
for normal use.

### Picker states

```text
●  live    Running Zellij session
○  saved   Exited session available for deletion
   new     Project without a session
```

The current session is marked with `(current)`. Sessions that do not correspond to a
discovered project are still included and labeled `session only`.

### Picker keys

| Key | Action |
| --- | --- |
| `Enter` | Open a live session or create a new project session |
| `Ctrl-x` | Kill a live session after confirmation (outside Zellij only) |
| `Ctrl-d` | Permanently delete a saved session after confirmation |
| `Esc` | Cancel |

Killing sessions is deliberately unavailable when the picker runs inside Zellij,
because `zj` cannot reliably identify and protect the session hosting the picker.
Saved sessions cannot be opened with Enter or as direct targets; delete one with
`Ctrl-d`, then open its project as a new session.

## How opening a project works

Outside Zellij, `zj` attaches directly to an existing live session. For a new project
session, it changes to the project directory and runs:

```sh
zellij attach --create SESSION_NAME options --session-serialization false
```

Inside Zellij, it switches directly to an existing live session. For a new project
session, it first creates a non-serializing session in the background, then switches:

```sh
zellij attach --create-background SESSION_NAME options \
  --default-cwd PROJECT_PATH \
  --session-serialization false
zellij action switch-session SESSION_NAME --cwd PROJECT_PATH
```

Every session created by `zj` explicitly disables Zellij session serialization,
regardless of the user's default. Older saved sessions and sessions created by other
tools can still appear and remain available for deletion with `Ctrl-d`.

Project session names normally combine the final two path components:

```text
~/research/recc  ->  research-recc
```

If multiple discovered projects produce the same name, each receives a deterministic
eight-character SHA-256 suffix to prevent a collision. A project name can therefore
change if a colliding project is discovered later.

## Zellij keybinding

Add a binding to the `keybinds` block in `~/.config/zellij/config.kdl`. This example
opens `zj` in a floating pane with `Ctrl-o`, then `j`:

```kdl
keybinds {
    session {
        bind "j" {
            Run "zj" {
                floating true
                close_on_exit true
                width "80%"
                height "70%"
                x "10%"
                y "15%"
            }
            SwitchToMode "Normal"
        }
    }
}
```

The Zellij server must have `zj` on its `PATH`. If it does not, replace `"zj"` with
the absolute path to the executable, such as `"/Users/you/.local/bin/zj"`. See Zellij's
documentation for the [`Run` keybinding action](https://zellij.dev/documentation/keybindings-possible-actions#run).

## Compatibility

`zj` parses the human-readable output of `zellij list-sessions --no-formatting`.
That output is not a stable machine-readable interface, so a future Zellij wording
change may require an update to `zj`. The current implementation has been checked
against Zellij 0.44.3 and fails loudly if it encounters an unfamiliar format.

## Rex picker

[`rex/init.lua`](rex/init.lua) is a separate project picker for the Rex terminal. It
does not use the `zj` command, Zellij, or fzf. It needs zoxide on the machine whose
projects you want to open.

Copy the file into the Rex configuration on the computer that runs the Rex app, not
on the remote host. On Windows, that is `%AppData%\rex\init.lua`; on macOS and Linux, it is
`~/.config/rex/init.lua`. If you already have
an `init.lua`, merge the two instead of overwriting yours. Then run **Reload Config**
in Rex.

- **Open Project…** (`Ctrl-Shift-o`) lists live sessions first, then zoxide projects.
  Choosing a project switches to its session, or creates one in that directory.
- **Close Sessions…**, in the command palette, closes sessions after confirmation.

Sessions are matched to projects by label, so a renamed session is no longer linked to
its project. The picker has been used in the Windows app; the Mac app is untested.

## Development

The test suite uses Python's standard library only:

```sh
python3 -m unittest discover -s tests -v
```
