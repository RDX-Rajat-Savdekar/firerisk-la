"""Raw files are written once, with a sidecar saying where and when they came from."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"


def _write(path: Path, content: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(content)
    tmp.replace(path)


def _readable(meta_path: Path) -> bool:
    try:
        json.loads(meta_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    return True


def _fetched(path: Path) -> str:
    meta_path = path.with_name(path.name + ".meta.json")
    return json.loads(meta_path.read_text())["fetched_at_utc"] if _readable(meta_path) else ""


def save_raw(source: str, name: str, content: bytes, url: str, root: Path = RAW) -> Path:
    """Rerun-safe: identical content is a no-op; changed content gets a new name, never an overwrite."""
    digest = hashlib.sha256(content).hexdigest()
    path = base = root / source / name
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        path = path.with_name(f"{path.stem}.{digest[:8]}{path.suffix}")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Sidecar first: a data file never appears without one. Also repairs a missing or truncated sidecar.
    meta_path = path.with_name(path.name + ".meta.json")
    # An answer that returns to earlier content (A, B, A) must count as the newest again.
    versions = [base, *base.parent.glob(f"{base.stem}.{'?' * 8}{base.suffix}")]
    again = path.exists() and _readable(meta_path) and any(_fetched(v) > _fetched(path) for v in versions)
    if again or not (path.exists() and _readable(meta_path)):
        fetched = (datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) if path.exists() and not again
                   else datetime.now(timezone.utc))
        meta = {"url": url, "fetched_at_utc": fetched.isoformat(), "sha256": digest}
        _write(meta_path, json.dumps(meta, indent=2).encode())
    if not path.exists():
        _write(path, content)
    return path
