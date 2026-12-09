"""Open Notepad from Start, type a sample message, and verify the result."""

from time import monotonic, sleep

from pywinauto import Desktop, keyboard


# Change this value when you want the automation to type different text.
MESSAGE = "This notepad is automated by DA-Desktop automation tool...!"


def run_notepad_automation(timeout: int = 20) -> None:
    """Open Notepad from Start, type MESSAGE, and verify the document text.

    Args:
        timeout: Maximum seconds to wait for the newly opened Notepad window.
    """
    # UIA (User Interface Automation) lets pywinauto find Windows and controls
    # by their accessible properties.
    desktop = Desktop(backend="uia")

    # Remember windows that were already open. Later we can select the Notepad
    # window created by this run instead of typing into an existing document.
    existing_notepad_handles = {
        window.handle
        for window in desktop.windows()
        if window.class_name() == "Notepad"
    }

    # Step 1: use the same Windows Start search flow a person would use.
    print("[1/3] Opening Start and searching for Notepad...", flush=True)
    keyboard.send_keys("{VK_LWIN}")
    sleep(0.5)
    keyboard.send_keys("notepad", with_spaces=True, pause=0.1)
    keyboard.send_keys("{ENTER}")

    # Step 2: wait for a new, visible Notepad window. The deadline prevents an
    # endless wait if Start search or Notepad launch does not succeed.
    print("[2/3] Waiting for the Notepad window...", flush=True)
    deadline = monotonic() + timeout
    while True:
        new_notepad_windows = [
            window
            for window in desktop.windows()
            if window.class_name() == "Notepad"
            and window.handle not in existing_notepad_handles
            and window.is_visible()
        ]
        if len(new_notepad_windows) == 1:
            notepad = new_notepad_windows[0]
            break
        if len(new_notepad_windows) > 1:
            raise RuntimeError(
                "More than one new Notepad window appeared; refusing to type "
                "into an ambiguous window."
            )
        if monotonic() >= deadline:
            raise TimeoutError(
                "No new Notepad window appeared. Check that Notepad launched "
                "from Start-menu search."
            )
        sleep(0.5)

    # Find the editable document control inside the Notepad window. Stop if the
    # UI exposes zero or multiple document controls rather than guessing.
    editors = notepad.descendants(control_type="Document")
    if len(editors) != 1:
        raise RuntimeError(
            f"Expected one Notepad document control, found {len(editors)}."
        )
    editor = editors[0]
    editor.set_focus()
    sleep(0.3)

    # Step 3: send the message to the focused document. A small delay between
    # keystrokes helps prevent characters from being dropped.
    print("[3/3] Notepad is open and focused. Typing the sample text...", flush=True)
    keyboard.send_keys(MESSAGE, with_spaces=True, pause=0.1)

    # Read the document back so the script reports success only if every
    # character matches the requested message.
    actual_text = editor.element_info.rich_text
    if actual_text != MESSAGE:
        raise RuntimeError(
            "Notepad text verification failed. "
            f"Expected {MESSAGE!r}, but found {actual_text!r}."
        )

    print("Done. Verified the exact sample text in Notepad.", flush=True)


# This guard means importing the file won't launch Notepad; the function runs
# automatically only when this file is started as a script.
if __name__ == "__main__":
    run_notepad_automation()
