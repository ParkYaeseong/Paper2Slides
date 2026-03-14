from __future__ import annotations

import json
from pathlib import Path
from typing import Any


SESSION_METADATA_FILE = "session_metadata.json"


def metadata_path(session_dir: Path) -> Path:
    return Path(session_dir) / SESSION_METADATA_FILE


def write_session_metadata(
    session_dir: Path,
    *,
    owner_sub: str,
    owner_email: str = "",
    owner_username: str = "",
    owner_name: str = "",
) -> dict[str, Any]:
    payload = {
        "owner_sub": str(owner_sub or "").strip(),
        "owner_email": str(owner_email or "").strip(),
        "owner_username": str(owner_username or "").strip(),
        "owner_name": str(owner_name or "").strip(),
    }
    target = metadata_path(session_dir)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def read_session_metadata(session_dir: Path) -> dict[str, Any]:
    target = metadata_path(session_dir)
    if not target.exists():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def has_session_access(metadata: dict[str, Any], user: dict[str, Any] | None) -> bool:
    if not metadata:
        return bool(user and str(user.get("role") or "") == "admin")
    if user is None:
        return False
    if str(user.get("role") or "") == "admin":
        return True
    owner_sub = str(metadata.get("owner_sub") or "").strip()
    return bool(owner_sub and owner_sub == str(user.get("sub") or "").strip())
