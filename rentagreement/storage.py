"""Document storage for generated PDFs and certificates on local disk."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


class DocumentStore:
    """Content-addressed-ish local storage. Swap for S3/GCS by implementing the same 3 methods."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, agreement_id: str, name: str, data: bytes) -> tuple[str, str]:
        if not (_SAFE.match(agreement_id) and _SAFE.match(name)):
            raise ValueError("unsafe document path")
        folder = self.root / agreement_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        return str(path.relative_to(self.root)), hashlib.sha256(data).hexdigest()

    def get(self, relative: str) -> bytes:
        path = (self.root / relative).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("path escapes storage root")
        return path.read_bytes()

    def path(self, relative: str) -> Path:
        return (self.root / relative).resolve()
