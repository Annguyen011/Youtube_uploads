"""Xác thực OAuth 2.0 và upload video lên YouTube qua Data API v3."""
import json
import os
import threading

import googleapiclient.discovery
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

import config

# Giới hạn số upload chạy song song (dùng chung cho mọi nơi gọi upload_video).
# Semaphore thay cho lock đơn để đăng nhiều video cùng lúc nhanh hơn mà không
# vượt quá giới hạn an toàn.
_upload_semaphore = threading.Semaphore(
    max(1, int(getattr(config, "UPLOAD_CONCURRENCY", 3)))
)
# Bảo vệ việc đọc/refresh/ghi token khi nhiều upload chạy song song.
_credentials_lock = threading.Lock()


class YouTubeError(Exception):
    """Lỗi xử lý nghiệp vụ muốn hiển thị cho người dùng."""


class UploadLimitExceeded(YouTubeError):
    """YouTube từ chối upload vì kênh đã chạm giới hạn."""


def _safe_read_json(path):
    import json
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def _token_file_valid(path: str) -> bool:
    """Kiểm tra file token.json có phải JSON hợp lệ và chứa thông tin xác thực."""
    if not os.path.exists(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return isinstance(data, dict) and bool(data.get("refresh_token") or data.get("token"))
    except (OSError, json.JSONDecodeError, ValueError):
        return False


def is_authenticated() -> bool:
    """Kiểm tra đã có token OAuth hợp lệ (file JSON đúng) hay chưa."""
    return _token_file_valid(config.TOKEN_FILE)


def has_client_secrets() -> bool:
    """Kiểm tra đã có file client_secrets.json (thông tin dự án Google Cloud)."""
    return os.path.exists(config.CLIENT_SECRETS_FILE)


def setup_status() -> dict:
    """Trả về trạng thái cấu hình để hiển thị trên trang Thiết lập."""
    return {
        "has_client_secrets": has_client_secrets(),
        "authed": is_authenticated(),
    }


def load_credentials():
    """Nạp credentials đã lưu, tự refresh nếu hết hạn.

    Nếu file token bị hỏng/rỗng, xóa file và raise lỗi thân thiện để
    người dùng đăng nhập lại thay vì làm app crash.
    """
    with _credentials_lock:
        return _load_credentials_locked()


def _load_credentials_locked():
    if not os.path.exists(config.TOKEN_FILE):
        raise YouTubeError("Chưa đăng nhập. Vui lòng kết nối tài khoản YouTube trước.")

    try:
        creds = Credentials.from_authorized_user_file(config.TOKEN_FILE, config.SCOPES)
    except (OSError, json.JSONDecodeError, ValueError):
        # Token hỏng -> xóa để người dùng đăng nhập lại từ đầu
        try:
            os.remove(config.TOKEN_FILE)
        except OSError:
            pass
        raise YouTubeError(
            "Phiên đăng nhập đã lưu bị hỏng hoặc trống. Vui lòng đăng nhập lại."
        )

    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            save_credentials(creds)
        except RefreshError:
            try:
                os.remove(config.TOKEN_FILE)
            except OSError:
                pass
            raise YouTubeError(
                "Phiên đăng nhập YouTube đã hết hạn hoặc bị thu hồi. "
                "Vui lòng kết nối lại tài khoản."
            )
    if not creds.valid:
        raise YouTubeError("Phiên đăng nhập không còn hợp lệ. Vui lòng đăng nhập lại.")
    return creds


def save_credentials(creds) -> None:
    """Lưu credentials xuống file token.json (ghi nguyên tử để tránh file rỗng).

    Chấp nhận cả google.oauth2.credentials.Credentials (có to_json())
    lẫn dict/Mapping (trường hợp fetch_token trả OAuth2Token).
    """
    os.makedirs(config.CONFIG_DIR, exist_ok=True)

    if hasattr(creds, "to_json"):
        payload = creds.to_json()
    elif isinstance(creds, dict):
        payload = json.dumps(creds)
    else:
        # Mapping (ví dụ OAuth2Token từ oauthlib) — chuyển sang dict
        payload = json.dumps(dict(creds))

    tmp = f"{config.TOKEN_FILE}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp, config.TOKEN_FILE)


def build_youtube():
    """Khởi tạo client YouTube Data API v3."""
    creds = load_credentials()
    return googleapiclient.discovery.build(
        "youtube", "v3", credentials=creds, cache_discovery=False
    )


def get_channel_info():
    """Lấy thông tin kênh hiện tại (tên, id, số video)."""
    youtube = build_youtube()
    resp = youtube.channels().list(
        part="snippet,statistics", mine=True
    ).execute()
    items = resp.get("items", [])
    if not items:
        return {"title": "Unknown", "id": None, "videoCount": 0}
    it = items[0]
    return {
        "title": it["snippet"]["title"],
        "id": it["id"],
        "videoCount": it["statistics"].get("videoCount", 0),
    }


def get_trending_video_titles(region_code: str = "VN", limit: int = 20) -> list:
    """Lấy tiêu đề video phổ biến gần đây theo khu vực từ YouTube Data API."""
    youtube = build_youtube()
    response = youtube.videos().list(
        part="snippet",
        chart="mostPopular",
        regionCode=region_code,
        hl="vi",
        maxResults=min(max(limit, 1), 50),
    ).execute()
    return [
        item.get("snippet", {}).get("title", "").strip()
        for item in response.get("items", [])
        if item.get("snippet", {}).get("title", "").strip()
    ]


def _parse_rfc3339(value: str):
    """Parse chuỗi RFC3339/ISO (có thể có 'Z') thành datetime aware."""
    from datetime import datetime
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def list_channel_videos(limit: int = 50, include_private: bool = False) -> list:
    """Liệt kê video của kênh hiện tại để làm mốc lên lịch tự động.

    Tách rõ 2 loại:
      - status="posted"    : video đã đăng (công khai/không công khai)
      - status="scheduled" : video đã đặt lịch nhưng chưa tới giờ đăng
      - status="private"   : video riêng tư chưa đặt lịch (nếu được yêu cầu)

    Mỗi phần tử: {id, title, time, status, url}, trong đó ``time`` là thời
    điểm đăng dạng RFC3339 để client tính mốc lịch tiếp theo.
    """
    from datetime import datetime, timezone

    youtube = build_youtube()
    resp = youtube.channels().list(
        part="contentDetails", mine=True
    ).execute()
    items = resp.get("items", [])
    if not items:
        return []
    uploads = (
        items[0].get("contentDetails", {})
        .get("relatedPlaylists", {})
        .get("uploads")
    )
    if not uploads:
        return []

    video_ids = []
    page_token = None
    while len(video_ids) < limit:
        page = youtube.playlistItems().list(
            part="contentDetails",
            playlistId=uploads,
            maxResults=min(50, limit - len(video_ids)),
            pageToken=page_token,
        ).execute()
        for it in page.get("items", []):
            vid = it.get("contentDetails", {}).get("videoId")
            if vid:
                video_ids.append(vid)
        page_token = page.get("nextPageToken")
        if not page_token:
            break
    if not video_ids:
        return []

    now = datetime.now(timezone.utc)
    videos = []
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        vres = youtube.videos().list(
            part="snippet,status", id=",".join(chunk)
        ).execute()
        for it in vres.get("items", []):
            snippet = it.get("snippet", {})
            status = it.get("status", {})
            publish_at = status.get("publishAt")
            published_at = snippet.get("publishedAt")
            privacy = status.get("privacyStatus", "")

            publish_dt = _parse_rfc3339(publish_at)
            if publish_dt and publish_dt > now:
                ref_time = publish_at
                state = "scheduled"
            elif privacy in ("public", "unlisted"):
                ref_time = publish_at or published_at
                state = "posted"
            elif include_private and privacy == "private":
                ref_time = published_at
                state = "private"
            else:
                # Video riêng tư chưa đặt lịch -> không dùng làm mốc
                continue
            if not ref_time:
                continue
            videos.append({
                "id": it.get("id"),
                "title": snippet.get("title", "(không tiêu đề)"),
                "time": ref_time,
                "status": state,
                "url": f"https://www.youtube.com/watch?v={it.get('id')}",
            })

    min_dt = datetime.min.replace(tzinfo=timezone.utc)
    videos.sort(key=lambda v: _parse_rfc3339(v["time"]) or min_dt)
    return videos


def delete_channel_video(video_id: str) -> None:
    """Xóa vĩnh viễn một video thuộc kênh đã xác thực."""
    if not video_id:
        raise YouTubeError("Thiếu ID video cần xóa.")
    youtube = build_youtube()
    try:
        youtube.videos().delete(id=video_id).execute()
    except HttpError as exc:
        status = getattr(exc.resp, "status", None)
        if status == 403:
            raise YouTubeError(
                "YouTube từ chối xóa video. Hãy đăng nhập lại và cấp quyền "
                "quản lý kênh, rồi thử lại."
            ) from exc
        if status == 404:
            raise YouTubeError("Không tìm thấy video để xóa.") from exc
        raise YouTubeError(f"YouTube API không thể xóa video: {exc}") from exc


def upload_video(path: str, title: str, description: str, tags, privacy: str,
                 category: str = None, publish_at: str = None,
                 progress_cb=None) -> tuple:
    """
    Upload một video lên YouTube với các tùy chọn.

    Nếu category=None (mặc định) thì KHÔNG gửi categoryId -> YouTube tự dùng
    danh mục mặc định của kênh.

    progress_cb: hàm nhận % (0-100) để báo tiến trình tải lên (tùy chọn).

    Trả về (video_id, video_url) thành công hoặc raise YouTubeError.
    """
    if publish_at and privacy != "private":
        raise YouTubeError(
            "Đặt lịch bằng YouTube yêu cầu video ở chế độ Riêng tư "
            "cho đến thời điểm đăng."
        )

    youtube = build_youtube()

    snippet = {
        "title": title,
        "description": description or "",
        "tags": tags,
    }
    if category:
        snippet["categoryId"] = category

    body = {
        "snippet": snippet,
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    if publish_at:
        body["status"]["publishAt"] = publish_at

    media = MediaFileUpload(path, chunksize=5 * 1024 * 1024, resumable=True)

    request = youtube.videos().insert(
        part="snippet,status", body=body, media_body=media
    )

    with _upload_semaphore:
        video_id = _resumable_upload(request, progress_cb=progress_cb)

    return video_id, f"https://www.youtube.com/watch?v={video_id}"


def _resumable_upload(request, progress_cb=None) -> str:
    """Thực hiện upload resumable, báo tiến trình ra console + callback."""
    response = None
    while response is None:
        try:
            status, response = request.next_chunk()
        except HttpError as exc:
            try:
                payload = json.loads(exc.content.decode("utf-8"))
            except (AttributeError, UnicodeDecodeError, json.JSONDecodeError):
                raise
            error_body = payload.get("error") if isinstance(payload, dict) else None
            errors = (
                error_body.get("errors", [])
                if isinstance(error_body, dict)
                else []
            )
            if not isinstance(errors, list):
                errors = []
            if any(
                isinstance(error, dict)
                and error.get("reason") == "uploadLimitExceeded"
                for error in errors
            ):
                raise UploadLimitExceeded(
                    "YouTube đã từ chối upload vì kênh/tài khoản đạt giới hạn. "
                    "Batch đã dừng các video chưa xử lý; hãy thử lại sau khi "
                    "YouTube cho phép upload hoặc kiểm tra xác minh kênh trong "
                    "YouTube Studio."
                ) from exc
            raise
        if status:
            pct = int(status.progress() * 100)
            print(f"Đang tải lên... {pct}%")
            if progress_cb:
                try:
                    progress_cb(pct)
                except Exception:  # noqa: BLE001 - không để lỗi callback làm hỏng upload
                    pass
    return response["id"]