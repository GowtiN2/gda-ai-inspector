# Desktop Automation Framework and Inspector Flow

This document describes the current workflow for authoring, running, and
reviewing desktop UI tests with the PyWinAuto framework and Desktop Element
Inspector. It is based on the implemented Inspector and generated scripts; it
does not assume AI-generated scripts, automatic healing, or CI/CD integration.

## End-to-end flow

```mermaid
flowchart TD
    A[Product owner / QA defines a requirement and expected outcome]
    B[Open the target app for inspection; prepare test data]
    C[Open GDA AI Inspector]
    D[Refresh visible applications and select the target window]
    E[Browse UIA elements and inspect properties / locator]
    F{Element exposed through UI Automation?}
    G[Agree and implement an alternate test approach]
    H{Choose authoring path}
    H1[Add actions manually in Script Builder]
    H2[Scan screens and add UIA actions; optionally import a requirement]
    I[Confirm UIA mappings; resolve missing or ambiguous steps]
    J[Review and edit draft; add meaningful assertions]
    K[Run Draft: execute all current steps from the beginning]
    L{App startup option}
    L1[Launch: connect to existing window]
    L2[Open application: start .exe or .lnk path]
    M[Execute ordered steps and checks against the live app]
    N[Write HTML report and screenshots]
    O{Expected behavior verified?}
    P[Review failure details, locator, and screenshot]
    Q[Update test data, locator, or steps; refresh Inspector if UI changed]
    R[Save final .py and non-sensitive local test data after draft passes]
    S[Product / QA reviews the passing result and makes release decision]

    A --> B --> C --> D --> E --> F
    F -- No --> G
    G --> J
    F -- Yes --> H
    H -- Script Builder --> H1 --> J
    H -- Guided capture / requirement --> H2 --> I --> J
    J --> K --> L
    L -- Existing app --> L1 --> M
    L -- Start app --> L2 --> M
    M --> N --> O
    O -- No --> P --> Q --> J --> K
    O -- Yes --> R --> S
```

## Workflow details

### 1. Define the test

Translate the requirement into a repeatable scenario with a clear starting
state, user actions, expected results, and any cleanup. Decide which test data
is safe to use in the target environment. A test case can be authored directly
as Python or bootstrapped with the Inspector.

### 2. Inspect the application

Run the Inspector from the `PyWinAuto` project folder:

```powershell
.\.venv\Scripts\python.exe ".\Element Inspector\element_inspector.py"
```

Use **Refresh** to list visible desktop windows, then select the target and
browse its UIA control tree. The Inspector shows element properties and a
pywinauto locator snippet. The tree loads child controls as needed; use
**Refresh elements** after an application/page transition and **Expand all**
when the full tree is needed.

Prefer stable locator properties such as Automation ID, name, and control
type. When matching controls are not unique, the Inspector can include a
`found_index`. Confirm the selected control and generated locator before using
them in a test. Applications or controls that do not expose UIA information
may not be available to this Inspector; record that constraint and agree on
another test approach rather than assuming the control can be automated.

### 3. Capture screens and build the flow

Choose **GDA IntelliGen** to open its guided-capture workspace beside the
Inspector's UIA tree. Select the target in **Visible applications**; it remains
the target until another window is selected. Choose
**Capture / rescan current screen** to scan the current UIA page, bring the
target forward, and start recording. Click, double-click, right-click, text
entry, keyboard navigation/shortcuts, checkbox interactions, dropdown choices,
and menu clicks are added to the ordered flow. Press **Ctrl+G** or use the
floating controls to stop or resume; resuming rescans the current screen.
Flow rows support action/test-data editing and UIA remapping.

Alternatively, import a local `.feature` or `.txt` file from the same
workspace. The Inspector parses supported actions and suggests matches
against the current UIA page. Confirm ambiguous matches or map them manually.
Missing values and unsupported sentences block generation instead of being
inferred. The recorder filters input to the selected application process. It
never records typed characters or resulting field values: text actions use
`${TEST_DATA}` or `${PASSWORD}` placeholders. The current IntelliGen uses
local deterministic parsing and UIA mapping; it is not connected to an LLM or
Azure. Import one Gherkin `Scenario` at a time; scenario outlines and
multi-scenario files are flagged for review.

### 4. Build and review the script

In **Script Builder**, review and edit the generated Python. Available
operations include window activation and checks; control locate, click,
double-click, right-click, key presses, type, clear, checkbox check/uncheck and
state checks, ComboBox selection, and object/text/visibility/enabled checks.
Type and clear are restricted to Edit controls; checkbox and ComboBox
operations require the matching UIA control type.

Review the editable Python before saving. Check that the locator points to the
intended control, the sequence reflects the requirement, and the assertions
prove the expected outcome. Add scenario-specific setup or cleanup where
needed. Use **Run Draft** to execute the current editable script, then save the
final `.py` and local test data after the accumulated flow passes. Non-sensitive
typed values may be saved to a sibling `.env` file; keep it out of source
control and reports. Sensitive fields including username, password, PIN,
secret key, API/access token, email/mail ID, and phone are masked; the recorder
does not inspect their typed contents. Selected-row
**Encrypt/Decrypt test data** uses Windows DPAPI, keeps decrypted values
masked, and saves ciphertext in a `.test_data.vault` sidecar instead of plain
`.env` or Python source. Execution reports stop taking screenshots after
sensitive data is entered.

### 5. Execute the test

**Run Draft** executes the current editor contents in a separate Python
process without saving the final `.py`. Typed values are passed from memory;
no `.env` file is written for the draft run. Each click replays every current
step from the beginning, so it is not a resume-at-next-step feature. The
confirmation warns that actions affect the live application. Use a safe test
environment and test data.

The generated connection uses pywinauto's UIA backend. **Launch** connects to,
restores, and focuses the selected window when it is already running. **Open
application** must be added as the first script step; it starts the application
from the supplied `.exe` or `.lnk` path. An `.exe` connects by process ID; a
`.lnk` opens through Windows and connects by window title. The file must exist
on the execution machine, and the launched window title must match the title
selected in the Inspector. Keep the desktop session available.

Draft reports and run logs are kept under
`Test Cases\.script_builder_runs\<run-id>\`. **Stop Run** terminates the script
process; the report may be incomplete and an application it launched may stay
open. Once the draft passes, save the final script and its local test data.

During execution, each generated step waits for the relevant window/control
state, performs its action, and records the result. Verification steps compare
text (ignoring capitalization and surrounding whitespace) or check object
existence, visibility, or enabled state. An uncaught failure stops the script
and is recorded before the error propagates.

### 6. Review and improve

Each run writes a local HTML execution report. Saved-script reports are under
the script's `Reports` folder; draft reports are under the ignored
`.script_builder_runs` folder. The report summarizes the run and its steps,
including failure details and available screenshots. Typed values are redacted
in the report; screenshots are stored under `Reports\Screenshots\<run-id>`.

For a failed run, use the failing step, locator/comments, error, and screenshot
to determine whether the cause is test data, a stale/ambiguous locator, an
application state change, or a real product defect. Update the test or raise a
defect as appropriate, then rerun. After a pass, QA/product owners can make
their normal acceptance or release decision.

## Roles and responsibilities

| Role | Responsibility |
| --- | --- |
| Product owner / business analyst | Define the scenario and acceptance criteria; review the outcome. |
| QA / automation author | Inspect controls, build and review the script, manage test data, run it, and triage failures. |
| GDA AI Inspector | Discover visible windows and UIA elements, show properties/locators, and generate editable script steps. |
| PyWinAuto execution/reporting | Connect to the target window, execute interactions and assertions, and write the HTML run report. |

## Current scope and boundaries

- The Inspector is a local Tkinter application and inspects desktop UI through
  pywinauto's UI Automation backend.
- **Run Draft** executes the current unsaved script in a separate process;
  final `.py` and `.env` files are saved separately after validation.
- **Launch** connects to an already-open window; **Open application** starts
  from a configured `.exe` or `.lnk` path.
- Local `.feature` and Gherkin-style `.txt` requirements can be parsed into
  proposed script steps; ambiguous mappings and data-changing actions require
  confirmation. Azure and AI-based requirement interpretation are deferred.
- Reports are per script run; suite-level aggregation is not currently part
  of this workflow.
- AI/Copilot script generation, automatic self-healing, and CI/CD execution
  are not represented as implemented features here.

For setup and detailed usage, see [PyWinAuto README](README.md) and
[Element Inspector README](Element%20Inspector/README.md).
