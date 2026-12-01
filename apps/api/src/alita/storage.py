"""Object storage interface. Local disk now; S3-compatible later."""

import hashlib
import uuid
from pathlib import Path
from typing import Protocol

from alita.config import settings


class ObjectStore(Protocol):
    def put(self, institution_id: uuid.UUID, data: bytes, suffix: str) -> str: ...

    def get(self, key: str) -> bytes: ...


class LocalDiskStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, institution_id: uuid.UUID, data: bytes, suffix: str) -> str:
        digest = hashlib.sha256(data).hexdigest()
        key = f"{institution_id}/{digest[:2]}/{uuid.uuid4().hex}{suffix}"
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("Invalid storage key")
        return path.read_bytes()


def get_store() -> ObjectStore:
    return LocalDiskStore(settings.storage_dir)
