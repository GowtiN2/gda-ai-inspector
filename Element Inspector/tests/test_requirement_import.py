import ast
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from typing import cast


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from pywinauto.base_wrapper import BaseWrapper

from element_inspector import ElementInspector
from requirement_import import parse_requirement_text, requirement_match_score


class FakeEditor:
    def __init__(self):
        self.content = ""

    def get(self, start, end):
        if (start, end) != ("1.0", "end-1c"):
            raise AssertionError("Unexpected script text range")
        return self.content

    def insert(self, index, content):
        if index != "end":
            raise AssertionError("Unexpected script insertion point")
        self.content += content

    def see(self, index):
        if index != "end":
            raise AssertionError("Unexpected script scroll target")


class FakeElementInfo:
    def __init__(self, name, control_type):
        self.name = name
        self.rich_text = name
        self.automation_id = ""
        self.control_type = control_type


class FakeControl:
    def __init__(self, name, control_type):
        self.element_info = FakeElementInfo(name, control_type)


class FakeWindow:
    def __init__(self, *controls):
        self._controls = controls

    def window_text(self):
        return "Sample application"

    def descendants(self):
        return list(self._controls)


class RequirementImportTests(unittest.TestCase):
    def test_parses_gherkin_steps_and_masks_password_values(self):
        requirement = (
            "Feature: Customer management\n"
            "Scenario: Create and delete a customer\n"
            "Given user launches Invoiso application\n"
            '| "C:\\Apps\\Invoiso.lnk" |\n'
            "When user verifies the welcome back screen\n"
            "| Welcome back |\n"
            "And user enters username in the user field\n"
            "| admin |\n"
            "And user enters password in the password field\n"
            "| local-password |\n"
            "Then user validates Home page\n"
            "And user clicks customer side menu button\n"
            "And user clicks New customer button to create a customer\n"
            "And user enters all the required fields\n"
            "| field | value |\n"
            "| Name | Example Customer |\n"
            "And user clicks Save customer button\n"
            "And user clicks delete button\n"
        )

        actions = parse_requirement_text(requirement)

        self.assertEqual(
            [action.action for action in actions],
            [
                "Open application",
                "Verify text",
                "Type",
                "Type",
                "Verify object",
                "Click",
                "Click",
                "Type",
                "Click",
                "Click",
            ],
        )
        self.assertEqual(actions[0].value, "C:\\Apps\\Invoiso.lnk")
        self.assertEqual(actions[1].target, "welcome back")
        self.assertEqual(actions[1].value, "Welcome back")
        self.assertEqual(actions[2].target, "user")
        self.assertEqual(actions[2].aliases, ("username",))
        self.assertEqual(actions[2].value, "admin")
        self.assertTrue(actions[3].sensitive)
        self.assertEqual(actions[3].display_value, "********")
        self.assertNotIn("local-password", actions[3].display_value)
        self.assertEqual(actions[4].target, "Home")
        self.assertEqual(actions[5].target, "customer")
        self.assertEqual(actions[6].target, "New customer")
        self.assertEqual(actions[7].target, "Name")
        self.assertEqual(actions[7].value, "Example Customer")
        self.assertTrue(actions[8].destructive)
        self.assertTrue(actions[9].destructive)
        self.assertFalse(any(action.issue for action in actions))

    def test_reports_missing_path_or_input_data(self):
        actions = parse_requirement_text(
            "Given user launches the application\n"
            "When user enters username in the username field\n"
        )

        self.assertIn(".exe or .lnk", actions[0].issue)
        self.assertIn("single-cell table row", actions[1].issue)

    def test_marks_unrecognized_and_unfilled_steps_for_review(self):
        actions = parse_requirement_text(
            "When user enters all the required fields\n"
            "Then the customer is successfully created\n"
        )

        self.assertEqual(actions[0].action, "Type")
        self.assertIn("field and value columns", actions[0].issue)
        self.assertEqual(actions[1].action, "Manual review")
        self.assertTrue(actions[1].issue)

    def test_requires_a_value_for_each_required_field(self):
        actions = parse_requirement_text(
            "When user enters all required fields\n"
            "| field | value |\n"
            "| Name | |\n"
        )

        self.assertEqual(actions[0].target, "Name")
        self.assertIn("Provide a value", actions[0].issue)

    def test_accepts_plain_text_with_one_action_per_line(self):
        actions = parse_requirement_text(
            "click Sign-in button\n"
            "verify Home page\n"
        )

        self.assertEqual(
            [action.action for action in actions],
            ["Click", "Verify object"],
        )
        self.assertEqual(actions[0].target, "Sign-in")
        self.assertEqual(actions[1].target, "Home")

    def test_parses_keyboard_actions_without_capturing_typed_text(self):
        actions = parse_requirement_text(
            "When user presses Enter in the username field\n"
            "And user presses Tab\n"
        )
        self.assertEqual(
            [(action.action, action.target, action.value) for action in actions],
            [
                ("Press key", "username", "{ENTER}"),
                ("Press key", "focused", "{TAB}"),
            ],
        )

    def test_parses_robot_keys_and_scroll_actions(self):
        actions = parse_requirement_text(
            "When user presses keys CTRL+A, ENTER on the search field\n"
            "And user scrolls down 3 in the customer list\n"
            "And user scrolls 0,-100 on the results panel\n"
            "And user scrolls until Sign in is visible using 0,-100\n"
        )

        self.assertEqual(
            [
                (action.action, action.target, action.value)
                for action in actions
            ],
            [
                ("Robot Keys", "search", "CTRL+A, ENTER"),
                ("Scroll", "customer list", "DOWN 3"),
                ("Scroll", "results panel", "0,-100"),
                ("Scroll until visible", "Sign in", "0,-100"),
            ],
        )

    def test_parses_invoiso_capture_actions_and_checkbox_state_checks(self):
        actions = parse_requirement_text(
            "verify Welcome back\n"
            "type username\n"
            "check Remember me checkbox\n"
            "verify Remember me checkbox is checked\n"
            "click Sign in button\n"
            "double-click Customers row\n"
            "select Chennai from City dropdown\n"
            "clear Search field\n"
            "right-click Customer row\n"
        )

        self.assertEqual(
            [action.action for action in actions],
            [
                "Verify object",
                "Type",
                "Check",
                "Verify checked",
                "Click",
                "Double-click",
                "Select",
                "Clear",
                "Right-click",
            ],
        )
        self.assertEqual(actions[3].target, "Remember me")
        self.assertEqual(actions[6].target, "City")
        self.assertEqual(actions[6].value, "Chennai")

    def test_ignores_feature_description_and_tags(self):
        actions = parse_requirement_text(
            "Feature: Customer management\n"
            "  Users can create customer records.\n"
            "  @smoke @desktop\n"
            "  Scenario: Save a customer\n"
            "    When user clicks Save customer button\n"
        )

        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0].action, "Click")
        self.assertEqual(actions[0].target, "Save customer")

    def test_requires_multiple_scenarios_to_be_imported_separately(self):
        actions = parse_requirement_text(
            "Feature: Customer management\n"
            "Scenario: Create customer\n"
            "When user clicks New customer button\n"
            "Scenario: Delete customer\n"
            "When user clicks Delete customer button\n"
        )

        self.assertEqual(actions[0].action, "Manual review")
        self.assertIn("one Scenario at a time", actions[0].issue)

    def test_rejects_files_without_steps(self):
        with self.assertRaisesRegex(ValueError, "No requirement steps"):
            parse_requirement_text("Feature: Empty\nScenario: No actions\n")

    def test_control_matching_normalizes_common_accessible_names(self):
        self.assertEqual(
            requirement_match_score(("Sign-in",), "Sign in"),
            1.0,
        )
        self.assertEqual(
            requirement_match_score(
                ("user", "username"), "Enter your username"
            ),
            1.0,
        )
        self.assertEqual(
            requirement_match_score(("customer",), "Customers"),
            1.0,
        )
        self.assertLess(
            requirement_match_score(("New customer",), "New"),
            0.82,
        )

    def test_generated_type_value_stays_out_of_python_source(self):
        secret_value = "local-test-secret"
        actions = parse_requirement_text(
            "When user enters password in password field\n"
            "| {} |\n".format(secret_value)
        )
        edit = FakeControl("Password", "Edit")
        window = FakeWindow(edit)
        editor = FakeEditor()
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._draft_run_process = None
        inspector._requirement_actions = actions
        inspector._requirement_mappings = {0: cast(BaseWrapper, edit)}
        inspector._requirement_suggestions = {}
        inspector._target_window = cast(BaseWrapper, window)
        inspector._script_data_prefix = "IMPORT"
        inspector._script_env_values = {}
        inspector._script_sensitive_keys = set()
        setattr(inspector, "script_editor", editor)
        inspector._requirement_frame = None
        inspector._requirement_path = None
        inspector._requirement_tree = None
        inspector._requirement_candidate = None
        inspector._requirement_candidate_combo = None
        inspector._requirement_status = None

        with patch("element_inspector.messagebox.showinfo"):
            inspector._generate_requirement_script()

        ast.parse(editor.content)
        self.assertNotIn(secret_value, editor.content)
        self.assertIn(
            "os.environ.get('DESKTOP_TEST_DATA_IMPORT_STEP_1')",
            editor.content,
        )
        self.assertEqual(
            inspector._script_env_values,
            {"DESKTOP_TEST_DATA_IMPORT_STEP_1": secret_value},
        )


if __name__ == "__main__":
    unittest.main()
