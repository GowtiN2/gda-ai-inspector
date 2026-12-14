# GDA IntelliGen

GDA IntelliGen is the desktop requirement-to-script workflow inside GDA AI
Inspector. It turns a supported requirement document into reviewable Python
steps that use pywinauto to automate Windows desktop applications.

## Current capability and AI status

The current release uses deterministic local parsing rules and matches
requirement wording against accessible Windows UI Automation (UIA) properties.
It does **not** call an LLM, send requirements to an AI service, or connect to
Azure. The GDA IntelliGen name identifies the product workflow; it does not
mean that LLM-based interpretation is already available.

The parser recognizes specific action patterns. It is not a general-purpose
English-language understanding system: unsupported or ambiguous sentences are
flagged for review instead of being guessed. Future AI capabilities can be
added separately and should keep generated code reviewable and require an
explicit headed dry run before tests interact with an application.

## Requirement format

Given/When/Then is a readable way to describe the requirement. It is not a
request to run a Cucumber framework: the final test is a Python script using
pywinauto.

Choose one scenario per file. Use Gherkin-style `Given`, `When`, `Then`, `And`,
or `But` steps, or write one supported action per line. Supported actions are:

- Launch/open an application.
- Verify/check an element or its text.
- Enter/type/fill/input text into a field.
- Click, double-click, right-click, check, or uncheck a control.
- Select an option from a dropdown or clear a field.
- Send Robot Framework-style keys or scroll a mapped control.
- Verify that a checkbox is checked or unchecked.

Use tables directly beneath steps to provide values:

- Application launch: one `.exe` or `.lnk` path in a single-cell table.
- Text verification: the expected text in a single-cell table.
- Text entry: the value in a single-cell table.
- Multiple required fields: a two-column `field` and `value` table, one row
  for each field.

The ready-to-copy [Invoiso desktop flow template](examples/GDA_IntelliGen_Desktop_Flow.feature)
shows the format, including a `.lnk` launch path, text checks, field values,
and customer actions. Replace its sample path and values with those for your
application and test environment. Keep real credentials and customer data out
of shared requirement files.

Multiple scenarios and `Scenario Outline` examples are not combined into one
script; import one scenario at a time.

## Capture a screen and build a flow

1. Launch the target application and select its window in **Visible
   applications**. That selected window remains the pinned target until you
   select another window.
2. Choose **GDA IntelliGen**. Its guided-capture workspace appears in the
   Inspector beside the UIA tree. Use its horizontal and vertical scrollbars
   to reach lower controls or view content extending past the panel.
3. Navigate the selected target to the screen you want, then choose
   **Capture / rescan current screen**. IntelliGen refreshes its UIA tree,
   brings the target forward, and starts recording while the Inspector moves
   behind it.
4. Interact with the target normally. Clicks, double-clicks, right-clicks,
   keyboard navigation/shortcuts, checkbox state changes, dropdown choices,
   and text-entry actions are added to **Proposed automation flow** in order.
   Mouse-wheel events are recorded as signed `deltaX,deltaY` Scroll actions.
   When a UIA control can be identified, it is mapped; otherwise the step
   scrolls at the cursor. The recorder is filtered to the selected application
   process. It records only a generic `Type` action for typed text; it never
   records the characters, clipboard contents, or resulting field value.
   To preview UIA controls under the pointer, use the floating **Inspect
   hover (target)** toggle. It only inspects while the selected application
   is foreground and the pointer is inside that window. The matching element
   is outlined, selected, and expanded in **UI elements**; a click-through
   popup shows its name, control type, Automation ID, class, hierarchy, and
   bounds. Hover previews do not add flow steps; only actual interactions do.
   Clicks and typing still go to the target application. Hover inspection is
   optional and turns off when capture is paused.
5. Press **Ctrl+G** or the floating **Stop** button to pause and return to the
   Inspector. Use the floating **Resume** button to rescan the target's
   current screen and continue. Captured actions are mapped to UIA controls;
   each row shows the control hierarchy and locator hints.
6. To add an element action after capture, select that control in **UI
   elements** and choose an action under **Add action from selected UIA
   control**. This includes **Wait**, **Robot Keys**, **Scroll**, and **Scroll
   until visible**, as well as the existing click, type, select, and verify
   actions. Enter the seconds or `deltaX,deltaY` value, then choose **Add
   step**. **Scroll until visible** searches for the selected UIA control by
   applying the entered wheel delta up to 100 times. Double-click a row's
   **Action** or **Test data** cell to edit it in place;
   press Enter or leave the cell to apply the change. Use Ctrl/Shift-click to
   select multiple rows, then choose **Delete selected**. Use **Add action
   from selected UIA control** to add a new step. Use **Map selected UIA
   control** to change a locator mapping. Verification actions such as
   **Verify object**, **Verify text**, **Verify visible**, and **Verify
   enabled** are available in the Action cell. Use the table's horizontal
   scrollbar to read long target, test-data, or UIA mapping values.
7. If a Feature File is present, choose **Browse...**, select a local UTF-8
   `.feature` or `.txt` file, then choose **Parse**. Parsed steps remain
   editable and can be mapped to the controls recorded from the target.
8. When the flow is ready, choose **Generate script steps**, review the
   generated Python in **Script Builder**, and then choose **Run Draft**.

For action value requirements and examples, including **Robot Keys** and
**Scroll**, see the
[automation action reference](ACTIONS_REFERENCE.md). The parser also accepts
steps such as `When user presses keys CTRL+A, ENTER on the search field` and
`And user scrolls down 3 in the customer list` or
`And user scrolls 0,-100 on the results panel`.

The capture session can be stopped at any time with **Ctrl+G** or the
floating controls. It does not record typed characters; text steps use
`${TEST_DATA}` or field-specific tokens such as `${PASSWORD}`, `${EMAIL}`,
`${PIN}`, and `${ACCESS_TOKEN}` for later editing or prompting. Keyboard
shortcuts are recorded as key actions, not as the text they might produce.

The requirement describes the intended action; it does not contain reliable
UI locators. IntelliGen must ground each target in controls exposed by the
running desktop application's UIA tree. Prefer a unique **Automation ID**;
when unavailable, the current generator uses the accessible **Name** and
**Control type**. If controls still collide, it may need an index among
matching controls, which can be fragile if the UI changes. Confirm the
selected control against the real application and refresh/remap if the
generated locator later fails.

If a desktop application exposes no usable UIA information, IntelliGen cannot
safely invent a locator from the requirement alone. That case needs manual
review or a separately designed identification method.

Mapping statuses:

- **Ready**: a launch step has a path and is ready for validation.
- **Mapped**: a control has been assigned to the requirement step.
- **Confirm match**: candidates exist, but a person must select the correct
  one.
- **Needs mapping**: no control is assigned yet.
- **Review requirement**: the wording or required test data needs correction.

`Verify object` checks that the mapped UI element exists. To verify exact
visible text, add the expected text as a single-cell table under the
verification step; this makes it a `Verify text` action. Supported examples
include “check Remember me,” “verify Remember me is checked,” and “select
Chennai from City dropdown.” Keyboard steps such as “press Enter in the
username field” are also supported.

## Generate, dry-run, and save

1. Resolve all **Review requirement**, **Needs mapping**, and unconfirmed
   candidate rows.
2. Make sure the application launch step, if present, is first and its `.exe`
   or `.lnk` file exists on the machine that will run the script.
3. Select **Generate script steps**. The generated Python is added to the
   Script Builder editor; it is not saved automatically. Save or clear any
   existing editor contents before generating another flow.
4. Review the generated code and test-data mappings. Save, submit, remove, and
   delete steps trigger a confirmation because they can change application
   data. Use a safe test environment and test records. Add a separate step if
   the application presents a confirmation dialog.
5. Select **Run Draft** to execute all current editor steps from the beginning
   against the live application in headed mode. Review the result, correct the
   flow, and rerun as needed.
6. After the flow passes, select **Save .py** and choose a test-case location.

Sensitive data is masked in the proposed-flow table. Labels such as username,
password, PIN, secret key, API/access token, email/mail ID, and phone are
treated as sensitive;
the recorder never reads the typed value. Use the selected row's
**Encrypt/Decrypt test data** control to toggle protection for that row. The
decrypted value remains masked. When saving a script, sensitive data is
protected with Windows DPAPI in a `.test_data.vault` sidecar and is available
only to the same Windows user at run time. If no value was provided, the
script prompts for it; it never embeds the secret in Python or `.env`.
Non-sensitive values are saved in a local `.env` file; keep it local and
never commit or share it.
Reports stop capturing screenshots once sensitive data is entered, to avoid
exposing populated fields in report images.

The current release uses local deterministic parsing; it does not connect to
an LLM or Azure. If an LLM is connected in a future release, it should receive
only flow actions, UIA metadata, and test-data placeholders—not protected
values.

## Troubleshooting

- **No steps found**: use supported `Given`/`When`/`Then` action wording or one
  supported action sentence per line.
- **Review requirement: add a field/value table**: add a two-column table
  below “enters all required fields,” with one value per row.
- **Needs mapping**: inspect the correct application window, capture/rescan
  its UIA controls, and choose a matching control from the current-screen list.
- **Wrong suggestion**: do not confirm it based only on the score; choose a
  better candidate or map the control from the Inspector tree.
- **Generation says the application file does not exist**: verify the exact
  `.exe`/`.lnk` path on the machine running the Inspector.
- **Generated locator fails during Run Draft**: reopen the relevant screen,
  refresh the element tree, remap the correct UI control, regenerate, and
  rerun.
