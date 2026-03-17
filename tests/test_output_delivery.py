import asyncio
from pathlib import Path

from api import server


def test_attach_output_links_uses_download_endpoint_for_slides():
    response_data = {"session_id": "session-123", "slides": []}
    pdf_file = {
        "filename": "slides.pdf",
        "relative_path": "demo/paper/fast/slides_academic_medium/20260317/slides.pdf",
    }

    server._attach_output_links(response_data, "session-123", "slides", pdf_file, [])

    assert response_data["ppt_url"] == (
        "/api/outputs/session-123/demo/paper/fast/slides_academic_medium/20260317/slides.pdf"
    )
    assert response_data["ppt_download_url"] == (
        "/api/download/session-123/demo/paper/fast/slides_academic_medium/20260317/slides.pdf"
    )


def test_attach_output_links_uses_image_fallback_for_poster():
    response_data = {"session_id": "session-456", "slides": []}
    image_files = [
        {
            "filename": "poster.png",
            "relative_path": "demo/paper/fast/poster_academic_medium/20260317/poster.png",
        }
    ]

    server._attach_output_links(response_data, "session-456", "poster", None, image_files)

    assert response_data["poster_url"] == (
        "/api/outputs/session-456/demo/paper/fast/poster_academic_medium/20260317/poster.png"
    )
    assert response_data["poster_download_url"] == (
        "/api/download/session-456/demo/paper/fast/poster_academic_medium/20260317/poster.png"
    )


def test_get_output_file_sets_inline_content_disposition(tmp_path, monkeypatch):
    output_dir = tmp_path / "outputs"
    output_dir.mkdir()
    asset_path = output_dir / "poster.png"
    asset_path.write_bytes(b"poster-bytes")

    monkeypatch.setattr(server, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(server, "_require_session_access", lambda session_id, user: Path("/tmp"))

    response = asyncio.run(server.get_output_file("session-789", "poster.png", user={"sub": "user-1"}))

    assert response.headers["content-disposition"] == 'inline; filename="poster.png"'


def test_download_file_keeps_attachment_content_disposition(tmp_path, monkeypatch):
    output_dir = tmp_path / "outputs"
    output_dir.mkdir()
    asset_path = output_dir / "slides.pdf"
    asset_path.write_bytes(b"pdf-bytes")

    monkeypatch.setattr(server, "OUTPUT_DIR", output_dir)
    monkeypatch.setattr(server, "_require_session_access", lambda session_id, user: Path("/tmp"))

    response = asyncio.run(server.download_file("session-987", "slides.pdf", user={"sub": "user-1"}))

    assert response.headers["content-disposition"] == 'attachment; filename="slides.pdf"'
