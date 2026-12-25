"""Serve only raster images cited by an owned, persisted assistant message."""
from __future__ import annotations

import json
from pathlib import Path

from app.database import ROOT, connect_db

VISUAL_ROOT = ROOT / "data" / "visual_assets"
MAX_IMAGES = 3
MAX_BYTES = 20 * 1024 * 1024
MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def selected_visual_indices(citations: list) -> list[int]:
    """Use citation order (first appearance in the answer), not raw search hits."""
    seen = set()
    selected = []
    for index, citation in enumerate(citations):
        if not isinstance(citation, dict) or citation.get("chunk_type") != "visual_asset":
            continue
        path, chunk_id = citation.get("image_path"), citation.get("chunk_id")
        if not isinstance(path, str) or not path.strip() or not isinstance(chunk_id, str) or not chunk_id.strip():
            continue
        if path in seen:
            continue
        seen.add(path)
        selected.append(index)
        if len(selected) == MAX_IMAGES:
            break
    return selected


def _read_image(relative: str) -> tuple[bytes, str] | None:
    # Corpus paths use POSIX-style relative names, even on Windows.
    parts = relative.split("/")
    if (len(parts) < 2 or parts[0] != "visual_assets"
            or any(not p or p in (".", "..") or p.endswith((" ", "."))
                   or any(ch in p for ch in ("\\", ":", "\x00")) for p in parts)):
        return None
    try:
        root = VISUAL_ROOT.resolve(strict=True)
        path = root.joinpath(*parts[1:]).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            return None
        media = MEDIA_TYPES.get(path.suffix.lower())
        if media is None:
            return None
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return None
        # Do not serve arbitrary content or active XML/SVG as an image.
        valid = (
            (media == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
            or (media == "image/jpeg" and data.startswith(b"\xff\xd8\xff"))
            or (media == "image/webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        )
        return (data, media) if valid else None
    except (OSError, ValueError, RuntimeError):
        return None


def get_cited_image(user_id: int, session_id: str, message_id: int, citation_index: int) -> tuple[bytes, str] | None:
    conn = connect_db()
    try:
        row = conn.execute(
            """SELECT m.citations_json FROM messages m JOIN sessions s ON s.id=m.session_id
               WHERE m.id=? AND m.session_id=? AND s.user_id=? AND m.role='assistant'""",
            (message_id, session_id, user_id),
        ).fetchone()
        if row is None:
            return None
        try:
            citations = json.loads(row["citations_json"] or "[]")
        except (TypeError, ValueError):
            return None
        if not isinstance(citations, list) or citation_index not in selected_visual_indices(citations):
            return None
        cited = citations[citation_index]
        chunk = conn.execute(
            "SELECT image_path FROM chunks WHERE id=? AND chunk_type='visual_asset'",
            (cited["chunk_id"],),
        ).fetchone()
        # Historical answers may cite logically deleted versions. The immutable
        # saved citation and retained corpus record, not current searchability,
        # authorize access. Never accept a filesystem path from a request.
        if chunk is None or chunk["image_path"] != cited["image_path"]:
            return None
        relative = chunk["image_path"]
    finally:
        conn.close()
    return _read_image(relative)
