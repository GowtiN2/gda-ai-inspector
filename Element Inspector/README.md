# PyWinAuto Element Inspector

This standalone desktop application inspects visible Windows applications
through pywinauto's UI Automation (UIA) backend.

The application title is **GDA AI Inspector**, with the workflow tagline
**Inspect, Generate, Execute, Report**. The interface uses distinct
filled, outlined, utility, and danger button styles with softly rounded
corners to make primary actions and navigation easier to scan.

## What it does

- Lists visible desktop windows with their process ID, class, and handle.
- Displays an application's accessible UI elements in an expandable tree.
- Shows common UIA properties for the selected window or element.
- Generates a starter pywinauto connection and locator snippet.
- Adds a positional `found_index` when a selected control's other locator
  properties are not unique within its window.
- Builds a Python script by adding selected controls one step at a time.
- Generates interaction steps and assertions for applications and controls.

Selecting a visible application or element outlines it in yellow. A confirmed
single-click restores and focuses its target for a three-second preview. The
inspector does not invoke control actions or change application data.
Controls that do not expose UIA information may not appear. Applications
running with higher privileges may require the inspector to run at the same
privilege level.

## Run

From the `PyWinAuto` project folder, run:

```powershell
.\.venv\Scripts\python.exe ".\Element Inspector\element_inspector.py"
```

Select **Refresh** to list open windows. Selecting a window loads its first
level of UI elements automatically; child branches remain lazy-loaded so large
applications stay responsive. After a login or page transition, choose
**Refresh elements** to reload the selected window's UIA tree without refreshing
the application list or changing application focus. Choose **Expand all** to
load and open all available descendants; this can take longer for applications
with large UI trees. Use **Refresh** in the application list only when you need
to discover newly opened or closed windows.

A single-click focuses the selected window and highlights it for three seconds,
then returns focus to the inspector. The preview begins after the system
double-click interval so that a double-click can be handled first. Double-click
an application to reload its UI elements without focusing or navigating to
that application. Single-clicking a UI element similarly focuses the
application and highlights the element for three seconds before returning to the
inspector. Double-click a UI element to expand or collapse its children without
focusing or navigating. Clicking a +/- tree indicator also expands or collapses
without starting a preview.

## Build an automation script

1. Select a titled application window, then choose **Script Builder** in the
   navigation bar.
   The action dropdown starts at **Select an Action**; choose an operation
   explicitly before adding a step.
2. With the application selected, choose **Launch** to reconnect to the
   already-running window, restore it, and focus it. Alternatively, choose
   **Open application**, enter the full path to its `.exe` file or `.lnk`
   shortcut, and add it as the first script step. For an `.exe`, the generated
   script starts the process and connects by process ID. For a `.lnk`, it opens
   the shortcut and connects by window title. The file must exist on the
   machine where the script runs.
3. Selecting the application loads its controls. If the screen has changed,
   choose **Refresh elements**; choose **Expand all** if you need to browse all
   descendants. Other application actions include **Restore**, **Minimize**,
   **Maximize**, and object/text/visibility/enabled checks. With the
   application selected (no UIA control), **Robot Keys**, **Scroll**, and
   the hard/condition-based **Wait** actions are also available.
4. Select a control and choose a supported action. All controls support
   **Locate only**, **Click**, **Double-click**, **Right-click**, **Wait**,
   **Wait until visible/enabled**, **Scroll**, **Scroll until visible**, and
   object, text, visibility, or enabled checks. Edit controls also support
   **Type** and **Clear**; CheckBox controls support **Check**, **Uncheck**, and
   checked state assertions; ComboBox controls support **Select**. **Type**
   focuses the field, selects its current contents, and types the entered text with
   keyboard input; **Clear** empties the field. **Robot Keys** accepts
   Robot Framework-style keys such as `CTRL+A` and `ENTER`; **Scroll** accepts
   signed `deltaX,deltaY` values and sends wheel input at the cursor or mapped
   control (moving to the application center if the cursor is outside it).
   **Scroll until visible** repeats the entered delta until the selected UIA
   element appears, with a 100-attempt limit. Wait values are in seconds. The
   proposed-flow table includes a horizontal scrollbar for long target,
   test-data, and UIA mapping values.
5. For **Type**, **Verify text**, **Select**, **Open application**, **Robot
   Keys**, **Scroll**, **Scroll until visible**, or **Wait**, enter
   the requested value. For **Open application**, use the full `.exe` or
   `.lnk` path and add it before any other steps. **Verify text** compares the
   complete Edit value, displayed control text, or application title after
   trimming surrounding whitespace and ignoring capitalization. On failure,
   the generated assertion reports both the expected and actual text.
6. Click **Add to Script** for each step. The script editor remains editable,
   and new step numbers are based on the steps currently present in the editor.
7. Choose **Run Draft** to execute the current editor contents without saving
   the final `.py` file. Each run replays all current steps from the beginning.
   The Inspector asks for confirmation because this performs real UI actions
   and can change application data. Review the generated code and use a safe
   test environment and test data.
8. After the accumulated steps pass, choose **Save .py**. The dialog suggests
   `Automation_Element_Identifier.py`. The Inspector creates
   `Test Cases\<script name>\` and saves the script there; it asks before
   replacing an existing script with the same name.

## GDA IntelliGen

Choose **GDA IntelliGen**, select a window in **Visible applications**, then
choose **Capture / rescan current screen**. The selected application is
brought forward and recorded while the Inspector moves behind it. Clicks,
double-clicks, right-clicks, text-entry actions, supported keyboard
actions, checkbox interactions, dropdown choices, and mouse-wheel scrolls
are added to the proposed flow. Scroll steps record signed `deltaX,deltaY`
values and map to a UIA control when available; otherwise they run at the
cursor position.
Use **Ctrl+G** or the floating controls to stop and resume; resuming rescans
the current screen. Flow rows can be edited and remapped to UIA controls.
Use **Inspect hover (target)** in the floating capture controls to outline
the UIA element under the pointer and show its name, control type, Automation
ID, class, hierarchy, and screen bounds in a pointer-adjacent preview.
Inspection is limited to the selected application while it is foreground;
the element is also selected and its path expanded in **UI elements**. The
outline and preview do not intercept clicks. Hover only previews elements; it
does not add flow steps. Capture still adds steps for actual interactions,
and hover inspection turns off when capture is paused.
Double-click a row's **Action** or **Test data** cell to edit it in place;
press Enter or leave the cell to apply the change. Use Ctrl/Shift-click to
select multiple rows, then choose **Delete selected**. New steps can still be
added from **Add action from selected UIA control**.
Use the IntelliGen panel's vertical and horizontal scrollbars to reach lower
controls or view content that extends beyond the panel.

The recorder filters input to the selected application process. It never
records typed characters or reads resulting field values: text actions use
`${TEST_DATA}` or field-specific placeholders. Sensitive fields including
username, password, PIN, secret key, API/access token, email/mail ID, and
phone are masked.
Selecting a row and using **Encrypt/Decrypt test data** toggles Windows DPAPI
protection for that row; decrypted data remains masked. Saved sensitive test
data is stored only as ciphertext in a `.test_data.vault` sidecar and can be
decrypted only by the same Windows user at runtime. Non-sensitive values use
a local `.env` file. Execution reports stop taking screenshots after
sensitive data is entered.

The current release uses deterministic local parsing and UIA matching; it
does not use an LLM or connect to Azure. For accepted syntax, control mapping,
test-data handling, and dry-run instructions, see the
[GDA IntelliGen guide](GDA_INTELLIGEN_README.md).
For action descriptions, value requirements, Robot Keys syntax, and scrolling,
see the [automation action reference](ACTIONS_REFERENCE.md).

Draft runs execute in a separate Python process so the Inspector remains
responsive. Their HTML reports and run logs are kept under
`Test Cases\.script_builder_runs\<run-id>\`; the temporary `draft.py` is
removed after the process ends. The report opens in the default browser. Use
**Stop Run** to terminate the script; a stopped run may not produce a report,
and any application it started may remain open. Final saved-script reports
are written under that test case's `Reports` subfolder.

The generated **Launch** step reconnects to and focuses the selected window
when it is already open. Use **Open application** when the test should start
the application from its executable or shortcut path. The path must be valid
on the execution machine, and the launched window title must match the title
selected in the Inspector; edit `WINDOW_TITLE` in the generated script if
needed. Each **Run Draft** click replays the complete current script from its
first step; it does not resume after the last passed step. Review actions
before running them: for example, clicking a title-bar **Close** button will
close the window. After the draft passes, the saved `.py` can still be run
manually from the `PyWinAuto` project folder:

```powershell
.\.venv\Scripts\python.exe .\Automation_Element_Identifier.py
```

Update the path if you saved the script elsewhere.

## HTML execution report

The dashboard uses a soft blue-gray light palette rather than a dark or stark
white theme.

Each generated script writes a self-contained HTML execution dashboard when it
exits, including when setup or an automation step fails. Reports are saved in a
timestamped `Reports` folder beside the script. The overview shows passed and
failed step totals in a graph, along with one test-case summary per script run.
Use **Test Cases** to open the case list, then select a case to view its
generated description, metadata, and test steps. The case description is
derived from the actions in the script; step descriptions use plain language
such as launching the application, clicking a control, or entering a value.
Type values are redacted in reports. Within a case, use the status filters or
search field to find steps; expand a step to view its target, value,
locator/comments, failure reason, and screenshot preview. Screenshots are saved
under `Reports\Screenshots\<run-id>`.

Currently, each script run is reported as one test case. Aggregating multiple
scripts into a suite-level report is a future extension.

The script stops at its first uncaught failure and records it before exiting.
The generated report opens in the default browser after the run. You can also
double-click its `.html` file in the `Reports` folder to reopen it in the
browser. Screenshots require Pillow, which is included in `requirements.txt`.
The report uses a dashboard-style layout but is generated locally without
Allure or another reporting package.

The inspector interface uses Python's built-in Tkinter. Automation scripts use
pywinauto, and Pillow captures the per-step screenshots.
