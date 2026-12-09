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
   **Maximize**, and object/text/visibility/enabled checks.
4. Select a control and choose **Locate only**, **Click**, **Double-click**,
   **Right-click**, **Type**, **Clear**, or an object/text/visibility/enabled
   check. **Type** and **Clear** are available for Edit controls. **Type**
   focuses the field, selects its current contents, and types the entered text
   with keyboard input; **Clear** empties the field.
5. For **Type**, **Verify text**, or **Open application**, enter the requested
   value in the text field. For **Open application**, use the full `.exe` or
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

## Import a local requirement

Choose **Import Requirement** beside **Script Builder** in the navigation bar
and browse to a local `.feature` or `.txt` file. The importer parses Gherkin
`Given`/`When`/`Then` steps or plain text with one supported action per line.
It uses local rules; it does not send files to a service, use AI, or connect to
Azure.
Import one Gherkin `Scenario` at a time; multiple scenarios and
`Scenario Outline` examples are marked for manual review instead of being
combined into one script.

Supported actions are launching/opening an application, verifying or checking
an element or its text, entering/type/fill input, and clicking/pressing/
selecting a control. Put the application `.exe` or `.lnk` path in a
single-cell table after its launch step. Put expected verification text or
input values in a single-cell table after the corresponding step. To enter
multiple required fields, use a two-column table with `field` and `value`
columns and one row per field. For example:

```gherkin
Given user launches Invoiso application
  | C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Invoiso.lnk |
When user verifies the welcome back screen
  | Welcome back |
And user enters username in the username field
  | admin |
And user enters password in the password field
  | local-password |
Then user validates Home page
And user clicks customer side menu button
And user clicks New customer button
And user enters all the required fields
  | field | value |
  | Name  | Example Customer |
And user clicks Save customer button
```

The importer scans controls exposed by the currently selected application
window. It automatically applies only clear, unique matches; ambiguous matches
are shown as suggestions for confirmation. If a control is not available in
the current UIA tree, navigate the application to that screen, choose
**Refresh elements**, then map the selected Inspector element. Unsupported
sentences, missing field values, or missing application paths are highlighted
and prevent script generation rather than being guessed.

Actions such as save, submit, remove, and delete require confirmation before
they are included. Generated steps are added to the editable Script Builder;
they are not saved automatically. Review the Python, use **Run Draft** for a
headed run against the live application, rerun as needed, and choose **Save
.py** after the flow passes. Type values, including passwords, are masked in
the import preview and are kept out of the generated Python source. Draft
runs pass them from memory; saving writes them to the local `.env` file beside
the script.

For each **Type** step, the entered value is stored as a uniquely named
environment variable rather than embedded in the generated Python source.
**Run Draft** passes these in-memory values to the temporary run without
writing a `.env` file. Saving the script writes them to a `.env` file beside
it, and the saved script loads that file when it runs. Existing `.env` entries
are preserved, and reports continue to redact typed values. The `.env` file
is local test data and should not be committed or shared.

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
