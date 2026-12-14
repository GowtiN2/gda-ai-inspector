import ast
import ctypes
import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
import tkinter as tk
from types import SimpleNamespace
from tkinter import ttk
from typing import Optional, cast
from unittest.mock import Mock, patch


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from dotenv import dotenv_values, load_dotenv
from pywinauto.base_wrapper import BaseWrapper
from pywinauto.keyboard import parse_keys

from element_inspector import (
    ElementInspector,
    APPLICATION_SCRIPT_ACTIONS,
    _draft_command,
    _test_cases_directory,
    build_script_application_step,
    build_script_header,
    build_script_step,
    control_script_actions,
    is_sensitive_control,
    robot_keys_to_pywinauto,
    parse_scroll_delta,
    parse_wait_seconds,
    write_test_data_env,
)
from requirement_import import RequirementAction
from secure_test_data import unprotect_test_data


class FakeEditInfo:
    def __init__(self, name="Password", automation_id=""):
        self.automation_id = automation_id
        self.control_type = "Edit"
        self.name = name
        self.rich_text = name
        self.element = SimpleNamespace(CurrentIsPassword=False)


class FakeEdit:
    def __init__(self, name="Password", automation_id=""):
        self.handle = 2
        self.element_info = FakeEditInfo(name, automation_id)
        self.typed_values = []
        self.mouse_moved = False
        self.mouse_visible = True
        self.parent_control: Optional[BaseWrapper] = None
        self.wait_calls = []

    def wait(self, wait_for, timeout=None):
        if wait_for not in ("exists", "ready", "visible", "enabled"):
            raise AssertionError("Unexpected wait condition")
        if timeout is not None and timeout <= 0:
            raise AssertionError("Wait timeout must be positive")
        self.wait_calls.append((wait_for, timeout))
        return self

    def wrapper_object(self):
        return self

    def click_input(self):
        return None

    def type_keys(self, value, **kwargs):
        self.typed_values.append(value)
        self.type_key_options = kwargs

    def move_mouse_input(self, coords=(None, None), absolute=False):
        self.mouse_coordinates = coords
        self.mouse_absolute = absolute
        self.mouse_moved = True

    def is_visible(self):
        return self.mouse_visible

    def parent(self):
        return self.parent_control


class FakeCheckBox(FakeEdit):
    def __init__(self, checked=False):
        super().__init__(name="Remember me")
        self.element_info.control_type = "CheckBox"
        self.toggle_state = 1 if checked else 0

    def get_toggle_state(self):
        return self.toggle_state

    def toggle(self):
        self.toggle_state = 0 if self.toggle_state else 1


class FakeComboBox(FakeEdit):
    def __init__(self):
        super().__init__(name="City")
        self.element_info.control_type = "ComboBox"
        self.selected_value = None

    def select(self, value):
        self.selected_value = value

    def selected_text(self):
        return self.selected_value or ""


class FakeScrollArea:
    def __init__(self, handle=3):
        self.handle = handle
        self.mouse_moved = False

    def wrapper_object(self):
        return self

    def is_visible(self):
        return True

    def move_mouse_input(self, coords=(None, None), absolute=False):
        self.mouse_moved = True
        self.mouse_coordinates = coords
        self.mouse_absolute = absolute


class FakeWindow:
    def __init__(self, *edits):
        self.handle = 1
        self.edits = edits
        self.edit = edits[0] if edits else None
        self.key_values = []
        self.wait_calls = []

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

    def rectangle(self):
        return SimpleNamespace(
            left=100, top=100, right=200, bottom=200
        )

    def restore(self):
        return None

    def set_focus(self):
        return None

    def wait(self, wait_for, timeout=None):
        if wait_for not in ("exists", "ready", "visible", "enabled"):
            raise AssertionError("Unexpected wait condition")
        if timeout is not None and timeout <= 0:
            raise AssertionError("Wait timeout must be positive")
        self.wait_calls.append((wait_for, timeout))
        return self

    def type_keys(self, value):
        self.key_values.append(value)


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


class FakeVariable:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class FakeSelectionTree:
    def __init__(self):
        self.selected = None
        self.visible = None

    def selection_set(self, item):
        self.selected = item

    def focus(self, item):
        self.focused = item

    def see(self, item):
        self.visible = item


class FakeChoiceCombo:
    def __init__(self, selected_index=0):
        self.selected_index = selected_index

    def current(self, index=None):
        if index is not None:
            self.selected_index = index
        return self.selected_index

    def configure(self, **kwargs):
        self.values = kwargs.get("values", ())

    def set(self, value):
        self.value = value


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
    def test_control_action_lists_include_type_specific_operations(self):
        self.assertIn("Type", control_script_actions("Edit"))
        self.assertIn("Clear", control_script_actions("Edit"))
        self.assertIn("Check", control_script_actions("CheckBox"))
        self.assertIn(
            "Verify checked", control_script_actions("CheckBox")
        )
        self.assertIn("Select", control_script_actions("ComboBox"))
        self.assertIn("Press key", control_script_actions("Button"))
        self.assertIn("Robot Keys", control_script_actions("Button"))
        self.assertIn("Scroll", control_script_actions("Button"))
        self.assertIn(
            "Scroll until visible", control_script_actions("Button")
        )
        self.assertIn("Wait", control_script_actions("Button"))
        self.assertIn(
            "Wait until visible", control_script_actions("Button")
        )
        self.assertIn(
            "Wait until enabled", control_script_actions("Button")
        )
        self.assertNotIn("Select", control_script_actions("Button"))

    def test_application_actions_include_unmapped_keyboard_wait_and_scroll(self):
        for action in (
            "Robot Keys",
            "Scroll",
            "Wait",
            "Wait for application",
            "Wait until visible",
            "Wait until enabled",
        ):
            self.assertIn(action, APPLICATION_SCRIPT_ACTIONS)

    def test_sensitive_control_is_detected_from_accessible_label(self):
        self.assertTrue(is_sensitive_control(cast(BaseWrapper, FakeEdit())))
        self.assertFalse(
            is_sensitive_control(
                cast(BaseWrapper, FakeEdit(name="Account name"))
            )
        )
        self.assertTrue(
            is_sensitive_control(
                cast(BaseWrapper, FakeEdit(name="Email Address"))
            )
        )
        password_control = FakeEdit(name="Field")
        password_control.element_info.element.CurrentIsPassword = True
        self.assertTrue(
            is_sensitive_control(cast(BaseWrapper, password_control))
        )

    def test_check_and_uncheck_are_idempotent(self):
        checkbox = FakeCheckBox()
        window = FakeWindow(checkbox)
        namespace = {
            "window": window,
            "report": FakeReport(),
        }
        generated = build_script_step(
            cast(BaseWrapper, checkbox), 1, "Check",
            target_window=cast(BaseWrapper, window),
        )
        exec(generated, namespace)
        exec(generated, namespace)
        self.assertEqual(checkbox.toggle_state, 1)

        generated = build_script_step(
            cast(BaseWrapper, checkbox), 2, "Uncheck",
            target_window=cast(BaseWrapper, window),
        )
        exec(generated, namespace)
        exec(generated, namespace)
        self.assertEqual(checkbox.toggle_state, 0)

    def test_combo_box_selection_uses_selected_option(self):
        combo = FakeComboBox()
        window = FakeWindow(combo)
        generated = build_script_step(
            cast(BaseWrapper, combo),
            1,
            "Select",
            "Chennai",
            target_window=cast(BaseWrapper, window),
        )
        exec(
            generated,
            {"window": window, "report": FakeReport()},
        )
        self.assertEqual(combo.selected_value, "Chennai")

    def test_select_placeholder_prompts_for_a_value(self):
        combo = FakeComboBox()
        window = FakeWindow(combo)
        key = "DESKTOP_TEST_DATA_CITY"
        generated = build_script_step(
            cast(BaseWrapper, combo),
            1,
            "Select",
            "${TEST_DATA}",
            test_data_key=key,
            target_window=cast(BaseWrapper, window),
            prompt_if_missing=True,
        )
        namespace = {
            "window": window,
            "report": FakeReport(),
            "_prompt_test_data": Mock(return_value="Chennai"),
        }

        exec(generated, namespace)

        self.assertEqual(combo.selected_value, "Chennai")

    def test_press_key_generates_a_keyboard_action(self):
        edit = FakeEdit(name="Username")
        generated = build_script_step(
            cast(BaseWrapper, edit),
            1,
            "Press key",
            "{ENTER}",
            target_window=cast(BaseWrapper, FakeWindow(edit)),
        )

        exec(
            generated,
            {"window": FakeWindow(edit), "report": FakeReport()},
        )

        self.assertIn("{ENTER}", edit.typed_values)

    def test_robot_keys_accept_framework_names_and_chords(self):
        self.assertEqual(
            robot_keys_to_pywinauto("CTRL+A, ENTER"),
            "^a{ENTER}",
        )
        self.assertEqual(
            robot_keys_to_pywinauto("SHIFT+TAB, ALT+F4"),
            "+{TAB}%{F4}",
        )
        self.assertEqual(robot_keys_to_pywinauto("SPACE"), "{SPACE}")
        self.assertEqual(robot_keys_to_pywinauto("CTRL"), "{VK_CONTROL}")
        self.assertEqual(robot_keys_to_pywinauto("PAGE_UP"), "{PGUP}")
        self.assertEqual(robot_keys_to_pywinauto("F24"), "{F24}")
        self.assertEqual(
            robot_keys_to_pywinauto("NUMPAD1"), "{VK_NUMPAD1}"
        )
        for value in (
            "CTRL+A, ENTER",
            "SHIFT+TAB",
            "ALT+F4",
            "CTRL",
            "SPACE",
            "CTRL+PLUS",
            "PAGE_UP",
            "NUMPAD1",
            "F24",
            "META+LEFT",
        ):
            parse_keys(robot_keys_to_pywinauto(value))

        edit = FakeEdit(name="Search")
        window = FakeWindow(edit)
        generated = build_script_step(
            cast(BaseWrapper, edit),
            1,
            "Robot Keys",
            "CTRL+A, ENTER",
            target_window=cast(BaseWrapper, window),
        )
        report = FakeReport()
        exec(generated, {"window": window, "report": report})

        self.assertEqual(edit.typed_values, ["^a{ENTER}"])
        self.assertEqual(report.steps[0][2], "CTRL+A, ENTER")

    def test_robot_keys_reject_unknown_keys(self):
        with self.assertRaisesRegex(ValueError, "Unsupported key"):
            robot_keys_to_pywinauto("CTRL+NOT_A_KEY")

    def test_scroll_action_uses_cursor_deltas_for_mapped_control(self):
        self.assertEqual(parse_scroll_delta("0,100"), (0, 100))
        self.assertEqual(parse_scroll_delta("100,0"), (100, 0))
        self.assertEqual(parse_scroll_delta("100,-100"), (100, -100))
        self.assertEqual(parse_scroll_delta("UP"), (0, 120))
        self.assertEqual(parse_scroll_delta("DOWN 3"), (0, -360))

        edit = FakeEdit(name="Customer list")
        window = FakeWindow(edit)
        generated = build_script_step(
            cast(BaseWrapper, edit),
            1,
            "Scroll",
            "100,-100",
            target_window=cast(BaseWrapper, window),
        )
        report = FakeReport()
        mouse_events = []
        fake_ctypes = SimpleNamespace(
            windll=SimpleNamespace(
                user32=SimpleNamespace(
                    mouse_event=lambda *args: mouse_events.append(args)
                )
            )
        )
        exec(
            generated,
            {"window": window, "report": report, "ctypes": fake_ctypes},
        )

        self.assertTrue(edit.mouse_moved)
        self.assertEqual(edit.mouse_coordinates, (None, None))
        self.assertFalse(edit.mouse_absolute)
        self.assertEqual(
            mouse_events,
            [
                (0x1000, 0, 0, 100, 0),
                (0x0800, 0, 0, -100, 0),
            ],
        )
        self.assertEqual(report.steps[0][2], "100,-100")

    def test_scroll_action_validates_deltas_and_legacy_steps(self):
        for value in ("LEFT", "0,0", "UP 0", "UP 101", "32768,0"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_scroll_delta(value)

    def test_control_wait_actions_use_seconds(self):
        edit = FakeEdit(name="Results")
        window = FakeWindow(edit)
        report = FakeReport()

        hard_wait = build_script_step(
            cast(BaseWrapper, edit),
            1,
            "Wait",
            "0.001",
            target_window=cast(BaseWrapper, window),
        )
        exec(hard_wait, {"window": window, "report": report})
        self.assertEqual(edit.wait_calls, [])
        self.assertEqual(report.steps[0][2], "0.001")

        for number, action, state in (
            (2, "Wait until visible", "visible"),
            (3, "Wait until enabled", "enabled"),
        ):
            generated = build_script_step(
                cast(BaseWrapper, edit),
                number,
                action,
                "2.5",
                target_window=cast(BaseWrapper, window),
            )
            exec(generated, {"window": window, "report": report})
            self.assertEqual(edit.wait_calls[-1], (state, 2.5))

    def test_scroll_until_visible_uses_xy_delta_and_stops_when_found(self):
        edit = FakeEdit(name="Offscreen result")
        edit.mouse_visible = False
        scroll_area = FakeScrollArea()
        edit.parent_control = cast(BaseWrapper, scroll_area)
        window = FakeWindow(edit)
        mouse_events = []

        def send_wheel_event(*arguments):
            mouse_events.append(arguments)
            edit.mouse_visible = True

        fake_ctypes = SimpleNamespace(
            windll=SimpleNamespace(
                user32=SimpleNamespace(mouse_event=send_wheel_event)
            )
        )
        generated = build_script_step(
            cast(BaseWrapper, edit),
            1,
            "Scroll until visible",
            "100,-100",
            target_window=cast(BaseWrapper, window),
        )
        report = FakeReport()

        exec(
            generated,
            {"window": window, "report": report, "ctypes": fake_ctypes},
        )

        self.assertTrue(edit.mouse_visible)
        self.assertTrue(scroll_area.mouse_moved)
        self.assertEqual(
            mouse_events,
            [
                (0x1000, 0, 0, 100, 0),
                (0x0800, 0, 0, -100, 0),
            ],
        )
        self.assertEqual(report.steps[0][2], "100,-100")

    def test_application_robot_keys_do_not_require_a_control(self):
        window = FakeWindow()
        generated = build_script_application_step(
            1, "Robot Keys", "CTRL+S, ENTER", "Sample application"
        )
        exec(generated, {"window": window, "report": FakeReport()})

        self.assertEqual(window.key_values, ["^s{ENTER}"])

    def test_application_scroll_uses_current_cursor_and_xy_deltas(self):
        window = FakeWindow()
        generated = build_script_application_step(
            1, "Scroll", "-100,0", "Sample application"
        )
        mouse_events = []
        cursor_positions = []
        fake_ctypes = SimpleNamespace(
            Structure=ctypes.Structure,
            c_long=ctypes.c_long,
            byref=ctypes.byref,
            WinError=ctypes.WinError,
            windll=SimpleNamespace(
                user32=SimpleNamespace(
                    GetCursorPos=lambda *_: True,
                    SetCursorPos=lambda *args: (
                        cursor_positions.append(args) or True
                    ),
                    mouse_event=lambda *args: mouse_events.append(args),
                )
            )
        )
        exec(
            generated,
            {
                "window": window,
                "report": FakeReport(),
                "ctypes": fake_ctypes,
            },
        )

        self.assertEqual(mouse_events, [(0x1000, 0, 0, -100, 0)])
        self.assertEqual(cursor_positions, [(150, 150)])

    def test_application_wait_actions_use_seconds_and_conditions(self):
        window = FakeWindow()
        hard_wait = build_script_application_step(
            1, "Wait", "0.001", "Sample application"
        )
        exec(hard_wait, {"window": window, "report": FakeReport()})

        for number, action, expected_state in (
            (2, "Wait for application", "ready"),
            (3, "Wait until visible", "visible"),
            (4, "Wait until enabled", "enabled"),
        ):
            generated = build_script_application_step(
                number, action, "2.5", "Sample application"
            )
            exec(generated, {"window": window, "report": FakeReport()})
            self.assertEqual(window.wait_calls[-1], (expected_state, 2.5))

        self.assertEqual(parse_wait_seconds("1.5"), 1.5)
        for value in ("0", "-1", "nan", "inf", "3601", "invalid"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_wait_seconds(value)

    def test_combo_box_verify_text_checks_selected_option(self):
        combo = FakeComboBox()
        combo.selected_value = "Chennai"
        window = FakeWindow(combo)
        generated = build_script_step(
            cast(BaseWrapper, combo),
            1,
            "Verify text",
            "Chennai",
            target_window=cast(BaseWrapper, window),
        )
        exec(
            generated,
            {"window": window, "report": FakeReport()},
        )
        self.assertEqual(combo.selected_value, "Chennai")

    def test_sensitive_value_is_prompted_and_not_embedded_in_script(self):
        secret = "sample-private-value"
        generated = build_script_step(
            cast(BaseWrapper, FakeEdit()),
            1,
            "Type",
            secret,
            test_data_key="DESKTOP_TEST_DATA_SECRET",
            sensitive=True,
        )

        ast.parse(generated)
        self.assertNotIn(secret, generated)
        self.assertIn("simpledialog.askstring", generated)
        self.assertIn("show='*'", generated)
        self.assertIn("report.mark_sensitive_data()", generated)

    def test_selected_row_encrypts_and_decrypts_without_displaying_secret(self):
        secret = "row-secret-value"
        tree = SimpleNamespace(
            selection=lambda: ("0",),
            selection_set=Mock(),
            focus=Mock(),
        )
        inspector = ElementInspector.__new__(ElementInspector)
        setattr(inspector, "_requirement_tree", tree)
        inspector._requirement_actions = [
            RequirementAction(1, "Type", "Password", value=secret)
        ]
        inspector._requirement_mappings = {}
        inspector._requirement_screens = {}
        inspector._delete_requirement_button = None
        inspector._refresh_requirement_rows = Mock()
        inspector._update_test_data_protection_button = Mock()
        inspector._set_requirement_status = Mock()
        inspector._row_encryption_button = Mock()

        inspector._toggle_selected_test_data_protection()

        encrypted = inspector._requirement_actions[0].value
        self.assertTrue(encrypted.startswith("dpapi:v1:"))
        self.assertNotIn(secret, encrypted)
        self.assertEqual(
            inspector._requirement_actions[0].display_value,
            "********",
        )

        inspector._toggle_selected_test_data_protection()

        self.assertEqual(inspector._requirement_actions[0].value, secret)
        self.assertEqual(
            inspector._requirement_actions[0].display_value,
            "********",
        )

    def test_inline_flow_edit_updates_action_and_test_data(self):
        inspector = ElementInspector.__new__(ElementInspector)
        tree = SimpleNamespace(
            selection_set=Mock(),
            focus=Mock(),
            see=Mock(),
        )
        setattr(inspector, "_requirement_tree", tree)
        inspector._requirement_actions = [
            RequirementAction(1, "Click", "Status label")
        ]
        inspector._requirement_mappings = {}
        inspector._delete_requirement_button = None
        inspector._refresh_requirement_rows = Mock()
        inspector._update_test_data_protection_button = Mock()
        inspector._set_requirement_status = Mock()

        updated = inspector._apply_requirement_row_edit(
            0, "Verify text", "Ready"
        )

        self.assertTrue(updated)
        self.assertEqual(
            inspector._requirement_actions[0].action, "Verify text"
        )
        self.assertEqual(
            inspector._requirement_actions[0].value, "Ready"
        )
        tree.selection_set.assert_called_once_with("0")
        tree.see.assert_called_once_with("0")

    def test_inline_encrypted_test_data_edit_stays_encrypted(self):
        inspector = ElementInspector.__new__(ElementInspector)
        editor = SimpleNamespace(
            get=Mock(return_value="replacement-secret"),
            destroy=Mock(),
        )
        setattr(inspector, "_requirement_cell_editor", editor)
        inspector._requirement_cell_edit_index = 0
        inspector._requirement_cell_edit_column = "#4"
        inspector._requirement_actions = [
            RequirementAction(
                1,
                "Type",
                "Password",
                value="dpapi:v1:old-ciphertext",
                sensitive=True,
            )
        ]
        inspector._requirement_mappings = {}
        inspector._requirement_tree = None
        inspector._delete_requirement_button = None
        inspector._row_encryption_button = None
        inspector._refresh_requirement_rows = Mock()
        inspector._set_requirement_status = Mock()
        inspector._update_test_data_protection_button = Mock()

        with patch(
            "element_inspector.protect_test_data",
            return_value="dpapi:v1:new-ciphertext",
        ) as protect:
            inspector._finish_requirement_cell_edit(commit=True)

        protect.assert_called_once_with("replacement-secret")
        self.assertEqual(
            inspector._requirement_actions[0].value,
            "dpapi:v1:new-ciphertext",
        )
        self.assertEqual(
            inspector._requirement_actions[0].display_value,
            "********",
        )

    def test_delete_multiple_flow_steps_reindexes_locator_metadata(self):
        inspector = ElementInspector.__new__(ElementInspector)
        tree = SimpleNamespace(selection=lambda: ("1", "3"))
        setattr(inspector, "_requirement_tree", tree)
        inspector._requirement_actions = [
            RequirementAction(1, "Click", "First"),
            RequirementAction(2, "Click", "Delete this"),
            RequirementAction(3, "Type", "Username", value="${USERNAME}"),
            RequirementAction(4, "Click", "Delete this too"),
        ]
        setattr(inspector, "_requirement_mappings", {
            0: "first-locator",
            1: "second-locator",
            2: "third-locator",
            3: "fourth-locator",
        })
        inspector._requirement_screens = {0: 1, 1: 1, 2: 2, 3: 2}
        setattr(inspector, "_requirement_suggestions", {
            1: ["remove-match"],
            2: ["keep-match"],
        })
        inspector._requirement_cell_editor = None
        inspector._delete_requirement_button = None
        inspector._refresh_requirement_rows = Mock()
        inspector._update_test_data_protection_button = Mock()
        inspector._set_requirement_status = Mock()

        inspector._delete_selected_requirement_steps()

        self.assertEqual(
            [action.target for action in inspector._requirement_actions],
            ["First", "Username"],
        )
        self.assertEqual(
            inspector._requirement_mappings,
            {0: "first-locator", 1: "third-locator"},
        )
        self.assertEqual(inspector._requirement_screens, {0: 1, 1: 2})
        self.assertEqual(
            inspector._requirement_suggestions,
            {1: ["keep-match"]},
        )

    def test_delete_all_flow_steps_clears_all_mappings(self):
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._requirement_actions = [
            RequirementAction(1, "Click", "First"),
            RequirementAction(2, "Type", "Password", value="${PASSWORD}"),
        ]
        inspector._requirement_tree = cast(ttk.Treeview, SimpleNamespace())
        inspector._requirement_mappings = {
            0: cast(BaseWrapper, "first"),
            1: cast(BaseWrapper, "password"),
        }
        inspector._requirement_screens = {0: 1, 1: 2}
        inspector._requirement_suggestions = {
            1: [(cast(BaseWrapper, object()), 1.0)]
        }
        inspector._requirement_cell_editor = None
        inspector._refresh_requirement_rows = Mock()
        inspector._update_test_data_protection_button = Mock()
        inspector._set_requirement_status = Mock()

        with patch(
            "element_inspector.messagebox.askyesno", return_value=True
        ):
            inspector._delete_all_requirement_steps()

        self.assertEqual(inspector._requirement_actions, [])
        self.assertEqual(inspector._requirement_mappings, {})
        self.assertEqual(inspector._requirement_screens, {})
        self.assertEqual(inspector._requirement_suggestions, {})
        inspector._refresh_requirement_rows.assert_called_once_with()
        inspector._update_test_data_protection_button.assert_called_once_with(
            -1
        )

    def test_select_all_flow_steps_selects_every_row(self):
        class SelectionTree:
            def __init__(self):
                self.selected = ()
                self.focused = None
                self.visible = None

            def get_children(self):
                return ("0", "1")

            def selection_set(self, *items):
                self.selected = items

            def focus(self, item):
                self.focused = item

            def see(self, item):
                self.visible = item

        inspector = ElementInspector.__new__(ElementInspector)
        tree = SelectionTree()
        inspector._requirement_tree = cast(ttk.Treeview, tree)
        inspector._delete_requirement_button = Mock()

        inspector._select_all_requirement_steps()

        self.assertEqual(tree.selected, ("0", "1"))
        self.assertEqual(tree.focused, "1")
        self.assertEqual(tree.visible, "1")
        inspector._delete_requirement_button.configure.assert_called_once_with(
            state="normal"
        )

    def test_guided_flow_adds_selected_ui_control_as_ordered_step(self):
        combo = FakeComboBox()
        window = FakeWindow(combo)
        inspector = ElementInspector.__new__(ElementInspector)
        flow_combo = FakeChoiceCombo(selected_index=1)
        flow_tree = FakeSelectionTree()
        setattr(inspector, "_flow_control_combo", flow_combo)
        setattr(inspector, "_capture_candidates", [cast(BaseWrapper, combo)])
        setattr(inspector, "_controls_by_iid", {"combo": cast(BaseWrapper, combo)})
        setattr(inspector, "_target_window", cast(BaseWrapper, window))
        setattr(inspector, "_flow_action", FakeVariable("Select"))
        setattr(inspector, "_flow_value", FakeVariable("Chennai"))
        setattr(inspector, "_flow_sensitive", FakeVariable(False))
        setattr(inspector, "_flow_value_entry", Mock())
        setattr(inspector, "_requirement_actions", [])
        setattr(inspector, "_requirement_mappings", {})
        setattr(inspector, "_requirement_screens", {})
        setattr(inspector, "_screen_capture_number", 1)
        setattr(inspector, "_requirement_tree", flow_tree)
        setattr(inspector, "_delete_requirement_button", None)
        setattr(inspector, "_refresh_requirement_rows", Mock())
        setattr(inspector, "_set_requirement_status", Mock())
        setattr(inspector, "_update_flow_value_input", Mock())

        inspector._add_selected_control_to_flow()

        self.assertEqual(len(inspector._requirement_actions), 1)
        self.assertEqual(inspector._requirement_actions[0].action, "Select")
        self.assertEqual(inspector._requirement_actions[0].target, "City")
        self.assertEqual(inspector._requirement_actions[0].value, "Chennai")
        self.assertIs(inspector._requirement_mappings[0], combo)
        self.assertEqual(inspector._requirement_screens[0], 1)
        self.assertEqual(flow_tree.selected, "0")

    def test_recorded_password_input_adds_only_a_placeholder_step(self):
        inspector = ElementInspector.__new__(ElementInspector)
        password = FakeEdit(name="Password")
        flow_tree = FakeSelectionTree()
        setattr(inspector, "_focused_target_control", Mock(return_value=password))
        setattr(inspector, "_last_recorded_type", None)
        setattr(inspector, "_last_dropdown_control", None)
        setattr(inspector, "_requirement_actions", [])
        setattr(inspector, "_requirement_mappings", {})
        setattr(inspector, "_requirement_screens", {})
        setattr(inspector, "_screen_capture_number", 1)
        setattr(inspector, "_requirement_tree", flow_tree)
        setattr(inspector, "_delete_requirement_button", None)
        setattr(inspector, "_requirement_cell_editor", None)
        setattr(inspector, "_row_encryption_button", None)
        setattr(inspector, "_refresh_requirement_rows", Mock())
        setattr(inspector, "_set_requirement_status", Mock())

        inspector._record_keyboard_interaction("text", "")
        inspector._record_keyboard_interaction("text", "")

        self.assertEqual(len(inspector._requirement_actions), 1)
        self.assertEqual(inspector._requirement_actions[0].action, "Type")
        self.assertEqual(
            inspector._requirement_actions[0].value,
            "${PASSWORD}",
        )
        self.assertTrue(inspector._requirement_actions[0].sensitive)

    def test_script_capture_generates_steps_and_keeps_test_data_protected(self):
        username = FakeEdit(name="Username", automation_id="username")
        password = FakeEdit(name="Password", automation_id="password")
        window = FakeWindow(username, password)
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._capture_destination = "script"
        inspector._script_capture_steps = []
        inspector._set_capture_toolbar_status = Mock()
        inspector._append_recorded_step(
            "Click", cast(BaseWrapper, username)
        )
        inspector._append_recorded_step(
            "Type", cast(BaseWrapper, username), "${TEST_DATA}"
        )
        inspector._append_recorded_step(
            "Type",
            cast(BaseWrapper, password),
            "${PASSWORD}",
            sensitive=True,
        )
        inspector._target_window = cast(BaseWrapper, window)
        script_editor = FakeScriptEditor(content="")
        inspector.script_editor = cast(tk.Text, script_editor)
        inspector._script_target_title = None
        inspector._script_data_prefix = "CAPTURE"
        inspector._script_env_values = {}
        inspector._script_sensitive_keys = set()
        inspector.root = cast(tk.Tk, object())
        inspector.draft_run_status = cast(ttk.Label, FakeStatus())

        with patch(
            "element_inspector.simpledialog.askstring",
            side_effect=["demo search", "secret-value"],
        ) as askstring:
            inspector._finalize_script_capture()

        script = script_editor.content
        ast.parse(script)
        self.assertIn("auto_id='username'", script)
        self.assertIn("auto_id='password'", script)
        self.assertNotIn("demo search", script)
        self.assertNotIn("secret-value", script)
        self.assertEqual(
            inspector._script_env_values,
            {
                "DESKTOP_TEST_DATA_CAPTURE_STEP_2": "demo search",
                "DESKTOP_TEST_DATA_CAPTURE_STEP_3": "secret-value",
            },
        )
        self.assertEqual(
            inspector._script_sensitive_keys,
            {"DESKTOP_TEST_DATA_CAPTURE_STEP_3"},
        )
        self.assertEqual(askstring.call_count, 2)
        self.assertEqual(
            askstring.call_args_list[1].kwargs["show"], "*"
        )
        self.assertEqual(inspector._script_capture_steps, [])

    def test_script_capture_keeps_locator_for_a_control_from_an_earlier_page(self):
        old_page_control = FakeEdit(
            name="Login username", automation_id="loginUsername"
        )
        current_page_control = FakeEdit(
            name="Continue", automation_id="continue"
        )
        window = FakeWindow(current_page_control)
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._capture_destination = "script"
        inspector._script_capture_steps = []
        inspector._set_capture_toolbar_status = Mock()
        inspector._append_recorded_step(
            "Click", cast(BaseWrapper, old_page_control)
        )
        inspector._target_window = cast(BaseWrapper, window)
        script_editor = FakeScriptEditor(content="")
        inspector.script_editor = cast(tk.Text, script_editor)
        inspector._script_target_title = None
        inspector._script_data_prefix = "PAGEFLOW"
        inspector._script_env_values = {}
        inspector._script_sensitive_keys = set()
        inspector.root = cast(tk.Tk, object())
        status = FakeStatus()
        inspector.draft_run_status = cast(ttk.Label, status)

        inspector._finalize_script_capture()

        self.assertIn("auto_id='loginUsername'", script_editor.content)
        self.assertIn("Review locators for controls", status.text)
        self.assertEqual(inspector._script_capture_steps, [])

    def test_capture_control_filter_limits_available_actions(self):
        inspector = ElementInspector.__new__(ElementInspector)
        edit = FakeEdit(name="Username")
        combo = FakeComboBox()
        choice = FakeChoiceCombo(selected_index=1)
        setattr(inspector, "_flow_control_combo", choice)
        setattr(
            inspector,
            "_captured_controls",
            [cast(BaseWrapper, edit), cast(BaseWrapper, combo)],
        )
        setattr(inspector, "_requirement_type_filter", FakeVariable("Edit"))
        setattr(inspector, "_set_flow_action_options", Mock())

        inspector._refresh_capture_control_candidates()

        self.assertEqual(inspector._capture_candidates, [edit])
        self.assertIn("Username [Edit]", choice.values[1])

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
            "_load_protected_test_data": Mock(return_value=None),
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
        self.assertIn("def _load_protected_test_data(key):", header)
        self.assertIn("def _prompt_test_data", header)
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
                "script_capture_button",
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
            setattr(inspector, "_target_window", None)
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

    def test_save_script_never_persists_sensitive_values(self):
        with tempfile.TemporaryDirectory() as directory:
            selected_path = Path(directory) / "selected" / "secret_case.py"
            test_cases_directory = Path(directory) / "Test Cases"
            case_directory = test_cases_directory / "secret_case"
            inspector = ElementInspector.__new__(ElementInspector)
            safe_key = "DESKTOP_TEST_DATA_SAFE"
            secret_key = "DESKTOP_TEST_DATA_SECRET"
            setattr(inspector, "script_editor", FakeScriptEditor())
            setattr(
                inspector,
                "_script_env_values",
                {safe_key: "safe value", secret_key: "secret value"},
            )
            setattr(inspector, "_script_sensitive_keys", {secret_key})

            with patch(
                "element_inspector.TEST_CASES_DIRECTORY",
                test_cases_directory,
            ), patch(
                "element_inspector.filedialog.asksaveasfilename",
                return_value=str(selected_path),
            ), patch(
                "element_inspector.messagebox.showinfo"
            ) as show_info:
                inspector._save_script()

            values = dotenv_values(case_directory / ".env")
            self.assertEqual(values[safe_key], "safe value")
            self.assertNotIn(secret_key, values)
            vault_text = (
                case_directory / ".test_data.vault"
            ).read_text(encoding="utf-8")
            self.assertNotIn("secret value", vault_text)
            self.assertEqual(
                unprotect_test_data(
                    json.loads(vault_text)[secret_key]
                ),
                "secret value",
            )
            self.assertIn(
                "Sensitive test data was encrypted",
                show_info.call_args[0][1],
            )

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
