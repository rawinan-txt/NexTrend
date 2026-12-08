"""Content-addressed preservation of raw input files (byte-for-byte copies)."""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from nextrend.config.settings import Settings
from nextrend.storage.db import Database, utcnow

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class RawFile:
    raw_file_id: str
    stored_path: str  # relative to settings.data_dir, POSIX separators
    already_known: bool


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def preserve(db: Database, settings: Settings, path: Path, source_id: str, run_id: str) -> RawFile:
    digest = sha256_file(path)
    row = db.conn.execute(
        "SELECT stored_path FROM raw_file WHERE raw_file_id = ?", [digest]
    ).fetchone()
    if row:
        return RawFile(digest, row[0], already_known=True)

    safe_name = _SAFE.sub("_", path.name)[-80:] or "file"
    rel = Path("raw") / source_id / digest[:2] / f"{digest}__{safe_name}"
    dest = settings.data_dir / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        shutil.copyfile(path, dest)
    db.conn.execute(
        "INSERT INTO raw_file VALUES (?, ?, ?, ?, ?, ?, ?)",
        [digest, source_id, path.name, rel.as_posix(), path.stat().st_size, run_id, utcnow()],
    )
    return RawFile(digest, rel.as_posix(), already_known=False)
