import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import upload_manager
import yt_upload


class UploadLimitBatchTests(unittest.TestCase):
    def setUp(self):
        self.batch_id = "upload-limit-test"
        upload_manager._batches[self.batch_id] = {
            "id": self.batch_id,
            "mode": "now",
            "total": 2,
            "items": [
                {
                    "path": "/tmp/first.mp4",
                    "filename": "first.mp4",
                    "meta": {"title": "first"},
                    "status": "pending",
                },
                {
                    "path": "/tmp/second.mp4",
                    "filename": "second.mp4",
                    "meta": {"title": "second"},
                    "status": "pending",
                },
            ],
        }

    def tearDown(self):
        upload_manager._batches.pop(self.batch_id, None)

    @patch("upload_manager._save_batch")
    @patch(
        "upload_manager.yt_upload.upload_video",
        side_effect=yt_upload.UploadLimitExceeded("Reached upload limit"),
    )
    def test_limit_stops_unstarted_items(self, upload_video, _save_batch):
        upload_manager._process_item(self.batch_id, 0)
        upload_manager._process_item(self.batch_id, 1)

        batch = upload_manager._batches[self.batch_id]
        self.assertEqual(batch["items"][0]["status"], "error")
        self.assertEqual(batch["items"][1]["status"], "skipped")
        self.assertIn("batch đã dừng", batch["items"][1]["error"])
        upload_video.assert_called_once()


class PerVideoCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.batch_id = "per-video-cleanup-test"
        self.paths = []
        items = []
        for name in ("success.mp4", "failure.mp4"):
            directory = os.path.join(self.temp_dir.name, name)
            os.makedirs(directory)
            path = os.path.join(directory, name)
            with open(path, "wb") as video:
                video.write(b"video")
            self.paths.append(path)
            items.append({
                "path": path,
                "filename": name,
                "meta": {"title": name},
                "status": "pending",
            })

        upload_manager._batches[self.batch_id] = {
            "id": self.batch_id,
            "mode": "now",
            "total": len(items),
            "options": {"delete_after": True},
            "items": items,
        }

    def tearDown(self):
        upload_manager._batches.pop(self.batch_id, None)
        self.temp_dir.cleanup()

    @patch("upload_manager._save_batch")
    @patch(
        "upload_manager.yt_upload.upload_video",
        side_effect=[
            ("video-id", "https://youtube.com/watch?v=video-id"),
            yt_upload.YouTubeError("upload failed"),
        ],
    )
    def test_successful_video_is_deleted_without_deleting_failed_video(
        self, _upload_video, _save_batch
    ):
        upload_manager._process_item(self.batch_id, 0)
        upload_manager._process_item(self.batch_id, 1)

        batch = upload_manager._batches[self.batch_id]
        self.assertEqual(batch["items"][0]["status"], "done")
        self.assertFalse(os.path.exists(self.paths[0]))
        self.assertEqual(batch["items"][1]["status"], "error")
        self.assertTrue(os.path.exists(self.paths[1]))

    @patch("upload_manager._save_batch")
    @patch("upload_manager.yt_upload.upload_video")
    @patch("upload_manager.media_probe.probe_video", return_value={"kind": "long"})
    def test_filtered_out_video_is_kept(
        self, _probe_video, upload_video, _save_batch
    ):
        batch = upload_manager._batches[self.batch_id]
        batch["options"]["filter"] = "short"

        upload_manager._process_item(self.batch_id, 0)

        self.assertEqual(batch["items"][0]["status"], "skipped")
        self.assertTrue(os.path.exists(self.paths[0]))
        upload_video.assert_not_called()

    @patch("upload_manager._save_batch")
    @patch("upload_manager.cleanup_upload", side_effect=PermissionError("denied"))
    @patch(
        "upload_manager.yt_upload.upload_video",
        return_value=("video-id", "https://youtube.com/watch?v=video-id"),
    )
    def test_cleanup_failure_keeps_success_status_and_reports_warning(
        self, _upload_video, _cleanup_upload, _save_batch
    ):
        upload_manager._process_item(self.batch_id, 0)

        item = upload_manager._batches[self.batch_id]["items"][0]
        self.assertEqual(item["status"], "done")
        self.assertTrue(os.path.exists(self.paths[0]))
        self.assertIn("Upload thành công nhưng không xóa được", item["error"])


if __name__ == "__main__":
    unittest.main()
