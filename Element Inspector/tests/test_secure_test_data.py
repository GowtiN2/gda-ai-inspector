import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
import base64
import ctypes


INSPECTOR_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSPECTOR_DIRECTORY))

from secure_test_data import (
    protect_test_data,
    standalone_vault_support,
    unprotect_test_data,
    write_protected_test_data,
)


@unittest.skipUnless(os.name == "nt", "Windows DPAPI is required")
class SecureTestDataTests(unittest.TestCase):
    def test_dpapi_round_trip_does_not_expose_plaintext(self):
        secret = "local-secret-987"

        encrypted = protect_test_data(secret)

        self.assertTrue(encrypted.startswith("dpapi:v1:"))
        self.assertNotIn(secret, encrypted)
        self.assertEqual(unprotect_test_data(encrypted), secret)

    def test_vault_persists_only_encrypted_values(self):
        secret = "vault-secret-456"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".test_data.vault"

            write_protected_test_data(path, {"PASSWORD": secret})

            contents = path.read_text(encoding="utf-8")
            stored = json.loads(contents)["PASSWORD"]
            self.assertNotIn(secret, contents)
            self.assertEqual(unprotect_test_data(stored), secret)

    def test_unprotect_rejects_plaintext_values(self):
        with self.assertRaisesRegex(ValueError, "not DPAPI-encrypted"):
            unprotect_test_data("not-encrypted")

    def test_generated_script_helper_loads_protected_sidecar(self):
        secret = "runtime-secret-123"
        with tempfile.TemporaryDirectory() as directory:
            script_path = Path(directory) / "case.py"
            vault_path = Path(directory) / ".test_data.vault"
            write_protected_test_data(vault_path, {"PASSWORD_KEY": secret})
            namespace = {
                "__file__": str(script_path),
                "Path": Path,
                "base64": base64,
                "ctypes": ctypes,
                "json": json,
                "os": os,
            }

            exec(standalone_vault_support(), namespace)

            self.assertEqual(
                namespace["_load_protected_test_data"]("PASSWORD_KEY"),
                secret,
            )


if __name__ == "__main__":
    unittest.main()
