import unittest
from unittest.mock import patch

import app as app_module


class ChannelVideoRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    @patch("app.yt_upload.list_channel_videos", return_value=[])
    @patch("app.yt_upload.is_authenticated", return_value=True)
    @patch("app.scheduler.get_jobs", return_value=[])
    def test_channel_video_endpoint_returns_videos(
        self, _jobs, _authenticated, _videos
    ):
        response = self.client.get("/channel-videos")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"ok": True, "videos": []})

    @patch("app.yt_upload.list_channel_videos", return_value=[
        {
            "id": "owned-video",
            "title": "My video",
            "status": "posted",
            "time": "2026-12-07T10:00:00Z",
            "url": "https://www.youtube.com/watch?v=owned-video",
        }
    ])
    @patch("app.yt_upload.is_authenticated", return_value=True)
    def test_video_page_lists_video_with_delete_confirmation(
        self, _authenticated, _videos
    ):
        response = self.client.get("/videos")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"My video", response.data)
        self.assertIn(b"X\xc3\xb3a video", response.data)

    @patch("app.yt_upload.delete_channel_video")
    @patch("app.yt_upload.list_channel_videos", return_value=[
        {"id": "owned-video", "title": "My video"}
    ])
    @patch("app.yt_upload.is_authenticated", return_value=True)
    def test_delete_route_only_deletes_a_video_from_channel_list(
        self, _authenticated, _videos, delete_video
    ):
        response = self.client.post("/videos/owned-video/delete")

        self.assertEqual(response.status_code, 302)
        delete_video.assert_called_once_with("owned-video")

    @patch("app.yt_upload.delete_channel_video")
    @patch("app.yt_upload.list_channel_videos", return_value=[])
    @patch("app.yt_upload.is_authenticated", return_value=True)
    def test_delete_route_rejects_video_not_in_channel_list(
        self, _authenticated, _videos, delete_video
    ):
        response = self.client.post("/videos/not-owned/delete")

        self.assertEqual(response.status_code, 302)
        delete_video.assert_not_called()

    @patch("app.yt_upload.delete_channel_video")
    @patch("app.yt_upload.list_channel_videos", return_value=[
        {"id": "owned-1", "title": "V1"},
        {"id": "owned-2", "title": "V2"},
    ])
    @patch("app.yt_upload.is_authenticated", return_value=True)
    def test_bulk_delete_only_deletes_owned_videos(
        self, _authenticated, _videos, delete_video
    ):
        response = self.client.post(
            "/videos/delete-selected",
            data={"video_ids": ["owned-1", "not-owned", "owned-2"]},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            [c.args[0] for c in delete_video.call_args_list],
            ["owned-1", "owned-2"],
        )

    def test_cleanup_uploads_removes_only_orphan_files(self):
        import os
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as upload_dir:
            orphan_dir = os.path.join(upload_dir, "tmp_orphan")
            protected_dir = os.path.join(upload_dir, "tmp_protected")
            os.makedirs(orphan_dir)
            os.makedirs(protected_dir)
            orphan_file = os.path.join(orphan_dir, "old.mp4")
            protected_file = os.path.join(protected_dir, "pending.mp4")
            with open(orphan_file, "wb") as f:
                f.write(b"old")
            with open(protected_file, "wb") as f:
                f.write(b"keep")

            with patch.object(app_module.config, "UPLOAD_DIR", upload_dir), \
                    patch("app.scheduler.get_jobs", return_value=[
                        {"status": "scheduled", "path": protected_file}
                    ]), \
                    patch("app.upload_manager.list_batches", return_value=[]):
                response = self.client.post("/cleanup-uploads")

            self.assertEqual(response.status_code, 302)
            self.assertFalse(os.path.exists(orphan_file))
            self.assertTrue(os.path.exists(protected_file))


if __name__ == "__main__":
    unittest.main()
