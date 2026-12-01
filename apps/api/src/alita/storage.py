"""Object storage interface. Local disk now; S3-compatible later."""

import hashlib
import uuid
from pathlib import Path
from typing import Protocol

from alita.config import settings


class ObjectStore(Protocol):
    def put(self, institution_id: uuid.UUID, data: bytes, suffix: str) -> str: ...

    def get(self, key: str) -> bytes: ...

    def path(self, key: str) -> Path: ...

    def put_at(self, key: str, data: bytes) -> None: ...

    def delete(self, key: str) -> None: ...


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

    def path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("Invalid storage key")
        return path

    def get(self, key: str) -> bytes:
        return self.path(key).read_bytes()

    def put_at(self, key: str, data: bytes) -> None:
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def delete(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)


def get_store() -> ObjectStore:
    return LocalDiskStore(settings.storage_dir)
