import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yt_upload
from scheduler import Scheduler


class ScheduledUploadCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.jobs_file = os.path.join(self.temp_dir.name, "jobs.json")
        self.scheduler = Scheduler(self.jobs_file)
        self.job_path = os.path.join(self.temp_dir.name, "scheduled.mp4")
        with open(self.job_path, "wb") as video:
            video.write(b"video")
        self.job = {
            "id": "scheduled-cleanup-test",
            "path": self.job_path,
            "meta": {"title": "scheduled video", "delete_after": True},
            "status": "scheduled",
        }
        self.scheduler._jobs[self.job["id"]] = self.job

    def tearDown(self):
        self.temp_dir.cleanup()

    @patch(
        "yt_upload.upload_video",
        return_value=("video-id", "https://youtube.com/watch?v=video-id"),
    )
    def test_successful_scheduled_upload_deletes_file(self, _upload_video):
        self.scheduler._execute(self.job)

        self.assertEqual(self.scheduler.get(self.job["id"])["status"], "done")
        self.assertFalse(os.path.exists(self.job_path))

    @patch(
        "yt_upload.upload_video",
        side_effect=yt_upload.YouTubeError("upload failed"),
    )
    def test_failed_scheduled_upload_keeps_file(self, _upload_video):
        self.scheduler._execute(self.job)

        self.assertEqual(self.scheduler.get(self.job["id"])["status"], "error")
        self.assertTrue(os.path.exists(self.job_path))


if __name__ == "__main__":
    unittest.main()
