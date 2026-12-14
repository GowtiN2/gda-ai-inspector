"""A standalone pywinauto-based desktop UI inspector."""

import ctypes
import math
import os
import re
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, replace
from itertools import count
from pathlib import Path
from queue import Empty, SimpleQueue
from types import TracebackType
from typing import (
    Callable,
    Dict,
    List,
    Optional,
    Set,
    Tuple,
    Type,
    Union,
    cast,
)

import tkinter as tk
from tkinter import font as tkfont
from tkinter import filedialog, messagebox, simpledialog, ttk

from dotenv import set_key
from PIL import Image, ImageDraw, ImageTk
from pywinauto import Desktop
from pywinauto.base_wrapper import BaseWrapper
from pywinauto.controls.uiawrapper import UIAWrapper
from pywinauto.uia_element_info import UIAElementInfo
from pywinauto.uia_defines import IUIA

from html_report import build_standalone_report_support
from interaction_recorder import WindowsInteractionRecorder
from requirement_import import (
    RequirementAction,
    parse_requirement_text,
    requirement_match_score,
)
from secure_test_data import (
    protect_test_data,
    standalone_vault_support,
    unprotect_test_data,
    write_protected_test_data,
)


APPLICATION_SCRIPT_ACTIONS = (
    "Launch",
    "Open application",
    "Robot Keys",
    "Scroll",
    "Wait",
    "Wait for application",
    "Wait until visible",
    "Wait until enabled",
    "Restore",
    "Minimize",
    "Maximize",
    "Verify object",
    "Verify text",
    "Verify visible",
    "Verify enabled",
)
CONTROL_SCRIPT_ACTIONS = (
    "Locate only",
    "Click",
    "Double-click",
    "Right-click",
    "Press key",
    "Robot Keys",
    "Scroll",
    "Scroll until visible",
    "Wait",
    "Wait until visible",
    "Wait until enabled",
    "Type",
    "Clear",
    "Check",
    "Uncheck",
    "Verify checked",
    "Verify unchecked",
    "Select",
    "Verify object",
    "Verify text",
    "Verify visible",
    "Verify enabled",
)
EDIT_SCRIPT_ACTIONS = ("Type", "Clear")
CHECKBOX_SCRIPT_ACTIONS = (
    "Check",
    "Uncheck",
    "Verify checked",
    "Verify unchecked",
)
VALUE_SCRIPT_ACTIONS = ("Type", "Verify text", "Select", "Press key")
CONTROL_WAIT_ACTIONS = ("Wait", "Wait until visible", "Wait until enabled")
CONTROL_VALUE_ACTIONS = (
    VALUE_SCRIPT_ACTIONS
    + ("Robot Keys", "Scroll", "Scroll until visible")
    + CONTROL_WAIT_ACTIONS
)
APPLICATION_VALUE_ACTIONS = (
    "Open application",
    "Robot Keys",
    "Scroll",
    "Wait",
    "Wait for application",
    "Wait until visible",
    "Wait until enabled",
)
ACTION_VALUE_ACTIONS = tuple(
    dict.fromkeys(CONTROL_VALUE_ACTIONS + APPLICATION_VALUE_ACTIONS)
)
CHECKBOX_CONTROL_TYPES = ("CheckBox",)
_HIGHLIGHT_TRANSPARENT_COLOR = "#010101"
_HIGHLIGHT_COLOR = "#FFCC00"


@dataclass(frozen=True)
class _CapturedScriptStep:
    action: str
    control: Optional[BaseWrapper]
    value: str
    sensitive: bool


class _ControlNotInTargetWindowError(ValueError):
    pass


def control_script_actions(control_type: str) -> Tuple[str, ...]:
    """Return actions supported by a UIA control type."""
    conditional_actions = (
        EDIT_SCRIPT_ACTIONS
        + CHECKBOX_SCRIPT_ACTIONS
        + ("Select",)
    )
    actions = [
        action
        for action in CONTROL_SCRIPT_ACTIONS
        if action not in conditional_actions
    ]
    if control_type == "Edit":
        actions.extend(EDIT_SCRIPT_ACTIONS)
    if control_type in CHECKBOX_CONTROL_TYPES:
        actions.extend(CHECKBOX_SCRIPT_ACTIONS)
    if control_type == "ComboBox":
        actions.append("Select")
    return tuple(actions)


def is_sensitive_control(control: Optional[BaseWrapper]) -> bool:
    """Identify common credential fields from their accessible UIA labels."""
    if control is None:
        return False
    info = control.element_info
    automation_element = getattr(info, "element", None)
    is_password = bool(
        getattr(automation_element, "CurrentIsPassword", False)
    )
    accessible_label = " ".join((info.name or "", info.automation_id or ""))
    return bool(
        is_password
        or re.search(
            r"\b(password|passcode|pin|secret|token|credential|api key|"
            r"access key|e-?mail|mail\s*id|phone|mobile|username|user\s+name|user id|"
            r"login(?: id)?)\b",
            accessible_label,
            re.IGNORECASE,
        )
    )


def _is_test_data_placeholder(value: str) -> bool:
    return bool(re.fullmatch(r"\$\{[A-Z][A-Z0-9_]*\}", value))


def _sensitive_data_placeholder(control: BaseWrapper) -> str:
    label = " ".join(
        (
            control.element_info.name or "",
            control.element_info.automation_id or "",
        )
    ).casefold()
    if "password" in label or "passcode" in label:
        return "${PASSWORD}"
    if re.search(r"\bpin\b", label):
        return "${PIN}"
    if "token" in label or "api key" in label or "access key" in label:
        return "${ACCESS_TOKEN}"
    if re.search(r"\b(?:e-?mail|mail\s*id)\b", label):
        return "${EMAIL}"
    if "phone" in label or "mobile" in label:
        return "${PHONE}"
    if re.search(r"\b(username|user\s+name|user id|login(?: id)?)\b", label):
        return "${USERNAME}"
    return "${SECRET}"


_KEYBOARD_SPECIAL_CHARACTERS = {
    "+": "{+}",
    "^": "{^}",
    "%": "{%}",
    "(": "{(}",
    ")": "{)}",
    "{": "{{}",
    "}": "{}}",
    "~": "{~}",
}
_ROBOT_KEY_MODIFIERS = {
    "CTRL": "^",
    "CONTROL": "^",
    "SHIFT": "+",
    "ALT": "%",
}
_ROBOT_KEY_HOLD_MODIFIERS = {
    "META": "VK_LWIN",
    "COMMAND": "VK_LWIN",
}
_ROBOT_MODIFIER_KEYS = {
    "CTRL": "VK_CONTROL",
    "CONTROL": "VK_CONTROL",
    "SHIFT": "VK_SHIFT",
    "ALT": "VK_MENU",
    "META": "VK_LWIN",
    "COMMAND": "VK_LWIN",
}
_ROBOT_KEY_ALIASES = {
    "RETURN": "ENTER",
    "ESCAPE": "ESC",
    "PAGE_UP": "PGUP",
    "PAGEUP": "PGUP",
    "PAGE_DOWN": "PGDN",
    "PAGEDOWN": "PGDN",
    "ARROW_LEFT": "LEFT",
    "ARROW_RIGHT": "RIGHT",
    "ARROW_UP": "UP",
    "ARROW_DOWN": "DOWN",
    "BACK": "BACKSPACE",
    "BS": "BACKSPACE",
    "DEL": "DELETE",
    "INS": "INSERT",
    "CAPS_LOCK": "CAPSLOCK",
    "NUM_LOCK": "NUMLOCK",
    "SCROLL_LOCK": "SCROLLLOCK",
    "PRINT_SCREEN": "PRTSC",
    "WINDOWS": "LWIN",
    "WIN": "LWIN",
    "META": "LWIN",
    "COMMAND": "LWIN",
    "PLUS": "+",
    "MINUS": "-",
    "EQUALS": "=",
    "COMMA": ",",
    "PERIOD": ".",
    "DOT": ".",
    "SLASH": "/",
    "BACKSLASH": "\\",
    "SEMICOLON": ";",
    "APOSTROPHE": "'",
    "LEFT_BRACKET": "[",
    "RIGHT_BRACKET": "]",
    "BACKTICK": "`",
    "PAUSE": "VK_PAUSE",
    "CLEAR": "VK_CLEAR",
    "SELECT": "VK_SELECT",
    "PRINT": "VK_PRINT",
    "EXECUTE": "VK_EXECUTE",
    "CANCEL": "VK_CANCEL",
    "ADD": "VK_ADD",
    "SUBTRACT": "VK_SUBTRACT",
    "MULTIPLY": "VK_MULTIPLY",
    "DIVIDE": "VK_DIVIDE",
    "DECIMAL": "VK_DECIMAL",
    "SEPARATOR": "VK_SEPARATOR",
}
_ROBOT_KEY_ALIASES.update(
    {
        "NUMPAD{}".format(number): "VK_NUMPAD{}".format(number)
        for number in range(10)
    }
)
_ROBOT_KEY_NAMES = frozenset(
    (
        "BACKSPACE", "TAB", "ENTER", "ESC", "SPACE", "PAGEUP", "PAGEDOWN",
        "PGUP", "PGDN", "END", "HOME", "LEFT", "UP", "RIGHT", "DOWN",
        "INSERT", "DELETE", "HELP",
        "LWIN", "RWIN", "CAPSLOCK", "NUMLOCK", "SCROLLLOCK", "PRTSC",
        "VK_PAUSE", "VK_CLEAR", "VK_SELECT", "VK_PRINT", "VK_EXECUTE",
        "VK_CANCEL", "VK_ADD", "VK_SUBTRACT", "VK_MULTIPLY", "VK_DIVIDE",
        "VK_DECIMAL", "VK_SEPARATOR",
    )
) | frozenset("F{}".format(number) for number in range(1, 25)) | frozenset(
    "VK_NUMPAD{}".format(number) for number in range(10)
)


def robot_keys_to_pywinauto(value: str) -> str:
    """Translate Robot Framework-style key names to pywinauto key syntax."""
    sequences = [sequence.strip() for sequence in value.split(",")]
    if not value.strip() or any(not sequence for sequence in sequences):
        raise ValueError(
            "Enter keys such as ENTER, CTRL+A, or CTRL+S, ENTER."
        )

    translated = []
    for sequence in sequences:
        tokens = [
            token.strip().upper().replace(" ", "_")
            for token in sequence.split("+")
        ]
        if any(not token for token in tokens):
            raise ValueError(
                "Separate key names with + and separate key presses with "
                "commas, for example CTRL+S, ENTER."
            )
        modifiers = tokens[:-1]
        if any(
            modifier not in _ROBOT_KEY_MODIFIERS
            and modifier not in _ROBOT_KEY_HOLD_MODIFIERS
            for modifier in modifiers
        ):
            raise ValueError(
                "Only CTRL, SHIFT, ALT, and META can modify another key."
            )
        modifier_keys = [
            _ROBOT_KEY_MODIFIERS.get(
                modifier, _ROBOT_KEY_HOLD_MODIFIERS.get(modifier)
            )
            for modifier in modifiers
        ]
        if len(set(modifier_keys)) != len(modifier_keys):
            raise ValueError("A key combination cannot repeat a modifier.")
        key_name = tokens[-1]
        if (
            key_name in _ROBOT_MODIFIER_KEYS
            or key_name in _ROBOT_KEY_HOLD_MODIFIERS
        ):
            if modifiers:
                raise ValueError(
                    "A modifier by itself cannot follow another modifier."
                )
            translated.append(
                "{{{}}}".format(_ROBOT_MODIFIER_KEYS[key_name])
            )
            continue

        key_name = _ROBOT_KEY_ALIASES.get(key_name, key_name)
        if len(key_name) == 1 and key_name.isalnum():
            key_specification = key_name.lower()
        elif len(key_name) == 1 and key_name.isprintable():
            key_specification = _KEYBOARD_SPECIAL_CHARACTERS.get(
                key_name, key_name
            )
        elif key_name in _ROBOT_KEY_NAMES:
            key_specification = "{{{}}}".format(key_name)
        else:
            raise ValueError(
                "Unsupported key {!r}. Use a standard key name such as "
                "ENTER, SPACE, F5, or NUMPAD1.".format(tokens[-1])
            )
        held_modifiers = [
            _ROBOT_KEY_HOLD_MODIFIERS[modifier]
            for modifier in modifiers
            if modifier in _ROBOT_KEY_HOLD_MODIFIERS
        ]
        translated.append(
            "".join(
                "{{{} down}}".format(modifier)
                for modifier in held_modifiers
            )
            + "".join(
                _ROBOT_KEY_MODIFIERS[modifier]
                for modifier in modifiers
                if modifier in _ROBOT_KEY_MODIFIERS
            )
            + key_specification
            + "".join(
                "{{{} up}}".format(modifier)
                for modifier in reversed(held_modifiers)
            )
        )
    return "".join(translated)


def parse_scroll_delta(value: str) -> Tuple[int, int]:
    """Parse signed X,Y wheel deltas, retaining the older UP/DOWN syntax."""
    match = re.fullmatch(
        r"\s*([+-]?[0-9]+)\s*,\s*([+-]?[0-9]+)\s*", value
    )
    if match is not None:
        delta_x, delta_y = int(match.group(1)), int(match.group(2))
    else:
        legacy_match = re.fullmatch(
            r"\s*(UP|DOWN)(?:\s+([0-9]+))?\s*",
            value,
            re.IGNORECASE,
        )
        if legacy_match is None:
            raise ValueError(
                "Enter scroll delta as X,Y (for example 100,0 or 0,-100)."
            )
        steps = int(legacy_match.group(2) or "1")
        if not 1 <= steps <= 100:
            raise ValueError("Scroll step count must be between 1 and 100.")
        delta_x = 0
        delta_y = 120 * steps
        if legacy_match.group(1).upper() == "DOWN":
            delta_y = -delta_y

    if delta_x == 0 and delta_y == 0:
        raise ValueError("At least one scroll delta must be non-zero.")
    if abs(delta_x) > 32767 or abs(delta_y) > 32767:
        raise ValueError("Scroll deltas must be between -32767 and 32767.")
    return delta_x, delta_y


def parse_wait_seconds(value: str) -> float:
    """Parse a positive wait duration in seconds."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        raise ValueError("Enter a wait duration in seconds.")
    if not math.isfinite(seconds) or not 0 < seconds <= 3600:
        raise ValueError(
            "Wait duration must be greater than 0 and at most 3600 seconds."
        )
    return seconds


def _cursor_scroll_lines(
    delta_x: int,
    delta_y: int,
    control_variable: Optional[str] = None,
    window_variable: Optional[str] = None,
) -> List[str]:
    lines = []
    if control_variable is not None:
        lines.append(
            "{}.wrapper_object().move_mouse_input("
            "coords=(None, None), absolute=False)".format(
                control_variable
            )
        )
    elif window_variable is not None:
        lines.extend(
            [
                "class _ScrollCursorPoint(ctypes.Structure):",
                "    _fields_ = [('x', ctypes.c_long), "
                "('y', ctypes.c_long)]",
                "_scroll_point = _ScrollCursorPoint()",
                "if not ctypes.windll.user32.GetCursorPos("
                "ctypes.byref(_scroll_point)):",
                "    raise ctypes.WinError()",
                "_scroll_window_rect = {}.rectangle()".format(
                    window_variable
                ),
                "if not (",
                "    _scroll_window_rect.left <= _scroll_point.x "
                "< _scroll_window_rect.right",
                "    and _scroll_window_rect.top <= _scroll_point.y "
                "< _scroll_window_rect.bottom",
                "):",
                "    if not ctypes.windll.user32.SetCursorPos(",
                "        int((_scroll_window_rect.left + "
                "_scroll_window_rect.right) / 2),",
                "        int((_scroll_window_rect.top + "
                "_scroll_window_rect.bottom) / 2),",
                "    ):",
                "        raise ctypes.WinError()",
            ]
        )
    if delta_x:
        lines.append(
            "ctypes.windll.user32.mouse_event(0x1000, 0, 0, {}, 0)".format(
                delta_x
            )
        )
    if delta_y:
        lines.append(
            "ctypes.windll.user32.mouse_event(0x0800, 0, 0, {}, 0)".format(
                delta_y
            )
        )
    return lines


def _scroll_until_visible_lines(
    control_variable: str, delta_x: int, delta_y: int
) -> List[str]:
    lines = [
        "import time",
        "window_wrapper = window.wrapper_object()",
        "window_wrapper.restore()",
        "window_wrapper.set_focus()",
        "window.wait('ready', timeout=10)",
        "{}.wait('exists', timeout=10)".format(control_variable),
        "control_wrapper = {}.wrapper_object()".format(control_variable),
        "for _scroll_attempt in range(100):",
        "    if control_wrapper.is_visible():",
        "        break",
        "    _scroll_parent = control_wrapper.parent()",
        "    if _scroll_parent is None:",
        "        raise RuntimeError("
        "'Could not find a scrollable ancestor for the element.')",
        "    for _parent_attempt in range(32):",
        "        if (",
        "            _scroll_parent.handle == window_wrapper.handle",
        "            or _scroll_parent.is_visible()",
        "        ):",
        "            break",
        "        _next_scroll_parent = _scroll_parent.parent()",
        "        if (",
        "            _next_scroll_parent is None",
        "            or _next_scroll_parent.handle == _scroll_parent.handle",
        "        ):",
        "            raise RuntimeError("
        "'Could not find a visible scroll area for the element.')",
        "        _scroll_parent = _next_scroll_parent",
        "    else:",
        "        raise RuntimeError("
        "'Could not find a visible scroll area for the element.')",
    ]
    lines.extend(
        "    " + line
        for line in _cursor_scroll_lines(
            delta_x, delta_y, "_scroll_parent"
        )
    )
    lines.extend(
        [
            "    time.sleep(0.1)",
            "else:",
            "    if not control_wrapper.is_visible():",
            "        raise TimeoutError("
            "'Element did not become visible after 100 scroll attempts.')",
        ]
    )
    return lines


YELLOW_OUTLINE = 0x00FFFF  # Win32 COLORREF for yellow.
HIGHLIGHT_PREVIEW_MS = 3000
UI_COLORS = {
    "background": "#F3F6FB",
    "panel": "#FFFFFF",
    "text": "#182235",
    "muted": "#65738A",
    "accent": "#315CE8",
    "accent_hover": "#244ED0",
    "accent_pressed": "#1C3FAA",
    "accent_light": "#E8EEFF",
    "utility_background": "#DCEEFF",
    "utility_hover": "#C8E4FA",
    "utility_text": "#174A69",
    "danger": "#F45F50",
    "danger_hover": "#DC4D40",
    "danger_pressed": "#C43E33",
    "soft_background": "#EEF1F6",
    "border": "#DCE3EF",
    "accent_border": "#91A8FF",
    "selection": "#E1EAFF",
    "code_background": "#FAFBFE",
}
ACTION_PLACEHOLDER = "Select an Action"
REFRESH_ICON_SIZE = 20
BUTTON_CORNER_RADIUS = 7

_SCRIPT_STEP_PATTERN = re.compile(r"^\s*#\s*Step\s+(\d+)\s*$", re.MULTILINE)
_SCRIPT_CONTROL_PATTERN = re.compile(
    r"^\s*control_(\d+)\s*=", re.MULTILINE
)


def _test_cases_directory() -> Path:
    if getattr(sys, "frozen", False):
        project_directory = Path(sys.executable).resolve().parent
    else:
        project_directory = Path(__file__).resolve().parents[1]
    return project_directory / "Test Cases"


def _draft_command(script_path: Path, log_path: Path) -> List[str]:
    if getattr(sys, "frozen", False):
        return [
            sys.executable,
            "--run-draft",
            str(script_path),
            str(log_path),
        ]
    return [sys.executable, "-u", str(script_path)]


TEST_CASES_DIRECTORY = _test_cases_directory()


def next_script_step_number(script: str) -> int:
    """Return one more than the highest step or generated control variable."""
    numbers = [
        int(match.group(1))
        for pattern in (_SCRIPT_STEP_PATTERN, _SCRIPT_CONTROL_PATTERN)
        for match in pattern.finditer(script)
    ]
    return max(numbers, default=0) + 1


def _control_locator_expression(
    control: BaseWrapper,
    target_window: Optional[BaseWrapper] = None,
    target_controls: Optional[List[BaseWrapper]] = None,
) -> str:
    info = control.element_info
    criteria = []
    if info.automation_id:
        criteria.append("auto_id={!r}".format(info.automation_id))
    elif info.name:
        criteria.append("title={!r}".format(info.name))
    if info.control_type:
        criteria.append("control_type={!r}".format(info.control_type))
    if not criteria:
        raise ValueError("The selected control has no usable UIA locator.")

    if target_window is not None:
        controls = (
            target_controls
            if target_controls is not None
            else target_window.descendants()
        )
        matching_controls = [
            candidate
            for candidate in controls
            if (
                not info.control_type
                or candidate.element_info.control_type == info.control_type
            )
            and (
                not info.automation_id
                or candidate.element_info.automation_id == info.automation_id
            )
            and (
                info.automation_id
                or not info.name
                or candidate.element_info.rich_text == info.name
            )
        ]
        selected_index = next(
            (
                index
                for index, candidate in enumerate(matching_controls)
                if candidate == control
            ),
            None,
        )
        if selected_index is None:
            raise _ControlNotInTargetWindowError(
                "The selected control is no longer present in the target "
                "window. Refresh the UI elements and try again."
            )
        if (
            len(matching_controls) > 1
            or (not info.automation_id and not info.name)
        ):
            criteria.append("found_index={}".format(selected_index))

    return "window.child_window({})".format(", ".join(criteria))


def build_code_snippet(
    window: BaseWrapper, control: Optional[BaseWrapper] = None
) -> str:
    """Build a pywinauto connection and locator snippet for an inspected item."""
    handle = window.handle
    lines = [
        "from pywinauto import Application",
        "",
        'app = Application(backend="uia").connect(handle={})'.format(handle),
        "window = app.window(handle={})".format(handle),
    ]

    if control is None or control.handle == handle:
        return "\n".join(lines)

    info = control.element_info
    if not info.automation_id and not info.name:
        lines.extend(
            [
                "",
                "# This unnamed control uses its position among matching "
                "controls as its locator.",
            ]
        )

    lines.extend(
        [
            "control = {}".format(_control_locator_expression(control, window)),
        ]
    )
    return "\n".join(lines)


def build_script_header(
    window_title: str, connect_to_window: bool = True
) -> str:
    """Create the reusable application connection section of a script."""
    if not window_title:
        raise ValueError("A titled window is required to generate a script.")
    type_key_helper = (
        "def _escape_type_keys(text):\n"
        "    special_characters = {!r}\n"
        "    escaped = []\n"
        "    for character in text:\n"
        "        replacement = special_characters.get(character)\n"
        "        escaped.append(character if replacement is None else replacement)\n"
        "    return ''.join(escaped)\n"
    ).format(_KEYBOARD_SPECIAL_CHARACTERS)
    header = (
        '"""Automation generated by Desktop Element Inspector."""\n'
        + build_standalone_report_support()
        + "\n"
        + "import base64\n"
        + "import ctypes\n"
        + "import json\n"
        + f"WINDOW_TITLE = {window_title!r}\n"
        + "report = HtmlExecutionReport(__file__, aut=WINDOW_TITLE)\n"
        + "atexit.register(report.write)\n"
        + "load_dotenv(\n"
        + "    dotenv_path=Path(__file__).resolve().with_name('.env'),\n"
        + "    override=False,\n"
        + "    interpolate=False,\n"
        + ")\n"
        + standalone_vault_support()
        + "\n"
        + type_key_helper
    )
    if connect_to_window:
        header += (
            "\nwith report.step(None, 'Application setup', 'Connect', "
            "WINDOW_TITLE, 'UIA backend'):\n"
            "    from pywinauto import Application\n"
            "    app = Application(backend='uia').connect(title=WINDOW_TITLE)\n"
            "    window = app.window(title=WINDOW_TITLE)\n"
            "    window.wait('exists', timeout=10)\n"
            "    report.set_screenshot_target(window.wrapper_object())\n"
        )
    return header


def _wrap_script_step(
    step_number: int,
    description: str,
    action: str,
    value: str,
    comments: str,
    body: List[str],
) -> str:
    """Wrap generated statements in a reportable execution step."""
    lines = [
        "# Step {}".format(step_number),
        "with report.step({}, {!r}, {!r}, {!r}, {!r}):".format(
            step_number, description, action, value, comments
        ),
    ]
    lines.extend("    {}".format(line) for line in body)
    return "\n".join(lines)


def _build_text_validation_lines(
    variable: str,
    text_reader: str,
    step_number: int,
    expected_text: str,
    target_description: str,
    expected_text_expression: Optional[str] = None,
) -> List[str]:
    """Generate a case-insensitive exact-text assertion with useful failure details."""
    actual_name = "_actual_text_{}".format(step_number)
    expected_name = "_expected_text_{}".format(step_number)
    failure_message = (
        "{} did not match expected text: expected={{!r}}, actual={{!r}}".format(
            target_description
        )
    )
    return [
        "{} = {}.wrapper_object().{}()".format(
            actual_name, variable, text_reader
        ),
        "{} = {}".format(
            expected_name,
            (
                expected_text_expression
                if expected_text_expression is not None
                else repr(expected_text)
            ),
        ),
        "assert str({}).strip().casefold() == "
        "str({}).strip().casefold(), {!r}.format({}, {})".format(
            actual_name,
            expected_name,
            failure_message,
            expected_name,
            actual_name,
        ),
    ]


def build_script_application_step(
    step_number: int,
    action: str = "Launch",
    text_value: str = "",
    window_title: str = "",
) -> str:
    """Create a window activation, interaction, or verification step."""
    if action not in APPLICATION_SCRIPT_ACTIONS:
        raise ValueError("Choose a supported application action.")

    if action == "Open application":
        if not text_value:
            raise ValueError("Enter the application's .exe or .lnk path.")
        application_path = Path(text_value)
        path_suffix = application_path.suffix.casefold()
        if path_suffix not in (".exe", ".lnk"):
            raise ValueError(
                "The application path must point to an .exe or .lnk file."
            )
        lines = [
            "from pathlib import Path",
            "from pywinauto import Application",
            "application_path = Path({!r}).expanduser()".format(
                text_value
            ),
            "if not application_path.is_file():",
            "    raise FileNotFoundError("
            "'Application file does not exist: {!s}'.format("
            "application_path))",
        ]
        if path_suffix == ".exe":
            lines.extend(
                [
                    "import subprocess",
                    "application_process = subprocess.Popen("
                    "[str(application_path)])",
                    "app = Application(backend='uia').connect("
                    "process=application_process.pid, timeout=30)",
                ]
            )
            comments = "Started executable and connected by process ID"
        else:
            lines.extend(
                [
                    "import os",
                    "os.startfile(str(application_path))",
                    "app = Application(backend='uia').connect("
                    "title=WINDOW_TITLE, timeout=30)",
                ]
            )
            comments = "Opened shortcut and connected by window title"
        lines.extend(
            [
                "window = app.window(title=WINDOW_TITLE)",
                "window.wait('ready', timeout=30)",
                "report.set_screenshot_target(window.wrapper_object())",
            ]
        )
        return _wrap_script_step(
            step_number,
            "Application window",
            action,
            text_value,
            comments,
            lines,
        )

    if action in (
        "Wait",
        "Wait for application",
        "Wait until visible",
        "Wait until enabled",
    ):
        seconds = parse_wait_seconds(text_value)
        if action == "Wait":
            lines = [
                "import time",
                "time.sleep({!r})".format(seconds),
            ]
        else:
            wait_state = {
                "Wait for application": "ready",
                "Wait until visible": "visible",
                "Wait until enabled": "enabled",
            }[action]
            lines = [
                "window.wait({!r}, timeout={!r})".format(
                    wait_state, seconds
                )
            ]
        return _wrap_script_step(
            step_number,
            "Application window",
            action,
            text_value,
            "Duration and timeout are in seconds",
            lines,
        )

    if action == "Robot Keys":
        key_value = robot_keys_to_pywinauto(text_value)
        lines = [
            "window_wrapper = window.wrapper_object()",
            "window_wrapper.restore()",
            "window_wrapper.set_focus()",
            "window.wait('ready', timeout=10)",
            "window_wrapper.type_keys({!r})".format(key_value),
        ]
        return _wrap_script_step(
            step_number,
            "Application window",
            action,
            text_value,
            "Sent to the focused application window",
            lines,
        )

    if action == "Scroll":
        delta_x, delta_y = parse_scroll_delta(text_value)
        lines = [
            "window_wrapper = window.wrapper_object()",
            "window_wrapper.restore()",
            "window_wrapper.set_focus()",
            "window.wait('ready', timeout=10)",
        ]
        lines.extend(
            _cursor_scroll_lines(
                delta_x,
                delta_y,
                window_variable="window_wrapper",
            )
        )
        return _wrap_script_step(
            step_number,
            "Application window",
            action,
            text_value,
            "Scroll at the current cursor position",
            lines,
        )

    lines = []
    if action in ("Verify object", "Verify text", "Verify visible", "Verify enabled"):
        lines.append("window.wait('exists', timeout=10)")
        if action == "Verify object":
            lines.append(
                "assert window.exists(), 'Expected application window to exist'"
            )
        elif action == "Verify text":
            if not text_value:
                raise ValueError("Enter expected text before adding this step.")
            lines.extend(
                _build_text_validation_lines(
                    "window",
                    "window_text",
                    step_number,
                    text_value,
                    "Application title",
                )
            )
        elif action == "Verify visible":
            lines.append(
                "assert window.wrapper_object().is_visible(), "
                "'Expected application window to be visible'"
            )
        else:
            lines.append(
                "assert window.wrapper_object().is_enabled(), "
                "'Expected application window to be enabled'"
            )
        value = text_value if action == "Verify text" else window_title
        return _wrap_script_step(
            step_number,
            "Application window",
            action,
            value,
            "Connected by window title",
            lines,
        )

    lines.extend(
        [
            "window_wrapper = window.wrapper_object()",
            "window_wrapper.{}()".format(
                "restore" if action == "Launch" else action.lower()
            ),
        ]
    )
    if action == "Launch":
        lines.extend(
            [
                "window_wrapper.set_focus()",
                "window.wait('ready', timeout=10)",
            ]
        )
    return _wrap_script_step(
        step_number,
        "Application window",
        action,
        window_title,
        "Connected by window title",
        lines,
    )


def build_script_step(
    control: BaseWrapper,
    step_number: int,
    action: str,
    text_value: str = "",
    test_data_key: Optional[str] = None,
    target_window: Optional[BaseWrapper] = None,
    sensitive: bool = False,
    prompt_if_missing: bool = False,
    target_controls: Optional[List[BaseWrapper]] = None,
) -> str:
    """Create one locator and optional action for the script builder."""
    if action not in CONTROL_SCRIPT_ACTIONS:
        raise ValueError("Choose a supported script action.")

    info = control.element_info
    if action in ("Verify text", "Select") and is_sensitive_control(control):
        raise ValueError(
            "Do not store secret field values in a flow. Use a Type action "
            "with Sensitive handling instead."
        )
    if action in EDIT_SCRIPT_ACTIONS and info.control_type != "Edit":
        raise ValueError("{} is only supported for Edit controls.".format(action))
    if action in CHECKBOX_SCRIPT_ACTIONS and info.control_type != "CheckBox":
        raise ValueError(
            "{} is only supported for CheckBox controls.".format(action)
        )
    if action == "Select" and info.control_type != "ComboBox":
        raise ValueError("Select is only supported for ComboBox controls.")
    if action == "Verify text" and not text_value:
        raise ValueError("Enter expected text before adding this step.")
    if action == "Select" and not text_value:
        raise ValueError("Enter the option to select.")
    if action == "Robot Keys":
        key_value = robot_keys_to_pywinauto(text_value)
    if action in ("Scroll", "Scroll until visible"):
        delta_x, delta_y = parse_scroll_delta(text_value)
    if action in CONTROL_WAIT_ACTIONS:
        wait_seconds = parse_wait_seconds(text_value)

    locator_expression = _control_locator_expression(
        control, target_window, target_controls
    )
    variable = "control_{}".format(step_number)
    lines = []
    if sensitive and action in VALUE_SCRIPT_ACTIONS:
        lines.append("report.mark_sensitive_data()")
    lines.append("{} = {}".format(variable, locator_expression))

    if action == "Wait":
        lines.extend(
            [
                "import time",
                "time.sleep({!r})".format(wait_seconds),
            ]
        )
    elif action in ("Wait until visible", "Wait until enabled"):
        wait_state = (
            "visible" if action == "Wait until visible" else "enabled"
        )
        lines.extend(
            [
                "window_wrapper = window.wrapper_object()",
                "window_wrapper.restore()",
                "window_wrapper.set_focus()",
                "window.wait('ready', timeout=10)",
                "{}.wait({!r}, timeout={!r})".format(
                    variable, wait_state, wait_seconds
                ),
            ]
        )
    elif action == "Scroll until visible":
        lines.extend(
            _scroll_until_visible_lines(
                variable, delta_x, delta_y
            )
        )
    elif action == "Verify object":
        lines.extend(
            [
                "assert {}.exists(timeout=10), "
                "'Expected UI element to exist'".format(variable),
            ]
        )
    elif action == "Verify text":
        text_reader = (
            "get_value"
            if info.control_type == "Edit"
            else (
                "selected_text"
                if info.control_type == "ComboBox"
                else "window_text"
            )
        )
        lines.extend(
            [
                "{}.wait('exists', timeout=10)".format(variable),
            ]
        )
        expected_text_expression = None
        if prompt_if_missing:
            if test_data_key is None:
                raise ValueError(
                    "A test-data key is required for prompted validation."
                )
            expected_text_expression = (
                "_prompt_test_data({!r}, {!r}, {!r})".format(
                    test_data_key,
                    "Enter expected text for {}:".format(
                        info.name or info.automation_id or "field"
                    ),
                    sensitive,
                )
            )
        lines.extend(
            _build_text_validation_lines(
                variable,
                text_reader,
                step_number,
                text_value,
                "UI element text",
                expected_text_expression,
            )
        )
    elif action in (
        "Verify visible",
        "Verify enabled",
        "Verify checked",
        "Verify unchecked",
    ):
        lines.append("{}.wait('exists', timeout=10)".format(variable))
        if action in ("Verify checked", "Verify unchecked"):
            expected_state = 1 if action == "Verify checked" else 0
            lines.append(
                "assert {}.wrapper_object().get_toggle_state() == {}, "
                "'Expected checkbox to be {}'".format(
                    variable,
                    expected_state,
                    "checked" if expected_state else "unchecked",
                )
            )
        else:
            property_name = (
                "is_visible" if action == "Verify visible" else "is_enabled"
            )
            lines.append(
                "assert {}.wrapper_object().{}(), "
                "'Expected UI element to be {}'".format(
                    variable,
                    property_name,
                    "visible" if property_name == "is_visible" else "enabled",
                )
            )
    elif action == "Locate only":
        lines.append("{}.wait('ready', timeout=10)".format(variable))
    else:
        lines.extend(
            [
                "window_wrapper = window.wrapper_object()",
                "window_wrapper.restore()",
                "window_wrapper.set_focus()",
                "window.wait('ready', timeout=10)",
                "{}.wait('ready', timeout=10)".format(variable),
            ]
        )
    if action == "Click":
        lines.append("{}.wrapper_object().click_input()".format(variable))
    elif action == "Double-click":
        lines.append(
            "{}.wrapper_object().double_click_input()".format(variable)
        )
    elif action == "Right-click":
        lines.append("{}.wrapper_object().right_click_input()".format(variable))
    elif action == "Press key":
        if not text_value:
            raise ValueError("Choose a key action before adding this step.")
        lines.append(
            "{}.wrapper_object().type_keys({!r})".format(
                variable, text_value
            )
        )
    elif action == "Robot Keys":
        lines.append(
            "{}.wrapper_object().type_keys({!r})".format(
                variable, key_value
            )
        )
    elif action == "Scroll":
        lines.extend(_cursor_scroll_lines(delta_x, delta_y, variable))
    elif action in ("Check", "Uncheck"):
        expected_state = 1 if action == "Check" else 0
        lines.append(
            "if {}.wrapper_object().get_toggle_state() != {}:".format(
                variable, expected_state
            )
        )
        lines.append("    {}.wrapper_object().toggle()".format(variable))
    elif action == "Select":
        selection_value = repr(text_value)
        if prompt_if_missing:
            if test_data_key is None:
                raise ValueError(
                    "A test-data key is required for prompted selection."
                )
            selection_variable = "_selection_value_{}".format(step_number)
            lines.append(
                "{} = _prompt_test_data({!r}, {!r}, {!r})".format(
                    selection_variable,
                    test_data_key,
                    "Enter the option to select for {}:".format(
                        info.name or info.automation_id or "dropdown"
                    ),
                    sensitive,
                )
            )
            selection_value = selection_variable
        lines.append(
            "{}.wrapper_object().select({})".format(
                variable, selection_value
            )
        )
    elif action == "Type":
        if not text_value:
            raise ValueError("Enter text before adding this step.")
        if test_data_key is None:
            test_data_key = "DESKTOP_TEST_DATA_STEP_{}".format(step_number)
        typed_value = "_typed_value_{}".format(step_number)
        lines.append(
            "{}.wrapper_object().click_input()".format(variable)
        )
        lines.append(
            "{}.wrapper_object().type_keys({!r})".format(
                variable, "^a{BACKSPACE}"
            )
        )
        lines.append(
            "{} = os.environ.get({!r})".format(typed_value, test_data_key)
        )
        lines.append(
            "if {} is None:".format(typed_value)
        )
        lines.append(
            "    {} = _load_protected_test_data({!r})".format(
                typed_value, test_data_key
            )
        )
        lines.append("if {} is None:".format(typed_value))
        if sensitive or prompt_if_missing:
            lines.extend(
                [
                    "    import tkinter as _tk",
                    "    from tkinter import simpledialog as _simpledialog",
                    "    _secret_prompt_root = _tk.Tk()",
                    "    _secret_prompt_root.withdraw()",
                    "    try:",
                    "        {} = _simpledialog.askstring("
                    "{!r}, {!r}, show={!r}, "
                    "parent=_secret_prompt_root)".format(
                        typed_value,
                        "Sensitive test data" if sensitive else "Test data",
                        "Enter test value for {}:".format(
                            info.name or info.automation_id or "field"
                        ),
                        "*" if sensitive else None,
                    ),
                    "    finally:",
                    "        _secret_prompt_root.destroy()",
                    "    if {} is None:".format(typed_value),
                    "        raise RuntimeError("
                    "'Sensitive test data entry was cancelled.')",
                ]
            )
        else:
            lines.append(
                "    raise RuntimeError({!r})".format(
                    "Missing test data {!r}; save the generated .env file "
                    "beside this script.".format(test_data_key)
                )
            )
        lines.append(
            "{}.wrapper_object().type_keys(_escape_type_keys({}), "
            "with_spaces=True, with_tabs=True, with_newlines=True)".format(
                variable, typed_value
            )
        )
    elif action == "Clear":
        lines.extend(
            [
                "{}.wrapper_object().click_input()".format(variable),
                "{}.wrapper_object().type_keys({!r})".format(
                    variable, "^a{BACKSPACE}"
                ),
            ]
        )

    description = info.name or info.automation_id or info.control_type
    value = "[REDACTED]" if sensitive or action == "Type" else ""
    if action in ("Verify text", "Select") and not sensitive:
        value = text_value
    elif action in (
        ("Robot Keys", "Scroll", "Scroll until visible")
        + CONTROL_WAIT_ACTIONS
    ):
        value = text_value
    return _wrap_script_step(
        step_number,
        description or "UI element",
        action,
        value,
        locator_expression,
        lines,
    )


def write_test_data_env(env_path: Path, values: Dict[str, str]) -> None:
    """Write generated test data while preserving other local .env entries."""
    for key, value in values.items():
        written, _, _ = set_key(
            str(env_path),
            key,
            value,
            quote_mode="always",
            encoding="utf-8",
        )
        if not written:
            raise OSError(
                "Could not save test data key {!r} to {!s}.".format(
                    key, env_path
                )
            )


class ElementInspector:
    """Tkinter interface for browsing visible windows and their UIA controls."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("GDA AI Inspector")
        self.root.geometry("1180x760")
        self.root.minsize(850, 520)
        self.root.report_callback_exception = self._report_callback_exception
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._item_ids = count(1)
        self._windows_by_iid: Dict[str, BaseWrapper] = {}
        self._controls_by_iid: Dict[str, BaseWrapper] = {}
        self._loaded_control_nodes = set()
        self._target_window: Optional[BaseWrapper] = None
        self._script_target_title: Optional[str] = None
        self._script_data_prefix = uuid.uuid4().hex[:8].upper()
        self._script_env_values: Dict[str, str] = {}
        self._script_sensitive_keys: Set[str] = set()
        self._requirement_frame: Optional[ttk.Frame] = None
        self._requirement_canvas: Optional[tk.Canvas] = None
        self._requirement_scroll_content: Optional[ttk.Frame] = None
        self._requirement_vertical_scrollbar: Optional[ttk.Scrollbar] = None
        self._requirement_horizontal_scrollbar: Optional[ttk.Scrollbar] = None
        self._requirement_path: Optional[tk.StringVar] = None
        self._requirement_tree: Optional[ttk.Treeview] = None
        self._requirement_candidate: Optional[tk.StringVar] = None
        self._requirement_candidate_combo: Optional[ttk.Combobox] = None
        self._requirement_type_filter: Optional[tk.StringVar] = None
        self._requirement_type_combo: Optional[ttk.Combobox] = None
        self._flow_control_combo: Optional[ttk.Combobox] = None
        self._delete_requirement_button: Optional[ttk.Button] = None
        self._delete_all_requirement_button: Optional[ttk.Button] = None
        self._captured_controls: List[BaseWrapper] = []
        self._capture_candidates: List[BaseWrapper] = []
        self._flow_action: Optional[tk.StringVar] = None
        self._flow_action_combo: Optional[ttk.Combobox] = None
        self._flow_value_label: Optional[ttk.Label] = None
        self._flow_value: Optional[tk.StringVar] = None
        self._flow_value_entry: Optional[ttk.Entry] = None
        self._flow_sensitive: Optional[tk.BooleanVar] = None
        self._flow_sensitive_checkbutton: Optional[ttk.Checkbutton] = None
        self._requirement_status: Optional[ttk.Label] = None
        self._requirement_actions: List[RequirementAction] = []
        self._requirement_mappings: Dict[int, BaseWrapper] = {}
        self._requirement_cell_editor: Optional[
            Union[ttk.Entry, ttk.Combobox]
        ] = None
        self._requirement_cell_edit_index: Optional[int] = None
        self._requirement_cell_edit_column: Optional[str] = None
        self._row_encryption_button: Optional[ttk.Button] = None
        self._requirement_screens: Dict[int, int] = {}
        self._screen_capture_number = 0
        self._requirement_suggestions: Dict[
            int, List[Tuple[BaseWrapper, float]]
        ] = {}
        self._navigation_pages: Dict[str, ttk.Frame] = {}
        self._navigation_buttons: Dict[str, ttk.Button] = {}
        self._rounded_button_images: List[ImageTk.PhotoImage] = []
        self._draft_run_process: Optional[subprocess.Popen] = None
        self._draft_run_script_path: Optional[Path] = None
        self._draft_run_log_path: Optional[Path] = None
        self._draft_run_after: Optional[str] = None
        self._draft_run_stopping = False
        self._single_click_delay_ms = (
            ctypes.windll.user32.GetDoubleClickTime() + 50
        )
        self._pending_window_focus: Optional[str] = None
        self._pending_control_focus: Optional[str] = None
        self._preview_return_after: Optional[str] = None
        self._suppress_window_release = False
        self._suppress_control_release = False
        self._control_indicator_clicked = False
        self._interaction_recorder: Optional[
            WindowsInteractionRecorder
        ] = None
        self._capture_toolbar: Optional[tk.Toplevel] = None
        self._capture_toolbar_status: Optional[ttk.Label] = None
        self._capture_stop_button: Optional[ttk.Button] = None
        self._capture_resume_button: Optional[ttk.Button] = None
        self._capture_inspect_button: Optional[ttk.Button] = None
        self._capture_inspect_enabled = False
        self._capture_destination = "flow"
        self._script_capture_steps: List[_CapturedScriptStep] = []
        self._capture_highlight_window: Optional[tk.Toplevel] = None
        self._capture_highlight_canvas: Optional[tk.Canvas] = None
        self._capture_preview_window: Optional[tk.Toplevel] = None
        self._capture_preview_label: Optional[tk.Label] = None
        self._capture_highlight_signature: Optional[
            Tuple[int, str, int, int, int, int]
        ] = None
        self._last_hovered_control_handle: Optional[int] = None
        self._capture_events: SimpleQueue[Callable[[], None]] = SimpleQueue()
        self._capture_poll_after: Optional[str] = None
        self._last_recorded_click: Optional[Tuple[int, float]] = None
        self._last_recorded_type: Optional[int] = None
        self._last_dropdown_control: Optional[BaseWrapper] = None
        self._last_dropdown_time = 0.0

        self._configure_theme()
        self._refresh_icon = self._build_refresh_icon()
        self._build_layout()
        self._refresh_windows()

    @staticmethod
    def _build_refresh_icon() -> ImageTk.PhotoImage:
        scale = 2
        size = REFRESH_ICON_SIZE * scale
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        color = UI_COLORS["utility_text"]
        width = 2 * scale
        inset = 4 * scale
        bounds = (inset, inset, size - inset, size - inset)
        draw.arc(bounds, start=195, end=345, fill=color, width=width)
        draw.arc(bounds, start=15, end=165, fill=color, width=width)
        draw.polygon(
            [
                (15 * scale, 2 * scale),
                (19 * scale, 6 * scale),
                (13 * scale, 6 * scale),
            ],
            fill=color,
        )
        draw.polygon(
            [
                (5 * scale, 18 * scale),
                (1 * scale, 14 * scale),
                (7 * scale, 14 * scale),
            ],
            fill=color,
        )
        image = image.resize(
            (REFRESH_ICON_SIZE, REFRESH_ICON_SIZE),
            Image.Resampling.LANCZOS,
        )
        return ImageTk.PhotoImage(image)

    def _configure_theme(self) -> None:
        palette = UI_COLORS
        self.root.configure(background=palette["background"])
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        style.configure(
            ".",
            font=("Segoe UI", 9),
            foreground=palette["text"],
        )
        style.configure(
            "TFrame",
            background=palette["background"],
        )
        style.configure(
            "Panel.TFrame",
            background=palette["panel"],
        )
        style.configure(
            "TLabel",
            background=palette["background"],
            foreground=palette["text"],
        )
        style.configure(
            "AppTitle.TLabel",
            font=("Segoe UI", 18, "bold"),
            foreground=palette["text"],
        )
        style.configure(
            "AppSubtitle.TLabel",
            font=("Segoe UI", 9),
            foreground=palette["muted"],
        )
        style.configure(
            "TLabelframe",
            background=palette["panel"],
            bordercolor=palette["border"],
            relief="solid",
            borderwidth=1,
        )
        style.configure(
            "TLabelframe.Label",
            background=palette["panel"],
            foreground=palette["text"],
            font=("Segoe UI", 9, "bold"),
        )
        style.configure(
            "TButton",
            padding=(11, 7),
            background=palette["panel"],
            foreground=palette["text"],
            bordercolor=palette["border"],
            borderwidth=1,
            relief="raised",
            focusthickness=2,
            focuscolor=palette["accent"],
        )
        style.map(
            "TButton",
            background=[
                ("disabled", palette["soft_background"]),
                ("pressed", palette["border"]),
                ("active", palette["soft_background"]),
            ],
            foreground=[("disabled", palette["muted"])],
        )
        style.configure(
            "Utility.TButton",
            padding=(11, 7),
            background=palette["utility_background"],
            foreground=palette["utility_text"],
            bordercolor="#B9D8F5",
            borderwidth=1,
            relief="raised",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Utility.TButton",
            background=[
                ("disabled", palette["soft_background"]),
                ("pressed", palette["utility_hover"]),
                ("active", palette["utility_hover"]),
            ],
            foreground=[
                ("disabled", palette["muted"]),
                ("!disabled", palette["utility_text"]),
            ],
        )
        style.configure(
            "Secondary.TButton",
            padding=(11, 7),
            background=palette["panel"],
            foreground=palette["accent"],
            bordercolor=palette["accent_border"],
            borderwidth=1,
            relief="solid",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Secondary.TButton",
            background=[
                ("disabled", palette["soft_background"]),
                ("pressed", palette["accent_light"]),
                ("active", palette["accent_light"]),
            ],
            foreground=[("disabled", palette["muted"])],
        )
        style.configure(
            "Soft.TButton",
            padding=(11, 7),
            background=palette["soft_background"],
            foreground=palette["text"],
            bordercolor="#E0E4EB",
            borderwidth=1,
            relief="raised",
        )
        style.map(
            "Soft.TButton",
            background=[
                ("disabled", palette["soft_background"]),
                ("pressed", "#E0E4EB"),
                ("active", "#E3E7EE"),
            ],
            foreground=[("disabled", palette["muted"])],
        )
        style.configure(
            "Primary.TButton",
            padding=(13, 8),
            background=palette["accent"],
            foreground="#FFFFFF",
            bordercolor=palette["accent"],
            borderwidth=1,
            relief="raised",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Primary.TButton",
            background=[
                ("disabled", palette["border"]),
                ("pressed", palette["accent_pressed"]),
                ("active", palette["accent_hover"]),
            ],
            foreground=[("disabled", palette["muted"]), ("!disabled", "#FFFFFF")],
        )
        style.configure(
            "Navigation.TButton",
            padding=(15, 9),
            background=palette["panel"],
            foreground=palette["accent"],
            bordercolor=palette["accent_border"],
            borderwidth=1,
            relief="solid",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Navigation.TButton",
            background=[
                ("pressed", palette["accent_light"]),
                ("active", palette["accent_light"]),
            ],
            foreground=[("active", palette["accent"])],
        )
        style.configure(
            "NavigationSelected.TButton",
            padding=(15, 9),
            background=palette["accent"],
            foreground="#FFFFFF",
            bordercolor=palette["accent"],
            borderwidth=1,
            relief="raised",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "NavigationSelected.TButton",
            background=[
                ("pressed", palette["accent_pressed"]),
                ("active", palette["accent_hover"]),
            ],
            foreground=[("active", "#FFFFFF")],
        )
        style.configure(
            "Import.TButton",
            padding=(15, 9),
            background=palette["accent"],
            foreground="#FFFFFF",
            bordercolor=palette["accent"],
            borderwidth=1,
            relief="raised",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Import.TButton",
            background=[
                ("disabled", palette["border"]),
                ("pressed", palette["accent_pressed"]),
                ("active", palette["accent_hover"]),
            ],
            foreground=[("disabled", palette["muted"]), ("!disabled", "#FFFFFF")],
        )
        style.configure(
            "Danger.TButton",
            padding=(11, 7),
            background=palette["danger"],
            foreground="#FFFFFF",
            bordercolor=palette["danger"],
            borderwidth=1,
            relief="raised",
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Danger.TButton",
            background=[
                ("disabled", palette["soft_background"]),
                ("pressed", palette["danger_pressed"]),
                ("active", palette["danger_hover"]),
            ],
            foreground=[("disabled", palette["muted"]), ("!disabled", "#FFFFFF")],
        )
        style.configure(
            "Treeview",
            background=palette["panel"],
            fieldbackground=palette["panel"],
            foreground=palette["text"],
            rowheight=27,
            bordercolor=palette["border"],
            lightcolor=palette["border"],
            darkcolor=palette["border"],
            font=("Segoe UI", 9),
        )
        style.map(
            "Treeview",
            background=[("selected", palette["selection"])],
            foreground=[("selected", palette["text"])],
        )
        style.configure(
            "Treeview.Heading",
            background=palette["background"],
            foreground=palette["muted"],
            font=("Segoe UI", 9, "bold"),
            padding=(8, 8),
            relief="flat",
        )
        style.map(
            "Treeview.Heading",
            background=[("active", palette["accent_light"])],
        )
        style.configure(
            "TEntry",
            fieldbackground=palette["panel"],
            foreground=palette["text"],
            bordercolor=palette["border"],
            padding=7,
        )
        style.configure(
            "TCombobox",
            fieldbackground=palette["panel"],
            background=palette["panel"],
            foreground=palette["text"],
            arrowcolor=palette["muted"],
            bordercolor=palette["border"],
            padding=7,
        )
        style.configure(
            "Prompt.TCombobox",
            fieldbackground=palette["panel"],
            background=palette["panel"],
            foreground=palette["muted"],
            arrowcolor=palette["muted"],
            bordercolor=palette["accent_border"],
            padding=7,
        )
        style.map(
            "Prompt.TCombobox",
            fieldbackground=[("readonly", palette["panel"])],
            foreground=[("readonly", palette["muted"])],
        )
        style.configure(
            "TScrollbar",
            background=palette["background"],
            troughcolor=palette["background"],
            bordercolor=palette["background"],
            arrowsize=12,
        )
        style.configure(
            "TPanedwindow",
            background=palette["background"],
        )
        self._configure_rounded_buttons(style)

    def _configure_rounded_buttons(self, style: ttk.Style) -> None:
        palette = UI_COLORS
        style_colors = {
            "TButton": (
                (palette["panel"], palette["border"]),
                (palette["soft_background"], palette["border"]),
                (palette["border"], palette["border"]),
                (palette["soft_background"], palette["border"]),
            ),
            "Utility.TButton": (
                (palette["utility_background"], "#B9D8F5"),
                (palette["utility_hover"], "#A8CEE9"),
                (palette["utility_hover"], "#A8CEE9"),
                (palette["soft_background"], palette["border"]),
            ),
            "Secondary.TButton": (
                (palette["panel"], palette["accent_border"]),
                (palette["accent_light"], palette["accent_border"]),
                (palette["accent_light"], palette["accent"]),
                (palette["soft_background"], palette["border"]),
            ),
            "Soft.TButton": (
                (palette["soft_background"], "#E0E4EB"),
                ("#E3E7EE", "#D5DAE3"),
                ("#E0E4EB", "#D5DAE3"),
                (palette["soft_background"], palette["border"]),
            ),
            "Primary.TButton": (
                (palette["accent"], palette["accent"]),
                (palette["accent_hover"], palette["accent_hover"]),
                (palette["accent_pressed"], palette["accent_pressed"]),
                (palette["border"], palette["border"]),
            ),
            "Navigation.TButton": (
                (palette["panel"], palette["accent_border"]),
                (palette["accent_light"], palette["accent_border"]),
                (palette["accent_light"], palette["accent"]),
                (palette["soft_background"], palette["border"]),
            ),
            "NavigationSelected.TButton": (
                (palette["accent"], palette["accent"]),
                (palette["accent_hover"], palette["accent_hover"]),
                (palette["accent_pressed"], palette["accent_pressed"]),
                (palette["border"], palette["border"]),
            ),
            "Import.TButton": (
                (palette["accent"], palette["accent"]),
                (palette["accent_hover"], palette["accent_hover"]),
                (palette["accent_pressed"], palette["accent_pressed"]),
                (palette["border"], palette["border"]),
            ),
            "Danger.TButton": (
                (palette["danger"], palette["danger"]),
                (palette["danger_hover"], palette["danger_hover"]),
                (palette["danger_pressed"], palette["danger_pressed"]),
                (palette["soft_background"], palette["border"]),
            ),
        }
        for button_style, color_states in style_colors.items():
            images = [
                self._create_rounded_button_image(fill, border)
                for fill, border in color_states
            ]
            self._rounded_button_images.extend(images)
            element_name = "Rounded.{}.border".format(
                button_style.replace(".", "_")
            )
            style.element_create(
                element_name,
                "image",
                images[0],
                ("active", images[1]),
                ("pressed", images[2]),
                ("disabled", images[3]),
                border=BUTTON_CORNER_RADIUS + 1,
                sticky="nsew",
            )
            style.layout(
                button_style,
                [
                    (
                        element_name,
                        {
                            "sticky": "nsew",
                            "children": [
                                (
                                    "Button.padding",
                                    {
                                        "sticky": "nsew",
                                        "children": [
                                            (
                                                "Button.label",
                                                {"sticky": "nsew"},
                                            )
                                        ],
                                    },
                                )
                            ],
                        },
                    )
                ],
            )

    def _create_rounded_button_image(
        self, fill: str, border: str
    ) -> ImageTk.PhotoImage:
        scale = 3
        image_size = 24 * scale
        corner_radius = BUTTON_CORNER_RADIUS * scale
        outline_width = scale
        image = Image.new("RGBA", (image_size, image_size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        inset = outline_width
        draw.rounded_rectangle(
            (inset, inset, image_size - inset - 1, image_size - inset - 1),
            radius=corner_radius,
            fill=fill,
            outline=border,
            width=outline_width,
        )
        image = image.resize(
            (24, 24),
            Image.Resampling.LANCZOS,
        )
        return ImageTk.PhotoImage(image, master=self.root)

    def _build_layout(self) -> None:
        app_header = ttk.Frame(self.root)
        app_header.pack(fill=tk.X, padx=16, pady=(14, 8))
        self.app_title_label = ttk.Label(
            app_header,
            text="GDA AI Inspector",
            style="AppTitle.TLabel",
        )
        self.app_title_label.pack(side=tk.LEFT)
        self.app_tagline_label = ttk.Label(
            app_header,
            text="Inspect → Generate → Execute → Report",
            style="AppSubtitle.TLabel",
        )
        self.app_tagline_label.pack(side=tk.LEFT, padx=(14, 0), pady=(6, 0))

        main_pane = ttk.Panedwindow(self.root, orient=tk.HORIZONTAL)
        main_pane.pack(fill=tk.BOTH, expand=True, padx=16, pady=(0, 14))

        left_pane = ttk.Panedwindow(main_pane, orient=tk.VERTICAL)
        main_pane.add(left_pane, weight=3)

        windows_frame = ttk.Frame(left_pane)
        left_pane.add(windows_frame, weight=1)

        windows_header = ttk.Frame(windows_frame)
        windows_header.pack(fill=tk.X, padx=6, pady=(4, 2))
        ttk.Label(windows_header, text="Visible applications").pack(
            side=tk.LEFT
        )
        self.refresh_windows_button = ttk.Button(
            windows_header,
            text="Refresh",
            image=self._refresh_icon,
            compound=tk.LEFT,
            command=self._refresh_windows,
            style="Utility.TButton",
        )
        self.refresh_windows_button.pack(side=tk.RIGHT, padx=4, pady=3)

        window_columns = ("pid", "class", "handle")
        self.window_tree = ttk.Treeview(
            windows_frame,
            columns=window_columns,
            show="tree headings",
            selectmode="browse",
        )
        self.window_tree.heading("#0", text="Window")
        self.window_tree.heading("pid", text="PID")
        self.window_tree.heading("class", text="Class")
        self.window_tree.heading("handle", text="Handle")
        self.window_tree.column("#0", width=250, stretch=True)
        self.window_tree.column("pid", width=70, stretch=False)
        self.window_tree.column("class", width=130, stretch=True)
        self.window_tree.column("handle", width=110, stretch=False)
        self._add_tree_scrollbar(windows_frame, self.window_tree)
        self.window_tree.bind(
            "<<TreeviewSelect>>", self._on_window_selected
        )
        self.window_tree.bind("<Double-1>", self._on_window_double_click)
        self.window_tree.bind(
            "<ButtonRelease-1>", self._on_window_click_released
        )

        window_buttons = ttk.Frame(windows_frame)
        window_buttons.pack(fill=tk.X, padx=6, pady=(0, 6))
        ttk.Button(
            window_buttons,
            text="Inspect selected window",
            command=self._inspect_selected_window,
            style="Secondary.TButton",
        ).pack(side=tk.LEFT, padx=(8, 0))

        controls_frame = ttk.LabelFrame(left_pane, text="UI elements")
        left_pane.add(controls_frame, weight=3)

        controls_header = ttk.Frame(controls_frame)
        controls_header.pack(fill=tk.X, padx=6, pady=(4, 0))
        self.refresh_elements_button = ttk.Button(
            controls_header,
            text="Refresh elements",
            image=self._refresh_icon,
            compound=tk.LEFT,
            command=self._refresh_control_tree,
            state=tk.DISABLED,
            style="Utility.TButton",
        )
        self.refresh_elements_button.pack(side=tk.RIGHT, padx=4, pady=3)
        self.expand_elements_button = ttk.Button(
            controls_header,
            text="Expand all",
            command=self._expand_all_control_nodes,
            state=tk.DISABLED,
            style="Utility.TButton",
        )
        self.expand_elements_button.pack(side=tk.RIGHT, padx=(0, 6))

        control_columns = ("type", "automation_id", "class")
        self.control_tree = ttk.Treeview(
            controls_frame,
            columns=control_columns,
            show="tree headings",
            selectmode="browse",
        )
        self.control_tree.heading("#0", text="Element")
        self.control_tree.heading("type", text="Control type")
        self.control_tree.heading("automation_id", text="Automation ID")
        self.control_tree.heading("class", text="Class")
        self.control_tree.column("#0", width=230, stretch=True)
        self.control_tree.column("type", width=115, stretch=False)
        self.control_tree.column("automation_id", width=140, stretch=True)
        self.control_tree.column("class", width=120, stretch=True)
        self._add_tree_scrollbar(controls_frame, self.control_tree)
        self.control_tree.bind(
            "<<TreeviewSelect>>", self._on_control_selected
        )
        self.control_tree.bind("<<TreeviewOpen>>", self._on_control_open)
        self.control_tree.bind("<Double-1>", self._on_control_double_click)
        self.control_tree.bind(
            "<ButtonPress-1>", self._on_control_click_pressed
        )
        self.control_tree.bind(
            "<ButtonRelease-1>", self._on_control_click_released
        )

        right_panel = ttk.Frame(main_pane)
        main_pane.add(right_panel, weight=2)
        navigation = ttk.Frame(right_panel)
        navigation.pack(fill=tk.X, padx=6, pady=(8, 8))

        pages = ttk.Frame(right_panel, style="Panel.TFrame")
        pages.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))
        self._navigation_pages = {
            "inspector": ttk.Frame(pages, style="Panel.TFrame"),
            "script": ttk.Frame(pages, style="Panel.TFrame"),
            "flow": ttk.Frame(pages, style="Panel.TFrame"),
        }
        for page_key, label in (
            ("inspector", "Inspector"),
            ("script", "Script Builder"),
        ):
            button = ttk.Button(
                navigation,
                text=label,
                width=15,
                style="Navigation.TButton",
                command=lambda selected_page=page_key: (
                    self._show_navigation_page(selected_page)
                ),
            )
            button.pack(side=tk.LEFT, padx=(0, 6))
            self._navigation_buttons[page_key] = button

        ttk.Separator(navigation, orient=tk.VERTICAL).pack(
            side=tk.LEFT, fill=tk.Y, padx=(6, 12), pady=4
        )
        self.import_requirement_button = ttk.Button(
            navigation,
            text="GDA IntelliGen",
            style="Import.TButton",
            command=self._open_requirement_importer,
        )
        self.import_requirement_button.pack(side=tk.LEFT)

        inspector_tab = self._navigation_pages["inspector"]
        inspector_pane = ttk.Panedwindow(inspector_tab, orient=tk.VERTICAL)
        inspector_pane.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

        properties_frame = ttk.LabelFrame(inspector_pane, text="Properties")
        inspector_pane.add(properties_frame, weight=1)
        self.properties_text = self._add_text_area(properties_frame)

        snippet_frame = ttk.LabelFrame(inspector_pane, text="pywinauto locator")
        inspector_pane.add(snippet_frame, weight=1)
        self.snippet_text = self._add_text_area(snippet_frame)

        script_tab = self._navigation_pages["script"]
        self._build_script_builder(script_tab)
        self._build_requirement_importer(
            self._navigation_pages["flow"]
        )
        self._show_navigation_page("inspector")

    def _show_navigation_page(self, page_key: str) -> None:
        page = self._navigation_pages.get(page_key)
        if page is None:
            raise ValueError("Unknown Inspector navigation page.")
        for other_page in self._navigation_pages.values():
            other_page.pack_forget()
        page.pack(fill=tk.BOTH, expand=True)
        for key, button in self._navigation_buttons.items():
            button.configure(
                style=(
                    "NavigationSelected.TButton"
                    if key == page_key
                    else "Navigation.TButton"
                )
            )
        self.import_requirement_button.configure(
            style=(
                "NavigationSelected.TButton"
                if page_key == "flow"
                else "Import.TButton"
            )
        )

    def _build_script_builder(self, parent: ttk.Frame) -> None:
        options = ttk.Frame(parent)
        options.pack(fill=tk.X, padx=8, pady=8)

        ttk.Label(options, text="Action").grid(
            row=0, column=0, sticky=tk.W, padx=(0, 6), pady=4
        )
        self.script_action = tk.StringVar(value=ACTION_PLACEHOLDER)
        self.script_action_combo = ttk.Combobox(
            options,
            textvariable=self.script_action,
            values=(ACTION_PLACEHOLDER,) + CONTROL_SCRIPT_ACTIONS,
            state="readonly",
            width=18,
            style="Prompt.TCombobox",
        )
        self.script_action_combo.grid(
            row=0, column=1, sticky=tk.W, pady=4
        )
        self.script_action_combo.bind(
            "<<ComboboxSelected>>", self._on_script_action_selected
        )
        self.script_capture_button = ttk.Button(
            options,
            text="GDA Capture",
            command=self._start_script_builder_capture,
            style="Secondary.TButton",
            state=tk.DISABLED,
        )
        self.script_capture_button.grid(
            row=0, column=2, sticky=tk.W, padx=(10, 0), pady=4
        )

        self.script_text_label = ttk.Label(
            options, text="Text / expected text"
        )
        self.script_text_label.grid(
            row=1, column=0, sticky=tk.W, padx=(0, 6), pady=4
        )
        self.script_text_value = ttk.Entry(options, state=tk.DISABLED)
        self.script_text_value.grid(
            row=1, column=1, sticky=tk.EW, pady=4
        )
        self._update_script_text_input()
        options.columnconfigure(1, weight=1)

        buttons = ttk.Frame(parent)
        buttons.pack(fill=tk.X, padx=8, pady=(0, 8))
        self.add_script_button = ttk.Button(
            buttons,
            text="Add to Script",
            command=self._add_to_script,
            style="Primary.TButton",
        )
        self.add_script_button.pack(side=tk.LEFT)
        self.run_draft_button = ttk.Button(
            buttons,
            text="Run Draft",
            command=self._run_script_draft,
            style="Primary.TButton",
        )
        self.run_draft_button.pack(side=tk.LEFT, padx=(8, 0))
        self.stop_draft_button = ttk.Button(
            buttons,
            text="Stop Run",
            command=self._stop_script_draft,
            state=tk.DISABLED,
            style="Danger.TButton",
        )
        self.stop_draft_button.pack(side=tk.LEFT, padx=(8, 0))
        self.save_script_button = ttk.Button(
            buttons,
            text="Save .py",
            command=self._save_script,
            style="Secondary.TButton",
        )
        self.save_script_button.pack(side=tk.LEFT, padx=(8, 0))
        self.clear_script_button = ttk.Button(
            buttons,
            text="Clear Script",
            command=self._clear_script,
            style="Soft.TButton",
        )
        self.clear_script_button.pack(side=tk.LEFT, padx=(8, 0))

        self.draft_run_status = ttk.Label(
            parent,
            text=(
                "Run Draft executes all current steps from the beginning "
                "against the live application."
            ),
            wraplength=900,
        )
        self.draft_run_status.pack(fill=tk.X, padx=8, pady=(0, 8))

        script_frame = ttk.LabelFrame(parent, text="Generated Python script")
        script_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.script_editor = self._add_text_area(
            script_frame, editable=True
        )

    def _on_flow_action_selected(self, event: tk.Event) -> None:
        if self._flow_action_combo is None or event.widget is not self._flow_action_combo:
            return
        if self._flow_sensitive is not None:
            if self._flow_action is not None and self._flow_action.get() == "Type":
                self._flow_sensitive.set(
                    self._flow_sensitive.get()
                    or is_sensitive_control(self._selected_capture_control())
                )
            else:
                self._flow_sensitive.set(False)
        self._update_flow_value_input()

    def _update_flow_value_input(self) -> None:
        if self._flow_action is None or self._flow_value_entry is None:
            return
        action = self._flow_action.get()
        if self._flow_value_label is not None:
            self._flow_value_label.configure(
                text={
                    "Robot Keys": "Key sequence",
                    "Scroll": "Wheel delta X,Y",
                    "Scroll until visible": "Wheel delta X,Y",
                    "Wait": "Seconds",
                    "Wait until visible": "Timeout (seconds)",
                    "Wait until enabled": "Timeout (seconds)",
                }.get(action, "Action value")
            )
        detected_sensitive = is_sensitive_control(
            self._selected_capture_control()
        )
        sensitive = (
            action == "Type"
            and (
                detected_sensitive
                or (
                    self._flow_sensitive is not None
                    and self._flow_sensitive.get()
                )
            )
        )
        self._flow_value_entry.configure(
            state=tk.NORMAL if action in ACTION_VALUE_ACTIONS else tk.DISABLED,
            show="*" if sensitive else "",
        )
        if self._flow_sensitive_checkbutton is not None:
            self._flow_sensitive_checkbutton.configure(
                state=(
                    tk.NORMAL
                    if action == "Type" and not detected_sensitive
                    else tk.DISABLED
                )
            )

    def _add_selected_control_to_flow(self) -> None:
        control = self._selected_capture_control()
        if (
            control is None
            or self._target_window is None
            or control.handle == self._target_window.handle
        ):
            messagebox.showinfo(
                "Select a UIA control",
                "Select a control in the UI elements tree before adding a "
                "flow step.",
            )
            return
        if self._flow_action is None or self._flow_value is None:
            return

        action = self._flow_action.get()
        if action == ACTION_PLACEHOLDER:
            messagebox.showinfo(
                "Select an action", "Choose an action for this UIA control."
            )
            return
        supported_actions = control_script_actions(
            control.element_info.control_type
        )
        if action not in supported_actions:
            messagebox.showerror(
                "Unsupported control action",
                "The selected action is not supported for this control type.",
            )
            return

        value = self._flow_value.get()
        if action in ACTION_VALUE_ACTIONS and not value:
            messagebox.showinfo(
                "Enter a value",
                "Enter a value for the selected action before adding it.",
            )
            return
        try:
            if action == "Robot Keys":
                robot_keys_to_pywinauto(value)
            elif action in ("Scroll", "Scroll until visible"):
                parse_scroll_delta(value)
            elif action in CONTROL_WAIT_ACTIONS:
                parse_wait_seconds(value)
        except ValueError as error:
            messagebox.showerror("Invalid action value", str(error))
            return

        info = control.element_info
        target = info.name or info.automation_id or info.control_type
        sensitive = (
            action == "Type"
            and (
                is_sensitive_control(control)
                or (
                    self._flow_sensitive is not None
                    and self._flow_sensitive.get()
                )
            )
        )
        normalized_target = target.casefold()
        destructive = (
            action in ("Click", "Double-click", "Right-click")
            and any(
                word in normalized_target.split()
                for word in ("delete", "remove", "submit", "save")
            )
        )
        step_index = len(self._requirement_actions)
        if self._screen_capture_number:
            self._requirement_screens[step_index] = (
                self._screen_capture_number
            )
        self._requirement_actions.append(
            RequirementAction(
                line_number=step_index + 1,
                action=action,
                target=target,
                value=value,
                sensitive=sensitive,
                destructive=destructive,
            )
        )
        self._requirement_mappings[step_index] = control
        self._refresh_requirement_rows()
        if self._requirement_tree is not None:
            self._requirement_tree.selection_set(str(step_index))
            self._requirement_tree.focus(str(step_index))
            self._requirement_tree.see(str(step_index))
        if self._delete_requirement_button is not None:
            self._delete_requirement_button.configure(state=tk.NORMAL)
        self._flow_value.set("")
        if self._flow_sensitive is not None:
            self._flow_sensitive.set(False)
        self._update_flow_value_input()
        self._set_requirement_status(
            "Added step {}: {} {}. Continue navigating and capture the next "
            "screen when needed.".format(step_index + 1, action, target)
        )

    def _selected_capture_control(self) -> Optional[BaseWrapper]:
        combo = self._flow_control_combo
        if combo is None:
            return None
        selected_index = combo.current()
        if (
            selected_index <= 0
            or selected_index > len(self._capture_candidates)
        ):
            return None
        return self._capture_candidates[selected_index - 1]

    def _on_flow_control_selected(self, event: tk.Event) -> None:
        if event.widget is not self._flow_control_combo:
            return
        control = self._selected_capture_control()
        if control is None:
            self._set_flow_action_options()
            return
        self._set_flow_action_options(control)
        self._show_control_details(control, focus_target=False)

    def _refresh_capture_control_candidates(self) -> None:
        combo = self._flow_control_combo
        if combo is None:
            return
        type_filter = (
            self._requirement_type_filter.get()
            if self._requirement_type_filter is not None
            else "All"
        )
        self._capture_candidates = [
            control
            for control in self._captured_controls
            if type_filter == "All"
            or control.element_info.control_type == type_filter
        ]
        labels = []
        for index, control in enumerate(self._capture_candidates, start=1):
            info = control.element_info
            label = info.name or info.automation_id or "(unnamed)"
            label += " [{}] #{}".format(
                info.control_type or "unknown", index
            )
            if info.automation_id and info.name:
                label += " — {}".format(info.automation_id)
            labels.append(label)
        combo.configure(values=("Select a UIA control",) + tuple(labels))
        combo.current(0)
        self._set_flow_action_options()

    def _capture_current_screen(self) -> None:
        if self._target_window is None:
            messagebox.showinfo(
                "Select an application",
                "Select a target application window before scanning its UIA "
                "controls.",
            )
            return
        if not self._scan_current_screen():
            return
        self._start_interaction_recording(destination="flow")

    def _start_script_builder_capture(self) -> None:
        if self._target_window is None:
            selection = self.window_tree.selection()
            if selection:
                self._target_window = self._windows_by_iid.get(selection[0])
        target = self._target_window
        if target is None:
            messagebox.showinfo(
                "Select an application",
                "Select a visible application before starting GDA Capture.",
            )
            return

        title = target.window_text().strip()
        if not title:
            messagebox.showerror(
                "Cannot start GDA Capture",
                "The selected application window has no title.",
            )
            return
        current_script = self.script_editor.get("1.0", "end-1c")
        if current_script.strip() and self._script_target_title is None:
            messagebox.showerror(
                "Script editor is not empty",
                "Save or clear manually entered script contents before "
                "starting GDA Capture.",
            )
            return
        if not current_script.strip():
            self._script_target_title = None
            self._script_env_values.clear()
            self._script_sensitive_keys.clear()
            self._script_capture_steps.clear()
            self._script_data_prefix = uuid.uuid4().hex[:8].upper()
        if (
            current_script.strip()
            and self._script_target_title is not None
            and title != self._script_target_title
        ):
            messagebox.showerror(
                "Different target window",
                "This script is already connected to {!r}. Save or clear it "
                "before capturing another application.".format(
                    self._script_target_title
                ),
            )
            return

        self._script_capture_steps.clear()
        if not self._scan_current_screen(include_capture_candidates=False):
            return
        self._start_interaction_recording(destination="script")

    def _scan_current_screen(
        self, include_capture_candidates: bool = True
    ) -> bool:
        if self._target_window is None:
            messagebox.showinfo(
                "Select an application",
                "Select a target application window before scanning its UIA "
                "controls.",
            )
            return False
        self._refresh_control_tree()
        if include_capture_candidates:
            self._captured_controls = list(
                self._target_window.descendants()
            )
            self._screen_capture_number += 1
            self._refresh_capture_control_candidates()
            self._auto_match_requirement_controls()
            self._set_requirement_status(
                "Screen scanned. Interact with the target; actions will be "
                "recorded in sequence. Ctrl+G stops capture."
            )
        elif self._requirement_status is not None:
            self._set_requirement_status(
                "Screen refreshed for Script Builder capture."
            )
        return True

    def _create_capture_toolbar(self) -> None:
        toolbar = self._capture_toolbar
        if toolbar is not None and toolbar.winfo_exists():
            toolbar.deiconify()
            return
        toolbar = tk.Toplevel(self.root)
        toolbar.title("GDA Capture")
        toolbar.resizable(False, False)
        toolbar.attributes("-topmost", True)
        toolbar.protocol("WM_DELETE_WINDOW", self._close_capture_toolbar)
        frame = ttk.Frame(toolbar, padding=(8, 6))
        frame.pack(fill=tk.BOTH, expand=True)
        self._capture_toolbar_status = ttk.Label(
            frame, text="Capture paused"
        )
        self._capture_toolbar_status.pack(side=tk.LEFT, padx=(0, 8))
        self._capture_inspect_button = ttk.Button(
            frame,
            text="Inspect hover (target): Off",
            command=self._toggle_capture_inspection,
            style="Secondary.TButton",
            state=tk.DISABLED,
        )
        self._capture_inspect_button.pack(side=tk.LEFT, padx=(0, 5))
        self._capture_stop_button = ttk.Button(
            frame,
            text="Stop",
            command=self._stop_interaction_recording,
            style="Danger.TButton",
        )
        self._capture_stop_button.pack(side=tk.LEFT)
        self._capture_resume_button = ttk.Button(
            frame,
            text="Resume",
            command=self._resume_interaction_recording,
            style="Primary.TButton",
        )
        self._capture_resume_button.pack(side=tk.LEFT, padx=(5, 0))
        toolbar.geometry("+30+30")
        self._capture_toolbar = toolbar

    def _toggle_capture_inspection(self) -> None:
        enable = not self._capture_inspect_enabled
        if enable:
            try:
                self._ensure_capture_highlight()
                self._ensure_capture_preview()
            except (OSError, tk.TclError, AttributeError) as error:
                self._set_capture_toolbar_status(
                    "Hover inspect unavailable: {}".format(error)
                )
                return
        self._capture_inspect_enabled = enable
        recorder = self._interaction_recorder
        if recorder is not None:
            recorder.hover_enabled = enable
        if self._capture_inspect_button is not None:
            self._capture_inspect_button.configure(
                text="Inspect hover (target): {}".format(
                    "On" if enable else "Off"
                )
            )
        if enable:
            self._set_capture_toolbar_status(
                "Recording · hover to inspect"
            )
        else:
            self._hide_capture_highlight()
            self._set_capture_toolbar_status("Recording")
        target_window = self._target_window
        if target_window is not None:
            target_wrapper = cast(UIAWrapper, target_window)
            target_wrapper.restore()
            target_wrapper.set_focus()
            ctypes.windll.user32.SetForegroundWindow(
                target_wrapper.handle
            )

    def _set_capture_toolbar_status(self, text: str) -> None:
        if self._capture_toolbar_status is not None:
            self._capture_toolbar_status.configure(text=text)

    def _ensure_capture_highlight(self) -> None:
        window = self._capture_highlight_window
        if window is not None and window.winfo_exists():
            return
        window = tk.Toplevel(self.root)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        try:
            window.attributes(
                "-transparentcolor", _HIGHLIGHT_TRANSPARENT_COLOR
            )
        except tk.TclError as error:
            window.destroy()
            raise OSError(
                "Transparent hover highlighting is unavailable."
            ) from error
        window.configure(background=_HIGHLIGHT_TRANSPARENT_COLOR)
        canvas = tk.Canvas(
            window,
            background=_HIGHLIGHT_TRANSPARENT_COLOR,
            borderwidth=0,
            highlightthickness=0,
        )
        canvas.pack(fill=tk.BOTH, expand=True)
        window.geometry("1x1+0+0")
        window.withdraw()
        window.update_idletasks()
        try:
            self._make_window_click_through(window)
        except (AttributeError, OSError):
            window.destroy()
            raise
        self._capture_highlight_window = window
        self._capture_highlight_canvas = canvas

    def _ensure_capture_preview(self) -> None:
        window = self._capture_preview_window
        if window is not None and window.winfo_exists():
            return
        window = tk.Toplevel(self.root)
        try:
            window.overrideredirect(True)
            window.attributes("-topmost", True)
            window.configure(background="#202A3A")
            label = tk.Label(
                window,
                background="#202A3A",
                foreground="#F3F6FB",
                justify=tk.LEFT,
                anchor=tk.W,
                font=("Segoe UI", 9),
                padx=10,
                pady=8,
                wraplength=420,
            )
            label.pack(fill=tk.BOTH, expand=True)
            window.geometry("1x1+0+0")
            window.withdraw()
            window.update_idletasks()
            self._make_window_click_through(window)
        except (AttributeError, OSError, tk.TclError):
            if window.winfo_exists():
                window.destroy()
            raise
        self._capture_preview_window = window
        self._capture_preview_label = label

    @staticmethod
    def _make_window_click_through(window: tk.Toplevel) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        get_window_long = getattr(
            user32, "GetWindowLongPtrW", user32.GetWindowLongW
        )
        get_window_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_window_long.restype = ctypes.c_ssize_t
        set_window_long = getattr(
            user32, "SetWindowLongPtrW", user32.SetWindowLongW
        )
        set_window_long.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_ssize_t,
        ]
        set_window_long.restype = ctypes.c_ssize_t
        set_window_position = user32.SetWindowPos
        set_window_position.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        set_window_position.restype = ctypes.c_int

        handle = ctypes.c_void_p(window.winfo_id())
        extended_style = get_window_long(handle, -20)
        extended_style |= 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080
        ctypes.set_last_error(0)
        set_window_long(handle, -20, extended_style)
        if ctypes.get_last_error():
            raise ctypes.WinError(ctypes.get_last_error())
        if not set_window_position(
            handle,
            ctypes.c_void_p(-1),
            0,
            0,
            0,
            0,
            0x0001 | 0x0002 | 0x0010 | 0x0020,
        ):
            raise ctypes.WinError(ctypes.get_last_error())

    def _hide_capture_highlight(self) -> None:
        window = self._capture_highlight_window
        if window is not None and window.winfo_exists():
            window.withdraw()
        preview = self._capture_preview_window
        if preview is not None and preview.winfo_exists():
            preview.withdraw()
        self._capture_highlight_signature = None
        self._last_hovered_control_handle = None

    def _show_capture_highlight(self, control: BaseWrapper) -> None:
        window = self._capture_highlight_window
        canvas = self._capture_highlight_canvas
        if (
            window is None
            or canvas is None
            or not window.winfo_exists()
        ):
            return
        rectangle = control.rectangle()
        left = int(rectangle.left)
        top = int(rectangle.top)
        right = int(rectangle.right)
        bottom = int(rectangle.bottom)
        width = right - left
        height = bottom - top
        if width < 4 or height < 4:
            self._hide_capture_highlight()
            return
        info = control.element_info
        signature = (
            control.handle,
            info.name or info.automation_id or info.control_type or "",
            left,
            top,
            right,
            bottom,
        )
        if (
            signature == self._capture_highlight_signature
            and window.state() == "normal"
        ):
            return
        self._capture_highlight_signature = signature
        canvas.configure(width=width, height=height)
        canvas.delete("hover-outline")
        canvas.create_rectangle(
            2,
            2,
            width - 2,
            height - 2,
            outline=_HIGHLIGHT_COLOR,
            width=3,
            tags="hover-outline",
        )
        window.geometry(
            "{}x{}{:+d}{:+d}".format(width, height, left, top)
        )
        window.deiconify()
        window.lift()

    def _capture_preview_hierarchy(self, control: BaseWrapper) -> str:
        names = []
        current: Optional[BaseWrapper] = control
        target_handle = (
            self._target_window.handle
            if self._target_window is not None
            else None
        )
        seen_handles = set()
        incomplete = False
        for _ in range(12):
            if current is None:
                break
            try:
                handle = current.handle
                if handle in seen_handles:
                    break
                seen_handles.add(handle)
                label = self._capture_preview_control_name(current)
                names.append(str(label).replace("\n", " ").replace("\r", " "))
                if target_handle is not None and handle == target_handle:
                    break
                current = current.parent()
            except Exception:
                incomplete = True
                break
        hierarchy = " > ".join(reversed(names)) or "(hierarchy unavailable)"
        if incomplete:
            hierarchy += " [partial]"
        return hierarchy

    @staticmethod
    def _capture_preview_control_name(control: BaseWrapper) -> str:
        info = control.element_info
        if (
            info.control_type
            in ("Edit", "ComboBox", "Document", "Text")
            and is_sensitive_control(control)
        ):
            return "[Sensitive field]"
        return (
            info.name
            or info.automation_id
            or info.control_type
            or "(unnamed)"
        )

    @staticmethod
    def _limit_preview_text(value: object, limit: int = 180) -> str:
        text = str(value or "-").replace("\n", " ").replace("\r", " ")
        if len(text) > limit:
            return text[: limit - 3] + "..."
        return text

    def _capture_preview_text(self, control: BaseWrapper) -> str:
        info = control.element_info
        name = self._capture_preview_control_name(control)
        rectangle = control.rectangle()
        hierarchy = self._capture_preview_hierarchy(control)
        return "\n".join(
            (
                "Name: {}".format(self._limit_preview_text(name)),
                "Type: {}".format(
                    self._limit_preview_text(info.control_type)
                ),
                "Automation ID: {}".format(
                    self._limit_preview_text(info.automation_id)
                ),
                "Class: {}".format(
                    self._limit_preview_text(info.class_name)
                ),
                "Hierarchy: {}".format(
                    self._limit_preview_text(hierarchy)
                ),
                "Bounds: {}, {}, {}, {}".format(
                    int(rectangle.left),
                    int(rectangle.top),
                    int(rectangle.right),
                    int(rectangle.bottom),
                ),
            )
        )

    def _show_capture_preview(
        self, control: BaseWrapper, x: int, y: int
    ) -> None:
        window = self._capture_preview_window
        label = self._capture_preview_label
        if (
            window is None
            or label is None
            or not window.winfo_exists()
        ):
            return
        label.configure(text=self._capture_preview_text(control))
        window.update_idletasks()
        width = window.winfo_reqwidth()
        height = window.winfo_reqheight()
        screen_width = window.winfo_screenwidth()
        screen_height = window.winfo_screenheight()
        left = x + 16
        top = y + 16
        if left + width > screen_width:
            left = x - width - 16
        if top + height > screen_height:
            top = y - height - 16
        left = max(0, min(left, screen_width - width))
        top = max(0, min(top, screen_height - height))
        window.geometry(
            "{}x{}{:+d}{:+d}".format(width, height, left, top)
        )
        window.deiconify()
        window.lift()

    def _queue_mouse_hover(self, x: int, y: int) -> None:
        if not self._capture_inspect_enabled:
            return
        self._capture_events.put(
            lambda: self._inspect_hovered_control(x, y)
        )

    def _inspect_hovered_control(self, x: int, y: int) -> None:
        if not self._capture_inspect_enabled:
            self._hide_capture_highlight()
            return
        if x < 0 or y < 0:
            self._hide_capture_highlight()
            self._set_capture_toolbar_status("Recording")
            return
        try:
            if (
                not self._target_window_is_foreground()
                or not self._point_is_inside_target_window(x, y)
            ):
                self._hide_capture_highlight()
                self._set_capture_toolbar_status(
                    "Inspect hover is limited to the selected application"
                )
                return
            control = Desktop(backend="uia").from_point(x, y)
            if (
                control.element_info.process_id == os.getpid()
                or not self._control_belongs_to_target_window(control)
            ):
                self._hide_capture_highlight()
                self._set_capture_toolbar_status(
                    "Recording · hover to inspect"
                )
                return
            self._show_capture_highlight(control)
            self._show_capture_preview(control, x, y)
            if control.handle != self._last_hovered_control_handle:
                self._reveal_control_in_tree(control)
                self._last_hovered_control_handle = control.handle
            info = control.element_info
            label = self._capture_preview_control_name(control)
            self._set_capture_toolbar_status(
                "Inspecting: {} [{}]".format(
                    label, info.control_type or "unknown"
                )
            )
        except Exception as error:
            self._hide_capture_highlight()
            self._set_capture_toolbar_status(
                "Hover inspect failed: {}: {}".format(
                    type(error).__name__, error
                )
            )

    def _target_window_is_foreground(self) -> bool:
        target_window = self._target_window
        if target_window is None:
            return False
        user32 = ctypes.windll.user32
        get_foreground_window = user32.GetForegroundWindow
        get_foreground_window.restype = ctypes.c_void_p
        get_window_thread_process_id = user32.GetWindowThreadProcessId
        get_window_thread_process_id.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        get_window_thread_process_id.restype = ctypes.c_uint32
        foreground = get_foreground_window()
        if not foreground:
            return False
        process_id = ctypes.c_uint32()
        get_window_thread_process_id(
            foreground, ctypes.byref(process_id)
        )
        return process_id.value == target_window.process_id()

    def _point_is_inside_target_window(self, x: int, y: int) -> bool:
        target_window = self._target_window
        if target_window is None:
            return False
        rectangle = target_window.rectangle()
        return (
            rectangle.left <= x < rectangle.right
            and rectangle.top <= y < rectangle.bottom
        )

    def _start_interaction_recording(
        self, destination: Optional[str] = None
    ) -> None:
        if self._target_window is None:
            return
        if (
            self._interaction_recorder is not None
            and self._interaction_recorder.active
        ):
            return
        if destination is not None:
            self._capture_destination = destination
        try:
            recorder = WindowsInteractionRecorder(
                target_process_id=self._target_window.process_id(),
                on_mouse=self._queue_mouse_interaction,
                on_keyboard=self._queue_keyboard_interaction,
                on_stop=self._queue_stop_interaction_recording,
                on_error=self._queue_capture_error,
                on_hover=self._queue_mouse_hover,
                on_scroll=self._queue_scroll_interaction,
            )
            recorder.start()
        except (OSError, AttributeError) as error:
            messagebox.showerror(
                "Could not start capture",
                "Windows input recording could not be started:\n{}".format(
                    error
                ),
            )
            return
        self._interaction_recorder = recorder
        self._last_recorded_click = None
        self._last_recorded_type = None
        self._last_dropdown_control = None
        self._create_capture_toolbar()
        if self._capture_toolbar_status is not None:
            self._capture_toolbar_status.configure(text="Recording")
        if self._capture_stop_button is not None:
            self._capture_stop_button.configure(state=tk.NORMAL)
        if self._capture_resume_button is not None:
            self._capture_resume_button.configure(state=tk.DISABLED)
        if self._capture_inspect_button is not None:
            self._capture_inspect_button.configure(state=tk.NORMAL)
        self._capture_inspect_enabled = False
        self.root.withdraw()
        target_window = cast(UIAWrapper, self._target_window)
        target_window.restore()
        target_window.set_focus()
        ctypes.windll.user32.SetForegroundWindow(target_window.handle)
        if self._capture_poll_after is None:
            self._capture_poll_after = self.root.after(
                25, self._drain_capture_events
            )

    def _queue_mouse_interaction(
        self, action: str, x: int, y: int
    ) -> None:
        self._capture_events.put(
            lambda: self._record_mouse_interaction(action, x, y)
        )

    def _queue_scroll_interaction(
        self, x: int, y: int, delta_x: int, delta_y: int
    ) -> None:
        self._capture_events.put(
            lambda: self._record_scroll_interaction(
                x, y, delta_x, delta_y
            )
        )

    def _queue_keyboard_interaction(self, kind: str, key: str) -> None:
        self._capture_events.put(
            lambda: self._record_keyboard_interaction(kind, key)
        )

    def _queue_stop_interaction_recording(self) -> None:
        self._capture_events.put(self._stop_interaction_recording)

    def _queue_capture_error(self, text: str) -> None:
        self._capture_events.put(
            lambda: self._set_requirement_status(text)
        )

    def _drain_capture_events(self) -> None:
        self._capture_poll_after = None
        try:
            while True:
                try:
                    callback = self._capture_events.get_nowait()
                except Empty:
                    break
                callback()
        finally:
            recorder = self._interaction_recorder
            if recorder is not None and recorder.active:
                self._capture_poll_after = self.root.after(
                    25, self._drain_capture_events
                )

    def _stop_interaction_recording(self) -> None:
        recorder = self._interaction_recorder
        if recorder is not None:
            try:
                recorder.stop()
            except OSError as error:
                messagebox.showerror("Could not stop capture", str(error))
                return
            recorder.hover_enabled = False
        self._capture_inspect_enabled = False
        self._hide_capture_highlight()
        self.root.deiconify()
        self.root.lift()
        if self._capture_toolbar_status is not None:
            self._capture_toolbar_status.configure(text="Capture paused")
        if self._capture_inspect_button is not None:
            self._capture_inspect_button.configure(
                text="Inspect hover (target): Off",
                state=tk.DISABLED,
            )
        if self._capture_stop_button is not None:
            self._capture_stop_button.configure(state=tk.DISABLED)
        if self._capture_resume_button is not None:
            self._capture_resume_button.configure(state=tk.NORMAL)
        if self._capture_destination == "script":
            self._finalize_script_capture()
        else:
            self._set_requirement_status(
                "Capture paused. Review or edit the flow, then resume or use "
                "Ctrl+G while recording to stop."
            )

    def _resume_interaction_recording(self) -> None:
        include_candidates = self._capture_destination != "script"
        if self._scan_current_screen(
            include_capture_candidates=include_candidates
        ):
            self._start_interaction_recording(
                destination=self._capture_destination
            )

    def _finalize_script_capture(self) -> None:
        captured_steps = self._script_capture_steps
        if not captured_steps:
            self.draft_run_status.configure(
                text="Capture paused. No Script Builder actions were captured."
            )
            return

        target = self._target_window
        if target is None:
            messagebox.showerror(
                "Could not generate captured steps",
                "The selected application is no longer available.",
            )
            return
        title = target.window_text().strip()
        if not title:
            messagebox.showerror(
                "Could not generate captured steps",
                "The selected application window has no title.",
            )
            return

        current_script = self.script_editor.get("1.0", "end-1c")
        if (
            current_script.strip()
            and self._script_target_title != title
        ):
            messagebox.showerror(
                "Different target window",
                "This script is already connected to a different "
                "application. Save or clear it before capturing here.",
            )
            return

        generated_steps = []
        controls_not_on_current_screen = []
        test_data_requests: List[Tuple[str, str, bool]] = []
        target_controls = (
            target.descendants()
            if any(step.control is not None for step in captured_steps)
            else None
        )
        next_step = next_script_step_number(current_script)
        try:
            for captured in captured_steps:
                test_data_key = None
                prompt_if_missing = False
                value = captured.value
                if captured.action in ("Type", "Select"):
                    test_data_key = (
                        "DESKTOP_TEST_DATA_{}_STEP_{}".format(
                            self._script_data_prefix, next_step
                        )
                    )
                    value = "${TEST_DATA}"
                    prompt_if_missing = True
                    target_name = (
                        captured.control.element_info.name
                        or captured.control.element_info.automation_id
                        or "control"
                    ) if captured.control is not None else "control"
                    test_data_requests.append(
                        (test_data_key, target_name, captured.sensitive)
                    )

                if captured.control is None:
                    generated_steps.append(
                        build_script_application_step(
                            next_step,
                            captured.action,
                            value,
                            title,
                        )
                    )
                else:
                    try:
                        generated_step = build_script_step(
                            captured.control,
                            next_step,
                            captured.action,
                            value,
                            test_data_key=test_data_key,
                            target_window=target,
                            sensitive=captured.sensitive,
                            prompt_if_missing=prompt_if_missing,
                            target_controls=target_controls,
                        )
                    except _ControlNotInTargetWindowError:
                        generated_step = build_script_step(
                            captured.control,
                            next_step,
                            captured.action,
                            value,
                            test_data_key=test_data_key,
                            sensitive=captured.sensitive,
                            prompt_if_missing=prompt_if_missing,
                        )
                        controls_not_on_current_screen.append(
                            captured.control.element_info.name
                            or captured.control.element_info.automation_id
                            or "unnamed UIA control"
                        )
                    generated_steps.append(generated_step)
                next_step += 1
        except ValueError as error:
            messagebox.showerror(
                "Could not generate captured steps", str(error)
            )
            return

        captured_values = {}
        sensitive_keys = set()
        for key, target_name, sensitive in test_data_requests:
            value = simpledialog.askstring(
                "Captured test data",
                "Enter test data for {}:".format(target_name),
                parent=self.root,
                show="*" if sensitive else None,
            )
            if value is not None:
                captured_values[key] = value
                if sensitive:
                    sensitive_keys.add(key)

        header = (
            build_script_header(title)
            if not current_script.strip()
            else ""
        )
        self.script_editor.insert(
            "end",
            header
            + ("\n" if header else "")
            + "\n".join(generated_steps)
            + "\n",
        )
        self._script_target_title = title
        self._script_env_values.update(captured_values)
        self._script_sensitive_keys.update(sensitive_keys)
        self.script_editor.see("end")
        captured_count = len(captured_steps)
        pending_count = len(test_data_requests) - len(captured_values)
        self._script_capture_steps.clear()
        status = (
            "Capture paused. Added {} action{} to Script Builder.".format(
                captured_count, "" if captured_count == 1 else "s"
            )
        )
        if pending_count:
            status += (
                " {} test value{} will be requested when the draft runs."
                .format(pending_count, "" if pending_count == 1 else "s")
            )
        if controls_not_on_current_screen:
            status += (
                " Review locators for controls no longer on the current "
                "screen: {}.".format(
                    ", ".join(controls_not_on_current_screen)
                )
            )
        self.draft_run_status.configure(text=status)

    def _close_capture_toolbar(self) -> None:
        if (
            self._interaction_recorder is not None
            and self._interaction_recorder.active
        ):
            self._stop_interaction_recording()
        toolbar = self._capture_toolbar
        self._capture_toolbar = None
        if toolbar is not None and toolbar.winfo_exists():
            toolbar.destroy()
        highlight = self._capture_highlight_window
        self._capture_highlight_window = None
        self._capture_highlight_canvas = None
        if highlight is not None and highlight.winfo_exists():
            highlight.destroy()
        preview = self._capture_preview_window
        self._capture_preview_window = None
        self._capture_preview_label = None
        if preview is not None and preview.winfo_exists():
            preview.destroy()

    def _focused_target_control(self) -> Optional[BaseWrapper]:
        target_window = self._target_window
        if target_window is None:
            return None
        try:
            get_focused_element = getattr(
                IUIA().iuia, "GetFocusedElement", None
            )
            if get_focused_element is None:
                raise RuntimeError(
                    "UI Automation focus lookup is unavailable."
                )
            focused = get_focused_element()
            control = UIAWrapper(
                UIAElementInfo(handle_or_elem=focused)
            )
            if not self._control_belongs_to_target_window(control):
                return None
            return control
        except Exception as error:
            self._set_requirement_status(
                "Could not identify the focused UIA control: {}: {}".format(
                    type(error).__name__, error
                )
            )
            return None

    def _control_belongs_to_target_window(
        self, control: BaseWrapper
    ) -> bool:
        target_window = self._target_window
        if target_window is None:
            return False
        if (
            control.element_info.process_id
            == target_window.process_id()
        ):
            return True
        control_rectangle = control.rectangle()
        target_rectangle = target_window.rectangle()
        return (
            control_rectangle.right > target_rectangle.left
            and control_rectangle.left < target_rectangle.right
            and control_rectangle.bottom > target_rectangle.top
            and control_rectangle.top < target_rectangle.bottom
        )

    def _record_keyboard_interaction(
        self, kind: str, key: str
    ) -> None:
        control = self._focused_target_control()
        if control is None:
            return
        control_type = control.element_info.control_type
        if (
            self._last_dropdown_control is not None
            and control.handle != self._last_dropdown_control.handle
            and control.element_info.control_type
            not in ("ListItem", "DataItem")
        ):
            self._last_dropdown_control = None
        if kind == "text":
            if control_type not in ("Edit", "ComboBox", "Document"):
                return
            if self._last_recorded_type == control.handle:
                return
            self._last_recorded_type = control.handle
            sensitive = is_sensitive_control(control)
            self._append_recorded_step(
                "Type",
                control,
                (
                    _sensitive_data_placeholder(control)
                    if sensitive
                    else "${TEST_DATA}"
                ),
                sensitive=sensitive,
            )
            return
        if kind == "key":
            self._last_recorded_type = None
            if (
                key == "ENTER"
                and control_type in ("ListItem", "DataItem")
                and self._last_dropdown_control is not None
            ):
                combo = self._last_dropdown_control
                self._append_recorded_step(
                    "Select",
                    combo,
                    "${TEST_DATA}",
                    sensitive=is_sensitive_control(combo),
                )
                self._last_dropdown_control = None
                return
            self._append_recorded_step(
                "Press key",
                control,
                (
                    key
                    if key.startswith(("^", "%", "+"))
                    else "{{{}}}".format(key)
                ),
            )

    def _record_mouse_interaction(
        self, action: str, x: int, y: int
    ) -> None:
        target_window = self._target_window
        if target_window is None:
            return
        try:
            if (
                not self._target_window_is_foreground()
                or not self._point_is_inside_target_window(x, y)
            ):
                return
            control = Desktop(backend="uia").from_point(x, y)
            if (
                control.element_info.process_id == os.getpid()
                or not self._control_belongs_to_target_window(control)
            ):
                return
        except Exception as error:
            self._set_requirement_status(
                "Could not identify the clicked UIA control: {}: {}".format(
                    type(error).__name__, error
                )
            )
            return

        if self._capture_inspect_enabled:
            self._show_capture_highlight(control)
        self._reveal_control_in_tree(control)
        control_type = control.element_info.control_type
        now = time.monotonic()
        self._last_recorded_type = None
        if (
            control_type not in ("ComboBox", "ListItem", "DataItem")
            or action != "left"
        ):
            self._last_dropdown_control = None
        if (
            action == "left"
            and control_type in ("ListItem", "DataItem")
            and self._last_dropdown_control is not None
            and now - self._last_dropdown_time < 10
        ):
            combo = self._last_dropdown_control
            self._append_recorded_step(
                "Select",
                combo,
                "${TEST_DATA}",
                sensitive=is_sensitive_control(combo),
            )
            self._last_dropdown_control = None
            return
        if action == "left" and control_type == "CheckBox":
            try:
                state = control.get_toggle_state()
            except Exception:
                action_name = "Click"
            else:
                action_name = "Check" if state else "Uncheck"
            self._append_recorded_step(action_name, control)
        elif action == "left":
            prior = self._last_recorded_click
            if (
                getattr(self, "_capture_destination", "flow") == "script"
                and prior is not None
                and prior[0] == control.handle
                and now - prior[1]
                <= self._single_click_delay_ms / 1000
                and self._script_capture_steps
                and self._script_capture_steps[-1].action == "Click"
                and self._script_capture_steps[-1].control is not None
                and self._script_capture_steps[-1].control.handle
                == control.handle
            ):
                self._script_capture_steps[-1] = replace(
                    self._script_capture_steps[-1],
                    action="Double-click",
                )
                self._last_recorded_click = None
                self._set_capture_toolbar_status(
                    "Captured Double-click: {}".format(
                        control.element_info.name
                        or control.element_info.automation_id
                        or control.element_info.control_type
                    )
                )
            elif (
                prior is not None
                and prior[0] == control.handle
                and now - prior[1]
                <= self._single_click_delay_ms / 1000
                and getattr(self, "_capture_destination", "flow") == "flow"
                and self._requirement_actions
                and self._requirement_actions[-1].action == "Click"
            ):
                index = len(self._requirement_actions) - 1
                self._requirement_actions[index] = replace(
                    self._requirement_actions[index],
                    action="Double-click",
                )
                self._last_recorded_click = None
                self._refresh_requirement_rows()
            elif control_type in ("ListItem", "DataItem"):
                self._append_recorded_step("Click", control)
                self._last_recorded_click = (control.handle, now)
            elif control_type == "ComboBox":
                self._last_dropdown_control = control
                self._last_dropdown_time = now
                self._append_recorded_step("Click", control)
            else:
                self._append_recorded_step("Click", control)
                self._last_recorded_click = (control.handle, now)
        elif action == "right":
            self._append_recorded_step("Right-click", control)

    def _record_scroll_interaction(
        self, x: int, y: int, delta_x: int, delta_y: int
    ) -> None:
        target_window = self._target_window
        if (
            target_window is None
            or not self._target_window_is_foreground()
            or not self._point_is_inside_target_window(x, y)
        ):
            return
        if delta_x == 0 and delta_y == 0:
            return

        control = None
        mapping_error = None
        try:
            candidate = Desktop(backend="uia").from_point(x, y)
            if (
                candidate.element_info.process_id != os.getpid()
                and self._control_belongs_to_target_window(candidate)
                and candidate.handle != target_window.handle
            ):
                control = candidate
        except Exception as error:
            mapping_error = "{}: {}".format(
                type(error).__name__, error
            )

        self._last_recorded_type = None
        self._last_dropdown_control = None
        if control is not None:
            if self._capture_inspect_enabled:
                self._show_capture_highlight(control)
            self._reveal_control_in_tree(control)
        self._append_recorded_step(
            "Scroll",
            control,
            "{},{}".format(delta_x, delta_y),
        )
        if mapping_error:
            self._set_requirement_status(
                "Captured cursor-based Scroll step; UIA mapping failed: "
                + mapping_error
            )

    def _append_recorded_step(
        self,
        action: str,
        control: Optional[BaseWrapper],
        value: str = "",
        sensitive: bool = False,
    ) -> None:
        if getattr(self, "_capture_destination", "flow") == "script":
            self._script_capture_steps.append(
                _CapturedScriptStep(action, control, value, sensitive)
            )
            target = (
                control.element_info.name
                or control.element_info.automation_id
                or control.element_info.control_type
                if control is not None
                else "cursor"
            )
            self._set_capture_toolbar_status(
                "Captured step {}: {} {}".format(
                    len(self._script_capture_steps), action, target
                )
            )
            return

        index = len(self._requirement_actions)
        info = control.element_info if control is not None else None
        if info is None:
            target = "cursor"
        else:
            target = info.name or info.automation_id or info.control_type
        self._requirement_actions.append(
            RequirementAction(
                line_number=index + 1,
                action=action,
                target=target,
                value=value,
                sensitive=sensitive,
            )
        )
        if control is not None:
            self._requirement_mappings[index] = control
        if self._screen_capture_number:
            self._requirement_screens[index] = self._screen_capture_number
        self._refresh_requirement_rows()
        if self._requirement_tree is not None:
            self._requirement_tree.selection_set(str(index))
            self._requirement_tree.focus(str(index))
            self._requirement_tree.see(str(index))
        if self._delete_requirement_button is not None:
            self._delete_requirement_button.configure(state=tk.NORMAL)
        self._update_test_data_protection_button(index)
        self._set_requirement_status(
            "Captured step {}: {} {}.".format(index + 1, action, target)
        )

    def _on_requirement_type_filter_selected(
        self, event: tk.Event
    ) -> None:
        if (
            self._requirement_type_filter is None
            or event.widget is not self._requirement_type_combo
        ):
            return
        self._refresh_capture_control_candidates()
        step_index = self._selected_requirement_index()
        self._auto_match_requirement_controls()
        if step_index is not None:
            self._refresh_requirement_candidates(step_index)

    def _set_flow_action_options(
        self, control: Optional[BaseWrapper] = None
    ) -> None:
        combo = self._flow_action_combo
        action_var = self._flow_action
        if combo is None or action_var is None:
            return
        actions = (
            control_script_actions(control.element_info.control_type)
            if control is not None
            else CONTROL_SCRIPT_ACTIONS
        )
        combo.configure(values=(ACTION_PLACEHOLDER,) + actions)
        if action_var.get() not in actions:
            action_var.set(ACTION_PLACEHOLDER)
        if self._flow_sensitive is not None:
            self._flow_sensitive.set(is_sensitive_control(control))
        self._update_flow_value_input()

    @staticmethod
    def _add_tree_scrollbar(
        parent: Union[ttk.Frame, ttk.LabelFrame],
        tree: ttk.Treeview,
        horizontal: bool = False,
    ) -> None:
        horizontal_scrollbar = None
        if horizontal:
            horizontal_scrollbar = ttk.Scrollbar(
                parent, orient=tk.HORIZONTAL, command=tree.xview
            )
            horizontal_scrollbar.pack(
                side=tk.BOTTOM, fill=tk.X, padx=6, pady=(0, 6)
            )
        scrollbar = ttk.Scrollbar(
            parent, orient=tk.VERTICAL, command=tree.yview
        )
        scrollbar.pack(
            side=tk.RIGHT,
            fill=tk.Y,
            padx=(0, 6),
            pady=(6, 0) if horizontal else 6,
        )
        tree.pack(
            side=tk.LEFT,
            fill=tk.BOTH,
            expand=True,
            padx=(6, 0),
            pady=(6, 0) if horizontal else 6,
        )
        if horizontal_scrollbar is not None:
            tree.configure(
                yscrollcommand=scrollbar.set,
                xscrollcommand=horizontal_scrollbar.set,
            )
        else:
            tree.configure(yscrollcommand=scrollbar.set)

    @staticmethod
    def _add_text_area(
        parent: ttk.LabelFrame, editable: bool = False
    ) -> tk.Text:
        palette = UI_COLORS
        state = tk.NORMAL if editable else tk.DISABLED
        text = tk.Text(
            parent,
            wrap=tk.NONE,
            height=10,
            state=state,
            background=(
                palette["code_background"]
                if editable
                else palette["panel"]
            ),
            foreground=palette["text"],
            insertbackground=palette["text"],
            selectbackground=palette["selection"],
            selectforeground=palette["text"],
            relief=tk.FLAT,
            borderwidth=0,
            padx=10,
            pady=8,
            font=("Consolas", 10),
        )
        vertical_scrollbar = ttk.Scrollbar(
            parent, orient=tk.VERTICAL, command=text.yview
        )
        horizontal_scrollbar = ttk.Scrollbar(
            parent, orient=tk.HORIZONTAL, command=text.xview
        )
        text.configure(
            yscrollcommand=vertical_scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )
        text.grid(row=0, column=0, sticky="nsew", padx=(6, 0), pady=(6, 0))
        vertical_scrollbar.grid(row=0, column=1, sticky="ns", pady=(6, 0))
        horizontal_scrollbar.grid(
            row=1, column=0, sticky="ew", padx=(6, 0), pady=(0, 6)
        )
        parent.rowconfigure(0, weight=1)
        parent.columnconfigure(0, weight=1)
        return text

    def _refresh_windows(self) -> None:
        self._cancel_pending_window_focus()
        self._cancel_pending_control_focus()
        self.window_tree.delete(*self.window_tree.get_children())
        self.control_tree.delete(*self.control_tree.get_children())
        self._windows_by_iid.clear()
        self._controls_by_iid.clear()
        self._loaded_control_nodes.clear()
        self._target_window = None
        self.script_capture_button.configure(state=tk.DISABLED)
        self.refresh_elements_button.configure(state=tk.DISABLED)
        self.expand_elements_button.configure(state=tk.DISABLED)
        self._set_text(self.properties_text, "")
        self._set_text(self.snippet_text, "")

        windows = Desktop(backend="uia").windows(visible_only=True)
        for window in sorted(windows, key=lambda item: item.window_text().casefold()):
            iid = str(next(self._item_ids))
            self._windows_by_iid[iid] = window
            title = window.window_text().strip() or "(untitled window)"
            self.window_tree.insert(
                "",
                tk.END,
                iid=iid,
                text=title,
                values=(
                    window.process_id(),
                    window.class_name(),
                    hex(window.handle),
                ),
            )

    def _on_window_selected(self, event: tk.Event) -> None:
        if event.widget is not self.window_tree:
            return
        selection = self.window_tree.selection()
        if not selection:
            return
        window = self._windows_by_iid[selection[0]]
        self._target_window = window
        self._inspect_selected_window()

    def _on_window_double_click(self, event: tk.Event) -> None:
        if event.widget is self.window_tree:
            self._cancel_pending_window_focus()
            self._suppress_window_release = True
            self._inspect_selected_window()

    def _on_window_click_released(self, event: tk.Event) -> None:
        if self._suppress_window_release:
            self._suppress_window_release = False
            return
        if event.widget is not self.window_tree:
            return
        iid = self.window_tree.identify_row(event.y)
        if iid and iid in self._windows_by_iid:
            self._schedule_window_focus(iid)

    def _inspect_selected_window(self) -> None:
        self._cancel_pending_window_focus()
        self._cancel_pending_control_focus()
        selection = self.window_tree.selection()
        if not selection:
            messagebox.showinfo(
                "Select a window", "Select a visible application window first."
            )
            return

        window = self._windows_by_iid[selection[0]]
        self._target_window = window
        self.script_capture_button.configure(state=tk.NORMAL)
        self._set_script_action_options(APPLICATION_SCRIPT_ACTIONS)
        self.refresh_elements_button.configure(state=tk.NORMAL)
        self.expand_elements_button.configure(state=tk.NORMAL)
        self.control_tree.delete(*self.control_tree.get_children())
        self._controls_by_iid.clear()
        self._loaded_control_nodes.clear()

        root_iid = "target-{}".format(next(self._item_ids))
        self._controls_by_iid[root_iid] = window
        title = window.window_text().strip() or "(untitled window)"
        self.control_tree.insert(
            "", tk.END, iid=root_iid, text=title, open=True
        )
        self._load_control_children(root_iid)
        self.control_tree.selection_set(root_iid)
        self.control_tree.focus(root_iid)
        self._show_control_details(window, focus_target=False)

    def _refresh_control_tree(self) -> None:
        self._inspect_selected_window()

    def _expand_all_control_nodes(self) -> None:
        root_items = self.control_tree.get_children()
        if not root_items:
            self._refresh_control_tree()
            root_items = self.control_tree.get_children()

        pending = list(root_items)
        while pending:
            iid = pending.pop()
            if iid not in self._controls_by_iid:
                continue
            if iid not in self._loaded_control_nodes:
                self._load_control_children(iid)
            self.control_tree.item(iid, open=True)
            pending.extend(
                child_iid
                for child_iid in self.control_tree.get_children(iid)
                if child_iid in self._controls_by_iid
            )

    def _on_control_open(self, event: tk.Event) -> None:
        if event.widget is not self.control_tree:
            return
        selection = self.control_tree.focus()
        if selection and selection not in self._loaded_control_nodes:
            self._load_control_children(selection)

    def _on_control_double_click(self, event: tk.Event) -> None:
        if event.widget is self.control_tree:
            self._cancel_pending_control_focus()
            self._suppress_control_release = True

    def _on_control_click_pressed(self, event: tk.Event) -> None:
        if event.widget is self.control_tree:
            self._control_indicator_clicked = (
                self.control_tree.identify("element", event.x, event.y)
                == "Treeitem.indicator"
            )

    def _on_control_click_released(self, event: tk.Event) -> None:
        if self._suppress_control_release:
            self._suppress_control_release = False
            self._control_indicator_clicked = False
            return
        if event.widget is not self.control_tree:
            return
        iid = self.control_tree.identify_row(event.y)
        if not iid or self.control_tree.identify(
            "element", event.x, event.y
        ) == "Treeitem.indicator":
            self._control_indicator_clicked = False
            return
        self._control_indicator_clicked = False
        self._schedule_control_focus(iid)

    def _load_control_children(self, parent_iid: str) -> None:
        parent = self._controls_by_iid.get(parent_iid)
        if parent is None:
            return

        for child_iid in self.control_tree.get_children(parent_iid):
            self.control_tree.delete(child_iid)
        self._loaded_control_nodes.add(parent_iid)

        for child in parent.children():
            iid = "control-{}".format(next(self._item_ids))
            info = child.element_info
            label = info.name or "(unnamed)"
            if info.control_type:
                label += " [{}]".format(info.control_type)
            self._controls_by_iid[iid] = child
            self.control_tree.insert(
                parent_iid,
                tk.END,
                iid=iid,
                text=label,
                values=(
                    info.control_type,
                    info.automation_id,
                    info.class_name,
                ),
            )
            self.control_tree.insert(iid, tk.END, text="")

    def _reveal_control_in_tree(self, control: BaseWrapper) -> bool:
        target_window = self._target_window
        if target_window is None:
            return False

        ancestors: List[BaseWrapper] = []
        current: Optional[BaseWrapper] = control
        seen_handles = set()
        for _ in range(64):
            if current is None:
                return False
            handle = current.handle
            if handle == target_window.handle:
                break
            if handle in seen_handles:
                return False
            seen_handles.add(handle)
            ancestors.append(current)
            try:
                parent = current.parent()
            except Exception:
                return False
            if parent is None:
                return False
            current = parent
        else:
            return False

        if current is None or current.handle != target_window.handle:
            return False
        root_iid = next(
            (
                iid
                for iid, item in self._controls_by_iid.items()
                if item.handle == target_window.handle
            ),
            None,
        )
        if root_iid is None:
            return False

        parent_iid = root_iid
        selected_iid = root_iid
        for ancestor in reversed(ancestors):
            if parent_iid not in self._loaded_control_nodes:
                self._load_control_children(parent_iid)
            child_iid = next(
                (
                    iid
                    for iid in self.control_tree.get_children(parent_iid)
                    if iid in self._controls_by_iid
                    and self._controls_by_iid[iid].handle
                    == ancestor.handle
                ),
                None,
            )
            if child_iid is None:
                return False
            self.control_tree.item(parent_iid, open=True)
            parent_iid = child_iid
            selected_iid = child_iid

        if selected_iid not in self._loaded_control_nodes:
            self._load_control_children(selected_iid)
        if self.control_tree.get_children(selected_iid):
            self.control_tree.item(selected_iid, open=True)
        self.control_tree.selection_set(selected_iid)
        self.control_tree.focus(selected_iid)
        self.control_tree.see(selected_iid)
        self._select_control_tree_item(selected_iid)
        return True

    def _on_control_selected(self, event: tk.Event) -> None:
        if event.widget is not self.control_tree:
            return
        selection = self.control_tree.selection()
        if not selection:
            return
        self._select_control_tree_item(selection[0])

    def _select_control_tree_item(self, iid: str) -> None:
        control = self._controls_by_iid.get(iid)
        if control is not None:
            if self._target_window and control.handle == self._target_window.handle:
                self._cancel_pending_control_focus()
                self._set_script_action_options(APPLICATION_SCRIPT_ACTIONS)
            else:
                self._set_script_action_options(
                    control_script_actions(
                        control.element_info.control_type
                    )
                )
                self._cancel_pending_control_focus()
            self._set_flow_action_options(control)
            self._show_control_details(control, focus_target=False)

    def _schedule_window_focus(self, iid: str) -> None:
        self._cancel_pending_window_focus()
        self._pending_window_focus = self.root.after(
            self._single_click_delay_ms, self._focus_selected_window, iid
        )

    def _focus_selected_window(self, iid: str) -> None:
        self._pending_window_focus = None
        if self.window_tree.selection() != (iid,):
            return
        window = self._windows_by_iid.get(iid)
        if window is not None:
            self._target_window = window
            self._highlight_control(window)

    def _schedule_control_focus(self, iid: str) -> None:
        self._cancel_pending_control_focus()
        self._pending_control_focus = self.root.after(
            self._single_click_delay_ms, self._focus_selected_control, iid
        )

    def _focus_selected_control(self, iid: str) -> None:
        self._pending_control_focus = None
        if self.control_tree.selection() != (iid,):
            return
        control = self._controls_by_iid.get(iid)
        if control is not None:
            self._highlight_control(control)

    def _cancel_pending_window_focus(self) -> None:
        if self._pending_window_focus is not None:
            self.root.after_cancel(self._pending_window_focus)
            self._pending_window_focus = None

    def _cancel_pending_control_focus(self) -> None:
        if self._pending_control_focus is not None:
            self.root.after_cancel(self._pending_control_focus)
            self._pending_control_focus = None

    def _set_script_action_options(self, actions: Tuple[str, ...]) -> None:
        self.script_action_combo.configure(
            values=(ACTION_PLACEHOLDER,) + actions
        )
        if self.script_action.get() not in actions:
            self.script_action.set(ACTION_PLACEHOLDER)
        self.script_action_combo.configure(
            style=(
                "Prompt.TCombobox"
                if self.script_action.get() == ACTION_PLACEHOLDER
                else "TCombobox"
            )
        )
        self._update_script_text_input()

    def _on_script_action_selected(self, event: tk.Event) -> None:
        if event.widget is not self.script_action_combo:
            return
        self.script_action_combo.configure(
            style=(
                "Prompt.TCombobox"
                if self.script_action.get() == ACTION_PLACEHOLDER
                else "TCombobox"
            )
        )
        self._update_script_text_input()

    def _update_script_text_input(self) -> None:
        action = self.script_action.get()
        selected_control = None
        selection = self.control_tree.selection()
        if selection:
            selected_control = self._controls_by_iid.get(selection[0])
            if (
                selected_control is not None
                and self._target_window is not None
                and selected_control.handle == self._target_window.handle
            ):
                selected_control = None
        is_secret = (
            action in VALUE_SCRIPT_ACTIONS
            and is_sensitive_control(selected_control)
        )
        self.script_text_value.configure(
            state=tk.NORMAL
            if action in ACTION_VALUE_ACTIONS
            else tk.DISABLED
        )
        self.script_text_value.configure(show="*" if is_secret else "")
        if action == ACTION_PLACEHOLDER:
            self.script_text_label.configure(text="Choose an action to continue")
            return
        label = {
            "Type": "Text to type",
            "Verify text": "Expected text (case-insensitive)",
            "Select": "Dropdown option",
            "Press key": "Key (for example {ENTER})",
            "Robot Keys": "Keys (for example CTRL+A, ENTER)",
            "Scroll": "Scroll delta X,Y (for example 0,100 or -100,0)",
            "Scroll until visible": (
                "Scroll delta X,Y (for example 0,-100; max 100 attempts)"
            ),
            "Open application": "Application path (.exe or .lnk)",
            "Wait": "Duration in seconds (for example 1.5)",
            "Wait until visible": "Timeout in seconds (for example 10)",
            "Wait until enabled": "Timeout in seconds (for example 10)",
            "Wait for application": "Timeout in seconds (for example 10)",
        }.get(action, "Text / expected text")
        self.script_text_label.configure(text=label)

    def _add_to_script(self) -> None:
        if self._target_window is None:
            window_selection = self.window_tree.selection()
            if window_selection:
                self._target_window = self._windows_by_iid.get(
                    window_selection[0]
                )
        if self._target_window is None:
            messagebox.showinfo(
                "Inspect a window",
                "Select a visible application before adding a script step.",
            )
            return

        control = None
        control_selection = self.control_tree.selection()
        if control_selection:
            selected_control = self._controls_by_iid.get(
                control_selection[0]
            )
            if (
                selected_control is not None
                and selected_control.handle != self._target_window.handle
            ):
                control = selected_control

        current_script = self.script_editor.get("1.0", "end-1c")
        if not current_script.strip():
            self._script_target_title = None
            self._script_env_values.clear()
            getattr(self, "_script_sensitive_keys", set()).clear()

        title = self._target_window.window_text().strip()
        if not title:
            messagebox.showerror(
                "Cannot create script",
                "The selected application window has no title. "
                "Choose a titled window so the script can reconnect to it.",
            )
            return
        if (
            self._script_target_title is not None
            and title != self._script_target_title
        ):
            messagebox.showerror(
                "Different target window",
                "This script is already connected to {!r}. Save or clear it "
                "before adding controls from another window.".format(
                    self._script_target_title
                ),
            )
            return

        action = self.script_action.get()
        if action == ACTION_PLACEHOLDER:
            messagebox.showinfo(
                "Select an action",
                "Choose an action before adding a step to the script.",
            )
            return
        text_value = self.script_text_value.get()
        if action == "Open application":
            if current_script.strip():
                messagebox.showerror(
                    "Open application must be first",
                    "Add this action before any other script steps, or clear "
                    "the script and start again.",
                )
                return
            executable_path = Path(text_value).expanduser()
            if executable_path.suffix.casefold() not in (".exe", ".lnk"):
                messagebox.showerror(
                    "Invalid application path",
                    "Enter the full path to the application's .exe or .lnk "
                    "file.",
                )
                return
            if not executable_path.is_file():
                messagebox.showerror(
                    "Application not found",
                    "The application file does not exist:\n{}".format(
                        executable_path
                    ),
                )
                return

        next_step = next_script_step_number(current_script)
        test_data_key = None
        sensitive = action == "Type" and is_sensitive_control(control)
        if action == "Type":
            test_data_key = "DESKTOP_TEST_DATA_{}_STEP_{}".format(
                self._script_data_prefix, next_step
            )
        try:
            if control is None:
                if action not in APPLICATION_SCRIPT_ACTIONS:
                    raise ValueError(
                        "Select an application and choose an application "
                        "action, or select "
                        "a UI element and choose a control action."
                    )
                step = build_script_application_step(
                    next_step, action, text_value, title
                )
            else:
                supported_actions = CONTROL_SCRIPT_ACTIONS
                if control.element_info.control_type != "Edit":
                    supported_actions = tuple(
                        action
                        for action in CONTROL_SCRIPT_ACTIONS
                        if action not in EDIT_SCRIPT_ACTIONS
                    )
                if action not in supported_actions:
                    raise ValueError(
                        "Choose an action supported for the selected "
                        "UI element."
                    )
                step = build_script_step(
                    control,
                    next_step,
                    action,
                    text_value,
                    test_data_key=test_data_key,
                    target_window=self._target_window,
                    sensitive=sensitive,
                )
        except ValueError as error:
            messagebox.showerror("Cannot add script step", str(error))
            return

        if self._script_target_title is None:
            if current_script.strip():
                messagebox.showerror(
                    "Script editor is not empty",
                    "Save or clear the current editor contents before "
                    "starting a generated script.",
                )
                return
            self.script_editor.insert(
                "end",
                build_script_header(
                    title, connect_to_window=action != "Open application"
                ),
            )
            self._script_target_title = title

        self.script_editor.insert("end", "\n" + step + "\n")
        if test_data_key is not None:
            self._script_env_values[test_data_key] = text_value
            if sensitive:
                if not hasattr(self, "_script_sensitive_keys"):
                    self._script_sensitive_keys = set()
                self._script_sensitive_keys.add(test_data_key)
        self.script_editor.see("end")

    def _open_requirement_importer(self) -> None:
        self._show_navigation_page("flow")

    def _build_requirement_importer(self, importer: ttk.Frame) -> None:
        self._requirement_frame = importer

        canvas = tk.Canvas(
            importer,
            background=UI_COLORS["panel"],
            borderwidth=0,
            highlightthickness=0,
        )
        vertical_scrollbar = ttk.Scrollbar(
            importer, orient=tk.VERTICAL, command=canvas.yview
        )
        horizontal_scrollbar = ttk.Scrollbar(
            importer, orient=tk.HORIZONTAL, command=canvas.xview
        )
        canvas.configure(
            yscrollcommand=vertical_scrollbar.set,
            xscrollcommand=horizontal_scrollbar.set,
        )
        vertical_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        horizontal_scrollbar.pack(side=tk.BOTTOM, fill=tk.X)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        content = ttk.Frame(canvas)
        content_window = canvas.create_window(
            (0, 0), window=content, anchor=tk.NW
        )

        def update_scroll_region(event: tk.Event) -> None:
            if event.widget is not content:
                return
            canvas.configure(scrollregion=canvas.bbox("all"))

        def resize_content(event: tk.Event) -> None:
            canvas.itemconfigure(
                content_window,
                width=max(event.width, content.winfo_reqwidth()),
            )
            canvas.configure(scrollregion=canvas.bbox("all"))

        content.bind("<Configure>", update_scroll_region)
        canvas.bind("<Configure>", resize_content)
        self._requirement_canvas = canvas
        self._requirement_scroll_content = content
        self._requirement_vertical_scrollbar = vertical_scrollbar
        self._requirement_horizontal_scrollbar = horizontal_scrollbar

        path_frame = ttk.Frame(content)
        path_frame.pack(fill=tk.X, padx=8, pady=(8, 4))
        ttk.Label(path_frame, text="Requirement file (optional)").pack(
            anchor=tk.W
        )
        self._requirement_path = tk.StringVar()
        ttk.Entry(
            path_frame, textvariable=self._requirement_path
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, pady=(2, 0))
        ttk.Button(
            path_frame,
            text="Browse...",
            command=self._browse_requirement_file,
            style="Secondary.TButton",
        ).pack(side=tk.LEFT, padx=(6, 0), pady=(2, 0))
        ttk.Button(
            path_frame,
            text="Parse",
            command=self._parse_requirement_file,
            style="Utility.TButton",
        ).pack(side=tk.LEFT, padx=(6, 0), pady=(2, 0))

        ttk.Label(
            content,
            text=(
                "Capture the selected application while you interact with it. "
                "Clicks, keys, text entry, and mouse-wheel scrolls are added "
                "to the flow; "
                "typed characters are never recorded. Use Ctrl+G or the "
                "floating controls to stop or resume."
            ),
            wraplength=500,
        ).pack(fill=tk.X, padx=8, pady=(0, 4))

        capture_frame = ttk.Frame(content)
        capture_frame.pack(fill=tk.X, padx=8, pady=3)
        ttk.Button(
            capture_frame,
            text="Capture / rescan current screen",
            command=self._capture_current_screen,
            style="Utility.TButton",
        ).pack(side=tk.LEFT)
        ttk.Label(capture_frame, text="Filter suggestions").pack(
            side=tk.LEFT, padx=(6, 3)
        )
        self._requirement_type_filter = tk.StringVar(value="All")
        filter_combo = ttk.Combobox(
            capture_frame,
            textvariable=self._requirement_type_filter,
            values=("All", "Edit", "Button", "CheckBox", "ComboBox", "Text"),
            state="readonly",
            width=8,
        )
        self._requirement_type_combo = filter_combo
        filter_combo.pack(side=tk.LEFT)
        filter_combo.bind(
            "<<ComboboxSelected>>",
            self._on_requirement_type_filter_selected,
        )
        self._row_encryption_button = ttk.Button(
            capture_frame,
            text="Encrypt test data",
            command=self._toggle_selected_test_data_protection,
            style="Secondary.TButton",
        )
        self._row_encryption_button.pack(side=tk.LEFT, padx=(6, 0))

        control_frame = ttk.Frame(content)
        control_frame.pack(fill=tk.X, padx=8, pady=3)
        ttk.Label(control_frame, text="Current screen UIA control").pack(
            anchor=tk.W, pady=(0, 2)
        )
        self._flow_control_combo = ttk.Combobox(
            control_frame,
            state="readonly",
            width=35,
        )
        self._flow_control_combo.pack(fill=tk.X, expand=True)
        self._flow_control_combo.bind(
            "<<ComboboxSelected>>", self._on_flow_control_selected
        )

        table_frame = ttk.LabelFrame(content, text="Proposed automation flow")
        table_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=3)
        table_frame.configure(width=760, height=320)
        table_frame.pack_propagate(False)
        table_toolbar = ttk.Frame(table_frame)
        table_toolbar.pack(fill=tk.X, padx=6, pady=(4, 0))
        ttk.Label(
            table_toolbar,
            text="Double-click Action or Test data to edit; Ctrl/Shift-click "
            "to select multiple steps.",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._delete_requirement_button = ttk.Button(
            table_toolbar,
            text="Delete selected",
            command=self._delete_selected_requirement_steps,
            style="Danger.TButton",
            state=tk.DISABLED,
        )
        self._delete_requirement_button.pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(
            table_toolbar,
            text="Select all",
            command=self._select_all_requirement_steps,
            style="Utility.TButton",
        ).pack(side=tk.RIGHT, padx=(6, 0))
        self._delete_all_requirement_button = ttk.Button(
            table_toolbar,
            text="Delete all",
            command=self._delete_all_requirement_steps,
            style="Danger.TButton",
            state=tk.DISABLED,
        )
        self._delete_all_requirement_button.pack(
            side=tk.RIGHT, padx=(6, 0)
        )
        ttk.Button(
            table_toolbar,
            text="Action guide",
            command=self._open_action_reference,
            style="Secondary.TButton",
        ).pack(side=tk.RIGHT, padx=(6, 0))
        columns = ("line", "action", "target", "data", "mapping")
        self._requirement_tree = ttk.Treeview(
            table_frame, columns=columns, show="headings", selectmode="extended"
        )
        for column, heading in (
            ("line", "Line"),
            ("action", "Action"),
            ("target", "Target"),
            ("data", "Test data"),
            ("mapping", "UIA mapping / review"),
        ):
            self._requirement_tree.heading(column, text=heading)
        self._requirement_tree.column("line", width=45, stretch=False)
        self._requirement_tree.column("action", width=100, stretch=False)
        self._requirement_tree.column("target", width=140, stretch=False)
        self._requirement_tree.column("data", width=140, stretch=False)
        self._requirement_tree.column("mapping", width=1000, stretch=False)
        self._add_tree_scrollbar(
            table_frame, self._requirement_tree, horizontal=True
        )
        self._requirement_tree.bind(
            "<<TreeviewSelect>>", self._on_requirement_selected
        )
        self._requirement_tree.bind(
            "<Double-1>", self._on_requirement_cell_double_click
        )

        flow_frame = ttk.LabelFrame(
            content, text="Add action from selected UIA control"
        )
        flow_frame.pack(fill=tk.X, padx=8, pady=3)
        self._flow_action = tk.StringVar(value=ACTION_PLACEHOLDER)
        self._flow_action_combo = ttk.Combobox(
            flow_frame,
            textvariable=self._flow_action,
            values=(ACTION_PLACEHOLDER,) + CONTROL_SCRIPT_ACTIONS,
            state="readonly",
            width=13,
        )
        self._flow_action_combo.pack(side=tk.LEFT, padx=(6, 3), pady=4)
        self._flow_action_combo.bind(
            "<<ComboboxSelected>>", self._on_flow_action_selected
        )
        self._flow_value_label = ttk.Label(flow_frame, text="Action value")
        self._flow_value_label.pack(side=tk.LEFT, padx=(3, 0))
        self._flow_value = tk.StringVar()
        self._flow_value_entry = ttk.Entry(
            flow_frame, textvariable=self._flow_value, state=tk.DISABLED
        )
        self._flow_value_entry.pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=3, pady=4
        )
        self._flow_sensitive = tk.BooleanVar(value=False)
        self._flow_sensitive_checkbutton = ttk.Checkbutton(
            flow_frame,
            text="Sensitive",
            variable=self._flow_sensitive,
            command=self._update_flow_value_input,
        )
        self._flow_sensitive_checkbutton.pack(side=tk.LEFT, padx=3)
        ttk.Button(
            flow_frame,
            text="Add step",
            command=self._add_selected_control_to_flow,
            style="Primary.TButton",
        ).pack(side=tk.LEFT, padx=(3, 6), pady=4)

        suggestion_frame = ttk.Frame(content)
        suggestion_frame.pack(fill=tk.X, padx=8, pady=3)
        ttk.Label(
            suggestion_frame, text="Suggested UIA control"
        ).pack(anchor=tk.W, pady=(0, 2))
        self._requirement_candidate = tk.StringVar()
        self._requirement_candidate_combo = ttk.Combobox(
            suggestion_frame,
            textvariable=self._requirement_candidate,
            state="readonly",
            width=20,
        )
        self._requirement_candidate_combo.pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(
            suggestion_frame,
            text="Confirm suggestion",
            command=self._confirm_requirement_suggestion,
            style="Secondary.TButton",
        ).pack(side=tk.LEFT, padx=(8, 0))

        actions_frame = ttk.Frame(content)
        actions_frame.pack(fill=tk.X, padx=8, pady=3)
        mapping_actions = ttk.Frame(actions_frame)
        mapping_actions.pack(fill=tk.X)
        ttk.Button(
            mapping_actions,
            text="Auto-match",
            command=self._auto_match_requirement_controls,
            style="Utility.TButton",
        ).pack(side=tk.LEFT)
        ttk.Button(
            mapping_actions,
            text="Map selected UIA control",
            command=self._map_selected_inspector_control,
            style="Secondary.TButton",
        ).pack(side=tk.LEFT, padx=(8, 0))
        generation_actions = ttk.Frame(actions_frame)
        generation_actions.pack(fill=tk.X, pady=(3, 0))
        ttk.Button(
            generation_actions,
            text="Generate script steps",
            command=self._generate_requirement_script,
            style="Primary.TButton",
        ).pack(side=tk.LEFT)
        ttk.Button(
            generation_actions,
            text="Script Builder",
            command=self._close_requirement_importer,
            style="Soft.TButton",
        ).pack(side=tk.LEFT, padx=(8, 0))
        self._requirement_status = ttk.Label(
            content,
            text=(
                "Select a target window, capture the current screen, then "
                "choose a UIA control and action to add a flow step."
            ),
            wraplength=500,
        )
        self._requirement_status.pack(fill=tk.X, padx=8, pady=(3, 8))
        self._update_flow_value_input()

    def _close_requirement_importer(self) -> None:
        if "script" in getattr(self, "_navigation_pages", {}):
            self._show_navigation_page("script")

    def _open_action_reference(self) -> None:
        reference_path = Path(__file__).with_name("ACTIONS_REFERENCE.md")
        if not reference_path.is_file():
            messagebox.showerror(
                "Action guide unavailable",
                "The action reference could not be found:\n{}".format(
                    reference_path
                ),
            )
            return
        try:
            os.startfile(str(reference_path))
        except OSError as error:
            messagebox.showerror(
                "Could not open action guide", str(error)
            )

    def _browse_requirement_file(self) -> None:
        if self._requirement_path is None:
            return
        selected_path = filedialog.askopenfilename(
            title="Choose local requirement file",
            filetypes=(
                ("Gherkin and text files", "*.feature *.txt"),
                ("All files", "*.*"),
            ),
        )
        if selected_path:
            self._requirement_path.set(selected_path)
            self._parse_requirement_file()

    def _parse_requirement_file(self) -> None:
        if self._requirement_path is None:
            return
        selected_path = self._requirement_path.get().strip()
        if not selected_path:
            messagebox.showinfo(
                "Choose a requirement",
                "Select a local .feature or .txt file first.",
            )
            return
        requirement_path = Path(selected_path)
        if requirement_path.suffix.casefold() not in (".feature", ".txt"):
            messagebox.showerror(
                "Unsupported file type",
                "Choose a .feature or .txt requirement file.",
            )
            return
        try:
            requirement_text = requirement_path.read_text(
                encoding="utf-8-sig"
            )
            actions = parse_requirement_text(requirement_text)
        except (OSError, UnicodeError, ValueError) as error:
            messagebox.showerror(
                "Could not import requirement", str(error)
            )
            return

        self._requirement_actions = actions
        self._requirement_mappings.clear()
        self._requirement_screens.clear()
        self._requirement_suggestions.clear()
        self._refresh_requirement_rows()
        self._auto_match_requirement_controls()

    def _auto_match_requirement_controls(self) -> None:
        if not self._requirement_actions:
            self._set_requirement_status(
                "Parse a requirement file before matching UI controls."
            )
            return
        target_window = self._target_window
        if target_window is None:
            self._set_requirement_status(
                "Select and inspect the target application in the main "
                "Inspector before matching its controls."
            )
            self._refresh_requirement_rows()
            return

        controls = target_window.descendants()
        type_filter = (
            self._requirement_type_filter.get()
            if self._requirement_type_filter is not None
            else "All"
        )
        for step_index, action in enumerate(self._requirement_actions):
            if (
                step_index in self._requirement_mappings
                or action.issue
                or action.action in ("Open application", "Manual review")
            ):
                continue
            scored_controls = []
            for control in controls:
                info = control.element_info
                if (
                    action.action in EDIT_SCRIPT_ACTIONS
                    and info.control_type != "Edit"
                ):
                    continue
                if (
                    action.action in CHECKBOX_SCRIPT_ACTIONS
                    and info.control_type != "CheckBox"
                ):
                    continue
                if (
                    action.action == "Select"
                    and info.control_type != "ComboBox"
                ):
                    continue
                if (
                    action.action in CONTROL_SCRIPT_ACTIONS
                    and action.action
                    not in control_script_actions(info.control_type)
                ):
                    continue
                if (
                    type_filter != "All"
                    and info.control_type != type_filter
                ):
                    continue
                accessible_names = (
                    info.name,
                    info.automation_id,
                    info.rich_text,
                )
                score = max(
                    (
                        requirement_match_score(
                            (target,),
                            accessible_name or "",
                        )
                        for target in (action.target,) + action.aliases
                        for accessible_name in accessible_names
                    ),
                    default=0.0,
                )
                if score > 0.0:
                    scored_controls.append((control, score))

            scored_controls.sort(key=lambda result: result[1], reverse=True)
            self._requirement_suggestions[step_index] = scored_controls[:5]
            if not scored_controls:
                continue
            best_control, best_score = scored_controls[0]
            second_score = (
                scored_controls[1][1] if len(scored_controls) > 1 else 0.0
            )
            if best_score >= 0.82 and best_score - second_score >= 0.15:
                self._map_requirement_control(step_index, best_control)

        self._refresh_requirement_rows()
        self._set_requirement_status(
            "Review the proposed matches. Ambiguous controls need explicit "
            "confirmation; requirements with missing data must be corrected "
            "before script generation."
        )

    def _on_requirement_selected(self, event: tk.Event) -> None:
        tree = self._requirement_tree
        if tree is None or event.widget is not tree:
            return
        if self._delete_requirement_button is not None:
            self._delete_requirement_button.configure(
                state=(
                    tk.NORMAL if tree.selection() else tk.DISABLED
                )
            )
        step_index = self._selected_requirement_index()
        if step_index is None:
            self._update_test_data_protection_button(-1)
            return
        self._update_test_data_protection_button(step_index)
        self._refresh_requirement_candidates(step_index)

    def _on_requirement_cell_double_click(
        self, event: tk.Event
    ) -> None:
        tree = self._requirement_tree
        if tree is None or event.widget is not tree:
            return
        row_id = tree.identify_row(event.y)
        column_id = tree.identify_column(event.x)
        if not row_id or column_id not in ("#2", "#4"):
            return
        if self._requirement_cell_editor is not None:
            self._finish_requirement_cell_edit(commit=True)
        step_index = int(row_id)
        if step_index < 0 or step_index >= len(self._requirement_actions):
            return
        bounds = tree.bbox(row_id, column_id)
        if not bounds:
            return
        x, y, width, height = bounds
        action = self._requirement_actions[step_index]
        if column_id == "#2":
            control = self._requirement_mappings.get(step_index)
            supported_actions = (
                control_script_actions(control.element_info.control_type)
                if control is not None
                else CONTROL_SCRIPT_ACTIONS
            )
            choices: List[str] = [
                str(supported_action)
                for supported_action in supported_actions
            ]
            for existing_action in ("Open application", "Manual review"):
                if existing_action not in choices:
                    choices.append(existing_action)
            if action.action not in choices:
                choices.append(action.action)
            editor: Union[ttk.Entry, ttk.Combobox] = ttk.Combobox(
                tree,
                values=choices,
                state="readonly",
            )
            editor.set(action.action)
            editor.bind(
                "<<ComboboxSelected>>",
                self._commit_requirement_cell_edit_event,
            )
        else:
            editor = ttk.Entry(tree)
            value = action.value
            encrypted = value.startswith("dpapi:v1:")
            control = self._requirement_mappings.get(step_index)
            sensitive = (
                action.sensitive
                or encrypted
                or is_sensitive_control(control)
            )
            editor.insert(0, "********" if sensitive else value)
            if sensitive:
                editor.configure(show="*")
            editor.selection_range(0, tk.END)
        editor.place(x=x, y=y, width=width, height=height)
        editor.focus_set()
        editor.bind("<Return>", self._commit_requirement_cell_edit_event)
        editor.bind("<Escape>", self._cancel_requirement_cell_edit_event)
        editor.bind("<FocusOut>", self._commit_requirement_cell_edit_event)
        self._requirement_cell_editor = editor
        self._requirement_cell_edit_index = step_index
        self._requirement_cell_edit_column = column_id

    def _commit_requirement_cell_edit_event(
        self, _event: tk.Event
    ) -> str:
        _ = _event
        self._finish_requirement_cell_edit(commit=True)
        return "break"

    def _cancel_requirement_cell_edit_event(
        self, _event: tk.Event
    ) -> str:
        _ = _event
        self._finish_requirement_cell_edit(commit=False)
        return "break"

    def _finish_requirement_cell_edit(self, commit: bool) -> None:
        editor = self._requirement_cell_editor
        step_index = self._requirement_cell_edit_index
        column_id = self._requirement_cell_edit_column
        if editor is None or step_index is None or column_id is None:
            return
        entered_value = editor.get()
        self._requirement_cell_editor = None
        self._requirement_cell_edit_index = None
        self._requirement_cell_edit_column = None
        editor.destroy()
        if (
            not commit
            or step_index >= len(self._requirement_actions)
            or column_id not in ("#2", "#4")
        ):
            return
        previous = self._requirement_actions[step_index]
        if column_id == "#2":
            new_action = entered_value
            value = previous.value
        else:
            new_action = previous.action
            if entered_value == "********" and (
                previous.sensitive
                or previous.value.startswith("dpapi:v1:")
                or is_sensitive_control(
                    self._requirement_mappings.get(step_index)
                )
            ):
                value = previous.value
            else:
                value = entered_value
            if (
                previous.value.startswith("dpapi:v1:")
                and value
                and value != previous.value
            ):
                try:
                    value = protect_test_data(value)
                except (OSError, ValueError) as error:
                    messagebox.showerror(
                        "Could not protect test data", str(error)
                    )
                    return
        self._apply_requirement_row_edit(step_index, new_action, value)

    def _update_test_data_protection_button(self, step_index: int) -> None:
        if self._row_encryption_button is None:
            return
        if step_index < 0 or step_index >= len(self._requirement_actions):
            self._row_encryption_button.configure(
                text="Encrypt test data",
                state=tk.DISABLED,
            )
            return
        value = self._requirement_actions[step_index].value
        self._row_encryption_button.configure(
            text=(
                "Decrypt test data"
                if value.startswith("dpapi:v1:")
                else "Encrypt test data"
            ),
            state=tk.NORMAL,
        )

    def _apply_requirement_row_edit(
        self, step_index: int, new_action: str, value: str
    ) -> bool:
        if step_index < 0 or step_index >= len(self._requirement_actions):
            return False
        previous = self._requirement_actions[step_index]
        if new_action not in CONTROL_SCRIPT_ACTIONS and new_action not in (
            "Open application",
            "Manual review",
        ):
            messagebox.showerror(
                "Unsupported action", "Choose a supported action."
            )
            return False
        control = self._requirement_mappings.get(step_index)
        if (
            control is not None
            and new_action in CONTROL_SCRIPT_ACTIONS
            and new_action != previous.action
            and new_action
            not in control_script_actions(
                control.element_info.control_type
            )
        ):
            messagebox.showerror(
                "Unsupported control action",
                "{} is not supported for {} controls.".format(
                    new_action, control.element_info.control_type
                ),
            )
            return False
        if new_action in CONTROL_VALUE_ACTIONS and not value:
            messagebox.showinfo(
                "Test data required",
                "Enter test data for the selected action or use a "
                "${TEST_DATA} placeholder.",
            )
            return False
        try:
            if new_action == "Robot Keys":
                robot_keys_to_pywinauto(value)
            elif new_action in ("Scroll", "Scroll until visible"):
                parse_scroll_delta(value)
            elif new_action in CONTROL_WAIT_ACTIONS:
                parse_wait_seconds(value)
        except ValueError as error:
            messagebox.showerror("Invalid action value", str(error))
            return False
        sensitive = new_action == "Type" and (
            previous.sensitive or is_sensitive_control(control)
        )
        normalized_target = previous.target.casefold()
        destructive = (
            new_action in ("Click", "Double-click", "Right-click")
            and any(
                word in normalized_target.split()
                for word in ("delete", "remove", "submit", "save")
            )
        )
        self._requirement_actions[step_index] = replace(
            previous,
            action=new_action,
            value=value,
            sensitive=sensitive,
            destructive=destructive,
        )
        self._refresh_requirement_rows()
        if self._requirement_tree is not None:
            self._requirement_tree.selection_set(str(step_index))
            self._requirement_tree.focus(str(step_index))
            self._requirement_tree.see(str(step_index))
        if self._delete_requirement_button is not None:
            self._delete_requirement_button.configure(state=tk.NORMAL)
        self._update_test_data_protection_button(step_index)
        self._set_requirement_status(
            "Updated flow step {}.".format(step_index + 1)
        )
        return True

    def _delete_selected_requirement_steps(self) -> None:
        tree = self._requirement_tree
        if tree is None:
            return
        if self._requirement_cell_editor is not None:
            self._finish_requirement_cell_edit(commit=True)
        selected_indices = sorted(
            {
                int(item)
                for item in tree.selection()
                if item.isdigit()
                and int(item) < len(self._requirement_actions)
            }
        )
        if not selected_indices:
            messagebox.showinfo(
                "Select flow steps", "Select one or more flow steps to delete."
            )
            return
        deleted = set(selected_indices)
        retained_indices = [
            index
            for index in range(len(self._requirement_actions))
            if index not in deleted
        ]
        self._requirement_actions = [
            self._requirement_actions[index]
            for index in retained_indices
        ]
        self._requirement_mappings = {
            new_index: self._requirement_mappings[old_index]
            for new_index, old_index in enumerate(retained_indices)
            if old_index in self._requirement_mappings
        }
        self._requirement_screens = {
            new_index: self._requirement_screens[old_index]
            for new_index, old_index in enumerate(retained_indices)
            if old_index in self._requirement_screens
        }
        self._requirement_suggestions = {
            new_index: self._requirement_suggestions[old_index]
            for new_index, old_index in enumerate(retained_indices)
            if old_index in self._requirement_suggestions
        }
        self._refresh_requirement_rows()
        self._update_test_data_protection_button(-1)
        self._set_requirement_status(
            "Deleted {} flow step{}.".format(
                len(selected_indices),
                "" if len(selected_indices) == 1 else "s",
            )
        )

    def _select_all_requirement_steps(self) -> None:
        tree = self._requirement_tree
        if tree is None:
            return
        items = tree.get_children()
        if not items:
            return
        tree.selection_set(*items)
        tree.focus(items[-1])
        tree.see(items[-1])
        if self._delete_requirement_button is not None:
            self._delete_requirement_button.configure(state=tk.NORMAL)

    def _delete_all_requirement_steps(self) -> None:
        if not self._requirement_actions:
            return
        if self._requirement_cell_editor is not None:
            self._finish_requirement_cell_edit(commit=True)
        if not messagebox.askyesno(
            "Delete all flow steps",
            "Delete all {} proposed automation steps?".format(
                len(self._requirement_actions)
            ),
        ):
            return
        deleted_count = len(self._requirement_actions)
        self._requirement_actions.clear()
        self._requirement_mappings.clear()
        self._requirement_screens.clear()
        self._requirement_suggestions.clear()
        self._refresh_requirement_rows()
        self._update_test_data_protection_button(-1)
        self._set_requirement_status(
            "Deleted all {} flow step{}.".format(
                deleted_count, "" if deleted_count == 1 else "s"
            )
        )

    def _toggle_selected_test_data_protection(self) -> None:
        step_index = self._selected_requirement_index()
        if step_index is None:
            messagebox.showinfo(
                "Select a flow step",
                "Select the proposed flow row whose test data you want to "
                "encrypt or decrypt.",
            )
            return
        action = self._requirement_actions[step_index]
        value = action.value
        try:
            if value.startswith("dpapi:v1:"):
                updated_value = unprotect_test_data(value)
                status = (
                    "Test data decrypted locally and remains masked in the "
                    "flow. It is not written in plaintext when saved."
                )
            else:
                if not value or value.startswith("${"):
                    messagebox.showinfo(
                        "No test data to encrypt",
                        "Double-click the selected row's Test data cell and "
                        "enter a value before encrypting.",
                    )
                    return
                updated_value = protect_test_data(value)
                status = (
                    "Selected row test data encrypted for this Windows user."
                )
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not protect test data", str(error)
            )
            return
        self._requirement_actions[step_index] = replace(
            action,
            value=updated_value,
            sensitive=True,
        )
        self._refresh_requirement_rows()
        if self._requirement_tree is not None:
            self._requirement_tree.selection_set(str(step_index))
            self._requirement_tree.focus(str(step_index))
        if self._delete_requirement_button is not None:
            self._delete_requirement_button.configure(state=tk.NORMAL)
        self._update_test_data_protection_button(step_index)
        self._set_requirement_status(status)

    def _refresh_requirement_candidates(self, step_index: int) -> None:
        if self._requirement_candidate_combo is None:
            return
        suggestions = self._filtered_requirement_suggestions(step_index)
        labels = [
            "{} [{}] ({:.0%})".format(
                control.element_info.name
                or control.element_info.automation_id
                or "(unnamed)",
                control.element_info.control_type or "unknown",
                score,
            )
            for control, score in suggestions
        ]
        self._requirement_candidate_combo.configure(values=labels)
        if self._requirement_candidate is not None:
            self._requirement_candidate.set(labels[0] if labels else "")

    def _filtered_requirement_suggestions(
        self, step_index: int
    ) -> List[Tuple[BaseWrapper, float]]:
        suggestions = self._requirement_suggestions.get(step_index, [])
        type_filter = (
            self._requirement_type_filter.get()
            if self._requirement_type_filter is not None
            else "All"
        )
        if type_filter != "All":
            suggestions = [
                (control, score)
                for control, score in suggestions
                if control.element_info.control_type == type_filter
            ]
        return suggestions

    def _confirm_requirement_suggestion(self) -> None:
        step_index = self._selected_requirement_index()
        if step_index is None:
            messagebox.showinfo(
                "Select a requirement step",
                "Select the requirement row whose suggestion you want to "
                "confirm.",
            )
            return
        if (
            self._requirement_candidate_combo is None
            or self._requirement_candidate_combo.current() < 0
        ):
            messagebox.showinfo(
                "No suggested control",
                "Auto-match the current UI or map an Inspector control "
                "manually first.",
            )
            return
        suggestions = self._filtered_requirement_suggestions(step_index)
        candidate_index = self._requirement_candidate_combo.current()
        if candidate_index >= len(suggestions):
            messagebox.showerror(
                "Suggestion is no longer available",
                "Auto-match the current UI again and choose a suggestion.",
            )
            return
        control = suggestions[candidate_index][0]
        if self._map_requirement_control(step_index, control):
            self._show_control_details(control, focus_target=False)
        self._refresh_requirement_rows()

    def _map_selected_inspector_control(self) -> None:
        step_index = self._selected_requirement_index()
        if step_index is None:
            messagebox.showinfo(
                "Select a requirement step",
                "Select the requirement row to map first.",
            )
            return
        control = self._selected_capture_control()
        if control is None:
            selection = self.control_tree.selection()
            if selection:
                control = self._controls_by_iid.get(selection[0])
        if control is None or (
            self._target_window is not None
            and control.handle == self._target_window.handle
        ):
            messagebox.showinfo(
                "Select a UI element",
                "Capture the screen and select a UIA control, rather than "
                "the application window.",
            )
            return
        if self._map_requirement_control(step_index, control):
            self._refresh_requirement_rows()

    def _map_requirement_control(
        self, step_index: int, control: BaseWrapper
    ) -> bool:
        action = self._requirement_actions[step_index]
        if action.issue or action.action in (
            "Open application",
            "Manual review",
        ):
            messagebox.showerror(
                "Requirement step needs correction",
                "Resolve the requirement issue before mapping this step:\n{}"
                .format(action.issue or action.action),
            )
            return False
        if (
            action.action in CONTROL_SCRIPT_ACTIONS
            and action.action
            not in control_script_actions(
                control.element_info.control_type
            )
        ):
            messagebox.showerror(
                "Unsupported control action",
                "{} is not supported for {} controls.".format(
                    action.action, control.element_info.control_type
                ),
            )
            return False
        self._requirement_mappings[step_index] = control
        if self._screen_capture_number:
            self._requirement_screens[step_index] = (
                self._screen_capture_number
            )
        self._requirement_suggestions.pop(step_index, None)
        self._refresh_requirement_rows()
        return True

    def _selected_requirement_index(self) -> Optional[int]:
        if self._requirement_tree is None:
            return None
        selection = self._requirement_tree.selection()
        if not selection:
            return None
        return int(selection[0])

    def _refresh_requirement_rows(self) -> None:
        tree = self._requirement_tree
        if tree is None or not tree.winfo_exists():
            return
        if self._requirement_cell_editor is not None:
            self._finish_requirement_cell_edit(commit=False)
        if self._delete_requirement_button is not None:
            self._delete_requirement_button.configure(state=tk.DISABLED)
        if self._delete_all_requirement_button is not None:
            self._delete_all_requirement_button.configure(
                state=(
                    tk.NORMAL
                    if self._requirement_actions
                    else tk.DISABLED
                )
            )
        tree.delete(*tree.get_children())
        mapping_statuses = []
        for index, action in enumerate(self._requirement_actions):
            if action.issue:
                mapping_status = "Review requirement: {}".format(action.issue)
            elif action.action == "Open application":
                mapping_status = "Ready"
            elif action.action == "Scroll" and action.target == "cursor":
                mapping_status = "Scroll at cursor"
            elif index in self._requirement_mappings:
                control = self._requirement_mappings[index]
                info = control.element_info
                screen_number = self._requirement_screens.get(index)
                screen_prefix = (
                    "Screen {} - ".format(screen_number)
                    if screen_number is not None
                    else ""
                )
                locator = (
                    "auto_id={!r}".format(info.automation_id)
                    if info.automation_id
                    else "name={!r}, type={!r}".format(
                        info.name or "",
                        info.control_type or "unknown",
                    )
                )
                mapping_status = "{}Mapped: {}; locator {}".format(
                    screen_prefix,
                    self._control_hierarchy_label(control),
                    locator,
                )
            elif self._requirement_suggestions.get(index):
                matches = self._requirement_suggestions[index][:3]
                names = [
                    control.element_info.name
                    or control.element_info.automation_id
                    or "(unnamed)"
                    for control, _ in matches
                ]
                mapping_status = "Confirm match: {}".format(
                    ", ".join(names)
                )
            else:
                mapping_status = "Needs mapping"
            mapping_statuses.append(mapping_status)
            tree.insert(
                "",
                tk.END,
                iid=str(index),
                values=(
                    action.line_number,
                    action.action,
                    action.display_target,
                    action.display_value or "-",
                    mapping_status,
                ),
            )
        tree_style = ttk.Style(tree)
        font_name = tree_style.lookup("Treeview", "font") or "TkDefaultFont"
        mapping_font = tkfont.Font(root=tree, font=font_name)
        mapping_width = max(
            (mapping_font.measure(status) + 32 for status in mapping_statuses),
            default=0,
        )
        tree.column(
            "mapping",
            width=max(1000, mapping_width),
            stretch=False,
        )

    def _control_hierarchy_label(self, control: BaseWrapper) -> str:
        names = []
        current = control
        target_handle = (
            self._target_window.handle
            if self._target_window is not None
            else None
        )
        visited = set()
        hierarchy_error = ""
        for _ in range(8):
            try:
                handle = current.handle
                if handle in visited:
                    break
                visited.add(handle)
                info = current.element_info
                label = (
                    info.name
                    or info.automation_id
                    or info.control_type
                    or ""
                )
                if label:
                    names.append(label)
                if target_handle is not None and handle == target_handle:
                    break
                parent = current.parent()
                if parent is None:
                    break
                current = parent
            except Exception as error:
                hierarchy_error = "{}: {}".format(
                    type(error).__name__, error
                )
                break
        hierarchy = " > ".join(reversed(names)) or "(unnamed UIA control)"
        if hierarchy_error:
            hierarchy += " [parent lookup failed: {}]".format(
                hierarchy_error
            )
        return hierarchy

    def _set_requirement_status(self, text: str) -> None:
        if self._requirement_status is not None:
            self._requirement_status.configure(text=text)

    def _generate_requirement_script(self) -> None:
        process = self._draft_run_process
        if process is not None and process.poll() is None:
            messagebox.showinfo(
                "Draft run is active",
                "Wait for the current draft run to finish before generating "
                "another script.",
            )
            return
        if not self._requirement_actions:
            messagebox.showinfo(
                "No requirement steps",
                "Parse a requirement file before generating script steps.",
            )
            return
        if self.script_editor.get("1.0", "end-1c").strip():
            messagebox.showinfo(
                "Script Builder is not empty",
                "Clear or save the current script before importing a "
                "requirement flow.",
            )
            return
        target_window = self._target_window
        if target_window is None:
            messagebox.showinfo(
                "Inspect the application",
                "Select and inspect the target application before generating "
                "script steps.",
            )
            return
        window_title = target_window.window_text().strip()
        if not window_title:
            messagebox.showerror(
                "Cannot create script",
                "The selected application window has no title.",
            )
            return

        open_steps = [
            index
            for index, action in enumerate(self._requirement_actions)
            if action.action == "Open application"
        ]
        if open_steps and (len(open_steps) != 1 or open_steps[0] != 0):
            messagebox.showerror(
                "Application launch must be first",
                "The application launch step must appear once and be the "
                "first requirement step.",
            )
            return

        unresolved = []
        for index, action in enumerate(self._requirement_actions):
            if action.issue:
                unresolved.append(
                    "Line {}: {}".format(action.line_number, action.issue)
                )
            elif (
                action.action not in ("Open application",)
                and not (
                    action.action == "Scroll"
                    and action.target == "cursor"
                )
                and index not in self._requirement_mappings
            ):
                unresolved.append(
                    "Line {}: map {!r} to an Inspector control.".format(
                        action.line_number, action.display_target
                    )
                )
            if action.action == "Open application" and action.value:
                if not Path(action.value).is_file():
                    unresolved.append(
                        "Line {}: application file does not exist: {}".format(
                            action.line_number, action.value
                        )
                    )
        if unresolved:
            messagebox.showerror(
                "Requirement flow is incomplete",
                "Resolve these items before generating:\n\n{}".format(
                    "\n".join(unresolved)
                ),
            )
            return

        risky_actions = [
            action
            for action in self._requirement_actions
            if action.destructive
        ]
        if risky_actions:
            risky_steps = "\n".join(
                "Line {}: {} {}".format(
                    action.line_number, action.action, action.target
                )
                for action in risky_actions
            )
            if not messagebox.askyesno(
                "Confirm data-changing steps",
                "This flow includes actions that may change or delete "
                "application data:\n\n{}\n\nInclude these steps?".format(
                    risky_steps
                ),
            ):
                return

        generated_steps = []
        env_values = {}
        sensitive_keys = set()
        step_number = 1
        try:
            for index, action in enumerate(self._requirement_actions):
                if action.action == "Open application":
                    generated_steps.append(
                        build_script_application_step(
                            step_number,
                            action.action,
                            action.value,
                            window_title,
                        )
                    )
                elif (
                    action.action == "Scroll"
                    and index not in self._requirement_mappings
                ):
                    generated_steps.append(
                        build_script_application_step(
                            step_number,
                            action.action,
                            action.value,
                            window_title,
                        )
                    )
                else:
                    test_data_key = None
                    placeholder_data = _is_test_data_placeholder(
                        action.value
                    )
                    protected_data = action.value.startswith("dpapi:v1:")
                    if (
                        action.action == "Type"
                        or (
                            action.action in ("Select", "Verify text")
                            and (placeholder_data or protected_data)
                        )
                    ):
                        test_data_key = (
                            "DESKTOP_TEST_DATA_{}_STEP_{}".format(
                                self._script_data_prefix, step_number
                            )
                        )
                    script_value = action.value
                    if (
                        action.action in ("Type", "Select", "Verify text")
                        and protected_data
                    ):
                        try:
                            script_value = unprotect_test_data(action.value)
                        except (OSError, ValueError) as error:
                            messagebox.showerror(
                                "Could not decrypt test data",
                                "Line {}: {}".format(
                                    action.line_number, error
                                ),
                            )
                            return
                    generated_steps.append(
                        build_script_step(
                            self._requirement_mappings[index],
                            step_number,
                            action.action,
                            script_value,
                            test_data_key=test_data_key,
                            target_window=target_window,
                            sensitive=action.sensitive,
                            prompt_if_missing=placeholder_data,
                        )
                    )
                    if test_data_key is not None:
                        if not placeholder_data:
                            env_values[test_data_key] = script_value
                        if action.sensitive:
                            sensitive_keys.add(test_data_key)
                step_number += 1
        except ValueError as error:
            messagebox.showerror(
                "Could not generate script steps", str(error)
            )
            return

        header = build_script_header(
            window_title,
            connect_to_window=not bool(open_steps),
        )
        self.script_editor.insert(
            "end", header + "\n" + "\n".join(generated_steps) + "\n"
        )
        self._script_target_title = window_title
        self._script_env_values.update(env_values)
        self._script_sensitive_keys.update(sensitive_keys)
        self.script_editor.see("end")
        self._close_requirement_importer()
        messagebox.showinfo(
            "Requirement flow generated",
            "Added {} ordered steps to Script Builder. Review the generated "
            "Python, then use Run Draft to test the flow in headed mode."
            .format(len(generated_steps)),
        )

    def _run_script_draft(self) -> None:
        if (
            self._draft_run_process is not None
            and self._draft_run_process.poll() is None
        ):
            return

        script = self.script_editor.get("1.0", "end-1c")
        if not script.strip():
            messagebox.showinfo(
                "Nothing to run", "Add a script step before running a draft."
            )
            return
        try:
            compile(script, "<script-builder-draft>", "exec")
        except SyntaxError as error:
            messagebox.showerror(
                "Invalid draft script",
                "Fix the Python syntax error on line {}:\n{}".format(
                    error.lineno, error.msg
                ),
            )
            return
        if not messagebox.askyesno(
            "Run current draft",
            "This executes the current Python script from the beginning "
            "against the live desktop. It is not a simulation and may change "
            "application data. Continue?",
        ):
            return

        run_directory = (
            TEST_CASES_DIRECTORY
            / ".script_builder_runs"
            / uuid.uuid4().hex
        )
        script_path = run_directory / "draft.py"
        log_path = run_directory / "run.log"
        try:
            run_directory.mkdir(parents=True, exist_ok=False)
            with script_path.open(
                "w", encoding="utf-8", newline="\n"
            ) as script_file:
                script_file.write(script.rstrip() + "\n")
            run_environment = os.environ.copy()
            run_environment.update(self._script_env_values)
            run_environment["PYTHONIOENCODING"] = "utf-8"
            with log_path.open("w", encoding="utf-8", newline="\n") as log_file:
                process = subprocess.Popen(
                    _draft_command(script_path, log_path),
                    cwd=str(run_directory),
                    env=run_environment,
                    stdout=log_file,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
        except OSError as error:
            cleanup_errors = []
            for temporary_path in (script_path, log_path):
                try:
                    temporary_path.unlink()
                except FileNotFoundError:
                    pass
                except OSError as cleanup_error:
                    cleanup_errors.append(str(cleanup_error))
            detail = ""
            if cleanup_errors:
                detail = "\nDraft cleanup failed: {}".format(
                    "; ".join(cleanup_errors)
                )
            messagebox.showerror(
                "Could not run draft", "{}{}".format(error, detail)
            )
            return

        self._draft_run_process = process
        self._draft_run_script_path = script_path
        self._draft_run_log_path = log_path
        self._draft_run_stopping = False
        for button in (
            self.add_script_button,
            self.script_capture_button,
            self.import_requirement_button,
            self.run_draft_button,
            self.save_script_button,
            self.clear_script_button,
        ):
            button.configure(state=tk.DISABLED)
        self.script_editor.configure(state=tk.DISABLED)
        self.stop_draft_button.configure(state=tk.NORMAL)
        self.draft_run_status.configure(
            text="Running all current steps from the beginning..."
        )
        self._draft_run_after = self.root.after(
            200, self._poll_script_draft
        )

    def _poll_script_draft(self) -> None:
        self._draft_run_after = None
        process = self._draft_run_process
        if process is None:
            return
        if process.poll() is None:
            self._draft_run_after = self.root.after(
                200, self._poll_script_draft
            )
            return
        self._finish_script_draft()

    def _finish_script_draft(self) -> None:
        process = self._draft_run_process
        log_path = self._draft_run_log_path
        script_path = self._draft_run_script_path
        if process is None or log_path is None:
            return

        try:
            run_output = log_path.read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError as error:
            run_output = ""
            log_read_error = " Could not read the run log: {}".format(error)
        else:
            log_read_error = ""

        report_match = re.search(
            r"^HTML execution report: (.+)$", run_output, re.MULTILINE
        )
        report_path = report_match.group(1).strip() if report_match else ""
        if self._draft_run_stopping:
            status = (
                "Draft run stopped. Its report may be incomplete, and any "
                "application it opened may still be running."
            )
        elif process.returncode == 0:
            status = "Draft run passed."
        else:
            status = "Draft run failed (exit code {}).".format(
                process.returncode
            )
        if report_path:
            status += " Report: {}".format(report_path)
        else:
            status += " Run log: {}".format(log_path)
        status += log_read_error

        if script_path is not None:
            try:
                script_path.unlink()
            except FileNotFoundError:
                pass
            except OSError as error:
                status += " Could not remove temporary script: {}".format(
                    error
                )

        self._draft_run_process = None
        self._draft_run_script_path = None
        self._draft_run_log_path = None
        self._draft_run_stopping = False
        self.script_editor.configure(state=tk.NORMAL)
        self.stop_draft_button.configure(state=tk.DISABLED)
        for button in (
            self.add_script_button,
            self.script_capture_button,
            self.import_requirement_button,
            self.run_draft_button,
            self.save_script_button,
            self.clear_script_button,
        ):
            button.configure(state=tk.NORMAL)
        self.script_capture_button.configure(
            state=(
                tk.NORMAL
                if self._target_window is not None
                else tk.DISABLED
            )
        )
        self.draft_run_status.configure(text=status)

    def _stop_script_draft(self) -> None:
        process = self._draft_run_process
        if process is None or process.poll() is not None:
            return
        if not messagebox.askyesno(
            "Stop draft run",
            "Terminate the running script? It may not produce a report, "
            "and any application it opened may remain running.",
        ):
            return
        try:
            process.terminate()
        except OSError as error:
            if process.poll() is None:
                messagebox.showerror("Could not stop draft run", str(error))
                return
            return
        self._draft_run_stopping = True
        self.draft_run_status.configure(text="Stopping the draft script...")

    def _on_close(self) -> None:
        process = self._draft_run_process
        if process is not None and process.poll() is None:
            messagebox.showinfo(
                "Draft run is active",
                "Wait for the draft run to finish or stop it before closing "
                "the Inspector.",
            )
            return
        if process is not None:
            self._finish_script_draft()
        if self._interaction_recorder is not None:
            try:
                self._interaction_recorder.stop()
            except OSError as error:
                messagebox.showerror("Could not stop capture", str(error))
                return
        if self._capture_poll_after is not None:
            self.root.after_cancel(self._capture_poll_after)
            self._capture_poll_after = None
        toolbar = self._capture_toolbar
        self._capture_toolbar = None
        if toolbar is not None and toolbar.winfo_exists():
            toolbar.destroy()
        highlight = self._capture_highlight_window
        self._capture_highlight_window = None
        self._capture_highlight_canvas = None
        if highlight is not None and highlight.winfo_exists():
            highlight.destroy()
        preview = self._capture_preview_window
        self._capture_preview_window = None
        self._capture_preview_label = None
        if preview is not None and preview.winfo_exists():
            preview.destroy()
        self.root.destroy()

    def _save_script(self) -> None:
        script = self.script_editor.get("1.0", "end-1c")
        if not script.strip():
            messagebox.showinfo(
                "Nothing to save", "Add a step or enter script code first."
            )
            return

        TEST_CASES_DIRECTORY.mkdir(parents=True, exist_ok=True)
        selected_path = filedialog.asksaveasfilename(
            title="Choose script name (folder created under Test Cases)",
            defaultextension=".py",
            initialdir=str(TEST_CASES_DIRECTORY),
            initialfile="Automation_Element_Identifier.py",
            confirmoverwrite=False,
            filetypes=(("Python files", "*.py"),),
        )
        if not selected_path:
            return
        script_name = Path(selected_path).name
        if not script_name:
            messagebox.showerror(
                "Invalid script name", "Choose a name for the Python script."
            )
            return
        if not script_name.lower().endswith(".py"):
            script_name = "{}.py".format(Path(script_name).stem)
        case_name = Path(script_name).stem
        if case_name in ("", ".", ".."):
            messagebox.showerror(
                "Invalid script name", "Choose a valid Python script name."
            )
            return

        case_directory = TEST_CASES_DIRECTORY / case_name
        script_path = case_directory / script_name
        if script_path.exists() and not messagebox.askyesno(
            "Confirm overwrite",
            "The selected file already exists. Replace it?",
        ):
            return

        case_directory.mkdir(parents=True, exist_ok=True)
        env_path = case_directory / ".env"
        vault_path = case_directory / ".test_data.vault"
        sensitive_keys = getattr(self, "_script_sensitive_keys", set())
        safe_values = {
            key: value
            for key, value in self._script_env_values.items()
            if key not in sensitive_keys
        }
        protected_values = {
            key: value
            for key, value in self._script_env_values.items()
            if key in sensitive_keys
        }
        try:
            if safe_values:
                write_test_data_env(env_path, safe_values)
            if sensitive_keys or vault_path.exists():
                write_protected_test_data(vault_path, protected_values)
            with open(
                script_path, "w", encoding="utf-8", newline="\n"
            ) as script_file:
                script_file.write(script.rstrip() + "\n")
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not save script", str(error)
            )
            return
        saved_message = "Saved automation script to:\n{}".format(script_path)
        if safe_values:
            saved_message += "\n\nTest data saved to:\n{}".format(
                env_path
            )
        if protected_values:
            saved_message += (
                "\n\nSensitive test data was encrypted with Windows DPAPI "
                "in:\n{}".format(vault_path)
            )
        elif sensitive_keys:
            saved_message += (
                "\n\nNo sensitive value was supplied; the script prompts "
                "securely when run."
            )
        messagebox.showinfo(
            "Script saved", saved_message
        )

    def _clear_script(self) -> None:
        script = self.script_editor.get("1.0", "end-1c")
        if script.strip() and not messagebox.askyesno(
            "Clear script", "Discard the script currently in the editor?"
        ):
            return
        self.script_editor.delete("1.0", tk.END)
        self._script_target_title = None
        self._script_env_values.clear()
        self._script_sensitive_keys.clear()
        self._script_data_prefix = uuid.uuid4().hex[:8].upper()

    def _show_control_details(
        self, control: BaseWrapper, focus_target: bool = True
    ) -> None:
        if focus_target:
            self._highlight_control(control)
        else:
            cast(UIAWrapper, control).draw_outline(
                colour=YELLOW_OUTLINE,
                thickness=3,  # type: ignore[arg-type]
            )
        self._set_text(
            self.properties_text, self._format_properties(control)
        )
        if self._target_window is not None:
            snippet_control = (
                None
                if control.handle == self._target_window.handle
                else control
            )
            self._set_text(
                self.snippet_text,
                build_code_snippet(self._target_window, snippet_control),
            )

    def _highlight_control(self, control: BaseWrapper) -> None:
        self._cancel_focus_return()
        if self._target_window is not None:
            target_window = cast(UIAWrapper, self._target_window)
            target_window.restore()
            target_window.set_focus()
        control_wrapper = cast(UIAWrapper, control)
        # pywinauto accepts Win32 COLORREF integers despite its narrower hint.
        control_wrapper.draw_outline(
            colour=YELLOW_OUTLINE, thickness=3  # type: ignore[arg-type]
        )
        self._preview_return_after = self.root.after(
            HIGHLIGHT_PREVIEW_MS, self._return_focus_to_inspector
        )

    def _cancel_focus_return(self) -> None:
        if self._preview_return_after is not None:
            self.root.after_cancel(self._preview_return_after)
            self._preview_return_after = None

    def _return_focus_to_inspector(self) -> None:
        self._preview_return_after = None
        self.root.lift()
        self.root.focus_force()

    @staticmethod
    def _format_properties(control: BaseWrapper) -> str:
        info = control.element_info
        properties = (
            ("Name", info.name),
            ("Control type", info.control_type),
            ("Automation ID", info.automation_id),
            ("Class name", info.class_name),
            ("Framework", info.framework_id),
            ("Process ID", info.process_id),
            ("Native handle", hex(info.handle) if info.handle else ""),
            ("Rectangle", info.rectangle),
            ("Enabled", info.enabled),
            ("Visible", info.visible),
        )
        return "\n".join(
            "{}: {}".format(label, value) for label, value in properties
        )

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        widget.configure(state=tk.DISABLED)

    @staticmethod
    def _report_callback_exception(
        exception_type: Type[BaseException],
        exception: BaseException,
        traceback: Optional[TracebackType],
    ) -> None:
        location = ""
        if traceback is not None:
            location = "\n{}:{}".format(
                traceback.tb_frame.f_code.co_filename,
                traceback.tb_lineno,
            )
        messagebox.showerror(
            "Inspector error",
            "{}: {}{}".format(exception_type.__name__, exception, location),
        )


def main() -> None:
    if (
        getattr(sys, "frozen", False)
        and len(sys.argv) == 4
        and sys.argv[1] == "--run-draft"
    ):
        import runpy

        script_path = Path(sys.argv[2]).resolve()
        log_path = Path(sys.argv[3]).resolve()
        sys.argv = [str(script_path)]
        with log_path.open(
            "a", encoding="utf-8", errors="replace", buffering=1
        ) as log_file:
            sys.stdout = log_file
            sys.stderr = log_file
            runpy.run_path(str(script_path), run_name="__main__")
        return

    root = tk.Tk()
    ElementInspector(root)
    root.mainloop()


if __name__ == "__main__":
    main()
