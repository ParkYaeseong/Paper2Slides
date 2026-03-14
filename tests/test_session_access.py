from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.session_access import has_session_access
from api.session_access import read_session_metadata
from api.session_access import write_session_metadata


def test_session_metadata_allows_owner_and_admin(tmp_path):
    session_dir = tmp_path / "session-1"
    session_dir.mkdir()

    write_session_metadata(
        session_dir,
        owner_sub="user-123",
        owner_email="slides@kribb.re.kr",
        owner_username="slides@kribb.re.kr",
        owner_name="Slides User",
    )

    metadata = read_session_metadata(session_dir)

    assert has_session_access(metadata, {"sub": "user-123", "role": "user"}) is True
    assert has_session_access(metadata, {"sub": "admin-1", "role": "admin"}) is True
    assert has_session_access(metadata, {"sub": "user-999", "role": "user"}) is False
