import sys
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from element_inspector import ElementInspector
from pywinauto.base_wrapper import BaseWrapper


class FakeTree:
    def __init__(self):
        self.children_by_parent = {"": ["root"]}
        self.open_items = set()

    def get_children(self, item=""):
        return tuple(self.children_by_parent.get(item, ()))

    def item(self, item, **kwargs):
        if kwargs.get("open"):
            self.open_items.add(item)


class ControlTreeRefreshTests(unittest.TestCase):
    def test_script_capture_refresh_skips_full_descendant_enumeration(self):
        inspector = ElementInspector.__new__(ElementInspector)
        target = SimpleNamespace(descendants=Mock())
        inspector._target_window = cast(BaseWrapper, target)
        inspector._refresh_control_tree = Mock()
        inspector._captured_controls = []
        inspector._screen_capture_number = 0
        inspector._requirement_status = None

        self.assertTrue(
            inspector._scan_current_screen(include_capture_candidates=False)
        )

        inspector._refresh_control_tree.assert_called_once_with()
        target.descendants.assert_not_called()
        self.assertEqual(inspector._screen_capture_number, 0)

    def test_selecting_window_inspects_it_automatically(self):
        inspector = ElementInspector.__new__(ElementInspector)
        window_tree = SimpleNamespace(selection=lambda: ("window-1",))
        window = object()
        setattr(inspector, "window_tree", window_tree)
        setattr(
            inspector,
            "_windows_by_iid",
            {"window-1": cast(BaseWrapper, window)},
        )
        inspector._inspect_selected_window = Mock()

        inspector._on_window_selected(
            cast(tk.Event, SimpleNamespace(widget=window_tree))
        )

        self.assertIs(inspector._target_window, window)
        inspector._inspect_selected_window.assert_called_once_with()

    def test_refresh_reinspects_selected_window(self):
        inspector = ElementInspector.__new__(ElementInspector)
        inspector._inspect_selected_window = Mock()

        inspector._refresh_control_tree()

        inspector._inspect_selected_window.assert_called_once_with()

    def test_expand_all_loads_and_opens_descendants(self):
        inspector = ElementInspector.__new__(ElementInspector)
        tree = FakeTree()
        setattr(inspector, "control_tree", tree)
        setattr(
            inspector,
            "_controls_by_iid",
            {
                "root": cast(BaseWrapper, object()),
                "child": cast(BaseWrapper, object()),
                "grandchild": cast(BaseWrapper, object()),
            },
        )
        inspector._loaded_control_nodes = set()

        def load_children(item):
            inspector._loaded_control_nodes.add(item)
            if item == "root":
                tree.children_by_parent[item] = ["child"]
            elif item == "child":
                tree.children_by_parent[item] = ["grandchild"]

        inspector._load_control_children = Mock(side_effect=load_children)

        inspector._expand_all_control_nodes()

        self.assertEqual(
            inspector._loaded_control_nodes,
            {"root", "child", "grandchild"},
        )
        self.assertEqual(
            tree.open_items,
            {"root", "child", "grandchild"},
        )


if __name__ == "__main__":
    unittest.main()
