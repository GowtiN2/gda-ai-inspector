# DA Desktop Automation - pywinauto starter

This folder contains a first desktop automation example. It opens Notepad from
the Windows Start menu and types:

> This notepad is automated by DA-Desktop automation tool...!

For the end-to-end workflow covering test authoring with the Desktop Element
Inspector, manual execution, reporting, and failure triage, see
[Framework and Inspector Flow](FRAMEWORK_AND_INSPECTOR_FLOW.md).

For requirement-to-script generation with GDA IntelliGen, see the
[GDA IntelliGen guide](Element%20Inspector/GDA_INTELLIGEN_README.md).

For private source repository and Windows executable build guidance, see
[Distribution](DISTRIBUTION.md).

## V-1.2 — Script Builder GDA Capture

This version adds target-application GDA Capture to Script Builder. It records
UI actions as ordered, editable pywinauto steps, prompts for test data without
reading typed values from the application, and protects sensitive values using
the existing secure test-data workflow. IntelliGen also supports bulk
selection and deletion of proposed flow steps. See the
[action reference](Element%20Inspector/ACTIONS_REFERENCE.md) for capture and
test-data details.

## What is pywinauto?

`pywinauto` is a Python library for controlling Windows desktop applications.
It can find application windows and controls, click or focus them, and send
keyboard input. This example uses the **UI Automation (UIA)** backend to find
the Notepad window.

## What the script does

The script performs these three visible phases:

1. Press the Windows key, search for Notepad, and launch it.
2. Find the new Notepad window and its document area.
3. Focus the document, type the sample message, and verify the resulting text.

## Walkthrough of the Python script

Open `run_notepad_automation.py` while following this walkthrough:

1. **Imports**: `Desktop` and `keyboard` come from pywinauto. `Desktop` looks
   for Windows and controls; `keyboard.send_keys(...)` sends key presses.
   `sleep` adds a short pause for the Start menu and Notepad to respond.
   `monotonic` measures the timeout without being affected by changes to the
   computer's clock.
2. **`MESSAGE`**: this constant holds the exact text to type. Change it to
   change what Notepad receives.
3. **`run_notepad_automation(timeout=20)`**: this function contains the
   automation. The `timeout` argument controls how long it waits for Notepad.
4. **Connect to the desktop**: `Desktop(backend="uia")` chooses pywinauto's
   UI Automation backend, which can inspect accessible Windows controls.
5. **Remember existing Notepad windows**: the script records their window
   handles before opening Start. A handle is an identifier for a window. This
   lets the script distinguish the new Notepad window from documents that were
   already open.
6. **Search from Start**: `{VK_LWIN}` presses the Windows key, the text
   `notepad` is typed, and `{ENTER}` launches the search result. The short
   pauses help Windows process the input in order.
7. **Wait for the new window**: the loop looks for one visible window whose
   class is `Notepad` and whose handle was not in the earlier list. It checks
   every half-second and stops at the timeout. It raises an error if no new
   window appears or if more than one candidate appears, rather than typing
   into an uncertain window.
8. **Find the document area**: `descendants(control_type="Document")` searches
   inside that Notepad window for its editable document control. The script
   requires exactly one match, then focuses it so the text goes to the editor.
9. **Type the message**: `keyboard.send_keys(MESSAGE, with_spaces=True, ...)`
   sends the exact message to the focused editor. `with_spaces=True` includes
   spaces in the input; `pause=0.1` slows the key sequence to reduce dropped
   characters.
10. **Verify the result**: `editor.element_info.rich_text` reads the document
    text back. The script compares it with `MESSAGE` and raises an error if
    even one character differs. It prints success only after they match.
11. **Script entry point**: the `if __name__ == "__main__":` block runs the
    function when you execute this file. It prevents Notepad from opening if
    another Python file imports this script.

## Requirements

- Windows 10 or Windows 11
- Python 3.8 or newer
- An interactive Windows desktop session (the screen must be unlocked)

## Setup

Open PowerShell in this `PyWinAuto` folder and run:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell prevents activating the virtual environment, you can skip
activation and install/run using the environment's Python directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run the example

With the virtual environment activated:

```powershell
python run_notepad_automation.py
```

Or without activating it:

```powershell
.\.venv\Scripts\python.exe run_notepad_automation.py
```

Notepad should open and display the message. Keep the desktop unlocked while
the script runs, and avoid using the keyboard or mouse until the automation
finishes because it interacts with the active desktop.

## A few pywinauto terms

- **`keyboard.send_keys(...)`** sends keyboard input, such as the Windows key
  or Enter.
- **`Desktop(backend="uia")`** lets the script inspect windows using Windows
  UI Automation.
- **`class_name()`** identifies the actual Notepad window, rather than matching
  any window title containing the word "Notepad".
- **`descendants(control_type="Document")`** finds Notepad's editable document
  area.
- **`set_focus()` and `keyboard.send_keys(...)`** focus the document and type
  the sample text. The script reads the document back to verify the exact
  result.

The dependency is listed in `requirements.txt`; recreate the virtual
environment and install that file when setting up this example on another
machine.

## TALOS Utility: enable execution highlighting

Run the complete workflow from this folder:

```powershell
python open_talos_utility.py
```

The script opens TALOS Utility from Start if it is not already running, selects
Settings, enables **Highlight during execution** if it is unchecked, clicks
Save, then accepts the Success dialog's default **OK** button.

On the current machine, pywinauto can identify the Java application window but
does not expose its settings controls through UI Automation or the Win32
backend. The automation uses checked, screenshot-calibrated window coordinates
instead.

You can also run the settings workflow directly:

```powershell
python save_talos_highlight_setting.py
```

The TALOS controls are Java controls that pywinauto cannot inspect on this
machine. The script uses positions relative to the application window,
calibrated from the supplied Settings screenshot. It checks the checkbox's
visible blue fill before and after clicking, so rerunning the workflow does
not toggle the setting back off. If the window layout or scaling changes
enough that the checkbox cannot be identified, it stops with an error instead
of blindly clicking.

The Java confirmation dialog exposes its title (`Success`) but not its message
text to pywinauto. The script waits for that dialog, then presses Enter to
accept its default **OK** button. The displayed message has been visually
confirmed as **Settings saved correctly**.

## Invoiso customer-creation script

Each test case has its own folder containing its script and data files:

```text
Test Cases/
└── Customer Creation/
    ├── Customer_Creation_Invoiso.py
    ├── customer_data.csv          # Local customer data; ignored by Git
    ├── customer_data.example.csv  # Safe template
    ├── .env.example
    └── .env                 # Local only; ignored by Git
```

The customer-creation script reads `customer_name`, `phone`, and `address`
from its sibling `customer_data.csv`. Save customer-provided Excel test data
as CSV (UTF-8) and map its column names to the required headers. Keep one
non-empty data row per run. The script validates the headers and row before
connecting to Invoiso. CSV is readable and editable in Excel; use an Excel
workbook only if a workflow needs multiple worksheets or workbook-specific
features. Copy `customer_data.example.csv` to `customer_data.csv` before
entering real test data. The local data file is ignored by Git because
customer-provided datasets may contain sensitive information.

For the Invoiso password, copy `.env.example` to `.env` in the same test-case
folder and set `INVOISO_PASSWORD`. The script loads that local file without
overriding an already-set environment variable. `.env` is ignored by the
included `.gitignore`; never commit it or put secrets in the CSV or report.
If the app needs sign-in and the password is missing, the script stops with
an explicit error instead of prompting interactively.

Run the case from the `PyWinAuto` folder:

```powershell
.\.venv\Scripts\python.exe ".\Test Cases\Customer Creation\Customer_Creation_Invoiso.py"
```

It signs in when needed, creates the customer from the CSV row, verifies it,
and deletes only the row created by that run. Use it only against a test
environment where creating and deleting that record is intended. Reports are
written under `Test Cases\Customer Creation\Reports`. The previous root-level
`Customer_Creation_Invoiso.py` remains as a compatibility launcher.

