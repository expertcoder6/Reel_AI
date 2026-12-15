"""Storage abstraction. Only the local backend is implemented in V1."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Protocol

from app.core.exceptions import AppError


class Storage(Protocol):
    def path(self, key: str) -> Path: ...
    def put_file(self, source: Path, key: str) -> int: ...
    def put_bytes(self, data: bytes, key: str) -> int: ...
    def delete_prefix(self, prefix: str) -> None: ...


_KEY = re.compile(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*(/[A-Za-z0-9_\-]+\.[A-Za-z0-9]+)?$")


class LocalStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key: str) -> Path:
        if not _KEY.match(key):
            raise AppError("VALIDATION_ERROR", "Invalid storage key.")
        resolved = (self.root / key).resolve()
        if not resolved.is_relative_to(self.root):
            raise AppError("VALIDATION_ERROR", "Invalid storage key.")
        return resolved

    def put_file(self, source: Path, key: str) -> int:
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        shutil.copyfile(source, partial)
        partial.replace(target)  # atomic: readers never see half a file
        return target.stat().st_size

    def put_bytes(self, data: bytes, key: str) -> int:
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return len(data)

    def delete_prefix(self, prefix: str) -> None:
        shutil.rmtree(self.path(prefix), ignore_errors=True)
