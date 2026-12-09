import sys
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from tkinter import ttk
from unittest.mock import Mock, patch


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from element_inspector import (
    ACTION_PLACEHOLDER,
    APPLICATION_SCRIPT_ACTIONS,
    ElementInspector,
)


class InspectorThemeTests(unittest.TestCase):
    def test_action_placeholder_branding_and_button_hierarchy(self):
        root = tk.Tk()
        root.withdraw()
        try:
            desktop = SimpleNamespace(windows=Mock(return_value=[]))
            with patch("element_inspector.Desktop", return_value=desktop):
                inspector = ElementInspector(root)

            self.assertEqual(root.title(), "GDA AI Inspector")
            self.assertEqual(
                inspector.app_title_label.cget("text"),
                "GDA AI Inspector",
            )
            self.assertEqual(
                inspector.app_tagline_label.cget("text"),
                "Inspect → Generate → Execute → Report",
            )
            self.assertEqual(
                inspector.script_action.get(), ACTION_PLACEHOLDER
            )
            self.assertEqual(
                inspector.script_action_combo.cget("style"),
                "Prompt.TCombobox",
            )
            self.assertEqual(
                inspector.script_text_label.cget("text"),
                "Choose an action to continue",
            )
            self.assertEqual(
                inspector.import_requirement_button.winfo_parent(),
                inspector._navigation_buttons["script"].winfo_parent(),
            )
            self.assertTrue(inspector.refresh_windows_button.cget("image"))
            self.assertTrue(inspector.refresh_elements_button.cget("image"))
            self.assertEqual(
                inspector.refresh_windows_button.cget("image"),
                inspector.refresh_elements_button.cget("image"),
            )

            style = ttk.Style(root)
            self.assertNotEqual(
                style.lookup("Utility.TButton", "background"),
                style.lookup("TButton", "background"),
            )
            for button_style in (
                "Utility.TButton",
                "Primary.TButton",
                "Secondary.TButton",
                "Danger.TButton",
            ):
                self.assertTrue(
                    style.layout(button_style)[0][0].startswith("Rounded.")
                )
            self.assertEqual(
                inspector.add_script_button.cget("style"),
                "Primary.TButton",
            )
            self.assertEqual(
                inspector.save_script_button.cget("style"),
                "Secondary.TButton",
            )
            self.assertEqual(
                inspector.stop_draft_button.cget("style"),
                "Danger.TButton",
            )

            inspector._set_script_action_options(APPLICATION_SCRIPT_ACTIONS)
            self.assertEqual(
                inspector.script_action.get(), ACTION_PLACEHOLDER
            )
            self.assertIn(
                "Launch", inspector.script_action_combo.cget("values")
            )
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
