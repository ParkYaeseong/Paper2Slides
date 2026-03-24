from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
import asyncio
import unittest
from unittest.mock import patch

from fastapi import BackgroundTasks, UploadFile

from api import server


class _DummyTask:
    def add_done_callback(self, callback):
        return None


class TestChatBackgroundDetach(unittest.TestCase):
    def test_chat_schedules_pipeline_with_asyncio_create_task(self):
        with TemporaryDirectory() as tmp_dir:
            upload_dir = Path(tmp_dir) / "uploads"
            upload_dir.mkdir()

            async def fake_run_pipeline_background(*args, **kwargs):
                return None

            scheduled = []

            def fake_create_task(coro):
                scheduled.append(coro)
                coro.close()
                return _DummyTask()

            with (
                patch.object(server, "UPLOAD_DIR", upload_dir),
                patch.object(server, "OIDC", None),
                patch.object(server, "session_manager", server.SessionManager()),
                patch.object(server, "run_pipeline_background", fake_run_pipeline_background),
                patch.object(server.asyncio, "create_task", fake_create_task),
            ):
                upload = UploadFile(filename="demo.md", file=BytesIO(b"# Demo\n"))
                response = asyncio.run(
                    server.chat(
                        background_tasks=BackgroundTasks(),
                        user=None,
                        message="",
                        content="paper",
                        output_type="slides",
                        style="academic",
                        length="medium",
                        density=None,
                        fast_mode="true",
                        session_id=None,
                        files=[upload],
                    )
                )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(scheduled), 1)


if __name__ == "__main__":
    unittest.main()
