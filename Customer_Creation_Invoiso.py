"""Backward-compatible launcher for the customer-creation test case."""
import runpy
from pathlib import Path


test_script = (
    Path(__file__).resolve().parent
    / "Test Cases"
    / "Customer Creation"
    / "Customer_Creation_Invoiso.py"
)
runpy.run_path(str(test_script), run_name="__main__")
