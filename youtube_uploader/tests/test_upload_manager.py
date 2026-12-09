import unittest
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


if __name__ == "__main__":
    unittest.main()
