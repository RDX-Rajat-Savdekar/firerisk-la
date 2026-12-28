"""Storage backend protocol and implementations (local Parquet/files + optional GCS adapter).

Defaults to LocalStorage rooted at ``data/processed``. Set ``FIRERISK_STORAGE_URI=gs://bucket/prefix``
(with ``google-cloud-storage`` installed and ADC configured) to use ``GCSStorageAdapter``.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol, runtime_checkable

import pandas as pd

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "data" / "processed"


@runtime_checkable
class StorageBackend(Protocol):
    """Minimal object-storage interface for pipeline artifacts and API reads."""

    backend_name: str

    def exists(self, key: str) -> bool: ...
    def read_bytes(self, key: str) -> bytes: ...
    def write_bytes(self, key: str, data: bytes) -> None: ...
    def read_parquet(self, key: str) -> pd.DataFrame: ...
    def read_json(self, key: str) -> dict: ...
    def list_prefix(self, prefix: str) -> list[str]: ...
    def stat(self, key: str) -> dict | None: ...


class LocalStorage:
    """Atomic filesystem-backed storage with path-traversal protection."""

    backend_name = "local"

    def __init__(self, root: Path = DEFAULT_ROOT) -> None:
        self.root = Path(root).resolve()

    def _resolve(self, key: str) -> Path:
        clean = key.lstrip("/")
        path = (self.root / clean).resolve()
        if path != self.root and not path.is_relative_to(self.root):
            raise ValueError(f"Path traversal rejected for key {key!r}")
        return path

    def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()

    def read_bytes(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def write_bytes(self, key: str, data: bytes) -> None:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def read_parquet(self, key: str) -> pd.DataFrame:
        return pd.read_parquet(self._resolve(key))

    def read_json(self, key: str) -> dict:
        return json.loads(self._resolve(key).read_text(encoding="utf-8"))

    def list_prefix(self, prefix: str = "") -> list[str]:
        base = self._resolve(prefix) if prefix else self.root
        if not base.exists():
            return []
        if base.is_file():
            return [base.relative_to(self.root).as_posix()]
        return sorted(p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file())

    def stat(self, key: str) -> dict | None:
        path = self._resolve(key)
        if not path.is_file():
            return None
        s = path.stat()
        return {
            "key": key,
            "size_bytes": s.st_size,
            "mtime_utc": datetime.fromtimestamp(s.st_mtime, tz=timezone.utc).isoformat(),
            "backend": self.backend_name,
        }


class GCSStorageAdapter:
    """Optional Google Cloud Storage backend (lazy dependency, zero fake credentials)."""

    backend_name = "gcs"

    def __init__(self, bucket: str, prefix: str = "") -> None:
        try:
            from google.cloud import storage  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Install google-cloud-storage and configure Application Default Credentials "
                "to enable GCSStorageAdapter."
            ) from exc
        self.bucket_name = bucket
        self.prefix = prefix.strip("/")
        self._client = storage.Client()
        self._bucket = self._client.bucket(bucket)

    def _blob_name(self, key: str) -> str:
        clean = key.lstrip("/")
        return f"{self.prefix}/{clean}" if self.prefix else clean

    def exists(self, key: str) -> bool:
        return bool(self._bucket.blob(self._blob_name(key)).exists())

    def read_bytes(self, key: str) -> bytes:
        return self._bucket.blob(self._blob_name(key)).download_as_bytes()

    def write_bytes(self, key: str, data: bytes) -> None:
        self._bucket.blob(self._blob_name(key)).upload_from_string(data)

    def read_parquet(self, key: str) -> pd.DataFrame:
        return pd.read_parquet(io.BytesIO(self.read_bytes(key)))

    def read_json(self, key: str) -> dict:
        return json.loads(self.read_bytes(key).decode("utf-8"))

    def list_prefix(self, prefix: str = "") -> list[str]:
        full = self._blob_name(prefix) if prefix else self.prefix
        out = []
        for blob in self._client.list_blobs(self._bucket, prefix=full):
            name = blob.name
            if self.prefix and name.startswith(f"{self.prefix}/"):
                name = name[len(self.prefix) + 1 :]
            out.append(name)
        return sorted(out)

    def stat(self, key: str) -> dict | None:
        blob = self._bucket.get_blob(self._blob_name(key))
        if blob is None:
            return None
        return {
            "key": key,
            "size_bytes": blob.size,
            "mtime_utc": blob.updated.astimezone(timezone.utc).isoformat() if blob.updated else None,
            "backend": self.backend_name,
        }


def storage_from_env(default_root: Path = DEFAULT_ROOT) -> StorageBackend:
    """Return GCSStorageAdapter when FIRERISK_STORAGE_URI=gs://bucket[/prefix], else LocalStorage."""
    uri = os.environ.get("FIRERISK_STORAGE_URI", "").strip()
    if uri.startswith("gs://"):
        rest = uri[len("gs://") :]
        bucket, _, prefix = rest.partition("/")
        if not bucket:
            raise ValueError(f"Invalid FIRERISK_STORAGE_URI: {uri!r}")
        return GCSStorageAdapter(bucket=bucket, prefix=prefix)
    return LocalStorage(default_root)
