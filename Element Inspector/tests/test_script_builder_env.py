import ast
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from dotenv import dotenv_values, load_dotenv
from pywinauto.base_wrapper import BaseWrapper

from element_inspector import (
    ElementInspector,
    _draft_command,
    _test_cases_directory,
    build_script_application_step,
    build_script_header,
    build_script_step,
    write_test_data_env,
)


class FakeEditInfo:
    def __init__(self, name="Password", automation_id=""):
        self.automation_id = automation_id
        self.control_type = "Edit"
        self.name = name
        self.rich_text = name


class FakeEdit:
    def __init__(self, name="Password", automation_id=""):
        self.element_info = FakeEditInfo(name, automation_id)
        self.typed_values = []

    def wait(self, wait_for, timeout=None):
        if wait_for not in ("exists", "ready"):
            raise AssertionError("Unexpected wait condition")
        if timeout is not None and timeout <= 0:
            raise AssertionError("Wait timeout must be positive")
        return self

    def wrapper_object(self):
        return self

    def click_input(self):
        return None

    def type_keys(self, value, **kwargs):
        self.typed_values.append(value)
        self.type_key_options = kwargs


class FakeWindow:
    def __init__(self, *edits):
        self.edits = edits
        self.edit = edits[0]

    def child_window(self, **kwargs):
        matching = []
        for edit in self.descendants():
            info = edit.element_info
            if (
                "control_type" in kwargs
                and info.control_type != kwargs["control_type"]
            ):
                continue
            if (
                "auto_id" in kwargs
                and info.automation_id != kwargs["auto_id"]
            ):
                continue
            if "title" in kwargs and info.rich_text != kwargs["title"]:
                continue
            matching.append(edit)
        return matching[kwargs.get("found_index", 0)]

    def descendants(self):
        return list(self.edits)

    def wrapper_object(self):
        return self

    def window_text(self):
        return "Sample application"

    def restore(self):
        return None

    def set_focus(self):
        return None

    def wait(self, wait_for, timeout=None):
        if wait_for not in ("exists", "ready"):
            raise AssertionError("Unexpected wait condition")
        if timeout is not None and timeout <= 0:
            raise AssertionError("Wait timeout must be positive")
        return self


class FakeReport:
    def __init__(self):
        self.steps = []
        self.screenshot_target = None

    def set_screenshot_target(self, target):
        self.screenshot_target = target

    @contextmanager
    def step(self, number, description, action, value="", comments=""):
        self.steps.append((number, action, value, description, comments))
        yield


class FakeStartedApplication:
    def __init__(self, window):
        self._window = window
        self.connection_arguments = None

    def connect(self, **kwargs):
        self.connection_arguments = kwargs
        return self

    def window(self, title):
        self.window_title = title
        return self._window


class FakeScriptEditor:
    def __init__(self, content="generated script"):
        self.content = content

    def get(self, start, end):
        if (start, end) != ("1.0", "end-1c"):
            raise AssertionError("Unexpected script text range")
        self.requested_range = (start, end)
        return self.content

    def insert(self, index, content):
        if index != "end":
            raise AssertionError("Unexpected script insertion point")
        self.content += content

    def see(self, index):
        if index != "end":
            raise AssertionError("Unexpected script scroll target")

    def configure(self, **kwargs):
        self.state = kwargs.get("state")


class FakeButton:
    def configure(self, **kwargs):
        self.state = kwargs.get("state")


class FakeStatus:
    def __init__(self):
        self.text = ""

    def configure(self, **kwargs):
        text = kwargs.get("text")
        if isinstance(text, str):
            self.text = text


class FakeRoot:
    def after(self, delay, callback):
        self.delay = delay
        self.scheduled_callback = callback
        return "after-id"


def generated_type_key_escaper():
    header = build_script_header("Sample application")
    syntax_tree = ast.parse(header)
    helper = next(
        node
        for node in syntax_tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_escape_type_keys"
    )
    namespace = {}
    helper_module = ast.Module(body=[helper], type_ignores=[])
    exec(
        compile(ast.fix_missing_locations(helper_module), "<header>", "exec"),
        namespace,
    )
    return namespace["_escape_type_keys"]


class ScriptBuilderEnvironmentTests(unittest.TestCase):
    def test_draft_command_runs_python_script_in_development(self):
        script_path = Path("draft.py")

        with patch.object(sys, "frozen", False, create=True):
            command = _draft_command(script_path, Path("run.log"))

        self.assertEqual(
            command, [sys.executable, "-u", str(script_path)]
        )

    def test_draft_command_routes_through_executable_when_frozen(self):
        script_path = Path("draft.py")

        with patch.object(sys, "frozen", True, create=True):
            command = _draft_command(script_path, Path("run.log"))
            cases_directory = _test_cases_directory()

        self.assertEqual(
            command,
            [
                sys.executable,
                "--run-draft",
                str(script_path),
                "run.log",
            ],
        )
        self.assertEqual(
            cases_directory,
            Path(sys.executable).resolve().parent / "Test Cases",
        )

    def test_type_step_loads_value_from_env_and_keeps_report_redacted(self):
        value = "sample+value{with}^keys%()~${NO_EXPANSION}"
        key = "DESKTOP_TEST_DATA_EXAMPLE_STEP_1"
        edit = FakeEdit()
        generated = build_script_step(
            cast(BaseWrapper, edit),
            1,
            "Type",
            value,
            test_data_key=key,
        )

        self.assertNotIn(value, generated)
        self.assertIn("os.environ.get({!r})".format(key), generated)
        report = FakeReport()
        escape_type_keys = generated_type_key_escaper()
        namespace = {
            "window": FakeWindow(edit),
            "report": report,
            "os": os,
            "_escape_type_keys": escape_type_keys,
        }
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            write_test_data_env(env_path, {key: value})
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop(key, None)
                load_dotenv(
                    dotenv_path=env_path,
                    override=True,
                    interpolate=False,
                )
                exec(generated, namespace)

        self.assertEqual(edit.typed_values[-1], escape_type_keys(value))
        self.assertEqual(
            report.steps,
            [
                (
                    1,
                    "Type",
                    "[REDACTED]",
                    "Password",
                    "window.child_window(title='Password', "
                    "control_type='Edit')",
                )
            ],
        )

    def test_type_step_fails_clearly_if_env_value_is_missing(self):
        key = "DESKTOP_TEST_DATA_MISSING_STEP_1"
        generated = build_script_step(
            cast(BaseWrapper, FakeEdit()),
            1,
            "Type",
            "sample",
            test_data_key=key,
        )
        namespace = {
            "window": FakeWindow(FakeEdit()),
            "report": FakeReport(),
            "os": os,
            "_escape_type_keys": generated_type_key_escaper(),
        }

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(key, None)
            with self.assertRaisesRegex(RuntimeError, key):
                exec(generated, namespace)

    def test_unnamed_duplicate_controls_get_a_found_index_locator(self):
        first_edit = FakeEdit(name="")
        selected_edit = FakeEdit(name="")
        window = FakeWindow(first_edit, selected_edit)

        generated = build_script_step(
            cast(BaseWrapper, selected_edit),
            1,
            "Locate only",
            target_window=cast(BaseWrapper, window),
        )

        self.assertIn(
            "window.child_window(control_type='Edit', found_index=1)",
            generated,
        )
        namespace = {"window": window, "report": FakeReport()}
        exec(generated, namespace)
        self.assertIs(namespace["control_1"], selected_edit)

    def test_named_duplicate_controls_get_a_found_index_locator(self):
        first_edit = FakeEdit(name="Username")
        selected_edit = FakeEdit(name="Username")
        window = FakeWindow(first_edit, selected_edit)

        generated = build_script_step(
            cast(BaseWrapper, selected_edit),
            1,
            "Locate only",
            target_window=cast(BaseWrapper, window),
        )

        self.assertIn(
            "window.child_window(title='Username', control_type='Edit', "
            "found_index=1)",
            generated,
        )

    def test_legacy_dashboard_script_uses_named_username_locator(self):
        script_path = INSPECTOR_DIRECTORY.parent / "New_Dashboard_validation.py"

        script = script_path.read_text(encoding="utf-8")

        self.assertIn(
            "window.child_window(title='Enter your username', "
            "control_type='Edit')",
            script,
        )
        self.assertNotIn(
            "window.child_window(control_type='Edit')",
            script,
        )

    def test_generated_header_loads_sibling_env_and_parses(self):
        header = build_script_header("Sample application")

        self.assertIn("import os", header)
        self.assertIn("from dotenv import load_dotenv", header)
        self.assertIn("color-scheme: light", header)
        self.assertIn(
            "dotenv_path=Path(__file__).resolve().with_name('.env')",
            header,
        )
        self.assertIn("override=False", header)
        self.assertIn("interpolate=False", header)
        ast.parse(header)

    def test_header_can_defer_connection_for_open_application_step(self):
        header = build_script_header(
            "Sample application", connect_to_window=False
        )

        self.assertNotIn(".connect(title=WINDOW_TITLE)", header)
        ast.parse(header)

    def test_open_application_step_starts_and_connects_to_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            executable_path = Path(directory) / "sample.exe"
            executable_path.write_bytes(b"")
            generated = build_script_application_step(
                1,
                "Open application",
                str(executable_path),
                "Sample application",
            )
            window = FakeWindow(FakeEdit())
            application = FakeStartedApplication(window)
            report = FakeReport()

            with patch(
                "subprocess.Popen",
                return_value=SimpleNamespace(pid=4321),
            ) as start_process, patch(
                "pywinauto.Application", return_value=application
            ) as create_application:
                exec(
                    compile(generated, "<generated-step>", "exec"),
                    {
                        "WINDOW_TITLE": "Sample application",
                        "report": report,
                    },
                )

            start_process.assert_called_once_with([str(executable_path)])
            self.assertEqual(
                application.connection_arguments,
                {"process": 4321, "timeout": 30},
            )
            self.assertEqual(application.window_title, "Sample application")
            create_application.assert_called_once_with(backend="uia")
            self.assertEqual(report.steps[0][1], "Open application")

    def test_open_application_step_supports_windows_shortcuts(self):
        with tempfile.TemporaryDirectory() as directory:
            shortcut_path = Path(directory) / "sample.lnk"
            shortcut_path.write_bytes(b"")
            generated = build_script_application_step(
                1,
                "Open application",
                str(shortcut_path),
                "Sample application",
            )
            window = FakeWindow(FakeEdit())
            application = FakeStartedApplication(window)
            report = FakeReport()

            with patch("os.startfile") as open_shortcut, patch(
                "pywinauto.Application", return_value=application
            ) as create_application:
                exec(
                    compile(generated, "<generated-step>", "exec"),
                    {
                        "WINDOW_TITLE": "Sample application",
                        "report": report,
                    },
                )

            open_shortcut.assert_called_once_with(str(shortcut_path))
            self.assertEqual(
                application.connection_arguments,
                {"title": "Sample application", "timeout": 30},
            )
            create_application.assert_called_once_with(backend="uia")
            self.assertEqual(report.steps[0][1], "Open application")

    def test_open_application_step_requires_an_executable_path(self):
        with self.assertRaisesRegex(ValueError, r"\.exe"):
            build_script_application_step(
                1, "Open application", "C:\\Apps\\sample.bat"
            )

    def test_open_application_is_added_before_deferred_window_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            executable_path = Path(directory) / "sample.exe"
            executable_path.write_bytes(b"")
            inspector = ElementInspector.__new__(ElementInspector)
            script_editor = FakeScriptEditor(content="")
            setattr(inspector, "_target_window", FakeWindow(FakeEdit()))
            setattr(
                inspector,
                "control_tree",
                SimpleNamespace(selection=lambda: ()),
            )
            setattr(inspector, "_controls_by_iid", {})
            setattr(inspector, "script_editor", script_editor)
            setattr(
                inspector,
                "script_action",
                SimpleNamespace(get=lambda: "Open application"),
            )
            setattr(
                inspector,
                "script_text_value",
                SimpleNamespace(get=lambda: str(executable_path)),
            )
            setattr(inspector, "_script_target_title", None)
            setattr(inspector, "_script_env_values", {})

            with patch("element_inspector.messagebox.showerror") as show_error:
                inspector._add_to_script()

            show_error.assert_not_called()
            ast.parse(script_editor.content)
            self.assertIn("subprocess.Popen", script_editor.content)
            self.assertIn("connect(", script_editor.content)
            self.assertNotIn(
                "connect(title=WINDOW_TITLE)", script_editor.content
            )
            self.assertEqual(inspector._script_target_title, "Sample application")

    def test_run_draft_uses_in_memory_values_and_keeps_final_script_unsaved(self):
        with tempfile.TemporaryDirectory() as directory:
            inspector = ElementInspector.__new__(ElementInspector)
            script_editor = FakeScriptEditor(
                "import os\n"
                "print(os.environ['DESKTOP_TEST_DATA_STEP_1'])"
            )
            status = FakeStatus()
            for name in (
                "add_script_button",
                "import_requirement_button",
                "run_draft_button",
                "save_script_button",
                "clear_script_button",
                "stop_draft_button",
            ):
                setattr(inspector, name, FakeButton())
            setattr(inspector, "root", FakeRoot())
            setattr(inspector, "script_editor", script_editor)
            setattr(inspector, "draft_run_status", status)
            setattr(
                inspector,
                "_script_env_values",
                {"DESKTOP_TEST_DATA_STEP_1": "unsaved value"},
            )
            setattr(inspector, "_draft_run_process", None)
            setattr(inspector, "_draft_run_script_path", None)
            setattr(inspector, "_draft_run_log_path", None)
            setattr(inspector, "_draft_run_after", None)
            setattr(inspector, "_draft_run_stopping", False)

            with patch(
                "element_inspector.TEST_CASES_DIRECTORY", Path(directory)
            ), patch(
                "element_inspector.messagebox.askyesno",
                return_value=True,
            ):
                inspector._run_script_draft()
                draft_path = cast(Path, inspector._draft_run_script_path)
                log_path = cast(Path, inspector._draft_run_log_path)
                self.assertEqual(
                    draft_path.read_text(encoding="utf-8"),
                    "import os\n"
                    "print(os.environ['DESKTOP_TEST_DATA_STEP_1'])\n",
                )
                process = inspector._draft_run_process
                if process is None:
                    self.fail("Run Draft did not start a child process")
                process.wait(timeout=10)
                inspector._poll_script_draft()

            self.assertFalse(draft_path.exists())
            self.assertEqual(
                log_path.read_text(encoding="utf-8").strip(),
                "unsaved value",
            )
            self.assertIn("Draft run passed", status.text)
            self.assertIn(str(log_path), status.text)
            self.assertEqual(script_editor.state, "normal")

    def test_save_script_writes_env_values_beside_script(self):
        with tempfile.TemporaryDirectory() as directory:
            selected_path = Path(directory) / "selected" / "generated_case.py"
            test_cases_directory = Path(directory) / "Test Cases"
            case_directory = test_cases_directory / "generated_case"
            script_path = case_directory / "generated_case.py"
            inspector = ElementInspector.__new__(ElementInspector)
            key = "DESKTOP_TEST_DATA_EXAMPLE_STEP_2"
            setattr(inspector, "script_editor", FakeScriptEditor())
            setattr(
                inspector,
                "_script_env_values",
                {key: "sample 'value\\path"},
            )

            with patch(
                "element_inspector.TEST_CASES_DIRECTORY",
                test_cases_directory,
            ), patch(
                "element_inspector.filedialog.asksaveasfilename",
                return_value=str(selected_path),
            ), patch(
                "element_inspector.messagebox.showinfo"
            ):
                inspector._save_script()

            self.assertEqual(
                script_path.read_text(encoding="utf-8"),
                "generated script\n",
            )
            values = dotenv_values(case_directory / ".env")
            self.assertEqual(values[key], "sample 'value\\path")

    def test_env_writer_preserves_existing_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text("EXISTING_SETTING='keep'\n", encoding="utf-8")

            write_test_data_env(
                env_path, {"DESKTOP_TEST_DATA_STEP_1": "new test value"}
            )

            values = dotenv_values(env_path)
            self.assertEqual(values["EXISTING_SETTING"], "keep")
            self.assertEqual(values["DESKTOP_TEST_DATA_STEP_1"], "new test value")


if __name__ == "__main__":
    unittest.main()
