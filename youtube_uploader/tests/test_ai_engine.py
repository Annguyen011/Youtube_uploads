import base64
import unittest
from unittest.mock import patch

import ai_engine


class TitleCleanupTests(unittest.TestCase):
    def test_removes_view_and_reaction_counts_but_keeps_hashtags(self):
        title = ai_engine.clean_title(
            "Bài học 2.8K views · 39 reactions ｜ #Shorts"
        )

        self.assertEqual(title, "Bài học #Shorts")

    def test_generated_heuristic_title_does_not_include_source_metrics(self):
        title = ai_engine._heuristic_single(
            "2.8K views · 39 reactions ｜ bai-hoc.mp4",
            "short",
            {},
            ["39 reactions", "tam ly"],
            "",
        )

        self.assertNotIn("views", title.lower())
        self.assertNotIn("reactions", title.lower())
        self.assertNotIn("2.8K", title)
        self.assertNotIn("39", title)

    def test_strips_metrics_and_id_from_underscored_filename(self):
        title = ai_engine._clean_words(
            "2.8K_views_39_reactions__Muon_mot_nguoi_phu_nu__1054044727440272.mp4"
        )

        self.assertEqual(title, "Muon Mot Nguoi Phu Nu")

    @patch("ai_engine._call_api_provider", return_value=[
        "Bài học 2.8K views · 39 reactions #Shorts"
    ])
    @patch("ai_engine.read_ai_config", return_value={
        "provider": "openai",
        "api_key": "test-key",
    })
    def test_generated_provider_titles_are_cleaned(self, _read_config, _call_api):
        titles = ai_engine.suggest_titles({}, "bai-hoc.mp4")

        self.assertEqual(titles, ["Bài học #Shorts"])

    @patch("ai_engine._post_json")
    def test_gemini_receives_video_frames_as_inline_images(self, post_json):
        post_json.return_value = {
            "candidates": [{
                "content": {"parts": [{"text": '{"titles":["Tiêu đề"]}'}]}
            }]
        }
        frame = b"jpeg-frame"

        titles = ai_engine._gemini(
            {"model": "gemini-3.5-flash-lite"},
            "test-key",
            "system",
            "prompt",
            [frame],
        )

        self.assertEqual(titles, ["Tiêu đề"])
        parts = post_json.call_args.args[1]["contents"][0]["parts"]
        self.assertEqual(
            parts[1]["inline_data"],
            {
                "mime_type": "image/jpeg",
                "data": base64.b64encode(frame).decode("ascii"),
            },
        )

    def test_trend_context_warns_ai_not_to_misrepresent_video(self):
        prompt = ai_engine._add_trend_context(
            "Viết tiêu đề", ["Video đang phổ biến"]
        )

        self.assertIn("Video đang phổ biến", prompt)
        self.assertIn("Không gán nội dung xu hướng không có trong video", prompt)

    @patch("ai_engine._call_api_single", side_effect=RuntimeError("AI unavailable"))
    @patch("ai_engine.read_ai_config", return_value={
        "provider": "gemini",
        "api_key": "test-key",
    })
    def test_title_status_reports_when_heuristic_fallback_was_used(
        self, _read_config, _call_api
    ):
        with patch("builtins.print"):
            _title, ai_generated = ai_engine.generate_title_with_status(
                {"kind": "short"}, "clip.mp4"
            )

        self.assertFalse(ai_generated)

    def test_clean_words_strips_facebook_prefix_and_bracket_id(self):
        self.assertEqual(
            ai_engine._clean_words("(1) Facebook [772814235856229].mp4"),
            "video",
        )

    def test_heuristic_single_supports_multiple_languages(self):
        en_title = ai_engine._heuristic_single(
            "(1) Facebook [772814235856229].mp4", "short", {}, [], "", language="en"
        )
        ja_title = ai_engine._heuristic_single(
            "(1) Facebook [772814235856229].mp4", "short", {}, [], "", language="ja"
        )

        self.assertIn("#Shorts", en_title)
        self.assertNotIn("Facebook", en_title)
        self.assertNotIn("#xuhuong", en_title)
        self.assertIn("#Shorts", ja_title)
        self.assertNotIn("Facebook", ja_title)

    def test_worldclass_preset_exists(self):
        preset = ai_engine.PROMPT_PRESETS.get("chuyen_gia_viral")
        self.assertIsNotNone(preset)
        self.assertIn("{language}", preset["prompt"])
        self.assertIn("CURIOSITY GAP", preset["prompt"])


if __name__ == "__main__":
    unittest.main()
