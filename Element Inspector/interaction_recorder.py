"""Target-window-scoped Windows input hooks for guided UIA capture."""

import ctypes
import os
import time
from typing import Callable, Optional, Tuple


_WH_KEYBOARD_LL = 13
_WH_MOUSE_LL = 14
_WM_KEYDOWN = 0x0100
_WM_SYSKEYDOWN = 0x0104
_WM_LBUTTONUP = 0x0202
_WM_RBUTTONUP = 0x0205
_WM_MBUTTONUP = 0x0208
_WM_MOUSEMOVE = 0x0200
_WM_MOUSEWHEEL = 0x020A
_WM_MOUSEHWHEEL = 0x020E
_VK_CONTROL = 0x11
_VK_SHIFT = 0x10
_VK_MENU = 0x12
_VK_G = 0x47
_KEY_ACTIONS = {
    0x08: "BACKSPACE",
    0x09: "TAB",
    0x0D: "ENTER",
    0x1B: "ESC",
    0x21: "PAGEUP",
    0x22: "PAGEDOWN",
    0x23: "END",
    0x24: "HOME",
    0x25: "LEFT",
    0x26: "UP",
    0x27: "RIGHT",
    0x28: "DOWN",
    0x2E: "DELETE",
}


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MouseHookData(ctypes.Structure):
    _fields_ = [
        ("pt", _Point),
        ("mouseData", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KeyboardHookData(ctypes.Structure):
    _fields_ = [
        ("vkCode", ctypes.c_uint32),
        ("scanCode", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class WindowsInteractionRecorder:
    """Observe input events only while the selected target process is active.

    Character keys are reported only as a generic text-entry signal. Their
    virtual-key codes and resulting text are never passed to the caller.
    """

    def __init__(
        self,
        target_process_id: int,
        on_mouse: Callable[[str, int, int], None],
        on_keyboard: Callable[[str, str], None],
        on_stop: Callable[[], None],
        on_error: Optional[Callable[[str], None]] = None,
        on_hover: Optional[Callable[[int, int], None]] = None,
        on_scroll: Optional[Callable[[int, int, int, int], None]] = None,
    ) -> None:
        self.target_process_id = target_process_id
        self.on_mouse = on_mouse
        self.on_keyboard = on_keyboard
        self.on_stop = on_stop
        self.on_error = on_error
        self.on_hover = on_hover
        self.on_scroll = on_scroll
        self.hover_enabled = False
        self._user32 = None
        self._kernel32 = None
        self._mouse_hook = None
        self._keyboard_hook = None
        self._mouse_callback = None
        self._keyboard_callback = None
        self._active = False
        self._last_hover_position: Optional[Tuple[int, int]] = None
        self._last_hover_time = 0.0

    @property
    def active(self) -> bool:
        return self._active

    def start(self) -> None:
        if os.name != "nt":
            raise OSError("Interaction recording requires Windows.")
        if self._active:
            return

        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        self._kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        hook_proc = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            ctypes.c_int,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        )
        self._mouse_callback = hook_proc(self._handle_mouse)
        self._keyboard_callback = hook_proc(self._handle_keyboard)
        module_handle = self._kernel32.GetModuleHandleW(None)
        self._user32.SetWindowsHookExW.restype = ctypes.c_void_p
        self._user32.SetWindowsHookExW.argtypes = [
            ctypes.c_int,
            hook_proc,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        self._user32.CallNextHookEx.restype = ctypes.c_ssize_t
        self._user32.CallNextHookEx.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        self._user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        self._user32.GetForegroundWindow.restype = ctypes.c_void_p
        self._user32.GetWindowThreadProcessId.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        self._user32.GetAsyncKeyState.argtypes = [ctypes.c_int]

        self._mouse_hook = self._user32.SetWindowsHookExW(
            _WH_MOUSE_LL, self._mouse_callback, module_handle, 0
        )
        if not self._mouse_hook:
            raise ctypes.WinError(ctypes.get_last_error())
        self._keyboard_hook = self._user32.SetWindowsHookExW(
            _WH_KEYBOARD_LL, self._keyboard_callback, module_handle, 0
        )
        if not self._keyboard_hook:
            error = ctypes.WinError(ctypes.get_last_error())
            self.stop()
            raise error
        self._active = True

    def stop(self) -> None:
        errors = []
        if self._user32 is not None:
            for name, hook in (
                ("keyboard", self._keyboard_hook),
                ("mouse", self._mouse_hook),
            ):
                if hook:
                    if self._user32.UnhookWindowsHookEx(hook):
                        if name == "keyboard":
                            self._keyboard_hook = None
                        else:
                            self._mouse_hook = None
                    else:
                        errors.append(
                            "{} hook: {}".format(
                                name,
                                ctypes.WinError(ctypes.get_last_error()),
                            )
                        )
        self._active = bool(
            self._keyboard_hook or self._mouse_hook
        )
        if errors:
            raise OSError(
                "Could not stop interaction recording: {}".format(
                    "; ".join(errors)
                )
            )

    def _target_is_foreground(self) -> bool:
        if self._user32 is None:
            return False
        foreground = self._user32.GetForegroundWindow()
        if not foreground:
            return False
        process_id = ctypes.c_uint32()
        self._user32.GetWindowThreadProcessId(
            foreground, ctypes.byref(process_id)
        )
        return process_id.value == self.target_process_id

    def _handle_mouse(self, code: int, message: int, data: int) -> int:
        if (
            code >= 0
            and message == _WM_MOUSEMOVE
            and self.hover_enabled
            and self.on_hover is not None
        ):
            if self._target_is_foreground():
                try:
                    event = ctypes.cast(
                        data, ctypes.POINTER(_MouseHookData)
                    ).contents
                    self._emit_hover(event.pt.x, event.pt.y)
                except Exception as error:
                    self._report_error(error)
            elif self._last_hover_position is not None:
                self._last_hover_position = None
                try:
                    self.on_hover(-1, -1)
                except Exception as error:
                    self._report_error(error)
        elif code >= 0 and self._target_is_foreground():
            if message in (_WM_MOUSEWHEEL, _WM_MOUSEHWHEEL):
                if self.on_scroll is not None:
                    try:
                        event = ctypes.cast(
                            data, ctypes.POINTER(_MouseHookData)
                        ).contents
                        wheel_delta = ctypes.c_short(
                            (event.mouseData >> 16) & 0xFFFF
                        ).value
                        delta_x = (
                            wheel_delta if message == _WM_MOUSEHWHEEL else 0
                        )
                        delta_y = (
                            wheel_delta if message == _WM_MOUSEWHEEL else 0
                        )
                        self.on_scroll(
                            event.pt.x,
                            event.pt.y,
                            delta_x,
                            delta_y,
                        )
                    except Exception as error:
                        self._report_error(error)
                return self._next_hook(
                    self._mouse_hook, code, message, data
                )
            action = {
                _WM_LBUTTONUP: "left",
                _WM_RBUTTONUP: "right",
                _WM_MBUTTONUP: "middle",
            }.get(message)
            if action is not None:
                try:
                    event = ctypes.cast(
                        data, ctypes.POINTER(_MouseHookData)
                    ).contents
                    self.on_mouse(action, event.pt.x, event.pt.y)
                except Exception as error:
                    self._report_error(error)
        return self._next_hook(self._mouse_hook, code, message, data)

    def _emit_hover(self, x: int, y: int) -> None:
        if not self.hover_enabled or self.on_hover is None:
            return
        now = time.monotonic()
        if (
            self._last_hover_position == (x, y)
            or now - self._last_hover_time < 0.08
        ):
            return
        self._last_hover_position = (x, y)
        self._last_hover_time = now
        self.on_hover(x, y)

    def _handle_keyboard(self, code: int, message: int, data: int) -> int:
        if code >= 0 and message in (_WM_KEYDOWN, _WM_SYSKEYDOWN):
            try:
                event = ctypes.cast(
                    data, ctypes.POINTER(_KeyboardHookData)
                ).contents
                user32 = self._user32
                if user32 is None:
                    return 0
                if (
                    event.vkCode == _VK_G
                    and self._target_is_foreground()
                    and user32.GetAsyncKeyState(_VK_CONTROL) & 0x8000
                ):
                    self.on_stop()
                    return 1
                if self._target_is_foreground():
                    control_down = bool(
                        user32.GetAsyncKeyState(_VK_CONTROL) & 0x8000
                    )
                    shift_down = bool(
                        user32.GetAsyncKeyState(_VK_SHIFT) & 0x8000
                    )
                    alt_down = bool(
                        user32.GetAsyncKeyState(_VK_MENU) & 0x8000
                    )
                    if (
                        (control_down or alt_down)
                        and self._is_text_key(event.vkCode)
                    ):
                        key = chr(event.vkCode).lower()
                        prefix = "^" if control_down else "%"
                        if shift_down:
                            prefix += "+"
                        self.on_keyboard("key", prefix + key)
                        return self._next_hook(
                            self._keyboard_hook, code, message, data
                        )
                    if event.vkCode == 0x09 and shift_down:
                        self.on_keyboard("key", "+{TAB}")
                        return self._next_hook(
                            self._keyboard_hook, code, message, data
                        )
                    action_key = _KEY_ACTIONS.get(event.vkCode)
                    if 0x70 <= event.vkCode <= 0x7B:
                        action_key = "F{}".format(event.vkCode - 0x6F)
                    if action_key:
                        key_sequence = "{{{}}}".format(action_key)
                        prefix = ""
                        if control_down:
                            prefix += "^"
                        if alt_down:
                            prefix += "%"
                        if shift_down:
                            prefix += "+"
                        self.on_keyboard(
                            "key",
                            prefix + key_sequence if prefix else action_key,
                        )
                    elif self._is_text_key(event.vkCode):
                        self.on_keyboard("text", "")
            except Exception as error:
                self._report_error(error)
        return self._next_hook(self._keyboard_hook, code, message, data)

    def _next_hook(self, hook, code: int, message: int, data: int) -> int:
        if self._user32 is None:
            return 0
        return self._user32.CallNextHookEx(
            hook, code, message, data
        )

    @staticmethod
    def _is_text_key(virtual_key: int) -> bool:
        return (
            0x30 <= virtual_key <= 0x39
            or 0x41 <= virtual_key <= 0x5A
            or 0x60 <= virtual_key <= 0x69
            or 0xBA <= virtual_key <= 0xC0
            or 0xDB <= virtual_key <= 0xDF
            or virtual_key == 0x20
        )

    def _report_error(self, error: Exception) -> None:
        if self.on_error is not None:
            self.on_error(
                "Input hook error: {}: {}".format(
                    type(error).__name__, error
                )
            )

    def __enter__(self) -> "WindowsInteractionRecorder":
        self.start()
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.stop()
