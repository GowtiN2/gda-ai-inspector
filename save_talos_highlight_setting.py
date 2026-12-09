"""Enable TALOS Utility's execution highlighting setting and save it."""

from time import monotonic, sleep
from typing import Tuple

import win32gui
from pywinauto import Desktop, keyboard


START_SEARCH_TEXT = "TALOS Utility"
WINDOW_TITLE = "ATOP TALOS Utility"
WINDOW_CLASS = "SunAwtFrame"

# Locations are relative to the Talos window's client area, based on the
# provided Settings-screen layout. Ratios allow for ordinary window resizing.
SETTINGS_TAB = (0.088, 0.015)
HIGHLIGHT_CHECKBOX = (0.099, 0.332)
SAVE_BUTTON = (0.144, 0.673)


def _find_talos_window(desktop: Desktop):
    """Return the one visible TALOS Utility window, if it is already open."""
    windows = [
        window
        for window in desktop.windows()
        if window.window_text() == WINDOW_TITLE
        and window.class_name() == WINDOW_CLASS
        and window.is_visible()
    ]
    if len(windows) > 1:
        raise RuntimeError(
            f"Found {len(windows)} visible TALOS Utility windows; "
            "cannot choose one safely."
        )
    return windows[0] if windows else None


def _get_talos_window(desktop: Desktop, timeout: int):
    """Find Talos or launch it with Windows Start search."""
    talos_window = _find_talos_window(desktop)
    if talos_window is not None:
        return talos_window

    print("[1/5] Opening Start and searching for TALOS Utility...", flush=True)
    keyboard.send_keys("{VK_LWIN}")
    sleep(0.5)
    keyboard.send_keys(START_SEARCH_TEXT, with_spaces=True, pause=0.1)
    keyboard.send_keys("{ENTER}")

    deadline = monotonic() + timeout
    while monotonic() < deadline:
        talos_window = _find_talos_window(desktop)
        if talos_window is not None:
            return talos_window
        sleep(0.5)
    raise TimeoutError(
        "TALOS Utility did not appear. Confirm it is installed and available "
        "in Windows Start search."
    )


def _client_point(window, ratio: Tuple[float, float]) -> Tuple[int, int]:
    """Convert a window-relative ratio to a point inside its client area."""
    left, top, right, bottom = win32gui.GetClientRect(window.handle)
    return (
        round((right - left) * ratio[0]),
        round((bottom - top) * ratio[1]),
    )


def _click_client_point(window, ratio: Tuple[float, float]) -> None:
    """Click a client-area point using its absolute screen coordinates."""
    client_point = _client_point(window, ratio)
    screen_point = win32gui.ClientToScreen(window.handle, client_point)
    window.click_input(coords=screen_point, absolute=True)


def _is_checkbox_checked(window) -> bool:
    """Read the checkbox's blue checked-state fill from the desktop pixels."""
    window.set_focus()
    sleep(0.2)
    center_x, center_y = _client_point(window, HIGHLIGHT_CHECKBOX)
    sample_x = center_x - max(2, round(_client_point(window, (0.003, 0))[0]))
    sample_y = center_y - max(2, round(_client_point(window, (0, 0.004))[1]))
    screen_x, screen_y = win32gui.ClientToScreen(
        window.handle, (sample_x, sample_y)
    )

    device_context = win32gui.GetDC(0)
    try:
        color = win32gui.GetPixel(device_context, screen_x, screen_y)
    finally:
        win32gui.ReleaseDC(0, device_context)

    red = color & 0xFF
    green = (color >> 8) & 0xFF
    blue = (color >> 16) & 0xFF
    if blue > red + 20 and blue > green + 5:
        return True
    if max(red, green, blue) > 220 and max(red, green, blue) - min(
        red, green, blue
    ) < 20:
        return False
    raise RuntimeError(
        "Could not determine whether the Highlight during execution "
        f"checkbox is checked (sampled RGB: {red}, {green}, {blue}). "
        "Check that the Settings screen is visible and matches the documented "
        "layout before retrying."
    )


def _visible_talos_dialogs(desktop: Desktop, process_id: int):
    """Return visible Java dialogs owned by the Talos process."""
    return [
        window
        for window in desktop.windows()
        if window.class_name() == "SunAwtDialog"
        and window.process_id() == process_id
        and window.is_visible()
    ]


def _dismiss_existing_success_dialog(desktop: Desktop, talos_window) -> None:
    """Dismiss a prior Talos Success dialog before starting a new save."""
    dialogs = _visible_talos_dialogs(desktop, talos_window.process_id())
    if not dialogs:
        return
    if len(dialogs) != 1 or dialogs[0].window_text() != "Success":
        titles = [window.window_text() for window in dialogs]
        raise RuntimeError(
            f"Talos has an unexpected open dialog: {titles!r}. "
            "Resolve it before running this automation."
        )

    dialogs[0].set_focus()
    keyboard.send_keys("{ENTER}")
    deadline = monotonic() + 5
    while monotonic() < deadline:
        if not _visible_talos_dialogs(desktop, talos_window.process_id()):
            return
        sleep(0.1)
    raise TimeoutError("The previous Talos Success dialog did not close.")


def _wait_for_success_dialog(desktop: Desktop, process_id: int, timeout: int):
    """Wait for Talos's Java save-confirmation dialog to appear."""
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        dialogs = _visible_talos_dialogs(desktop, process_id)
        success_dialogs = [
            window for window in dialogs if window.window_text() == "Success"
        ]
        if len(success_dialogs) == 1:
            return success_dialogs[0]
        if len(success_dialogs) > 1:
            raise RuntimeError(
                "More than one Success dialog appeared; cannot verify "
                "which save operation it belongs to."
            )
        if dialogs:
            titles = [window.window_text() for window in dialogs]
            raise RuntimeError(
                f"Talos displayed an unexpected dialog: {titles!r}."
            )
        sleep(0.25)
    raise TimeoutError(
        "The Talos Success dialog did not appear after clicking Save."
    )


def _accept_success_dialog(desktop: Desktop, talos_window, timeout: int) -> None:
    """Press Enter on Talos's default OK button and verify the dialog closes."""
    success_dialog = _wait_for_success_dialog(
        desktop, talos_window.process_id(), timeout
    )
    success_dialog.set_focus()
    print(
        "[5/5] Success dialog detected. Accepting its default OK button...",
        flush=True,
    )
    keyboard.send_keys("{ENTER}")

    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if not _visible_talos_dialogs(desktop, talos_window.process_id()):
            print(
                "Done. TALOS Utility saved the setting and the confirmation "
                "dialog was closed.",
                flush=True,
            )
            return
        sleep(0.1)
    raise TimeoutError("The Talos Success dialog did not close after Enter.")


def save_talos_highlight_setting(timeout: int = 30) -> None:
    """Enable highlighting during execution and click the Talos Save button."""
    desktop = Desktop(backend="uia")
    talos_window = _get_talos_window(desktop, timeout)
    _dismiss_existing_success_dialog(desktop, talos_window)
    talos_window.set_focus()
    sleep(0.3)

    print("[2/5] Opening the Settings tab...", flush=True)
    _click_client_point(talos_window, SETTINGS_TAB)
    sleep(0.3)

    print("[3/5] Checking Highlight during execution...", flush=True)
    if not _is_checkbox_checked(talos_window):
        _click_client_point(talos_window, HIGHLIGHT_CHECKBOX)
        sleep(0.3)
        if not _is_checkbox_checked(talos_window):
            raise RuntimeError(
                "The Highlight during execution checkbox did not appear "
                "checked after clicking it."
            )
    else:
        print("Highlight during execution is already enabled.", flush=True)

    print("[4/5] Clicking Save...", flush=True)
    _click_client_point(talos_window, SAVE_BUTTON)
    _accept_success_dialog(desktop, talos_window, timeout)


if __name__ == "__main__":
    save_talos_highlight_setting()
