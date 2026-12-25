from __future__ import annotations

import base64
import ctypes
import json
import os
import threading
from pathlib import Path
from typing import Protocol


class SecureStorage(Protocol):
    def get(self, key: str) -> bytes | None:
        ...

    def set(self, key: str, value: bytes) -> None:
        ...

    def set_text(self, key: str, value: str) -> None:
        ...

    def get_text(self, key: str) -> str | None:
        ...

    def delete(self, key: str) -> None:
        ...


class DPAPISecureStorage:
    def __init__(self, path: Path):
        if os.name != "nt":
            raise RuntimeError("DPAPI secure storage is only available on Windows")
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._crypt32 = ctypes.WinDLL("crypt32.dll")
        self._kernel32 = ctypes.WinDLL("kernel32.dll")
        self._configure_api()
        self._lock = threading.Lock()

    def _configure_api(self) -> None:
        class DataBlob(ctypes.Structure):
            _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.c_void_p)]

        self._DataBlob = DataBlob
        protect = self._crypt32.CryptProtectData
        protect.argtypes = [
            ctypes.POINTER(DataBlob), ctypes.c_wchar_p, ctypes.POINTER(DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(DataBlob),
        ]
        protect.restype = ctypes.c_int
        unprotect = self._crypt32.CryptUnprotectData
        unprotect.argtypes = [
            ctypes.POINTER(DataBlob), ctypes.c_wchar_p, ctypes.POINTER(DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(DataBlob),
        ]
        unprotect.restype = ctypes.c_int
        self._kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        self._kernel32.LocalFree.restype = ctypes.c_void_p

    def _load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, values: dict[str, str]) -> None:
        temporary = self.path.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps(values), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, self.path)

    def _protect(self, value: bytes) -> str:
        buffer = ctypes.create_string_buffer(value)
        input_blob = self._DataBlob(len(value), ctypes.addressof(buffer))
        output_blob = self._DataBlob()
        result = self._crypt32.CryptProtectData(
            ctypes.byref(input_blob), None, None, None, None, 0, ctypes.byref(output_blob)
        )
        if not result:
            raise ctypes.WinError()
        try:
            return base64.b64encode(ctypes.string_at(output_blob.pbData, output_blob.cbData)).decode("ascii")
        finally:
            self._kernel32.LocalFree(output_blob.pbData)

    def _unprotect(self, value: str) -> bytes:
        encrypted = base64.b64decode(value)
        buffer = ctypes.create_string_buffer(encrypted)
        input_blob = self._DataBlob(len(encrypted), ctypes.addressof(buffer))
        output_blob = self._DataBlob()
        result = self._crypt32.CryptUnprotectData(
            ctypes.byref(input_blob), None, None, None, None, 0, ctypes.byref(output_blob)
        )
        if not result:
            raise ctypes.WinError()
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            self._kernel32.LocalFree(output_blob.pbData)

    # The file is re-read on every operation: the hub, the agent and the CLI are
    # separate processes sharing it, and a cached copy would overwrite their changes.
    def get(self, key: str) -> bytes | None:
        with self._lock:
            value = self._load().get(key)
        return self._unprotect(value) if value is not None else None

    def get_text(self, key: str) -> str | None:
        value = self.get(key)
        return value.decode("utf-8") if value is not None else None

    def set(self, key: str, value: bytes) -> None:
        protected = self._protect(value)
        with self._lock:
            values = self._load()
            values[key] = protected
            self._save(values)

    def set_text(self, key: str, value: str) -> None:
        self.set(key, value.encode("utf-8"))

    def delete(self, key: str) -> None:
        with self._lock:
            values = self._load()
            if values.pop(key, None) is not None:
                self._save(values)
