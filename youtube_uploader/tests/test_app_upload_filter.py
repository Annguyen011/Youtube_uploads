import unittest
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app as app_module


class UploadFilterTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    @patch("app.upload_manager.create_batch", return_value="batch-id")
    @patch("app.yt_upload.is_authenticated", return_value=True)
    def test_selected_filter_is_saved_for_this_batch(
        self, _authenticated, create_batch
    ):
        with TemporaryDirectory() as upload_dir:
            with patch.object(app_module.config, "UPLOAD_DIR", upload_dir):
                response = self.client.post(
                    "/upload",
                    data={
                        "video": (BytesIO(b"video"), "clip.mp4"),
                        "upload_id": "test-upload",
                        "upload_filter": "short",
                    },
                    content_type="multipart/form-data",
                )

        self.assertEqual(response.status_code, 200)
        options = create_batch.call_args.args[2]
        self.assertEqual(options["filter"], "short")

    def test_setup_saves_short_long_filter_and_deletion_default(self):
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as config_dir:
            with patch.object(app_module.config, "CONFIG_DIR", config_dir), \
                    patch.object(
                        app_module.config, "SETTINGS_FILE",
                        f"{config_dir}/settings.json",
                    ):
                response = self.client.post(
                    "/setup",
                    data={
                        "action": "settings",
                        "upload_filter": "long",
                        "delete_after_upload": "1",
                    },
                )
                saved = app_module.app_settings.read_settings()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(saved["upload_filter"], "long")
        self.assertTrue(saved["delete_after_upload"])

    @patch("app.scheduler.get", side_effect=[
        {"status": "scheduled"},
        {"status": "uploading"},
    ])
    @patch("app.scheduler.delete_job", return_value=True)
    def test_bulk_delete_only_removes_queued_jobs(self, delete_job, get_job):
        response = self.client.post(
            "/jobs/delete-selected",
            data={"job_ids": ["queued-job", "uploading-job"]},
        )

        self.assertEqual(response.status_code, 302)
        delete_job.assert_called_once_with("queued-job")
        self.assertEqual(get_job.call_count, 2)


if __name__ == "__main__":
    unittest.main()
