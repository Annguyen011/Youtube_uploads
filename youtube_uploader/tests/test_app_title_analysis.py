import unittest
from io import BytesIO
from unittest.mock import patch

import app as app_module


class BatchTitleAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    @patch("app.media_probe.save_temp_upload", return_value="/tmp/clip.mp4")
    @patch("app.media_probe.probe_video", return_value={
        "kind": "short",
        "duration": 12,
        "duration_text": "0m12s",
        "aspect": "9:16",
        "width": 720,
        "height": 1280,
    })
    @patch("app.media_probe.extract_video_frames", return_value=[b"frame"])
    @patch("app.ai_engine.generate_title_with_status",
           return_value=("Tiêu đề phù hợp", True))
    @patch("app.ai_engine.ai_config_status", return_value={
        "provider": "gemini",
        "kind": "gemini",
        "has_key": True,
    })
    @patch("app.yt_upload.get_trending_video_titles", return_value=["Video hot"])
    @patch("app.yt_upload.is_authenticated", return_value=True)
    def test_batch_generation_uses_video_frames_and_youtube_trends(
        self, _authenticated, _trends, _ai_status, generate_title,
        _extract_frames, _probe, _save,
    ):
        response = self.client.post(
            "/analyze-batch",
            data={"video": (BytesIO(b"video"), "clip.mp4")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertTrue(result["results"][0]["visual_analysis"])
        self.assertEqual(result["trend_count"], 1)
        generate_title.assert_called_once()
        self.assertEqual(
            generate_title.call_args.kwargs["video_frames"], [b"frame"]
        )
        self.assertEqual(
            generate_title.call_args.kwargs["trends"], ["Video hot"]
        )

    @patch("app.media_probe.save_temp_upload", return_value="/tmp/clip.mp4")
    @patch("app.media_probe.probe_video", return_value={
        "kind": "short",
        "duration": 12,
        "duration_text": "0m12s",
        "aspect": "9:16",
        "width": 720,
        "height": 1280,
    })
    @patch("app.ai_engine.generate_title_with_status",
           return_value=("English Viral Title #Shorts", True))
    @patch("app.ai_engine.ai_config_status", return_value={
        "provider": "heuristic",
        "kind": "heuristic",
        "has_key": False,
    })
    def test_batch_generation_passes_selected_language(
        self, _ai_status, generate_title, _probe, _save,
    ):
        response = self.client.post(
            "/analyze-batch",
            data={
                "video": (BytesIO(b"video"), "clip.mp4"),
                "language": "en",
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(generate_title.call_args.kwargs["language"], "en")


if __name__ == "__main__":
    unittest.main()
