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


if __name__ == "__main__":
    unittest.main()
