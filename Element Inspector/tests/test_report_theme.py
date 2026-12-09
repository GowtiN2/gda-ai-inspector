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


if __name__ == "__main__":
    unittest.main()
