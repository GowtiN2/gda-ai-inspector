import ctypes
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock, patch

from pywinauto.base_wrapper import BaseWrapper


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from interaction_recorder import (
    _MouseHookData,
    _WM_MOUSEHWHEEL,
    _WM_MOUSEWHEEL,
    WindowsInteractionRecorder,
)
from element_inspector import ElementInspector


class InteractionRecorderTests(unittest.TestCase):
    def test_hover_notifications_are_throttled(self):
        events = []
        recorder = WindowsInteractionRecorder(
            target_process_id=1,
            on_mouse=lambda *_: None,
            on_keyboard=lambda *_: None,
            on_stop=lambda: None,
            on_hover=lambda x, y: events.append((x, y)),
        )
        recorder.hover_enabled = True
        with patch(
            "interaction_recorder.time.monotonic",
            side_effect=(1.0, 1.02, 1.09),
        ):
            recorder._emit_hover(10, 20)
            recorder._emit_hover(30, 40)
            recorder._emit_hover(30, 40)

        self.assertEqual(events, [(10, 20), (30, 40)])

    def test_text_classifier_does_not_return_key_values(self):
        self.assertTrue(WindowsInteractionRecorder._is_text_key(ord("A")))
        self.assertTrue(WindowsInteractionRecorder._is_text_key(ord("7")))
        self.assertTrue(WindowsInteractionRecorder._is_text_key(0x20))
        self.assertFalse(WindowsInteractionRecorder._is_text_key(0x0D))
        self.assertFalse(WindowsInteractionRecorder._is_text_key(0x11))

    def test_mouse_wheel_events_report_signed_xy_deltas(self):
        events = []
        recorder = WindowsInteractionRecorder(
            target_process_id=1,
            on_mouse=lambda *_: None,
            on_keyboard=lambda *_: None,
            on_stop=lambda: None,
            on_scroll=lambda *args: events.append(args),
        )
        recorder._target_is_foreground = lambda: True

        with patch.object(recorder, "_next_hook", return_value=0):
            for message, delta, expected in (
                (_WM_MOUSEWHEEL, 120, (0, 0, 0, 120)),
                (_WM_MOUSEWHEEL, -100, (0, 0, 0, -100)),
                (_WM_MOUSEHWHEEL, -120, (0, 0, -120, 0)),
            ):
                event = _MouseHookData()
                event.pt.x, event.pt.y = 0, 0
                event.mouseData = (delta & 0xFFFF) << 16
                data = ctypes.cast(
                    ctypes.pointer(event), ctypes.c_void_p
                ).value
                if data is None:
                    self.fail("Mouse hook event pointer was not created")
                recorder._handle_mouse(0, message, data)
                self.assertEqual(events[-1], expected)

    def test_intelligen_scroll_maps_control_or_records_cursor_position(self):
        inspector = ElementInspector.__new__(ElementInspector)
        target_window = SimpleNamespace(handle=1)
        control = SimpleNamespace(
            handle=2,
            element_info=SimpleNamespace(process_id=os.getpid() + 1),
        )
        inspector._target_window = cast(BaseWrapper, target_window)
        inspector._target_window_is_foreground = Mock(return_value=True)
        inspector._point_is_inside_target_window = Mock(return_value=True)
        inspector._control_belongs_to_target_window = Mock(
            return_value=True
        )
        inspector._capture_inspect_enabled = False
        inspector._reveal_control_in_tree = Mock(return_value=True)
        inspector._append_recorded_step = Mock()

        with patch("element_inspector.Desktop") as desktop:
            desktop.return_value.from_point.return_value = control
            inspector._record_scroll_interaction(10, 20, 100, 0)
        inspector._append_recorded_step.assert_called_once_with(
            "Scroll", control, "100,0"
        )

        inspector._append_recorded_step.reset_mock()
        control.handle = target_window.handle
        with patch("element_inspector.Desktop") as desktop:
            desktop.return_value.from_point.return_value = control
            inspector._record_scroll_interaction(10, 20, 0, -100)
        inspector._append_recorded_step.assert_called_once_with(
            "Scroll", None, "0,-100"
        )


if __name__ == "__main__":
    unittest.main()
