import sys
import tempfile
import unittest
from pathlib import Path


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from html_report import HtmlExecutionReport


class ReportThemeTests(unittest.TestCase):
    def test_report_uses_a_tinted_light_theme(self):
        with tempfile.TemporaryDirectory() as directory:
            report = HtmlExecutionReport(Path(directory) / "sample_case.py")
            document = report._render_report([], 0)

        style = document.split("<style>", 1)[1].split("</style>", 1)[0]
        self.assertIn("color-scheme: light", style)
        self.assertIn("--page: #eaf0f3", style)
        self.assertIn("background: #e3ecef", style)
        self.assertNotIn("color-scheme: dark", style)
        self.assertNotIn("--page: #07182e", style)
        self.assertIn('<div class="brand-mark">DA</div>', document)
        self.assertIn("DA Reporting Tool", document)
        self.assertNotIn("DESKTOP FLOW", document)

    def test_report_describes_checkbox_and_dropdown_actions(self):
        self.assertIn(
            "User checks the Remember me.",
            HtmlExecutionReport._describe_step(
                {"action": "Check", "description": "Remember me", "comments": ""}
            ),
        )
        self.assertIn(
            "is checked",
            HtmlExecutionReport._describe_step(
                {
                    "action": "Verify checked",
                    "description": "Remember me",
                    "comments": "",
                }
            ),
        )
        self.assertIn(
            "User selects the configured option in the City dropdown.",
            HtmlExecutionReport._describe_step(
                {
                    "action": "Select",
                    "description": "City",
                    "comments": "control_type='ComboBox'",
                }
            ),
        )
        self.assertIn(
            "User presses the configured key in the username field.",
            HtmlExecutionReport._describe_step(
                {
                    "action": "Press key",
                    "description": "username field",
                    "comments": "",
                }
            ),
        )

    def test_sensitive_data_disables_screenshots_for_the_rest_of_the_run(self):
        class ScreenshotTarget:
            def __init__(self):
                self.capture_count = 0

            def capture_as_image(self):
                self.capture_count += 1
                return None

        with tempfile.TemporaryDirectory() as directory:
            report = HtmlExecutionReport(Path(directory) / "sample_case.py")
            target = ScreenshotTarget()
            report.set_screenshot_target(target)
            report.mark_sensitive_data()

            with report.step(1, "Password", "Type", "[REDACTED]"):
                pass

        self.assertEqual(target.capture_count, 0)
        self.assertIn(
            "Screenshot omitted to protect sensitive test data.",
            report._steps[0]["comments"],
        )


if __name__ == "__main__":
    unittest.main()
