import ast
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import cast


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
PROJECT_DIRECTORY = INSPECTOR_DIRECTORY.parent
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from pywinauto.base_wrapper import BaseWrapper

from element_inspector import (
    build_script_application_step,
    build_script_step,
)


class FakeElementInfo:
    automation_id = ""
    control_type = "Text"
    name = "Welcome back"


class FakeControl:
    element_info = FakeElementInfo()

    def wait(self, wait_for, timeout=None):
        if wait_for not in ("exists", "ready"):
            raise AssertionError("Unexpected wait condition")
        if timeout is not None and timeout <= 0:
            raise AssertionError("Wait timeout must be positive")
        return self

    def wrapper_object(self):
        return self

    def window_text(self) -> str:
        return " Welcome back "


class FakeWindow(FakeControl):
    def child_window(self, **kwargs):
        if kwargs.get("title") != "Welcome back":
            raise AssertionError("Unexpected control locator")
        return FakeControl()

    def window_text(self) -> str:
        return "Welcome back"


class FakeReport:
    @contextmanager
    def step(self, number, description, action, value="", comments=""):
        if (
            number < 0
            or action != "Verify text"
            or not isinstance(description, str)
            or not isinstance(value, str)
            or not isinstance(comments, str)
        ):
            raise AssertionError("Unexpected report step")
        yield


class TextValidationTests(unittest.TestCase):
    def test_dashboard_validation_script_accepts_ui_case_difference(self):
        test_script = PROJECT_DIRECTORY / "New_Dashboard_validation.py"
        tree = ast.parse(test_script.read_text(encoding="utf-8"))
        step = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.With)
            and isinstance(node.items[0].context_expr, ast.Call)
            and getattr(node.items[0].context_expr.func, "attr", None) == "step"
            and node.items[0].context_expr.args
            and isinstance(node.items[0].context_expr.args[0], ast.Constant)
            and node.items[0].context_expr.args[0].value == 2
        )
        generated = compile(
            ast.fix_missing_locations(
                ast.Module(body=[step], type_ignores=[])
            ),
            str(test_script),
            "exec",
        )

        exec(
            generated,
            {"window": FakeWindow(), "report": FakeReport()},
        )

    def test_control_text_match_ignores_case_and_outer_whitespace(self):
        generated = build_script_step(
            cast(BaseWrapper, FakeControl()), 2, "Verify text", "Welcome Back"
        )

        exec(generated, {"window": FakeWindow(), "report": FakeReport()})

    def test_control_text_mismatch_reports_expected_and_actual(self):
        generated = build_script_step(
            cast(BaseWrapper, FakeControl()), 3, "Verify text", "Dashboard"
        )

        with self.assertRaisesRegex(
            AssertionError, r"expected=.*actual="
        ):
            exec(generated, {"window": FakeWindow(), "report": FakeReport()})

    def test_application_title_match_ignores_case(self):
        generated = build_script_application_step(
            1, "Verify text", "WELCOME BACK", "Welcome back"
        )
        window = FakeWindow()

        exec(generated, {"window": window, "report": FakeReport()})


if __name__ == "__main__":
    unittest.main()
