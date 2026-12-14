"""Windows user-scoped protection for desktop automation test data."""

import base64
import ctypes
import json
import os
from pathlib import Path
from typing import Dict


_PREFIX = "dpapi:v1:"


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi():
    if os.name != "nt":
        raise OSError("Protected test data is supported only on Windows.")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.c_wchar_p,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = ctypes.c_int
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32, kernel32


def protect_test_data(value: str) -> str:
    """Encrypt a value so only the current Windows user can decrypt it."""
    crypt32, kernel32 = _dpapi()
    encoded = value.encode("utf-8")
    source_buffer = ctypes.create_string_buffer(encoded)
    source = _DataBlob(
        len(encoded),
        ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)),
    )
    protected = _DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(source),
        "GDA desktop automation test data",
        None,
        None,
        None,
        0x01,
        ctypes.byref(protected),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ciphertext = ctypes.string_at(protected.pbData, protected.cbData)
    finally:
        kernel32.LocalFree(protected.pbData)
    return _PREFIX + base64.b64encode(ciphertext).decode("ascii")


def unprotect_test_data(value: str) -> str:
    """Decrypt a DPAPI-protected test-data value for local execution."""
    if not value.startswith(_PREFIX):
        raise ValueError("The selected test data is not DPAPI-encrypted.")
    crypt32, kernel32 = _dpapi()
    try:
        ciphertext = base64.b64decode(
            value[len(_PREFIX):].encode("ascii"),
            validate=True,
        )
    except (UnicodeEncodeError, ValueError) as error:
        raise ValueError("The protected test data is malformed.") from error
    source_buffer = ctypes.create_string_buffer(ciphertext)
    source = _DataBlob(
        len(ciphertext),
        ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)),
    )
    plaintext = _DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(plaintext),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(
            plaintext.pbData, plaintext.cbData
        ).decode("utf-8")
    finally:
        kernel32.LocalFree(plaintext.pbData)


def write_protected_test_data(path: Path, values: Dict[str, str]) -> None:
    """Persist values as DPAPI ciphertext in a local JSON sidecar."""
    encrypted = {
        key: protect_test_data(value)
        for key, value in values.items()
    }
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary_path.write_text(
            json.dumps(encrypted, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(str(temporary_path), str(path))
    except OSError:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass
        raise


def standalone_vault_support() -> str:
    """Return runtime code for loading the encrypted sidecar in saved tests."""
    return (
        "def _load_protected_test_data(key):\n"
        "    vault_path = Path(__file__).resolve().with_name("
        "'.test_data.vault')\n"
        "    if not vault_path.is_file():\n"
        "        return None\n"
        "    try:\n"
        "        with vault_path.open('r', encoding='utf-8') as vault_file:\n"
        "            encrypted_values = json.load(vault_file)\n"
        "    except (OSError, ValueError) as error:\n"
        "        raise RuntimeError('Could not read protected test data: "
        "{}'.format(error))\n"
        "    encrypted = encrypted_values.get(key)\n"
        "    if encrypted is None:\n"
        "        return None\n"
        "    prefix = 'dpapi:v1:'\n"
        "    if not isinstance(encrypted, str) or not "
        "encrypted.startswith(prefix):\n"
        "        raise RuntimeError('Protected test data has an invalid "
        "format.')\n"
        "    ciphertext = base64.b64decode("
        "encrypted[len(prefix):].encode('ascii'), validate=True)\n"
        "    class _DataBlob(ctypes.Structure):\n"
        "        _fields_ = [('cbData', ctypes.c_uint32), "
        "('pbData', ctypes.POINTER(ctypes.c_ubyte))]\n"
        "    source_buffer = ctypes.create_string_buffer(ciphertext)\n"
        "    source = _DataBlob(len(ciphertext), ctypes.cast("
        "source_buffer, ctypes.POINTER(ctypes.c_ubyte)))\n"
        "    plaintext = _DataBlob()\n"
        "    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)\n"
        "    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)\n"
        "    crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(_DataBlob), "
        "ctypes.POINTER(ctypes.c_wchar_p), ctypes.POINTER(_DataBlob), "
        "ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, "
        "ctypes.POINTER(_DataBlob)]\n"
        "    crypt32.CryptUnprotectData.restype = ctypes.c_int\n"
        "    kernel32.LocalFree.argtypes = [ctypes.c_void_p]\n"
        "    kernel32.LocalFree.restype = ctypes.c_void_p\n"
        "    if not crypt32.CryptUnprotectData(ctypes.byref(source), None, "
        "None, None, None, 0x01, ctypes.byref(plaintext)):\n"
        "        raise ctypes.WinError(ctypes.get_last_error())\n"
        "    try:\n"
        "        return ctypes.string_at(plaintext.pbData, "
        "plaintext.cbData).decode('utf-8')\n"
        "    finally:\n"
        "        kernel32.LocalFree(plaintext.pbData)\n"
        "\n"
        "def _prompt_test_data(key, prompt, sensitive=False):\n"
        "    value = os.environ.get(key)\n"
        "    if value is None:\n"
        "        value = _load_protected_test_data(key)\n"
        "    if value is not None:\n"
        "        return value\n"
        "    import tkinter as _tk\n"
        "    from tkinter import simpledialog as _simpledialog\n"
        "    root = _tk.Tk()\n"
        "    root.withdraw()\n"
        "    try:\n"
        "        value = _simpledialog.askstring(\n"
        "            'Sensitive test data' if sensitive else 'Test data',\n"
        "            prompt,\n"
        "            show='*' if sensitive else None,\n"
        "            parent=root,\n"
        "        )\n"
        "    finally:\n"
        "        root.destroy()\n"
        "    if value is None:\n"
        "        raise RuntimeError('Test data entry was cancelled.')\n"
        "    return value\n"
    )
