# Automation action reference

GDA AI Inspector generates Python automation scripts using pywinauto. Choose
a UIA control before adding a control action. In IntelliGen, actions and values
can also be edited in the Proposed automation flow before generating the
script.

## Application actions

| Action | Value required? | What it does |
| --- | --- | --- |
| Launch | No | Connects to the selected, already-running application window and focuses it. |
| Open application | Yes: full `.exe` or `.lnk` path | Starts the application. Add it as the first step. |
| Robot Keys | Yes: key names or key combinations | Sends keyboard input to the focused application window. |
| Scroll | Yes: `deltaX,deltaY` | Sends horizontal and/or vertical wheel input at the current cursor position. |
| Wait | Yes: duration in seconds | Pauses for the specified duration. |
| Wait for application | Yes: timeout in seconds | Waits for the application window to become ready. |
| Wait until visible / Wait until enabled | Yes: timeout in seconds | Waits for the selected application window to become visible or enabled. |
| Restore / Minimize / Maximize | No | Changes the selected application's window state. |
| Verify object | No | Fails if the selected application window does not exist. |
| Verify text | Yes: expected text | Checks the application title, ignoring case and surrounding whitespace. |
| Verify visible / Verify enabled | No | Checks the selected window's visibility or enabled state. |

## UI control actions

| Action | Value required? | What it does |
| --- | --- | --- |
| Locate only | No | Waits for the mapped UIA control to be ready; performs no input. |
| Click / Double-click / Right-click | No | Performs the corresponding mouse action on the mapped control. |
| Press key | Yes: pywinauto key syntax | Sends a key to the mapped control, for example `{ENTER}` or `^a`. |
| Robot Keys | Yes: key names or key combinations | Sends Robot Framework-style key names using pywinauto. See below. |
| Scroll | Yes: `deltaX,deltaY` | Moves the pointer to the mapped control and scrolls it; see below. |
| Scroll until visible | Yes: `deltaX,deltaY` | Repeats the wheel delta until the selected UIA element becomes visible, up to 100 attempts. |
| Wait | Yes: duration in seconds | Pauses for the specified duration without requiring the element to be present. |
| Wait until visible / Wait until enabled | Yes: timeout in seconds | Waits for the mapped UIA element to become visible or enabled. |
| Type | Yes: text or test-data placeholder | Replaces the Edit control's contents. Sensitive values are masked and protected. |
| Clear | No | Clears the mapped Edit control. |
| Check / Uncheck | No | Sets a CheckBox to the requested state. |
| Verify checked / Verify unchecked | No | Checks a CheckBox's state. |
| Select | Yes: dropdown option | Selects an option in a ComboBox. |
| Verify object | No | Fails if the mapped UIA control does not exist. |
| Verify text | Yes: expected text | Checks the control's displayed or selected text. |
| Verify visible / Verify enabled | No | Checks the mapped control's visibility or enabled state. |

Actions such as Click and Double-click do not need a value. Actions that do
need one show an enabled value field; invalid values are rejected before the
step is added or generated.

## Script Builder capture

Select a visible application, open **Script Builder**, and choose **GDA
Capture** beside the Action selector. Interactions are scoped to that target
application. Clicks, double-clicks, keyboard actions, dropdown selections, and
scrolling are added as ordered script steps when capture is stopped. Text
entry records only the target Edit control and a Type action; the actual text
typed into the application is never read.

After stopping capture, GDA prompts for test data for captured Type and Select
steps. Values stay in memory for **Run Draft**. **Save .py** writes ordinary
test data to the companion `.env` file and protects sensitive values with
Windows DPAPI in `.test_data.vault`; sensitive prompts are masked. If a prompt
is cancelled, the generated script requests that value when it runs. Review
the generated steps and target before running the draft.

## IntelliGen proposed flow

Use **Select all** to select every proposed step, **Delete selected** to
remove selected rows, or **Delete all** to clear the flow after confirmation.
Deleting flow steps also clears their UIA mappings and test-data protection
state.

## Robot Keys

Enter one key, a modifier combination, or comma-separated key presses:

| Value | Meaning |
| --- | --- |
| `ENTER`, `SPACE`, `TAB`, `ESC` | Press one named key. |
| `CTRL+A`, `SHIFT+TAB`, `ALT+F4` | Press a key with one or more modifiers. |
| `CTRL+S, ENTER` | Send multiple key presses in order. |
| `F1` through `F24`, `NUMPAD0` through `NUMPAD9` | Press a function or number-pad key. |
| `PAGE_UP`, `PAGE_DOWN`, `ARROW_LEFT`, `ARROW_RIGHT` | Common Robot Framework aliases are accepted. |
| `CTRL`, `SHIFT`, `ALT`, `META` | Press and release a modifier by itself. |

Key names are case-insensitive. `CONTROL` is an alias for `CTRL`; `RETURN` is
an alias for `ENTER`; and `ESCAPE` is an alias for `ESC`. A single letter or
digit can be sent by entering it as the key. Separate combinations or keys
with commas, not spaces. For example, use `CTRL+A, ENTER`, not `CTRL+A ENTER`.

The action accepts Robot Framework-style key names but generates a native
pywinauto `type_keys` call; it does not require Robot Framework to be
installed. It sends key events, not text data, and should not be used to enter
passwords or other secrets.

## Scroll

Enter signed horizontal and vertical wheel deltas as `deltaX,deltaY`:

- `0,100` scrolls vertically up; `0,-100` scrolls down.
- `100,0` scrolls horizontally right; `-100,0` scrolls left.
- `100,-100` sends both horizontal and vertical wheel input.

In Script Builder, select the application (not a UIA control) to scroll at the
current cursor position. If the cursor is outside that application, the script
moves it to the application window's center first. With a UIA control selected,
the generated script moves the pointer to that control before scrolling.
IntelliGen uses the captured/mapped control when available; otherwise it uses
the cursor position. The older `UP`, `DOWN`, `UP 3`, and `DOWN 3` forms remain
accepted for existing flows.

Choose **Scroll until visible** with a selected UIA element when it is present
in the UIA tree but currently off-screen. Enter the X/Y wheel delta to apply
on each attempt. The script scrolls the nearest visible ancestor (or the
application window), checks the selected element's UIA visibility, and stops
when it becomes visible. It makes at most 100 attempts, then raises a timeout
instead of continuing indefinitely. The action requires the element to exist
in the UIA tree before scrolling can begin.

## Waits

All wait values are seconds and may include decimals, for example `1.5`.
`Wait` is a fixed delay. `Wait for application` waits for the selected window;
`Wait until visible` and `Wait until enabled` wait for the selected window or
UIA element, depending on whether the application or a control is selected.
Condition-wait values are maximum timeouts. All wait values must be greater
than zero and no more than 3600 seconds.

## Test data and safety

Use `${TEST_DATA}` or a field-specific placeholder such as `${PASSWORD}` when
the value should be supplied at run time. Never put real credentials in a
shared feature file or script. Passwords and other sensitive values remain
masked in the flow and are not written into generated reports.

Generated steps operate on the selected live desktop application. Review the
target, action, and data before using **Run Draft**, especially for actions
that submit, save, delete, or otherwise change application data.
