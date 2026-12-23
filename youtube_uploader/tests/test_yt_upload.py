import unittest
import os
import tempfile
from unittest.mock import Mock, patch

import yt_upload
from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError


class YouTubeSchedulingTests(unittest.TestCase):
    @patch("yt_upload.build_youtube")
    def test_scheduling_requires_private_visibility(self, build_youtube):
        for privacy in ("public", "unlisted"):
            with self.subTest(privacy=privacy):
                with self.assertRaisesRegex(yt_upload.YouTubeError, "Riêng tư"):
                    yt_upload.upload_video(
                        "video.mp4",
                        "title",
                        "",
                        [],
                        privacy,
                        publish_at="2026-12-20T07:00:00+0700",
                    )

        build_youtube.assert_not_called()


class YouTubeVideoManagementTests(unittest.TestCase):
    @patch("yt_upload.build_youtube")
    def test_delete_uses_the_requested_channel_video_id(self, build_youtube):
        youtube = build_youtube.return_value
        yt_upload.delete_channel_video("video-id")

        youtube.videos.return_value.delete.assert_called_once_with(id="video-id")
        youtube.videos.return_value.delete.return_value.execute.assert_called_once_with()

    @patch("yt_upload.build_youtube")
    def test_trending_titles_are_requested_for_the_selected_region(self, build_youtube):
        youtube = build_youtube.return_value
        youtube.videos.return_value.list.return_value.execute.return_value = {
            "items": [
                {"snippet": {"title": "Xu hướng"}},
                {"snippet": {"title": " "}},
            ]
        }

        titles = yt_upload.get_trending_video_titles("VN", 20)

        self.assertEqual(titles, ["Xu hướng"])
        youtube.videos.return_value.list.assert_called_once_with(
            part="snippet",
            chart="mostPopular",
            regionCode="VN",
            hl="vi",
            maxResults=20,
        )


class YouTubeCredentialTests(unittest.TestCase):
    def test_revoked_refresh_token_is_removed_and_reported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            token_file = os.path.join(temp_dir, "token.json")
            with open(token_file, "w", encoding="utf-8") as token:
                token.write('{"refresh_token":"revoked"}')

            creds = Mock()
            creds.expired = True
            creds.refresh_token = "revoked"
            creds.refresh.side_effect = RefreshError("invalid_grant")

            with patch.object(yt_upload.config, "TOKEN_FILE", token_file), \
                    patch.object(
                        yt_upload.Credentials,
                        "from_authorized_user_file",
                        return_value=creds,
                    ):
                with self.assertRaisesRegex(
                    yt_upload.YouTubeError,
                    "kết nối lại",
                ):
                    yt_upload.load_credentials()

            self.assertFalse(os.path.exists(token_file))


class YouTubeUploadLimitTests(unittest.TestCase):
    def test_upload_limit_error_is_converted_to_a_friendly_error(self):
        class Response:
            status = 400
            reason = "Bad Request"

        payload = (
            b'{"error":{"errors":[{"reason":"uploadLimitExceeded"}]}}'
        )
        request = Mock()
        request.next_chunk.side_effect = HttpError(Response(), payload)

        with self.assertRaisesRegex(
            yt_upload.UploadLimitExceeded, "Batch đã dừng"
        ):
            yt_upload._resumable_upload(request)

    def test_other_http_errors_are_not_rewritten(self):
        class Response:
            status = 400
            reason = "Bad Request"

        payload = b'{"error":{"errors":[{"reason":"invalidTitle"}]}}'
        request = Mock()
        request.next_chunk.side_effect = HttpError(Response(), payload)

        with self.assertRaises(HttpError):
            yt_upload._resumable_upload(request)


if __name__ == "__main__":
    unittest.main()
