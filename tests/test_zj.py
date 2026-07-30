import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch


MODULE_PATH = Path(__file__).parents[1] / "zj.py"
SPEC = importlib.util.spec_from_file_location("zj", MODULE_PATH)
zj = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = zj
SPEC.loader.exec_module(zj)


class SessionNameTests(unittest.TestCase):
    def test_project_name_is_readable_without_a_collision(self):
        with tempfile.TemporaryDirectory() as root:
            project = Path(root, "research", "recc")
            project.mkdir(parents=True)

            self.assertEqual(zj.session_name_for(project), "research-recc")

    def test_colliding_project_names_get_distinct_stable_suffixes(self):
        with tempfile.TemporaryDirectory() as root:
            first = Path(root, "one", "work", "api")
            second = Path(root, "two", "work", "api")
            first.mkdir(parents=True)
            second.mkdir(parents=True)

            first_candidates = zj.merge_candidates([first, second], [])
            second_candidates = zj.merge_candidates([first, second], [])
            first_name = first_candidates[0].session_name
            second_name = first_candidates[1].session_name

            self.assertEqual(first_candidates, second_candidates)
            self.assertNotEqual(first_name, second_name)
            self.assertRegex(first_name, r"work-api--[0-9a-f]{8}$")
            self.assertRegex(second_name, r"work-api--[0-9a-f]{8}$")


class ParseSessionsTests(unittest.TestCase):
    def test_parses_live_current_and_exited_sessions_with_spaces(self):
        output = (
            "work-api--12345678 [Created 2h 3m ago] \n"
            "current project [Created 10s ago] (current)\n"
            "saved project [Created 1day ago] (EXITED - attach to resurrect)\n"
        )
        self.assertEqual(
            zj.parse_sessions(output),
            [
                zj.Session("work-api--12345678", zj.SessionState.LIVE),
                zj.Session("current project", zj.SessionState.LIVE, True),
                zj.Session("saved project", zj.SessionState.SAVED),
            ],
        )

    def test_rejects_malformed_output_and_session_names(self):
        invalid = [
            "some future machine-readable format",
            "../bad [Created 2m ago]",
            "bad/name [Created 2m ago]",
        ]
        for output in invalid:
            with self.subTest(output=output), self.assertRaisesRegex(zj.ZjError, "unrecognized"):
                zj.parse_sessions(output)


class CandidateTests(unittest.TestCase):
    def test_merges_project_state_and_keeps_session_only_entries(self):
        with tempfile.TemporaryDirectory() as root:
            project = Path(root, "work", "api")
            project.mkdir(parents=True)
            name = zj.session_name_for(project)
            sessions = [
                zj.Session(name, zj.SessionState.SAVED),
                zj.Session("scratch", zj.SessionState.LIVE),
            ]

            self.assertEqual(
                zj.merge_candidates([project], sessions),
                [
                    zj.Candidate(name, project.resolve(), zj.SessionState.SAVED),
                    zj.Candidate("scratch", None, zj.SessionState.LIVE),
                ],
            )

    def test_directory_discovery_only_ignores_paths_that_disappeared(self):
        self.assertEqual(zj.canonical_directories(["/definitely/missing/zj/path"]), [])

        with patch.object(zj.Path, "resolve", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(zj.ZjError, "denied"):
                zj.canonical_directories(["/private/project"])


class TransitionTests(unittest.TestCase):
    def test_saved_session_cannot_be_opened(self):
        candidate = zj.Candidate("saved", Path("/tmp/saved"), zj.SessionState.SAVED)
        with (
            patch.object(zj, "_inside_zellij") as inside,
            patch.object(zj.os, "chdir") as chdir,
            patch.object(zj.os, "execv") as execv,
            patch.object(zj.subprocess, "run") as run,
            self.assertRaisesRegex(zj.ZjError, "only be deleted with Ctrl-D"),
        ):
            zj._transition(candidate, "/bin/zellij")

        inside.assert_not_called()
        chdir.assert_not_called()
        execv.assert_not_called()
        run.assert_not_called()

    def test_outside_zellij_changes_directory_and_execs(self):
        candidate = zj.Candidate(
            "work-api--12345678", Path("/tmp/work api/$x;z"), zj.SessionState.NEW
        )
        with (
            patch.object(zj, "_inside_zellij", return_value=False),
            patch.object(zj.os, "chdir") as chdir,
            patch.object(zj.os, "execv", side_effect=SystemExit) as execv,
            self.assertRaises(SystemExit),
        ):
            zj._transition(candidate, "/opt/homebrew/bin/zellij")

        chdir.assert_called_once_with(Path("/tmp/work api/$x;z"))
        execv.assert_called_once_with(
            "/opt/homebrew/bin/zellij",
            [
                "/opt/homebrew/bin/zellij",
                "attach",
                "--create",
                "work-api--12345678",
                "options",
                "--session-serialization",
                "false",
            ],
        )

    def test_outside_zellij_attaches_to_live_session_without_create_options(self):
        candidate = zj.Candidate("work-api", Path("/tmp/work api"), zj.SessionState.LIVE)
        with (
            patch.object(zj, "_inside_zellij", return_value=False),
            patch.object(zj.os, "chdir") as chdir,
            patch.object(zj.os, "execv", side_effect=SystemExit) as execv,
            self.assertRaises(SystemExit),
        ):
            zj._transition(candidate, "/bin/zellij")

        chdir.assert_called_once_with(Path("/tmp/work api"))
        execv.assert_called_once_with(
            "/bin/zellij", ["/bin/zellij", "attach", "work-api"]
        )

    def test_inside_zellij_switches_without_nesting(self):
        candidate = zj.Candidate(
            "work-api--12345678", Path("/tmp/work api"), zj.SessionState.LIVE
        )
        run = Mock(return_value=Mock(returncode=0))
        with patch.object(zj, "_inside_zellij", return_value=True), patch.object(
            zj.subprocess, "run", run
        ):
            zj._transition(candidate, "/opt/homebrew/bin/zellij")

        run.assert_called_once_with(
            [
                "/opt/homebrew/bin/zellij",
                "action",
                "switch-session",
                "work-api--12345678",
                "--cwd",
                "/tmp/work api",
            ],
            check=False,
        )

    def test_inside_zellij_creates_new_session_without_serialization_before_switching(self):
        candidate = zj.Candidate(
            "work-api--12345678", Path("/tmp/work api"), zj.SessionState.NEW
        )
        run = Mock(return_value=Mock(returncode=0))
        with patch.object(zj, "_inside_zellij", return_value=True), patch.object(
            zj.subprocess, "run", run
        ):
            zj._transition(candidate, "/bin/zellij")

        self.assertEqual(
            run.call_args_list,
            [
                call(
                    [
                        "/bin/zellij",
                        "attach",
                        "--create-background",
                        "work-api--12345678",
                        "options",
                        "--default-cwd",
                        "/tmp/work api",
                        "--session-serialization",
                        "false",
                    ],
                    cwd=Path("/tmp/work api"),
                    check=False,
                ),
                call(
                    [
                        "/bin/zellij",
                        "action",
                        "switch-session",
                        "work-api--12345678",
                        "--cwd",
                        "/tmp/work api",
                    ],
                    check=False,
                ),
            ],
        )

    def test_inside_zellij_does_not_switch_when_background_creation_fails(self):
        candidate = zj.Candidate("work-api", Path("/tmp/work api"), zj.SessionState.NEW)
        run = Mock(return_value=Mock(returncode=7))
        with (
            patch.object(zj, "_inside_zellij", return_value=True),
            patch.object(zj.subprocess, "run", run),
            self.assertRaisesRegex(zj.ZjError, "command failed with exit code 7"),
        ):
            zj._transition(candidate, "/bin/zellij")

        run.assert_called_once_with(
            [
                "/bin/zellij",
                "attach",
                "--create-background",
                "work-api",
                "options",
                "--default-cwd",
                "/tmp/work api",
                "--session-serialization",
                "false",
            ],
            cwd=Path("/tmp/work api"),
            check=False,
        )

    def test_session_only_switch_does_not_invent_directory(self):
        run = Mock(return_value=Mock(returncode=0))
        with patch.object(zj, "_inside_zellij", return_value=True), patch.object(
            zj.subprocess, "run", run
        ):
            zj._transition(
                zj.Candidate("scratch", None, zj.SessionState.LIVE),
                "/opt/homebrew/bin/zellij",
            )

        self.assertEqual(
            run.call_args.args[0],
            ["/opt/homebrew/bin/zellij", "action", "switch-session", "scratch"],
        )


class CommandTests(unittest.TestCase):
    def test_zoxide_no_match_is_not_an_error(self):
        result = Mock(returncode=1, stdout="", stderr="zoxide: no match found\n")
        with patch.object(zj, "_require_command", return_value="/bin/zoxide"), patch.object(
            zj.subprocess, "run", return_value=result
        ):
            self.assertIsNone(zj._resolve_zoxide("missing"))

    def test_zoxide_failure_is_reported(self):
        result = Mock(returncode=1, stdout="", stderr="zoxide: could not write to database\n")
        with (
            patch.object(zj, "_require_command", return_value="/bin/zoxide"),
            patch.object(zj.subprocess, "run", return_value=result),
            self.assertRaisesRegex(zj.ZjError, "could not write"),
        ):
            zj._resolve_zoxide("project")

    def test_fzf_enter_returns_indexed_candidate_without_serializing_it(self):
        candidates = [
            zj.Candidate("first", None, zj.SessionState.LIVE),
            zj.Candidate("name $';&", Path("/tmp/a b/$x;z"), zj.SessionState.NEW),
        ]
        result = Mock(returncode=0, stdout=f"\n{zj.format_candidate(candidates[1])}\t1\n")
        run = Mock(return_value=result)
        with patch.object(zj, "_require_command", return_value="/bin/fzf"), patch.object(
            zj.subprocess, "run", run
        ):
            self.assertEqual(zj._pick(candidates), zj.Selection("", candidates[1]))

        self.assertIn(f"{zj.format_candidate(candidates[1])}\t1", run.call_args.kwargs["input"])

    def test_fzf_lists_live_candidates_first_stably_with_original_indices(self):
        candidates = [
            zj.Candidate("saved-project", Path("/tmp/saved"), zj.SessionState.SAVED),
            zj.Candidate("live-session", None, zj.SessionState.LIVE),
            zj.Candidate("new-project", Path("/tmp/new"), zj.SessionState.NEW),
            zj.Candidate("live-project", Path("/tmp/live"), zj.SessionState.LIVE),
            zj.Candidate("saved-session", None, zj.SessionState.SAVED),
        ]
        result = Mock(returncode=0, stdout=f"\n{zj.format_candidate(candidates[3])}\t3\n")
        run = Mock(return_value=result)
        with patch.object(zj, "_require_command", return_value="/bin/fzf"), patch.object(
            zj.subprocess, "run", run
        ):
            self.assertEqual(zj._pick(candidates), zj.Selection("", candidates[3]))

        self.assertEqual(
            run.call_args.kwargs["input"],
            "".join(
                f"{zj.format_candidate(candidates[index])}\t{index}\n"
                for index in [1, 3, 0, 2, 4]
            ),
        )

    def test_fzf_rejects_malformed_or_out_of_range_indices(self):
        candidate = zj.Candidate("scratch", None, zj.SessionState.LIVE)
        outputs = ("\nlabel\t-1\n", "\nlabel\t1\n", "\nlabel\tx\n", "\nlabel\t١\n", "\n0\n")
        for output in outputs:
            result = Mock(returncode=0, stdout=output)
            with (
                self.subTest(output=output),
                patch.object(zj, "_require_command", return_value="/bin/fzf"),
                patch.object(zj.subprocess, "run", return_value=result),
                self.assertRaisesRegex(zj.ZjError, "candidate index"),
            ):
                zj._pick([candidate])

    def test_fzf_rejects_unknown_action_keys(self):
        candidate = zj.Candidate("scratch", None, zj.SessionState.LIVE)
        result = Mock(returncode=0, stdout="ctrl-z\nlabel\t0\n")
        with (
            patch.object(zj, "_require_command", return_value="/bin/fzf"),
            patch.object(zj.subprocess, "run", return_value=result),
            self.assertRaisesRegex(zj.ZjError, "action key"),
        ):
            zj._pick([candidate])

    def test_fzf_cancel_has_no_selection_and_marks_kill_unavailable_inside(self):
        candidate = zj.Candidate("scratch", None, zj.SessionState.LIVE)
        run = Mock(return_value=Mock(returncode=130, stdout=""))
        with (
            patch.object(zj, "_inside_zellij", return_value=True),
            patch.object(zj, "_require_command", return_value="/bin/fzf"),
            patch.object(zj.subprocess, "run", run),
        ):
            self.assertIsNone(zj._pick([candidate]))

        self.assertTrue(
            any("ctrl-x: unavailable inside Zellij" in arg for arg in run.call_args.args[0])
        )

    def test_fzf_keeps_stderr_attached_for_interactive_ui(self):
        candidate = zj.Candidate("scratch", None, zj.SessionState.LIVE)
        run = Mock(return_value=Mock(returncode=130, stdout=""))
        with patch.object(zj, "_require_command", return_value="/bin/fzf"), patch.object(
            zj.subprocess, "run", run
        ):
            zj._pick([candidate])

        self.assertEqual(run.call_args.kwargs["stdout"], zj.subprocess.PIPE)
        self.assertNotIn("stderr", run.call_args.kwargs)
        self.assertNotIn("capture_output", run.call_args.kwargs)

    def test_mutation_failure_is_reported(self):
        with patch.object(
            zj.subprocess, "run", return_value=Mock(returncode=7)
        ), self.assertRaisesRegex(zj.ZjError, "exit code 7"):
            zj._mutate(["zellij", "kill-session", "scratch"])


class PickerLoopTests(unittest.TestCase):
    def run_loop(self, selections, inside=False):
        with (
            patch.object(zj, "_sessions", return_value=[]),
            patch.object(zj, "_candidates", return_value=[]),
            patch.object(zj, "_pick", side_effect=selections),
            patch.object(zj, "_inside_zellij", return_value=inside),
            patch.object(zj, "_mutate") as mutate,
            patch.object(zj, "_transition") as transition,
            patch.object(zj, "_confirm", return_value=True) as confirm,
        ):
            zj._picker_loop("sessions", "/bin/zellij")
        return mutate, transition, confirm

    def test_killing_is_refused_inside_even_with_stale_current_metadata(self):
        candidate = zj.Candidate("renamed-current-session", None, zj.SessionState.LIVE)
        mutate, _, confirm = self.run_loop(
            [zj.Selection("ctrl-x", candidate), None], inside=True
        )
        mutate.assert_not_called()
        confirm.assert_not_called()

    def test_confirmed_kill_runs_outside_zellij(self):
        candidate = zj.Candidate("scratch", None, zj.SessionState.LIVE)
        mutate, _, _ = self.run_loop([zj.Selection("ctrl-x", candidate), None])
        mutate.assert_called_once_with(["/bin/zellij", "kill-session", "scratch"])

    def test_enter_on_saved_session_is_refused_and_picker_reopens(self):
        saved = zj.Candidate("saved", None, zj.SessionState.SAVED)
        mutate, transition, confirm = self.run_loop([zj.Selection("", saved), None])

        mutate.assert_not_called()
        transition.assert_not_called()
        confirm.assert_not_called()

    def test_delete_only_accepts_saved_sessions(self):
        live = zj.Candidate("live", None, zj.SessionState.LIVE)
        saved = zj.Candidate("saved", None, zj.SessionState.SAVED)
        mutate, _, _ = self.run_loop(
            [zj.Selection("ctrl-d", live), zj.Selection("ctrl-d", saved), None]
        )
        mutate.assert_called_once_with(["/bin/zellij", "delete-session", "saved"])


if __name__ == "__main__":
    unittest.main()
