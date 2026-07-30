# Repository Guide

## Scope

- This is a single-module CLI: edit `zj.py`; tests live in `tests/test_zj.py` and import that tracked file directly.
- Do not edit `build/` or `zellij_jump.egg-info/`; they are ignored generated output. Preserve the executable mode of `zj.py`.
- The installed `zj` command maps to `zj:main`; local installation is `uv tool install .`.

## Validation

- Full suite: `python3 -m unittest discover -s tests -v`.
- One test: `python3 -m unittest -v tests.test_zj.ClassName.test_method_name`.
- `./zj.py --help` is the non-destructive CLI smoke check. Running the picker can attach, switch, kill, or delete Zellij sessions.
- Tests mock external tools and subprocesses; they do not verify live interoperability with Zellij, zoxide, fzf, or fd.
- The repository defines no lint, format, typecheck, codegen, or release command; do not invent one.

## Execution Invariants

- Direct targets resolve in this order: existing path, exact live/saved session name, then zoxide query.
- Outside Zellij, transitions replace the process with `zellij attach --create`; inside Zellij, they use `zellij action switch-session` and pass `--cwd` only for project-backed candidates.
- Keep Zellij session-output parsing strict and fail loudly on unknown shapes; the no-sessions path also depends on Zellij's exact stderr text.
- Preserve kill/delete state checks, confirmation prompts, and the prohibition on killing sessions from inside Zellij.
- Keep fzf selection index-based and range-validated. External commands use argument arrays, not shell-serialized candidate data.
- After kill/delete, refresh sessions and candidates before reopening the picker.
