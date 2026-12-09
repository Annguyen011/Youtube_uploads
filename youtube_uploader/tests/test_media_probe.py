import unittest
from unittest.mock import patch

import media_probe


class VideoFrameExtractionTests(unittest.TestCase):
    @patch("media_probe.subprocess.run")
    @patch("media_probe.shutil.which", return_value="/usr/bin/ffmpeg")
    def test_extracts_three_resized_frames_for_a_video(self, _which, run):
        run.return_value.returncode = 0
        run.return_value.stdout = b"jpeg"

        frames = media_probe.extract_video_frames("clip.mp4", duration=10)

        self.assertEqual(frames, [b"jpeg", b"jpeg", b"jpeg"])
        self.assertEqual(run.call_count, 3)
        self.assertIn("scale=640:640:force_original_aspect_ratio=decrease",
                      run.call_args.args[0])

    @patch("media_probe.subprocess.run")
    @patch("media_probe.shutil.which", return_value=None)
    def test_returns_no_frames_when_ffmpeg_is_unavailable(self, _which, run):
        self.assertEqual(media_probe.extract_video_frames("clip.mp4"), [])
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
