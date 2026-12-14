"""HTML reports for generated desktop automation scripts."""

import html
import inspect
import re
import time
import webbrowser
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path


class HtmlExecutionReport:
    """Collect test steps and create pass/failure HTML reports."""

    def __init__(
        self,
        script_path,
        aut="Desktop application",
        test_description=None,
        browser="Windows desktop",
        global_data_sheet="N/A",
        configuration_name="Default",
    ):
        self._script_path = Path(script_path).resolve()
        self._test_name = " ".join(
            re.sub(r"[_-]+", " ", self._script_path.stem).split()
        )
        self._test_name = re.sub(
            r"^(?:test|automation)\s+",
            "",
            self._test_name,
            flags=re.IGNORECASE,
        ).strip()
        if not self._test_name:
            self._test_name = "Desktop test"
        self._aut = aut
        self._test_description = test_description
        self._browser = browser
        self._global_data_sheet = global_data_sheet
        self._configuration_name = configuration_name
        self._started_at = datetime.now().astimezone()
        self._started_clock = time.perf_counter()
        self._run_id = self._started_at.strftime("%Y%m%d_%H%M%S_%f")
        self._steps = []
        self._screenshot_target = None
        self._written = False
        self._sensitive_data_seen = False
        self._report_directory = self._script_path.parent / "Reports"
        self._report_directory.mkdir(parents=True, exist_ok=True)

    def set_screenshot_target(self, target):
        self._screenshot_target = target

    def mark_sensitive_data(self):
        self._sensitive_data_seen = True

    @contextmanager
    def step(
        self,
        number,
        description,
        action,
        value="",
        comments="",
    ):
        started_at = datetime.now().astimezone()
        started_clock = time.perf_counter()
        record = {
            "number": number,
            "description": description,
            "action": action,
            "value": "[REDACTED]" if action.lower() == "type" else value,
            "comments": comments,
            "status": "",
            "started_at": started_at,
            "duration": 0.0,
            "error": "",
            "screenshot": "",
        }
        try:
            yield
        except BaseException as error:
            record["status"] = "FAILED"
            record["error"] = "{}: {}".format(type(error).__name__, error)
            record["duration"] = time.perf_counter() - started_clock
            self._capture_screenshot(record)
            self._steps.append(record)
            raise
        else:
            record["status"] = "PASSED"
            record["duration"] = time.perf_counter() - started_clock
            if number is not None:
                self._capture_screenshot(record)
            self._steps.append(record)

    def _capture_screenshot(self, record):
        if self._sensitive_data_seen:
            record["comments"] = self._append_comment(
                record["comments"],
                "Screenshot omitted to protect sensitive test data.",
            )
            return
        if self._screenshot_target is None:
            record["comments"] = self._append_comment(
                record["comments"], "Screenshot unavailable: no target window."
            )
            return

        try:
            image = self._screenshot_target.capture_as_image()
            if image is None:
                record["comments"] = self._append_comment(
                    record["comments"],
                    "Screenshot unavailable: no image returned.",
                )
                return

            relative_path = (
                Path("Screenshots")
                / self._run_id
                / "{}.png".format(self._screenshot_name(record["number"]))
            )
            screenshot_path = self._report_directory / relative_path
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            image.save(str(screenshot_path), format="PNG")
            record["screenshot"] = relative_path.as_posix()
        except Exception as error:
            record["comments"] = self._append_comment(
                record["comments"],
                "Screenshot capture failed: {}: {}".format(
                    type(error).__name__, error
                ),
            )

    @staticmethod
    def _append_comment(comments, addition):
        if not comments:
            return addition
        return "{}; {}".format(comments, addition)

    @staticmethod
    def _screenshot_name(number):
        if number is None:
            return "setup"
        return "step_{}".format(number)

    @staticmethod
    def _format_duration(seconds):
        total_seconds = int(seconds)
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return "{:02d}:{:02d}:{:02d}".format(hours, minutes, seconds)

    @staticmethod
    def _describe_step(record):
        action = str(record["action"]).strip().lower()
        description = " ".join(str(record["description"]).split()).strip()
        target = description or "selected element"
        if target.lower().startswith("enter your "):
            target = target[len("enter your "):]
        elif target.lower().startswith("enter the "):
            target = target[len("enter the "):]

        control_type = re.search(
            r"control_type=['\"]([^'\"]+)['\"]",
            str(record["comments"]),
        )
        control_nouns = {
            "Button": "button",
            "Edit": "field",
            "CheckBox": "checkbox",
            "ComboBox": "dropdown",
            "RadioButton": "radio button",
            "ListItem": "list item",
            "MenuItem": "menu item",
        }
        noun = control_nouns.get(control_type.group(1), "") if control_type else ""
        if noun and target.lower().endswith(noun):
            noun = ""
        if action in ("connect", "launch", "restore", "minimize", "maximize"):
            phrases = {
                "connect": "User connects to the application.",
                "launch": (
                    "User brings the application window to the foreground "
                    "and focuses it."
                ),
                "restore": "User restores the application window.",
                "minimize": "User minimizes the application window.",
                "maximize": "User maximizes the application window.",
            }
            return phrases[action]
        if action == "type":
            target = re.sub(
                r"\s+(?:field|text box)$", "", target, flags=re.IGNORECASE
            )
            return "User enters [REDACTED] in the {} field.".format(target.lower())
        if action == "clear":
            target = re.sub(
                r"\s+(?:field|text box)$", "", target, flags=re.IGNORECASE
            )
            return "User clears the {} field.".format(target.lower())
        if action == "click":
            suffix = " {}".format(noun) if noun else ""
            return "User clicks the {}{}.".format(target, suffix)
        if action == "double-click":
            suffix = " {}".format(noun) if noun else ""
            return "User double-clicks the {}{}.".format(target, suffix)
        if action == "right-click":
            suffix = " {}".format(noun) if noun else ""
            return "User right-clicks the {}{}.".format(target, suffix)
        if action == "press key":
            return "User presses the configured key in the {}.".format(target)
        if action in ("check", "uncheck"):
            return "User {}s the {}.".format(action, target)
        if action == "verify checked":
            return "User verifies that the {} is checked.".format(target)
        if action == "verify unchecked":
            return "User verifies that the {} is unchecked.".format(target)
        if action == "select":
            suffix = " {}".format(noun) if noun else ""
            return "User selects the configured option in the {}{}.".format(
                target, suffix
            )
        if action == "locate only":
            return "User locates the {}.".format(target)
        if action == "verify object":
            return "User verifies that the {} exists.".format(target)
        if action == "verify text":
            return "User verifies the displayed text in the {}.".format(target)
        if action == "verify visible":
            return "User verifies that the {} is visible.".format(target)
        if action == "verify enabled":
            return "User verifies that the {} is enabled.".format(target)
        return "User performs {} on the {}.".format(action or "an action", target)

    def _describe_test_case(self, steps):
        if self._test_description:
            return self._test_description
        test_steps = [step for step in steps if step["number"] is not None]
        if not test_steps:
            test_steps = steps
        if not test_steps:
            return "Automated desktop test case for {}.".format(self._test_name)
        return " ".join(self._describe_step(step) for step in test_steps)

    def _render_step(self, record):
        failed = record["status"] == "FAILED"
        status = "FAILED" if failed else "PASSED"
        status_class = "failed" if failed else "passed"
        label = (
            "Setup"
            if record["number"] is None
            else "Step {}".format(record["number"])
        )
        screenshot = "<span class='muted'>No screenshot</span>"
        if record["screenshot"]:
            screenshot_path = html.escape(record["screenshot"], quote=True)
            screenshot = (
                "<a class='screenshot' href='{path}' target='_blank' "
                "rel='noopener'><img src='{path}' alt='Screenshot for {label}' "
                "loading='lazy'><span>Open screenshot</span></a>"
            ).format(path=screenshot_path, label=html.escape(label, quote=True))

        error = ""
        if record["error"]:
            error = (
                "<div class='failure-note'><strong>Failure reason</strong>"
                "<p>{}</p></div>"
            ).format(html.escape(record["error"]))
        value = html.escape(str(record["value"])) or "<span class='muted'>—</span>"
        comments = (
            html.escape(str(record["comments"]))
            if record["comments"]
            else "<span class='muted'>No additional notes</span>"
        )
        target = html.escape(str(record["description"]))
        return """<article class="step-card {status_class}" data-status="{status_key}">
<div class="step-marker">{icon}</div>
<div class="step-main">
<div class="step-heading">
<div><span class="step-number">{label}</span><h3>{description}</h3></div>
<span class="state-chip {status_class}">{status}</span>
</div>
<div class="step-facts"><span>{action}</span><span>{timestamp}</span>
<span>{duration}</span></div>
<details><summary>Step details and evidence</summary>
<div class="step-details">
<div><strong>Target</strong><p>{target}</p></div>
<div><strong>Value</strong><code>{value}</code></div>
<div><strong>Comments / locator</strong><p>{comments}</p></div>
<div class="evidence"><strong>Screenshot</strong>{screenshot}</div>
{error}
</div></details>
</div></article>""".format(
            status_class=status_class,
            status_key=status.lower(),
            icon="&#10006;" if failed else "&#10003;",
            label=html.escape(label),
            description=html.escape(self._describe_step(record)),
            target=target or "<span class='muted'>Not specified</span>",
            status=status,
            action=html.escape(str(record["action"])),
            timestamp=record["started_at"].strftime("%H:%M:%S"),
            duration="{:.2f}s".format(record["duration"]),
            value=value,
            comments=comments,
            screenshot=screenshot,
            error=error,
        )

    def _render_report(self, steps, duration):
        failures = [step for step in steps if step["status"] == "FAILED"]
        test_steps = [step for step in steps if step["number"] is not None]
        step_failures = [
            step for step in test_steps if step["status"] == "FAILED"
        ]
        passed = len(test_steps) - len(step_failures)
        total = len(test_steps)
        status = "FAILED" if failures else "PASSED"
        status_class = "failed" if failures else "passed"
        pass_rate = round(passed * 100 / total) if total else 0
        fail_rate = round(len(step_failures) * 100 / total) if total else 0
        step_cards = "\n".join(
            self._render_step(step) for step in test_steps
        )
        if not step_cards:
            step_cards = (
                "<div class='empty-state'><strong>No steps recorded</strong>"
                "<span>The script ended before an automation step was captured.</span>"
                "</div>"
            )
        case_description = self._describe_test_case(steps)
        error_banner = ""
        if failures:
            first_failure = failures[0]
            error_banner = (
                "<div class='run-alert'><strong>Run stopped on failure</strong>"
                "<span>{}</span><span>{}</span></div>"
            ).format(
                html.escape(self._describe_step(first_failure)),
                html.escape(first_failure["error"]),
            )
        case_card = """<button class="case-card" type="button" data-open-case="case-detail">
<span class="case-id">TC-001</span>
<span class="case-main"><strong>{name}</strong><span>{description}</span></span>
<span class="case-result"><span class="state-chip {status_class}">{status}</span>
<span class="case-counts">{passed} passed &nbsp;·&nbsp; {failed} failed</span></span>
</button>""".format(
            name=html.escape(self._test_name),
            description=html.escape(case_description),
            status_class=status_class,
            status=status,
            passed=passed,
            failed=len(step_failures),
        )

        substitutions = {
            "@@TITLE@@": html.escape(self._test_name),
            "@@CASE_CARD@@": case_card,
            "@@CASE_ID@@": "TC-001",
            "@@CASE_COUNT@@": "1",
            "@@STATUS@@": status,
            "@@STATUS_CLASS@@": status_class,
            "@@DATE@@": self._started_at.strftime("%Y-%m-%d"),
            "@@START_TIME@@": self._started_at.strftime("%H:%M:%S"),
            "@@RUN_ID@@": self._run_id,
            "@@DESCRIPTION@@": html.escape(case_description),
            "@@AUT@@": html.escape(str(self._aut)),
            "@@BROWSER@@": html.escape(self._browser),
            "@@DATA_SHEET@@": html.escape(self._global_data_sheet),
            "@@CONFIGURATION@@": html.escape(self._configuration_name),
            "@@TOTAL@@": str(total),
            "@@PASSED@@": str(passed),
            "@@FAILED@@": str(len(step_failures)),
            "@@DURATION@@": self._format_duration(duration),
            "@@PASS_RATE@@": str(pass_rate),
            "@@FAIL_RATE@@": str(fail_rate),
            "@@DONUT_CLASS@@": "no-data" if total == 0 else "",
            "@@STEP_CARDS@@": step_cards,
            "@@ERROR_BANNER@@": error_banner,
        }
        document = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Execution insights | @@TITLE@@</title>
<style>
:root {
  color-scheme: light;
  --page: #eaf0f3; --panel: #eff4f5; --panel-hi: #e7eff1;
  --line: #d3dfe4; --text: #263943; --muted: #647982;
  --cyan: #347f99; --teal: #348d80; --orange: #b96837;
  --yellow: #9c7a27; --green: #347958; --red: #b14e53;
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body { margin: 0; background: radial-gradient(ellipse at 50% -20%, #edf3f5 0, var(--page) 66%);
  color: var(--text); font: 14px "Segoe UI", Arial, sans-serif; }
a { color: var(--cyan); }
.topbar { height: 66px; padding: 0 30px; display: flex; align-items: center;
  justify-content: space-between; background: #e3ecef; border-bottom: 1px solid #d0dde1; }
.brand { display: flex; align-items: center; gap: 12px; font-weight: 700; letter-spacing: .04em; }
.brand-mark { width: 34px; height: 34px; border-radius: 9px; display: grid;
  place-items: center; color: #f7fbfc; background: linear-gradient(135deg, var(--cyan), var(--teal)); }
.brand small { display: block; color: var(--muted); font-size: 9px; letter-spacing: .16em; margin-top: 3px; }
.top-meta { display: flex; align-items: center; gap: 14px; color: var(--muted); font-size: 12px; }
.shell { max-width: 1580px; margin: auto; padding: 28px 30px 48px; }
.hero { display: flex; justify-content: space-between; align-items: end; gap: 24px; margin: 4px 0 22px; }
.eyebrow { color: var(--cyan); font-size: 10px; font-weight: 700; letter-spacing: .18em; margin: 0 0 9px; }
h1 { margin: 0; font-size: clamp(25px, 3vw, 36px); letter-spacing: -.03em; }
.hero p { color: var(--muted); margin: 9px 0 0; max-width: 700px; }
.run-id { text-align: right; color: var(--muted); font: 11px Consolas, monospace; }
.run-id strong { display: block; color: var(--text); font-size: 13px; margin-top: 6px; }
.state-chip { display: inline-flex; align-items: center; border-radius: 20px; padding: 6px 11px;
  font-size: 10px; font-weight: 800; letter-spacing: .08em; }
.state-chip.passed { background: #deeee9; color: #287565; }
.state-chip.failed { background: #f7e6e5; color: #a8464d; }
.overview-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; }
.metric { min-height: 100px; padding: 17px 18px; border: 1px solid var(--line); border-radius: 10px;
  background: linear-gradient(145deg, #f1f6f7, #eaf2f4); box-shadow: 0 8px 22px #52697414; }
.metric-label { color: var(--muted); font-size: 11px; }
.metric strong { display: block; font-size: 24px; margin-top: 12px; }
.metric strong.passed-text { color: var(--teal); }
.metric strong.failed-text { color: var(--red); }
.metadata { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px;
  margin: 14px 0 24px; }
.meta-card { min-width: 0; padding: 13px 15px; border: 1px solid var(--line); border-radius: 8px;
  background: #eef4f5; }
.meta-card strong { display: block; color: var(--cyan); font-size: 10px; letter-spacing: .08em;
  margin-bottom: 7px; text-transform: uppercase; }
.meta-card span { display: block; overflow-wrap: anywhere; color: var(--text); font-size: 12px; }
.main-grid { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(260px, .8fr); gap: 16px; }
.panel { min-width: 0; border: 1px solid var(--line); border-radius: 11px; overflow: hidden;
  background: linear-gradient(155deg, #f0f5f6, #eaf1f3 75%); box-shadow: 0 9px 24px #52697416; }
.panel-head { display: flex; justify-content: space-between; align-items: center; gap: 12px;
  padding: 18px 20px; border-bottom: 1px solid #d7e2e5; }
.panel-head h2 { margin: 0; font-size: 16px; }
.panel-head p { color: var(--muted); font-size: 11px; margin: 5px 0 0; }
.count-pill { border: 1px solid #bfd2d8; border-radius: 20px; padding: 5px 9px;
  color: #4a6d78; font-size: 10px; white-space: nowrap; }
.toolbar { padding: 12px 18px; display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
  border-bottom: 1px solid #d7e2e5; }
.filter { border: 1px solid #c8d8dd; border-radius: 16px; padding: 6px 10px; color: #52666e;
  background: #edf3f5; cursor: pointer; font: inherit; font-size: 10px; }
.filter.active { border-color: var(--cyan); color: #fff; background: var(--cyan); font-weight: 700; }
.search { flex: 1; min-width: 150px; margin-left: auto; border: 1px solid #c8d8dd; border-radius: 6px;
  padding: 8px 10px; color: var(--text); background: #edf3f5; font: inherit; font-size: 11px; }
.step-list { padding: 12px; }
.step-card { display: flex; gap: 13px; margin-bottom: 10px; padding: 15px;
  border: 1px solid #d4dfe3; border-radius: 9px; background: #edf3f5; }
.step-card:last-child { margin-bottom: 0; }
.step-card[hidden] { display: none; }
.step-marker { flex: 0 0 26px; height: 26px; display: grid; place-items: center;
  border-radius: 50%; font-weight: 800; }
.step-card.passed .step-marker { color: #287565; background: #e0f0eb; }
.step-card.failed .step-marker { color: #a8464d; background: #f7e6e5; }
.step-main { flex: 1; min-width: 0; }
.step-heading { display: flex; justify-content: space-between; align-items: start; gap: 10px; }
.step-number { color: var(--cyan); font-size: 9px; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; }
.step-heading h3 { margin: 5px 0 0; font-size: 14px; overflow-wrap: anywhere; }
.step-facts { display: flex; flex-wrap: wrap; gap: 8px; margin: 11px 0; }
.step-facts span { border: 1px solid #d5e0e4; border-radius: 4px; padding: 4px 7px;
  color: #536871; font-size: 10px; }
details { border-top: 1px solid #d7e2e5; padding-top: 10px; }
summary { color: #477282; cursor: pointer; font-size: 10px; }
.step-details { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; padding-top: 12px; }
.step-details > div { min-width: 0; }
.step-details strong { display: block; color: var(--muted); font-size: 9px; letter-spacing: .08em;
  margin-bottom: 6px; text-transform: uppercase; }
.step-details p, .step-details code { margin: 0; color: #41555e; font: 11px/1.5 Consolas, monospace;
  overflow-wrap: anywhere; white-space: pre-wrap; }
.evidence { grid-column: 1 / -1; }
.screenshot { display: inline-flex; flex-direction: column; gap: 5px; max-width: 220px;
  font-size: 10px; text-decoration: none; }
.screenshot img { display: block; max-width: 100%; max-height: 130px; border: 1px solid #bfd3d9;
  border-radius: 5px; object-fit: cover; object-position: top; }
.failure-note { grid-column: 1 / -1; padding: 11px; border-left: 3px solid var(--red);
  border-radius: 4px; background: #f9e9e8; }
.failure-note p { color: #833f43; }
.muted { color: #6b7e85; font-size: 10px; }
.side-stack { display: flex; flex-direction: column; gap: 14px; }
.chart-panel { padding: 18px; }
.chart-panel h2 { margin: 0; font-size: 15px; }
.chart-panel > p { color: var(--muted); font-size: 11px; margin: 6px 0 18px; }
.outcome-bar { display: flex; overflow: hidden; height: 10px; border-radius: 9px; background: #dce7ea; }
.outcome-bar .passed-bar { flex: 0 0 @@PASS_RATE@@%; background: linear-gradient(90deg, #1cbfca, var(--teal)); }
.outcome-bar .failed-bar { flex: 0 0 @@FAIL_RATE@@%; background: linear-gradient(90deg, #ffae67, var(--red)); }
.legend { display: flex; justify-content: space-between; gap: 8px; margin-top: 14px; color: var(--muted); font-size: 11px; }
.legend b { color: var(--text); }
.run-info { padding: 18px; }
.run-info h2 { margin: 0 0 14px; font-size: 15px; }
.info-row { display: flex; justify-content: space-between; gap: 16px; padding: 10px 0;
  border-top: 1px solid #d7e2e5; font-size: 11px; }
.info-row span:first-child { color: var(--muted); }
.info-row span:last-child { text-align: right; overflow-wrap: anywhere; }
.run-alert { display: flex; flex-direction: column; gap: 6px; padding: 13px 15px;
  border: 1px solid #dfc0c2; border-radius: 8px; background: #faeded; color: #704146; font-size: 11px; }
.run-alert strong { color: #a84950; }
.empty-state { display: flex; flex-direction: column; align-items: center; gap: 8px;
  padding: 48px 20px; color: var(--muted); text-align: center; }
.empty-state strong { color: var(--text); font-size: 15px; }
.footer { padding: 25px 0 0; color: #74868e; font-size: 10px; text-align: center; }
.view[hidden] { display: none !important; }
.nav-tabs { display: flex; align-items: center; gap: 7px; }
.nav-tab { border: 1px solid transparent; border-radius: 6px; padding: 8px 12px;
  color: #536a73; background: transparent; cursor: pointer; font: inherit; font-size: 11px; }
.nav-tab.active, .nav-tab:hover { border-color: #c7d8dd; color: var(--text); background: #e5eff2; }
.nav-tab-count { margin-left: 5px; border-radius: 10px; padding: 2px 6px;
  color: #fff; background: var(--cyan); font-size: 9px; font-weight: 800; }
.dashboard-grid { display: grid; grid-template-columns: minmax(270px, .75fr) minmax(0, 1.5fr);
  gap: 15px; margin-top: 16px; }
.chart-panel { min-height: 270px; }
.donut-wrap { display: flex; align-items: center; gap: 22px; min-height: 175px; }
.donut { position: relative; flex: 0 0 142px; width: 142px; height: 142px; border-radius: 50%;
  background: conic-gradient(var(--teal) 0 @@PASS_RATE@@%, var(--orange) @@PASS_RATE@@% 100%); }
.donut.no-data { background: #d5e0e4; }
.donut::after { position: absolute; inset: 14px; border-radius: 50%; background: #f2f6f7; content: ""; }
.donut-center { position: absolute; z-index: 1; inset: 0; display: flex; flex-direction: column;
  align-items: center; justify-content: center; }
.donut-center strong { color: var(--text); font-size: 27px; }
.donut-center span { color: var(--muted); font-size: 10px; }
.chart-legend { display: flex; flex-direction: column; gap: 13px; }
.chart-legend span { color: var(--muted); font-size: 11px; }
.chart-legend b { display: block; color: var(--text); font-size: 17px; margin-top: 3px; }
.legend-dot { display: inline-block; width: 8px; height: 8px; margin-right: 6px; border-radius: 50%; }
.legend-dot.pass { background: var(--teal); }
.legend-dot.fail { background: var(--orange); }
.case-overview { display: flex; flex-direction: column; }
.case-overview .panel-head { border-bottom: 0; }
.case-card { display: flex; width: calc(100% - 28px); align-items: center; gap: 15px;
  margin: 0 14px 14px; padding: 16px; border: 1px solid #d0dfe3; border-radius: 8px;
  color: var(--text); background: linear-gradient(120deg, #f1f6f7, #e8f0f2);
  cursor: pointer; text-align: left; }
.case-card:hover { border-color: #9bbdc5; background: #e6f0f2; }
.case-id { flex: 0 0 auto; border: 1px solid #c5d8de; border-radius: 5px; padding: 6px 8px;
  color: var(--cyan); font: 10px Consolas, monospace; }
.case-main { display: flex; flex: 1; min-width: 0; flex-direction: column; gap: 5px; }
.case-main strong { font-size: 13px; }
.case-main > span { color: var(--muted); font-size: 10px; line-height: 1.5; }
.case-result { display: flex; flex: 0 0 auto; flex-direction: column; align-items: end; gap: 7px; }
.case-counts { color: var(--muted); font-size: 9px; white-space: nowrap; }
.primary-button, .back-button { align-self: flex-start; border: 1px solid #b6d2d7; border-radius: 6px;
  padding: 9px 13px; color: #2c515c; background: linear-gradient(100deg, #dceef1, #deeee9);
  cursor: pointer; font: inherit; font-size: 11px; font-weight: 700; }
.primary-button { margin: 0 14px 16px; }
.back-button { margin-bottom: 17px; color: #426975; background: #e5eff1; }
.case-list { padding: 16px; }
.case-list .case-card { width: 100%; margin: 0; }
.case-detail-heading { margin: 0 0 20px; }
.case-detail-heading .eyebrow { margin-bottom: 6px; }
.case-detail-heading h2 { margin: 0; font-size: 25px; }
.case-detail-heading p { max-width: 900px; color: var(--muted); line-height: 1.6; }
.case-detail-summary { display: flex; align-items: center; gap: 12px; margin-bottom: 15px; }
.case-detail-summary .metric { flex: 1; min-height: 75px; padding: 13px 15px; }
.case-detail-summary .metric strong { margin-top: 7px; font-size: 19px; }
@media (max-width: 1050px) {
  .overview-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .metadata { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 760px) {
  .topbar { padding: 0 16px; }
  .shell { padding: 22px 14px 34px; }
  .hero { align-items: start; flex-direction: column; }
  .run-id { text-align: left; }
  .overview-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metadata { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .main-grid { grid-template-columns: 1fr; }
  .dashboard-grid { grid-template-columns: 1fr; }
  .top-meta > span:first-child { display: none; }
}
@media (max-width: 430px) {
  .overview-grid { grid-template-columns: 1fr 1fr; gap: 8px; }
  .metric { padding: 13px; }
  .metadata { grid-template-columns: 1fr 1fr; }
  .step-details { grid-template-columns: 1fr; }
  .evidence, .failure-note { grid-column: auto; }
  .donut-wrap { align-items: start; flex-direction: column; }
  .case-card { align-items: start; flex-wrap: wrap; }
  .case-result { align-items: start; margin-left: 50px; }
  .case-detail-summary { align-items: stretch; flex-wrap: wrap; }
  .case-detail-summary .metric { min-width: calc(50% - 6px); }
}
@media print {
  body { background: #fff; color: #17283e; }
  .topbar, .panel, .metric, .meta-card, .step-card { color: #17283e; background: #fff; box-shadow: none; }
  .toolbar { display: none; }
  .shell { max-width: none; padding: 10px; }
  .main-grid { display: block; }
  .side-stack { margin-top: 15px; }
  .step-card, .panel { break-inside: avoid; }
}
</style></head>
<body>
<div class="topbar"><div class="brand"><div class="brand-mark">DA</div>
<div>DA Reporting Tool<small>EXECUTION INSIGHTS</small></div></div>
<div class="top-meta"><span>LOCAL TEST RUN</span>
<nav class="nav-tabs" aria-label="Report navigation">
<button class="nav-tab active" type="button" data-view-target="overview-view">Overview</button>
<button class="nav-tab" type="button" data-view-target="cases-view">Test Cases
<span class="nav-tab-count">@@CASE_COUNT@@</span></button>
</nav></div>
</div>
<main class="shell">
<section class="view" id="overview-view">
<section class="hero"><div><p class="eyebrow">RUN OVERVIEW / @@DATE@@</p>
<h1>Execution dashboard</h1><p>Run summary and test-case results.</p></div>
<div class="run-id">EXECUTION STARTED<strong>@@DATE@@ &nbsp; @@START_TIME@@</strong>
<span>RUN @@RUN_ID@@</span></div></section>
<section class="overview-grid" aria-label="Execution summary">
<div class="metric"><span class="metric-label">Final result</span>
<strong class="@@STATUS_CLASS@@-text">@@STATUS@@</strong></div>
<div class="metric"><span class="metric-label">Test cases</span><strong>@@CASE_COUNT@@</strong></div>
<div class="metric"><span class="metric-label">Test steps</span><strong>@@TOTAL@@</strong></div>
<div class="metric"><span class="metric-label">Passed</span><strong class="passed-text">@@PASSED@@</strong></div>
<div class="metric"><span class="metric-label">Failed</span><strong class="failed-text">@@FAILED@@</strong></div>
<div class="metric"><span class="metric-label">Run duration</span><strong>@@DURATION@@</strong></div>
</section>
<div class="dashboard-grid">
<section class="panel chart-panel"><h2>Step outcome</h2>
<p>Passed and failed steps for this run.</p>
<div class="donut-wrap"><div class="donut @@DONUT_CLASS@@" role="img"
aria-label="@@PASSED@@ steps passed and @@FAILED@@ failed">
<div class="donut-center"><strong>@@TOTAL@@</strong><span>test steps</span></div></div>
<div class="chart-legend"><span><i class="legend-dot pass"></i>Passed<b>@@PASSED@@</b></span>
<span><i class="legend-dot fail"></i>Failed<b>@@FAILED@@</b></span></div></div>
</section>
<section class="panel case-overview"><div class="panel-head"><div>
<h2>Test case overview</h2><p>Review the case summary; open it for step-level details.</p>
</div><span class="count-pill">@@CASE_COUNT@@ CASE</span></div>
@@CASE_CARD@@
<button class="primary-button" type="button" data-view-target="cases-view">Open Test Cases</button>
</section>
</div>
<footer class="footer">Generated locally by Desktop Element Inspector · @@RUN_ID@@</footer>
</section>

<section class="view" id="cases-view" hidden>
<button class="back-button" type="button" data-view-target="overview-view">← Overview</button>
<section class="hero"><div><p class="eyebrow">RUN @@RUN_ID@@</p>
<h1>Test Cases</h1><p>Cases included in this execution report.</p></div>
<div class="run-id">@@DATE@@ &nbsp; @@START_TIME@@</div></section>
<section class="panel"><div class="panel-head"><div><h2>Test case list</h2>
<p>Select a case to view its description and test steps.</p></div>
<span class="count-pill">@@CASE_COUNT@@ CASE</span></div>
<div class="case-list">@@CASE_CARD@@</div></section>
</section>

<section class="view" id="case-detail" hidden>
<button class="back-button" type="button" data-view-target="cases-view">← Test Cases</button>
<section class="case-detail-heading"><p class="eyebrow">@@CASE_ID@@ / TEST CASE</p>
<h2>@@TITLE@@</h2><p>@@DESCRIPTION@@</p></section>
<div class="case-detail-summary">
<div class="metric"><span class="metric-label">Result</span>
<strong class="@@STATUS_CLASS@@-text">@@STATUS@@</strong></div>
<div class="metric"><span class="metric-label">Test steps</span><strong>@@TOTAL@@</strong></div>
<div class="metric"><span class="metric-label">Passed</span><strong class="passed-text">@@PASSED@@</strong></div>
<div class="metric"><span class="metric-label">Failed</span><strong class="failed-text">@@FAILED@@</strong></div>
<div class="metric"><span class="metric-label">Duration</span><strong>@@DURATION@@</strong></div>
</div>
<section class="metadata" id="environment" aria-label="Test case details">
<div class="meta-card"><strong>Application under test</strong><span>@@AUT@@</span></div>
<div class="meta-card"><strong>Browser / platform</strong><span>@@BROWSER@@</span></div>
<div class="meta-card"><strong>Global data sheet</strong><span>@@DATA_SHEET@@</span></div>
<div class="meta-card"><strong>Configuration</strong><span>@@CONFIGURATION@@</span></div>
<div class="meta-card"><strong>Execution started</strong><span>@@DATE@@ @@START_TIME@@</span></div>
</section>
<div class="main-grid">
<section class="panel" id="steps">
<div class="panel-head"><div><h2>Test steps</h2>
<p>Action details, locator information, status, and captured evidence.</p></div>
<span class="count-pill">@@TOTAL@@ TEST STEPS</span></div>
<div class="toolbar" role="group" aria-label="Filter test steps">
<button class="filter active" data-filter="all">All</button>
<button class="filter" data-filter="passed">Passed</button>
<button class="filter" data-filter="failed">Failed</button>
<input class="search" id="step-search" type="search" placeholder="Search test steps..." aria-label="Search test steps">
</div>
@@ERROR_BANNER@@
<div class="step-list" id="step-list">@@STEP_CARDS@@</div>
</section>
<aside class="side-stack">
<section class="panel run-info"><h2>Test case details</h2>
<div class="info-row"><span>Case</span><span>@@CASE_ID@@ · @@TITLE@@</span></div>
<div class="info-row"><span>Description</span><span>@@DESCRIPTION@@</span></div>
<div class="info-row"><span>Application</span><span>@@AUT@@</span></div>
<div class="info-row"><span>Result</span><span class="state-chip @@STATUS_CLASS@@">@@STATUS@@</span></div>
</section>
<section class="panel chart-panel"><h2>Step outcome</h2>
<div class="outcome-bar" role="img" aria-label="@@PASSED@@ passed, @@FAILED@@ failed">
<span class="passed-bar"></span><span class="failed-bar"></span></div>
<div class="legend"><span><b>@@PASSED@@</b> passed</span><span><b>@@FAILED@@</b> failed</span></div>
</section>
</aside>
</div>
<footer class="footer">Generated locally by Desktop Element Inspector · @@RUN_ID@@</footer>
</section>
</main>
<script>
(() => {
  const views = Array.from(document.querySelectorAll(".view"));
  const navButtons = Array.from(document.querySelectorAll(".nav-tab"));
  const showView = (viewId) => {
    views.forEach((view) => { view.hidden = view.id !== viewId; });
    navButtons.forEach((button) => {
      const activeView = viewId === "case-detail" ? "cases-view" : viewId;
      button.classList.toggle("active", button.dataset.viewTarget === activeView);
    });
    window.scrollTo(0, 0);
  };
  document.querySelectorAll("[data-view-target]").forEach((button) => {
    button.addEventListener("click", () => showView(button.dataset.viewTarget));
  });
  document.querySelectorAll("[data-open-case]").forEach((button) => {
    button.addEventListener("click", () => showView(button.dataset.openCase));
  });
  const buttons = Array.from(document.querySelectorAll(".filter"));
  const cards = Array.from(document.querySelectorAll(".step-card"));
  const search = document.getElementById("step-search");
  let activeFilter = "all";
  const applyFilter = () => {
    const query = search.value.toLowerCase().trim();
    cards.forEach((card) => {
      const statusMatches = activeFilter === "all" || card.dataset.status === activeFilter;
      const textMatches = card.textContent.toLowerCase().includes(query);
      card.hidden = !(statusMatches && textMatches);
    });
  };
  buttons.forEach((button) => {
    button.addEventListener("click", () => {
      activeFilter = button.dataset.filter;
      buttons.forEach((item) => item.classList.toggle("active", item === button));
      applyFilter();
    });
  });
  search.addEventListener("input", applyFilter);
})();
</script>
</body></html>
"""
        return re.sub(
            r"@@[A-Z_]+@@",
            lambda match: substitutions[match.group(0)],
            document,
        )

    def write(self):
        if self._written:
            return

        duration = time.perf_counter() - self._started_clock
        document = self._render_report(self._steps, duration)

        report_path = self._report_directory / "{}_report_{}.html".format(
            self._script_path.stem, self._run_id
        )
        report_path.write_text(document, encoding="utf-8")
        self._written = True
        report_uri = report_path.as_uri()
        print("HTML execution report: {}".format(report_path))
        try:
            opened = webbrowser.open(report_uri, new=2)
        except webbrowser.Error as error:
            print("Could not open the report automatically: {}".format(error))
            print("Open it manually: {}".format(report_path))
        else:
            if not opened:
                print("Could not open the report automatically.")
                print("Open it manually: {}".format(report_path))


def build_standalone_report_support():
    """Return the report helper code embedded into saved automation scripts."""
    imports = (
        "import atexit\n"
        "import html\n"
        "import os\n"
        "import re\n"
        "import time\n"
        "import webbrowser\n"
        "from contextlib import contextmanager\n"
        "from datetime import datetime\n"
        "from pathlib import Path\n"
        "from dotenv import load_dotenv\n"
    )
    return (
        imports
        + "\n"
        + inspect.getsource(HtmlExecutionReport)
    )
