#!/usr/bin/env python3
"""Project-centric Zellij session picker."""

from __future__ import annotations

import argparse
import hashlib
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata


class ZjError(RuntimeError):
    pass


class SessionState(str, Enum):
    LIVE = "live"
    SAVED = "saved"
    NEW = "new"


@dataclass(frozen=True)
class Session:
    name: str
    state: SessionState
    current: bool = False


@dataclass(frozen=True)
class Candidate:
    session_name: str
    path: Path | None
    state: SessionState
    current: bool = False


@dataclass(frozen=True)
class Selection:
    key: str
    candidate: Candidate


SESSION_LINE = re.compile(
    r"^(?P<name>.+) \[Created .+ ago\]"
    r"(?: \((?P<suffix>current|EXITED - attach to resurrect)\))?$"
)


def session_name_for(path: Path) -> str:
    return _readable_session_name(_canonical_project(path))


def _canonical_project(path: Path) -> Path:
    canonical = path.expanduser().resolve(strict=True)
    if not canonical.is_dir():
        raise ZjError(f"not a directory: {canonical}")
    return canonical


def _readable_session_name(path: Path) -> str:
    readable = "-".join(_slug(part) for part in path.parts[-2:])
    return readable.strip("-") or "project"


def _disambiguated_session_name(path: Path, readable: str) -> str:
    digest = hashlib.sha256(os.fsencode(path)).hexdigest()[:8]
    return f"{readable}--{digest}"


def _slug(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_value.lower()).strip("-")


def _valid_session_name(name: str) -> bool:
    return bool(name.strip()) and name not in {".", ".."} and "/" not in name


def parse_sessions(output: str) -> list[Session]:
    sessions: list[Session] = []
    for raw_line in output.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue
        match = SESSION_LINE.fullmatch(line)
        if not match or not _valid_session_name(match.group("name")):
            raise ZjError(f"unrecognized zellij list-sessions output: {raw_line!r}")
        suffix = match.group("suffix")
        state = (
            SessionState.SAVED
            if suffix == "EXITED - attach to resurrect"
            else SessionState.LIVE
        )
        sessions.append(Session(match.group("name"), state, suffix == "current"))
    return sessions


def canonical_directories(paths: list[str]) -> list[Path]:
    result: list[Path] = []
    seen: set[Path] = set()
    for raw_path in paths:
        try:
            path = Path(raw_path).expanduser().resolve(strict=True)
        except FileNotFoundError:
            continue
        except (OSError, RuntimeError) as error:
            raise ZjError(f"cannot resolve discovered directory {raw_path!r}: {error}") from error
        if path.is_dir() and path not in seen:
            seen.add(path)
            result.append(path)
    return result


def merge_candidates(paths: list[Path], sessions: list[Session]) -> list[Candidate]:
    sessions_by_name = {session.name: session for session in sessions}
    matched: set[str] = set()
    candidates: list[Candidate] = []
    canonical_paths = [_canonical_project(path) for path in paths]
    paths_by_name: dict[str, set[Path]] = {}
    for canonical in canonical_paths:
        name = _readable_session_name(canonical)
        paths_by_name.setdefault(name, set()).add(canonical)
    for canonical in canonical_paths:
        readable = _readable_session_name(canonical)
        name = (
            _disambiguated_session_name(canonical, readable)
            if len(paths_by_name[readable]) > 1
            else readable
        )
        session = sessions_by_name.get(name)
        if session:
            matched.add(name)
            candidates.append(Candidate(name, canonical, session.state, session.current))
        else:
            candidates.append(Candidate(name, canonical, SessionState.NEW))
    candidates.extend(
        Candidate(session.name, None, session.state, session.current)
        for session in sessions
        if session.name not in matched
    )
    return candidates


def _display_path(path: Path) -> str:
    text = str(path)
    home = str(Path.home())
    if text == home:
        return "~"
    return "~" + text[len(home) :] if text.startswith(home + os.sep) else text


def _safe_label(value: str) -> str:
    return "".join(char if char >= " " and char not in "\t\x7f" else "?" for char in value)


def format_candidate(candidate: Candidate) -> str:
    marker = {
        SessionState.LIVE: "●",
        SessionState.SAVED: "○",
        SessionState.NEW: " ",
    }[candidate.state]
    if candidate.path is None:
        short, location = candidate.session_name, "session only"
    else:
        location = _display_path(candidate.path)
        parts = location.split(os.sep)
        short = location if len(parts) <= 2 else os.sep.join(parts[-2:])
    current = "  (current)" if candidate.current else ""
    return (
        f"{marker}  {candidate.state.value:<5}  {_safe_label(short):<28}  "
        f"{_safe_label(location)}{current}"
    )


def _require_command(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise ZjError(f"required command not found in PATH: {name}")
    return path


def _failure_detail(result: subprocess.CompletedProcess[str]) -> str:
    return result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"


def _capture(argv: list[str], description: str) -> str:
    result = subprocess.run(argv, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        raise ZjError(f"{description} failed: {_failure_detail(result)}")
    return result.stdout


def _sessions(zellij: str) -> list[Session]:
    result = subprocess.run(
        [zellij, "list-sessions", "--no-formatting"],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        return parse_sessions(result.stdout)
    if result.stderr.strip() == "No active zellij sessions found.":
        return []
    raise ZjError(f"zellij list-sessions failed: {_failure_detail(result)}")


def _zoxide_paths() -> list[Path]:
    output = _capture([_require_command("zoxide"), "query", "-l"], "zoxide query")
    return canonical_directories(output.splitlines())


def _fd_paths() -> list[Path]:
    argv = [
        _require_command("fd"),
        "--type", "d",
        "--hidden",
        "--absolute-path",
        "--exclude", ".git",
        "--exclude", "Library",
        "--exclude", "node_modules",
        "--exclude", ".Trash",
        "--exclude", ".cache",
        "--exclude", ".npm",
        ".",
        str(Path.home()),
    ]
    return canonical_directories(_capture(argv, "fd").splitlines())


def _resolve_zoxide(query: str) -> Path | None:
    result = subprocess.run(
        [_require_command("zoxide"), "query", "--", query],
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode == 1 and result.stderr.strip() == "zoxide: no match found":
        return None
    if result.returncode != 0:
        raise ZjError(f"zoxide query failed: {_failure_detail(result)}")
    paths = canonical_directories([result.stdout.strip()])
    if len(paths) != 1:
        raise ZjError(f"zoxide query returned an invalid directory: {result.stdout.strip()!r}")
    return paths[0]


def _pick(candidates: list[Candidate]) -> Selection | None:
    if not candidates:
        raise ZjError("no projects or Zellij sessions found")
    ordered = sorted(
        enumerate(candidates),
        key=lambda item: item[1].state is not SessionState.LIVE,
    )
    records = [
        f"{format_candidate(candidate)}\t{index}" for index, candidate in ordered
    ]
    kill_hint = "ctrl-x: unavailable inside Zellij" if _inside_zellij() else "ctrl-x: kill live"
    result = subprocess.run(
        [
            _require_command("fzf"),
            "--delimiter=\t",
            "--with-nth=1",
            "--no-multi",
            "--layout=reverse",
            "--border",
            "--prompt=project> ",
            f"--header=enter: open  {kill_hint}  ctrl-d: delete saved  esc: cancel",
            "--expect=ctrl-x,ctrl-d",
        ],
        input="\n".join(records) + "\n",
        text=True,
        stdout=subprocess.PIPE,
        check=False,
    )
    if result.returncode in (1, 130):
        return None
    if result.returncode != 0:
        raise ZjError(f"fzf failed with exit code {result.returncode}")
    lines = result.stdout.splitlines()
    if len(lines) != 2:
        raise ZjError("fzf returned a malformed selection")
    key = lines[0]
    if key not in {"", "ctrl-x", "ctrl-d"}:
        raise ZjError("fzf returned an invalid action key")
    _, separator, index_text = lines[1].rpartition("\t")
    if not separator or not index_text.isascii() or not index_text.isdecimal():
        raise ZjError("fzf returned an invalid candidate index")
    index = int(index_text)
    if index >= len(candidates):
        raise ZjError("fzf returned an out-of-range candidate index")
    return Selection(key, candidates[index])


def _mutate(argv: list[str], *, cwd: Path | None = None) -> None:
    result = subprocess.run(argv, cwd=cwd, check=False)
    if result.returncode != 0:
        raise ZjError(f"command failed with exit code {result.returncode}: {' '.join(argv)}")


def _transition(candidate: Candidate, zellij: str) -> None:
    if candidate.state is SessionState.SAVED:
        raise ZjError("saved sessions can only be deleted with Ctrl-D in the picker")
    if not _inside_zellij():
        if candidate.path is not None:
            os.chdir(candidate.path)
        argv = [zellij, "attach"]
        if candidate.state is SessionState.NEW:
            argv.append("--create")
        argv.append(candidate.session_name)
        if candidate.state is SessionState.NEW:
            argv.extend(("options", "--session-serialization", "false"))
        os.execv(zellij, argv)
    if candidate.state is SessionState.NEW:
        _mutate(
            [
                zellij,
                "attach",
                "--create-background",
                candidate.session_name,
                "options",
                "--default-cwd",
                str(candidate.path),
                "--session-serialization",
                "false",
            ],
            cwd=candidate.path,
        )
    argv = [zellij, "action", "switch-session", candidate.session_name]
    if candidate.path is not None:
        argv.extend(("--cwd", str(candidate.path)))
    result = subprocess.run(argv, check=False)
    if result.returncode != 0:
        raise ZjError(f"zellij switch-session failed with exit code {result.returncode}")


def _confirm(prompt: str) -> bool:
    try:
        answer = input(f"{prompt} [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def _inside_zellij() -> bool:
    return bool(os.environ.get("ZELLIJ"))


def _direct_candidate(target: str, sessions: list[Session]) -> Candidate:
    path = Path(target).expanduser()
    if path.exists():
        if not path.is_dir():
            raise ZjError(f"not a directory: {path}")
        return merge_candidates([path.resolve(strict=True)], sessions)[0]
    by_name = {session.name: session for session in sessions}
    if target in by_name:
        session = by_name[target]
        return Candidate(session.name, None, session.state, session.current)
    resolved = _resolve_zoxide(target)
    if resolved is not None:
        return merge_candidates([resolved], sessions)[0]
    raise ZjError(f"no directory or Zellij session matches: {target}")


def _candidates(mode: str, sessions: list[Session]) -> list[Candidate]:
    if mode == "sessions":
        return [Candidate(s.name, None, s.state, s.current) for s in sessions]
    paths = _zoxide_paths()
    if mode == "all":
        paths = canonical_directories([*(str(path) for path in paths), *(str(path) for path in _fd_paths())])
    return merge_candidates(paths, sessions)


def _picker_loop(mode: str, zellij: str) -> None:
    while True:
        selection = _pick(_candidates(mode, _sessions(zellij)))
        if selection is None:
            return
        candidate = selection.candidate
        if selection.key == "ctrl-x":
            if _inside_zellij():
                print(
                    "zj: refusing to kill sessions from inside Zellij because the current "
                    "session cannot be identified reliably",
                    file=sys.stderr,
                )
            elif candidate.state is not SessionState.LIVE:
                print("zj: Ctrl-X only kills live sessions", file=sys.stderr)
            elif candidate.current:
                print("zj: refusing to kill the session running this picker", file=sys.stderr)
            elif _confirm(f"Kill live session {candidate.session_name!r}?"):
                _mutate([zellij, "kill-session", candidate.session_name])
            continue
        if selection.key == "ctrl-d":
            if candidate.state is not SessionState.SAVED:
                print("zj: Ctrl-D only deletes exited, resurrectable sessions", file=sys.stderr)
            elif _confirm(f"Permanently delete saved session {candidate.session_name!r}?"):
                _mutate([zellij, "delete-session", candidate.session_name])
            continue
        if candidate.state is SessionState.SAVED:
            print("zj: saved sessions can only be deleted with Ctrl-D", file=sys.stderr)
            continue
        _transition(candidate, zellij)
        return


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="switch, create, or clean up project-centric Zellij sessions"
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--all", action="store_true", help="include directories discovered by fd")
    modes.add_argument("--sessions", action="store_true", help="show only live and saved Zellij sessions")
    parser.add_argument(
        "target", nargs="?", help="directory, zoxide query, or exact live session name"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        zellij = _require_command("zellij")
        sessions = _sessions(zellij)
        if args.target:
            _transition(_direct_candidate(args.target, sessions), zellij)
        else:
            mode = "all" if args.all else "sessions" if args.sessions else "default"
            _picker_loop(mode, zellij)
        return 0
    except ZjError as error:
        print(f"zj: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
