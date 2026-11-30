"""Private content-addressed minimized artifacts; never public HTTP paths."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.nfp_contract import NfpError, canonical


def _path(root: Path, key: str) -> Path:
    if not re.fullmatch(r"(?:nfp|accepted/N-FP)/[a-f0-9-]{36}/[a-f0-9]{64}\.json", key):
        raise NfpError("nfp_artifact_integrity")
    root = root.resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root):
        raise NfpError("nfp_artifact_integrity")
    return path


def write_artifact(root: Path, document: dict, *, prefix: str):
    data = canonical(document)
    sha = hashlib.sha256(data).hexdigest()
    key = f"{prefix}/{sha}.json"
    path = _path(root, key)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            os.chmod(temporary, 0o600)
            stream.write(data)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return key, sha


def read_artifact(root: Path, key: str, sha: str, max_bytes: int):
    try:
        path = _path(root, key)
        with path.open("rb") as stream:
            data = stream.read(max_bytes + 1)
        if len(data) > max_bytes or hashlib.sha256(data).hexdigest() != sha:
            raise NfpError("nfp_artifact_integrity")
        return json.loads(data)
    except (OSError, ValueError):
        raise NfpError("nfp_artifact_integrity") from None
