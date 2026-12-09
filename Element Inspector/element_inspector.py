"""A standalone pywinauto-based desktop UI inspector."""

import ctypes
import os
import re
import subprocess
import sys
import uuid
from itertools import count
from pathlib import Path
from types import TracebackType
from typing import Dict, List, Optional, Tuple, Type, Union, cast

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from dotenv import set_key
from PIL import Image, ImageDraw, ImageTk
from pywinauto import Desktop
from pywinauto.base_wrapper import BaseWrapper
from pywinauto.controls.uiawrapper import UIAWrapper

from html_report import build_standalone_report_support
from requirement_import import (
    RequirementAction,
    parse_requirement_text,
    requirement_match_score,
)


APPLICATION_SCRIPT_ACTIONS = (
    "Launch",
    "Open application",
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
    "Type",
    "Clear",
    "Verify object",
    "Verify text",
    "Verify visible",
    "Verify enabled",
)
EDIT_SCRIPT_ACTIONS = ("Type", "Clear")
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
    control: BaseWrapper, target_window: Optional[BaseWrapper] = None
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
        matching_controls = [
            candidate
            for candidate in target_window.descendants()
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
            raise ValueError(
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
        + f"WINDOW_TITLE = {window_title!r}\n"
        + "report = HtmlExecutionReport(__file__, aut=WINDOW_TITLE)\n"
        + "atexit.register(report.write)\n"
        + "load_dotenv(\n"
        + "    dotenv_path=Path(__file__).resolve().with_name('.env'),\n"
        + "    override=False,\n"
        + "    interpolate=False,\n"
        + ")\n"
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
        "{} = {!r}".format(expected_name, expected_text),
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
) -> str:
    """Create one locator and optional action for the script builder."""
    if action not in CONTROL_SCRIPT_ACTIONS:
        raise ValueError("Choose a supported script action.")

    info = control.element_info
    if action in EDIT_SCRIPT_ACTIONS and info.control_type != "Edit":
        raise ValueError("{} is only supported for Edit controls.".format(action))
    if action == "Verify text" and not text_value:
        raise ValueError("Enter expected text before adding this step.")

    locator_expression = _control_locator_expression(control, target_window)
    variable = "control_{}".format(step_number)
    lines = [
        "{} = {}".format(variable, locator_expression),
    ]

    if action == "Verify object":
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
            else "window_text"
        )
        lines.extend(
            [
                "{}.wait('exists', timeout=10)".format(variable),
            ]
        )
        lines.extend(
            _build_text_validation_lines(
                variable,
                text_reader,
                step_number,
                text_value,
                "UI element text",
            )
        )
    elif action in ("Verify visible", "Verify enabled"):
        lines.append("{}.wait('exists', timeout=10)".format(variable))
        property_name = "is_visible" if action == "Verify visible" else "is_enabled"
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
        lines.append("if {} is None:".format(typed_value))
        lines.append(
            "    raise RuntimeError({!r})".format(
                "Missing test data {!r}; save the generated .env file beside "
                "this script.".format(test_data_key)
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
    value = "[REDACTED]" if action == "Type" else ""
    if action == "Verify text":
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
        self._requirement_window: Optional[tk.Toplevel] = None
        self._requirement_path: Optional[tk.StringVar] = None
        self._requirement_tree: Optional[ttk.Treeview] = None
        self._requirement_candidate: Optional[tk.StringVar] = None
        self._requirement_candidate_combo: Optional[ttk.Combobox] = None
        self._requirement_status: Optional[ttk.Label] = None
        self._requirement_actions: List[RequirementAction] = []
        self._requirement_mappings: Dict[int, BaseWrapper] = {}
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
            text="Import Requirement",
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

    @staticmethod
    def _add_tree_scrollbar(
        parent: Union[ttk.Frame, ttk.LabelFrame], tree: ttk.Treeview
    ) -> None:
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 0), pady=6)
        scrollbar = ttk.Scrollbar(
            parent, orient=tk.VERTICAL, command=tree.yview
        )
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 6), pady=6)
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

    def _on_control_selected(self, event: tk.Event) -> None:
        if event.widget is not self.control_tree:
            return
        selection = self.control_tree.selection()
        if not selection:
            return
        control = self._controls_by_iid.get(selection[0])
        if control is not None:
            if self._target_window and control.handle == self._target_window.handle:
                self._cancel_pending_control_focus()
                self._set_script_action_options(APPLICATION_SCRIPT_ACTIONS)
            else:
                actions = CONTROL_SCRIPT_ACTIONS
                if control.element_info.control_type != "Edit":
                    actions = tuple(
                        action
                        for action in CONTROL_SCRIPT_ACTIONS
                        if action not in EDIT_SCRIPT_ACTIONS
                    )
                self._set_script_action_options(actions)
                self._cancel_pending_control_focus()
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
        self.script_text_value.configure(
            state=tk.NORMAL
            if action in ("Type", "Verify text", "Open application")
            else tk.DISABLED
        )
        if action == ACTION_PLACEHOLDER:
            self.script_text_label.configure(text="Choose an action to continue")
            return
        label = {
            "Type": "Text to type",
            "Verify text": "Expected text (case-insensitive)",
            "Open application": "Application path (.exe or .lnk)",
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
        self.script_editor.see("end")

    def _open_requirement_importer(self) -> None:
        self._show_navigation_page("script")
        if (
            self._requirement_window is not None
            and self._requirement_window.winfo_exists()
        ):
            self._requirement_window.lift()
            self._requirement_window.focus_force()
            return

        importer = tk.Toplevel(self.root)
        importer.title("Import Requirement")
        importer.geometry("1050x600")
        importer.minsize(820, 460)
        importer.transient(self.root)
        importer.protocol(
            "WM_DELETE_WINDOW", self._close_requirement_importer
        )
        self._requirement_window = importer

        path_frame = ttk.Frame(importer)
        path_frame.pack(fill=tk.X, padx=10, pady=(10, 4))
        ttk.Label(path_frame, text="Local .feature or .txt file").pack(
            side=tk.LEFT, padx=(0, 8)
        )
        self._requirement_path = tk.StringVar()
        ttk.Entry(
            path_frame, textvariable=self._requirement_path
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(
            path_frame,
            text="Browse...",
            command=self._browse_requirement_file,
            style="Secondary.TButton",
        ).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(
            path_frame,
            text="Parse",
            command=self._parse_requirement_file,
            style="Utility.TButton",
        ).pack(side=tk.LEFT, padx=(8, 0))

        ttk.Label(
            importer,
            text=(
                "Local rule-based import supports Gherkin steps and "
                "action-per-line text. It matches accessible UIA controls; "
                "confirm ambiguous suggestions. Refresh the Inspector after "
                "page changes. Type values are kept out of the generated "
                "Python source."
            ),
            wraplength=1000,
        ).pack(fill=tk.X, padx=10, pady=(0, 8))

        table_frame = ttk.LabelFrame(importer, text="Proposed automation flow")
        table_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)
        columns = ("line", "action", "target", "data", "mapping")
        self._requirement_tree = ttk.Treeview(
            table_frame, columns=columns, show="headings", selectmode="browse"
        )
        for column, heading in (
            ("line", "Line"),
            ("action", "Action"),
            ("target", "Target"),
            ("data", "Test data"),
            ("mapping", "UIA mapping / review"),
        ):
            self._requirement_tree.heading(column, text=heading)
        self._requirement_tree.column("line", width=50, stretch=False)
        self._requirement_tree.column("action", width=125, stretch=False)
        self._requirement_tree.column("target", width=185, stretch=True)
        self._requirement_tree.column("data", width=170, stretch=True)
        self._requirement_tree.column("mapping", width=360, stretch=True)
        self._add_tree_scrollbar(table_frame, self._requirement_tree)
        self._requirement_tree.bind(
            "<<TreeviewSelect>>", self._on_requirement_selected
        )

        suggestion_frame = ttk.Frame(importer)
        suggestion_frame.pack(fill=tk.X, padx=10, pady=4)
        ttk.Label(
            suggestion_frame, text="Suggested UIA control"
        ).pack(side=tk.LEFT, padx=(0, 8))
        self._requirement_candidate = tk.StringVar()
        self._requirement_candidate_combo = ttk.Combobox(
            suggestion_frame,
            textvariable=self._requirement_candidate,
            state="readonly",
            width=70,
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

        actions_frame = ttk.Frame(importer)
        actions_frame.pack(fill=tk.X, padx=10, pady=4)
        ttk.Button(
            actions_frame,
            text="Auto-match current UI",
            command=self._auto_match_requirement_controls,
            style="Utility.TButton",
        ).pack(side=tk.LEFT)
        ttk.Button(
            actions_frame,
            text="Map selected Inspector element",
            command=self._map_selected_inspector_control,
            style="Secondary.TButton",
        ).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(
            actions_frame,
            text="Generate script steps",
            command=self._generate_requirement_script,
            style="Primary.TButton",
        ).pack(side=tk.RIGHT)
        ttk.Button(
            actions_frame,
            text="Close",
            command=self._close_requirement_importer,
            style="Soft.TButton",
        ).pack(side=tk.RIGHT, padx=(0, 8))
        self._requirement_status = ttk.Label(
            importer,
            text=(
                "Choose a local requirement file. To map an item manually, "
                "select its control in the Inspector, then select the "
                "requirement row and use Map selected Inspector element."
            ),
            wraplength=1000,
        )
        self._requirement_status.pack(fill=tk.X, padx=10, pady=(4, 10))

    def _close_requirement_importer(self) -> None:
        importer = self._requirement_window
        self._requirement_window = None
        self._requirement_path = None
        self._requirement_tree = None
        self._requirement_candidate = None
        self._requirement_candidate_combo = None
        self._requirement_status = None
        self._requirement_actions.clear()
        self._requirement_mappings.clear()
        self._requirement_suggestions.clear()
        if importer is not None and importer.winfo_exists():
            importer.destroy()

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
                if action.action == "Type" and info.control_type != "Edit":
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
        selection = tree.selection()
        if not selection:
            return
        step_index = int(selection[0])
        suggestions = self._requirement_suggestions.get(step_index, [])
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
        if self._requirement_candidate_combo is not None:
            self._requirement_candidate_combo.configure(values=labels)
        if self._requirement_candidate is not None:
            self._requirement_candidate.set(labels[0] if labels else "")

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
        suggestions = self._requirement_suggestions.get(step_index, [])
        candidate_index = self._requirement_candidate_combo.current()
        if candidate_index >= len(suggestions):
            messagebox.showerror(
                "Suggestion is no longer available",
                "Auto-match the current UI again and choose a suggestion.",
            )
            return
        self._map_requirement_control(
            step_index, suggestions[candidate_index][0]
        )
        self._refresh_requirement_rows()

    def _map_selected_inspector_control(self) -> None:
        step_index = self._selected_requirement_index()
        if step_index is None:
            messagebox.showinfo(
                "Select a requirement step",
                "Select the requirement row to map first.",
            )
            return
        selection = self.control_tree.selection()
        if not selection:
            messagebox.showinfo(
                "Select an Inspector control",
                "Select the matching UI element in the main Inspector first.",
            )
            return
        control = self._controls_by_iid.get(selection[0])
        if control is None or (
            self._target_window is not None
            and control.handle == self._target_window.handle
        ):
            messagebox.showinfo(
                "Select a UI element",
                "Select a UI element rather than the application window.",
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
            action.action == "Type"
            and control.element_info.control_type != "Edit"
        ):
            messagebox.showerror(
                "Input control required",
                "Type actions must be mapped to an Edit control.",
            )
            return False
        self._requirement_mappings[step_index] = control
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
        tree.delete(*tree.get_children())
        for index, action in enumerate(self._requirement_actions):
            if action.issue:
                mapping_status = "Review requirement: {}".format(action.issue)
            elif action.action == "Open application":
                mapping_status = "Ready"
            elif index in self._requirement_mappings:
                control = self._requirement_mappings[index]
                info = control.element_info
                mapping_status = "Mapped: {} [{}]".format(
                    info.name or info.automation_id or "(unnamed)",
                    info.control_type or "unknown",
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
                else:
                    test_data_key = None
                    if action.action == "Type":
                        test_data_key = (
                            "DESKTOP_TEST_DATA_{}_STEP_{}".format(
                                self._script_data_prefix, step_number
                            )
                        )
                    generated_steps.append(
                        build_script_step(
                            self._requirement_mappings[index],
                            step_number,
                            action.action,
                            action.value,
                            test_data_key=test_data_key,
                            target_window=target_window,
                        )
                    )
                    if test_data_key is not None:
                        env_values[test_data_key] = action.value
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
            self.import_requirement_button,
            self.run_draft_button,
            self.save_script_button,
            self.clear_script_button,
        ):
            button.configure(state=tk.NORMAL)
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
        if self._script_env_values:
            write_test_data_env(env_path, self._script_env_values)
        with open(script_path, "w", encoding="utf-8", newline="\n") as script_file:
            script_file.write(script.rstrip() + "\n")
        saved_message = "Saved automation script to:\n{}".format(script_path)
        if self._script_env_values:
            saved_message += "\n\nTest data saved to:\n{}".format(
                env_path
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
