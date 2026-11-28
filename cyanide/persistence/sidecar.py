"""Sidecar file format: a JSON envelope around the document.

    {
      "schema_version": 1,
      "app": "cyanide",
      "saved_at": 1764316800.123,
      "checksum": "sha256 of the canonical JSON of 'document'",
      "document": { ... see model.schema ... }
    }

The checksum lets us tell a damaged file (bit rot, truncated copy, manual
edit gone wrong) from a valid one, which matters when choosing a backup.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from ..model.document import Document
from ..model.schema import SCHEMA_VERSION, SchemaError, document_from_dict, document_to_dict, migrate


class SidecarError(Exception):
    """The sidecar exists but cannot be trusted."""


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def encode(doc: Document) -> bytes:
    body = document_to_dict(doc)
    env = {
        "schema_version": SCHEMA_VERSION,
        "app": "cyanide",
        "saved_at": round(time.time(), 3),
        "checksum": hashlib.sha256(_canonical(body)).hexdigest(),
        "document": body,
    }
    # Human-readable (indent) — it's the user's data, they may want to look.
    return (json.dumps(env, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def decode(data: bytes) -> Document:
    try:
        env = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise SidecarError(f"not valid JSON: {e}") from e
    if not isinstance(env, dict) or env.get("app") != "cyanide":
        raise SidecarError("not a Cyanide sidecar")
    body = env.get("document")
    checksum = env.get("checksum")
    if not isinstance(body, dict) or not isinstance(checksum, str):
        raise SidecarError("sidecar is missing its document or checksum")
    # verify integrity of what was written *before* migrating it
    if hashlib.sha256(_canonical(body)).hexdigest() != checksum:
        raise SidecarError("checksum mismatch — file is damaged")
    try:
        env = migrate(env)
        return document_from_dict(env["document"])
    except SchemaError as e:
        raise SidecarError(f"invalid document: {e}") from e


def read(path: Path) -> Document:
    try:
        data = path.read_bytes()
    except OSError as e:
        raise SidecarError(f"cannot read {path}: {e}") from e
    return decode(data)
