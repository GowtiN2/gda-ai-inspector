import os
import sys
import threading
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from tkinter import ttk
from typing import cast
from unittest.mock import Mock, patch

from pywinauto.base_wrapper import BaseWrapper


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from element_inspector import (
    ACTION_PLACEHOLDER,
    APPLICATION_SCRIPT_ACTIONS,
    ElementInspector,
)


class InspectorThemeTests(unittest.TestCase):
    def test_script_builder_places_capture_next_to_action_selector(self):
        root = tk.Tk()
        root.withdraw()
        try:
            desktop = SimpleNamespace(windows=Mock(return_value=[]))
            with patch("element_inspector.Desktop", return_value=desktop):
                inspector = ElementInspector(root)

            self.assertEqual(
                inspector.script_capture_button.grid_info()["column"], 2
            )
            self.assertEqual(
                str(inspector.script_capture_button.cget("text")),
                "GDA Capture",
            )
            self.assertEqual(
                str(inspector.script_capture_button.cget("state")),
                "disabled",
            )
        finally:
            root.destroy()

    def test_intelligen_page_provides_two_axis_scrolling(self):
        root = tk.Tk()
        root.withdraw()
        try:
            desktop = SimpleNamespace(windows=Mock(return_value=[]))
            with patch("element_inspector.Desktop", return_value=desktop):
                inspector = ElementInspector(root)

            inspector._open_requirement_importer()
            root.update_idletasks()

            canvas = inspector._requirement_canvas
            vertical_scrollbar = inspector._requirement_vertical_scrollbar
            horizontal_scrollbar = inspector._requirement_horizontal_scrollbar
            self.assertIsNotNone(canvas)
            self.assertIsNotNone(vertical_scrollbar)
            self.assertIsNotNone(horizontal_scrollbar)
            assert canvas is not None
            assert vertical_scrollbar is not None
            assert horizontal_scrollbar is not None
            self.assertTrue(canvas.cget("yscrollcommand"))
            self.assertTrue(canvas.cget("xscrollcommand"))
            self.assertLess(canvas.xview()[1], 1.0)
            self.assertLess(canvas.yview()[1], 1.0)
            self.assertEqual(str(vertical_scrollbar.cget("orient")), "vertical")
            self.assertEqual(
                str(horizontal_scrollbar.cget("orient")), "horizontal"
            )
            assert inspector._requirement_status is not None
            assert inspector._requirement_scroll_content is not None
            assert inspector._requirement_tree is not None
            self.assertEqual(
                str(inspector._requirement_tree.cget("selectmode")),
                "extended",
            )
            self.assertTrue(inspector._requirement_tree.bind("<Double-1>"))
            self.assertTrue(
                inspector._requirement_tree.cget("xscrollcommand")
            )
            self.assertLess(inspector._requirement_tree.xview()[1], 1.0)
            table_scrollbars = [
                child
                for child in inspector._requirement_tree.master.winfo_children()
                if isinstance(child, ttk.Scrollbar)
            ]
            horizontal_table_scrollbar = next(
                child
                for child in table_scrollbars
                if str(child.cget("orient")) == "horizontal"
            )
            self.assertGreater(
                horizontal_table_scrollbar.winfo_width(), 100
            )
            inspector._requirement_tree.xview_moveto(1.0)
            root.update_idletasks()
            self.assertGreater(
                inspector._requirement_tree.xview()[0], 0.0
            )
            self.assertFalse(
                any(
                    isinstance(child, ttk.LabelFrame)
                    and child.cget("text") == "Edit selected flow step"
                    for child in inspector._requirement_scroll_content.winfo_children()
                )
            )
            self.assertEqual(
                inspector._requirement_status.master,
                inspector._requirement_scroll_content,
            )
        finally:
            root.destroy()

    def test_capture_hook_events_are_processed_on_the_tk_thread(self):
        root = tk.Tk()
        root.withdraw()
        try:
            desktop = SimpleNamespace(windows=Mock(return_value=[]))
            with patch("element_inspector.Desktop", return_value=desktop):
                inspector = ElementInspector(root)

            with patch.object(inspector, "_record_mouse_interaction") as record:
                worker = threading.Thread(
                    target=inspector._queue_mouse_interaction,
                    args=("left", 20, 30),
                )
                worker.start()
                worker.join(timeout=2)
                self.assertFalse(worker.is_alive())
                record.assert_not_called()

                inspector._drain_capture_events()
                record.assert_called_once_with("left", 20, 30)
        finally:
            root.destroy()

    def test_selecting_flow_row_does_not_preview_live_control(self):
        inspector = ElementInspector.__new__(ElementInspector)
        tree = cast(
            ttk.Treeview,
            SimpleNamespace(selection=Mock(return_value=("6",))),
        )
        inspector._requirement_tree = tree
        inspector._delete_requirement_button = Mock()
        inspector._selected_requirement_index = Mock(return_value=6)
        inspector._update_test_data_protection_button = Mock()
        inspector._refresh_requirement_candidates = Mock()
        inspector._show_control_details = Mock()

        inspector._on_requirement_selected(
            cast(tk.Event, SimpleNamespace(widget=tree))
        )

        inspector._show_control_details.assert_not_called()
        inspector._refresh_requirement_candidates.assert_called_once_with(6)

    def test_browser_child_control_can_belong_to_target_window(self):
        inspector = ElementInspector.__new__(ElementInspector)
        target_rectangle = SimpleNamespace(
            left=0, top=0, right=800, bottom=600
        )
        target = SimpleNamespace(
            process_id=Mock(return_value=100),
            rectangle=Mock(return_value=target_rectangle),
        )
        inspector._target_window = cast(BaseWrapper, target)
        control_rectangle = Mock(
            return_value=SimpleNamespace(
                left=100, top=100, right=300, bottom=200
            )
        )
        control = cast(BaseWrapper, SimpleNamespace(
            element_info=SimpleNamespace(process_id=200),
            rectangle=control_rectangle,
        ))

        self.assertTrue(
            inspector._control_belongs_to_target_window(control)
        )
        control_rectangle.return_value = SimpleNamespace(
            left=900, top=700, right=1000, bottom=800
        )
        self.assertFalse(
            inspector._control_belongs_to_target_window(control)
        )

    def test_queued_hover_is_ignored_after_inspection_is_disabled(self):
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._capture_inspect_enabled = False
        inspector._hide_capture_highlight = Mock()

        with patch("element_inspector.Desktop") as desktop:
            inspector._inspect_hovered_control(50, 60)

        desktop.assert_not_called()
        inspector._hide_capture_highlight.assert_called_once_with()

    def test_hover_inspection_is_rejected_outside_selected_foreground_window(self):
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._capture_inspect_enabled = True
        inspector._target_window_is_foreground = Mock(return_value=False)
        inspector._point_is_inside_target_window = Mock(return_value=True)
        inspector._hide_capture_highlight = Mock()
        inspector._set_capture_toolbar_status = Mock()

        with patch("element_inspector.Desktop") as desktop:
            inspector._inspect_hovered_control(50, 60)

        desktop.assert_not_called()
        inspector._hide_capture_highlight.assert_called_once_with()

    def test_hovered_control_expands_and_selects_its_tree_path(self):
        class FakeTree:
            def __init__(self):
                self.children = {"root": [], "container": [], "field": []}
                self.opened = []
                self.selected = None

            def get_children(self, item):
                return tuple(self.children[item])

            def item(self, item, open=False):
                if open:
                    self.opened.append(item)

            def selection_set(self, item):
                self.selected = item

            def focus(self, item):
                self.focused = item

            def see(self, item):
                self.visible = item

        target = SimpleNamespace(handle=1)
        container = SimpleNamespace(handle=2, parent=Mock(return_value=target))
        field = SimpleNamespace(
            handle=3, parent=Mock(return_value=container)
        )
        tree = FakeTree()
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._target_window = cast(BaseWrapper, target)
        inspector._controls_by_iid = {"root": cast(BaseWrapper, target)}
        inspector._loaded_control_nodes = set()
        inspector.control_tree = cast(ttk.Treeview, tree)
        inspector._select_control_tree_item = Mock()

        def load_children(parent_iid):
            inspector._loaded_control_nodes.add(parent_iid)
            if parent_iid == "root":
                tree.children["root"] = ["container"]
                inspector._controls_by_iid["container"] = cast(
                    BaseWrapper, container
                )
            elif parent_iid == "container":
                tree.children["container"] = ["field"]
                inspector._controls_by_iid["field"] = cast(
                    BaseWrapper, field
                )

        inspector._load_control_children = Mock(side_effect=load_children)

        self.assertTrue(
            inspector._reveal_control_in_tree(cast(BaseWrapper, field))
        )
        self.assertEqual(tree.selected, "field")
        self.assertEqual(tree.focused, "field")
        self.assertIn("root", tree.opened)
        self.assertIn("container", tree.opened)
        inspector._select_control_tree_item.assert_called_once_with("field")

    def test_hover_preview_shows_uia_details_without_secret_names(self):
        inspector = ElementInspector.__new__(ElementInspector)
        target = SimpleNamespace(
            handle=1,
            element_info=SimpleNamespace(
                name="Login",
                automation_id="",
                control_type="Window",
                class_name="ApplicationWindow",
                element=SimpleNamespace(CurrentIsPassword=False),
            ),
            parent=Mock(return_value=None),
        )
        control = SimpleNamespace(
            handle=2,
            element_info=SimpleNamespace(
                name="ACCESS_TOKEN actual-secret-value",
                automation_id="token-input",
                control_type="Edit",
                class_name="Edit",
                process_id=os.getpid() + 1,
                element=SimpleNamespace(CurrentIsPassword=False),
            ),
            rectangle=Mock(
                return_value=SimpleNamespace(
                    left=10, top=20, right=110, bottom=50
                )
            ),
            parent=Mock(return_value=target),
        )
        inspector._target_window = cast(BaseWrapper, target)

        preview = inspector._capture_preview_text(
            cast(BaseWrapper, control)
        )

        self.assertIn("Name: [Sensitive field]", preview)
        self.assertIn("Type: Edit", preview)
        self.assertIn("Automation ID: token-input", preview)
        self.assertIn("Class: Edit", preview)
        self.assertIn("Login > [Sensitive field]", preview)
        self.assertIn("Bounds: 10, 20, 110, 50", preview)
        self.assertNotIn("actual-secret-value", preview)

    def test_hover_preview_never_appends_a_flow_step(self):
        inspector = ElementInspector.__new__(ElementInspector)
        target = SimpleNamespace(handle=1)
        control = SimpleNamespace(
            handle=2,
            element_info=SimpleNamespace(
                process_id=os.getpid() + 1,
                name="Username",
                automation_id="username",
                control_type="Edit",
                class_name="Edit",
                element=SimpleNamespace(CurrentIsPassword=False),
            ),
        )
        inspector._capture_inspect_enabled = True
        inspector._target_window = cast(BaseWrapper, target)
        inspector._target_window_is_foreground = Mock(return_value=True)
        inspector._point_is_inside_target_window = Mock(return_value=True)
        inspector._control_belongs_to_target_window = Mock(
            return_value=True
        )
        inspector._show_capture_highlight = Mock()
        inspector._show_capture_preview = Mock()
        inspector._reveal_control_in_tree = Mock(return_value=True)
        inspector._set_capture_toolbar_status = Mock()
        inspector._last_hovered_control_handle = None
        inspector._append_recorded_step = Mock()

        with patch("element_inspector.Desktop") as desktop:
            desktop.return_value.from_point.return_value = control
            inspector._inspect_hovered_control(25, 30)

        inspector._show_capture_preview.assert_called_once_with(
            control, 25, 30
        )
        inspector._reveal_control_in_tree.assert_called_once_with(control)
        inspector._append_recorded_step.assert_not_called()

    def test_action_placeholder_branding_and_button_hierarchy(self):
        root = tk.Tk()
        root.withdraw()
        try:
            desktop = SimpleNamespace(windows=Mock(return_value=[]))
            with patch("element_inspector.Desktop", return_value=desktop):
                inspector = ElementInspector(root)

            inspector._ensure_capture_preview()
            root.update_idletasks()
            preview_window = inspector._capture_preview_window
            self.assertIsNotNone(preview_window)
            assert preview_window is not None
            self.assertTrue(preview_window.winfo_exists())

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
                inspector.import_requirement_button.cget("text"),
                "GDA IntelliGen",
            )
            inspector._open_requirement_importer()
            self.assertIs(
                inspector._requirement_frame,
                inspector._navigation_pages["flow"],
            )
            assert inspector._flow_action_combo is not None
            assert inspector._flow_action is not None
            assert inspector._flow_value_entry is not None
            self.assertIn(
                "Robot Keys",
                inspector._flow_action_combo.cget("values"),
            )
            self.assertIn(
                "Scroll",
                inspector._flow_action_combo.cget("values"),
            )
            for action in (
                "Scroll until visible",
                "Wait",
                "Wait until visible",
                "Wait until enabled",
            ):
                self.assertIn(
                    action,
                    inspector._flow_action_combo.cget("values"),
                )
            assert inspector._requirement_tree is not None
            self.assertTrue(
                any(
                    isinstance(child, ttk.Button)
                    and child.cget("text") == "Action guide"
                    for container in inspector._requirement_tree.master.winfo_children()
                    for child in container.winfo_children()
                )
            )
            inspector._flow_action.set("Robot Keys")
            inspector._update_flow_value_input()
            self.assertEqual(
                str(inspector._flow_value_entry.cget("state")),
                "normal",
            )
            assert inspector._flow_value_label is not None
            self.assertEqual(
                inspector._flow_value_label.cget("text"),
                "Key sequence",
            )
            inspector._flow_action.set("Scroll until visible")
            inspector._update_flow_value_input()
            self.assertEqual(
                inspector._flow_value_label.cget("text"),
                "Wheel delta X,Y",
            )
            self.assertEqual(
                inspector.import_requirement_button.cget("style"),
                "NavigationSelected.TButton",
            )
            inspector._close_requirement_importer()
            self.assertEqual(
                inspector.import_requirement_button.cget("style"),
                "Import.TButton",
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
