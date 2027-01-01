"""Xác thực OAuth 2.0 và upload video lên YouTube qua Data API v3."""
import json
import os
import random
import re
import shutil
import threading
import time
from datetime import datetime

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


class QuotaExceededError(YouTubeError):
    """YouTube Data API v3 đã hết hạn mức (quota) miễn phí 10.000 điểm/ngày."""


QUOTA_EXCEEDED_MSG = (
    "YouTube Data API v3 đã hết hạn mức miễn phí hôm nay (10.000 điểm/ngày). "
    "Hạn mức tự reset lúc 14:00–15:00 giờ Việt Nam (00:00 giờ Mỹ). "
    "Bạn có thể đợi tới giờ reset hoặc đổi file client_secret.json sang một project Google Cloud khác."
)


def _is_quota_exceeded(exc) -> bool:
    """Kiểm tra HttpError có phải lỗi quotaExceeded / dailyLimitExceeded từ YouTube API không."""
    if not isinstance(exc, HttpError):
        return False
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status != 403:
        return False
    raw = ""
    try:
        raw = (exc.content or b"").decode("utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        raw = str(exc)
    low = (raw + " " + str(exc)).lower()
    return ("quotaexceeded" in low) or ("dailylimitexceeded" in low) or ("exceeded your" in low and "quota" in low)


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


def save_credentials(creds, sync_active: bool = True) -> None:
    """Lưu credentials xuống file token.json (ghi nguyên tử để tránh file rỗng).

    Chấp nhận cả google.oauth2.credentials.Credentials (có to_json())
    lẫn dict/Mapping (trường hợp fetch_token trả OAuth2Token).
    Đặt sync_active=False khi vừa đăng nhập tài khoản mới để tránh ghi đè
    bản sao token của tài khoản cũ trước khi remember_current_account() chạy.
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

    # Đồng bộ bản sao token của tài khoản đang hoạt động khi refresh token.
    if sync_active:
        try:
            reg = _read_accounts_registry()
            active_id = reg.get("active_id")
            if active_id and active_id in reg.get("accounts", {}):
                _write_account_token(active_id, payload)
        except OSError:
            pass
    else:
        # Vừa đăng nhập tài khoản mới -> BẮT BUỘC xóa cache kênh cũ ngay lập tức
        # để không bị gắn nhầm token mới vào ID kênh cũ!
        invalidate_caches()


# ---------------------------------------------------------------------------
# Quản lý nhiều tài khoản đã nhớ (chuyển nhanh 1 click)
# ---------------------------------------------------------------------------
def _safe_account_id(raw_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(raw_id or "")).strip("_") or "default"


def _account_token_path(account_id: str) -> str:
    safe_id = _safe_account_id(account_id)
    return os.path.join(getattr(config, "TOKENS_DIR", os.path.join(config.CONFIG_DIR, "tokens")), f"{safe_id}.json")


def _accounts_file_path() -> str:
    return getattr(config, "ACCOUNTS_FILE", os.path.join(config.CONFIG_DIR, "accounts.json"))


def _read_accounts_registry() -> dict:
    data = _safe_read_json(_accounts_file_path())
    if not isinstance(data, dict):
        return {"active_id": None, "accounts": {}}
    accounts = data.get("accounts")
    if not isinstance(accounts, dict):
        accounts = {}
    return {"active_id": data.get("active_id"), "accounts": accounts}


def _write_accounts_registry(reg: dict) -> None:
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    path = _accounts_file_path()
    tmp = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _write_account_token(account_id: str, payload: str) -> str:
    path = _account_token_path(account_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp, path)
    return path


def remember_current_account(channel: dict = None) -> dict | None:
    """Lưu tài khoản hiện đang đăng nhập vào danh sách tài khoản đã nhớ."""
    if not _token_file_valid(config.TOKEN_FILE):
        return None
    if channel is None:
        try:
            # Luôn hỏi trực tiếp YouTube API (không dùng cache) để đảm bảo đúng 100% ID kênh thật
            channel = get_channel_info(force_refresh=True)
        except Exception:  # noqa: BLE001
            return None
    raw_id = channel.get("id") or channel.get("title") or "default"
    account_id = _safe_account_id(raw_id)
    with open(config.TOKEN_FILE, "r", encoding="utf-8") as f:
        payload = f.read()
    _write_account_token(account_id, payload)
    reg = _read_accounts_registry()
    reg["accounts"][account_id] = {
        "id": account_id,
        "title": channel.get("title") or "Kênh YouTube",
        "videoCount": channel.get("videoCount", 0),
        "last_used": datetime.now().isoformat(timespec="seconds"),
    }
    reg["active_id"] = account_id
    _write_accounts_registry(reg)
    return reg["accounts"][account_id]


def list_saved_accounts() -> tuple:
    """Trả về (danh_sách_tài_khoản_hợp_lệ, active_id)."""
    reg = _read_accounts_registry()
    active_id = reg.get("active_id") if is_authenticated() else None
    items = []
    for acc_id, meta in reg.get("accounts", {}).items():
        if not isinstance(meta, dict):
            continue
        token_path = _account_token_path(acc_id)
        if not _token_file_valid(token_path):
            continue
        items.append({
            "id": acc_id,
            "title": meta.get("title") or acc_id,
            "videoCount": meta.get("videoCount", 0),
            "last_used": meta.get("last_used", ""),
            "active": acc_id == active_id,
        })
    items.sort(key=lambda x: (not x["active"], x.get("last_used", "")), reverse=False)
    # Đưa tài khoản active lên đầu, sau đó mới nhất trước
    active_items = [x for x in items if x["active"]]
    other_items = sorted(
        [x for x in items if not x["active"]],
        key=lambda x: x.get("last_used", ""),
        reverse=True,
    )
    return active_items + other_items, active_id


_CHANNEL_CACHE = {"ts": 0.0, "data": None}
_CHANNEL_CACHE_LOCK = threading.Lock()
_CHANNEL_CACHE_TTL = 60  # 60 giây

_VIDEOS_CACHE = {}
_VIDEOS_CACHE_LOCK = threading.Lock()
_VIDEOS_CACHE_TTL = 180  # 3 phút (tiết kiệm quota YouTube API)
_LAST_VIDEOS_WARNING = None


def get_last_videos_warning():
    """Trả về cảnh báo gần nhất khi list_channel_videos phải dùng cache dự phòng do hết quota."""
    return _LAST_VIDEOS_WARNING


def _videos_disk_cache_path() -> str:
    reg = _read_accounts_registry()
    active_id = _safe_account_id(reg.get("active_id") or "default")
    return os.path.join(config.CONFIG_DIR, f"videos_cache_{active_id}.json")


def _read_videos_disk_cache() -> list:
    data = _safe_read_json(_videos_disk_cache_path())
    if isinstance(data, dict) and isinstance(data.get("videos"), list):
        return [dict(v) for v in data["videos"]]
    return []


def _write_videos_disk_cache(videos: list) -> None:
    try:
        os.makedirs(config.CONFIG_DIR, exist_ok=True)
        path = _videos_disk_cache_path()
        tmp = f"{path}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "videos": videos}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _update_cached_video_title(video_id: str, new_title: str) -> None:
    """Cập nhật tiêu đề mới ngay trong cache RAM + đĩa (không tốn quota tải lại toàn bộ kênh)."""
    with _VIDEOS_CACHE_LOCK:
        for key, (ts, items) in list(_VIDEOS_CACHE.items()):
            for v in items:
                if v.get("id") == video_id:
                    v["title"] = new_title
    disk_videos = _read_videos_disk_cache()
    if disk_videos:
        changed = False
        for v in disk_videos:
            if v.get("id") == video_id:
                v["title"] = new_title
                changed = True
        if changed:
            _write_videos_disk_cache(disk_videos)


def invalidate_caches() -> None:
    """Xóa cache thông tin kênh & danh sách video khi đổi tài khoản / đăng / xóa video."""
    with _CHANNEL_CACHE_LOCK:
        _CHANNEL_CACHE["ts"] = 0.0
        _CHANNEL_CACHE["data"] = None
    with _VIDEOS_CACHE_LOCK:
        _VIDEOS_CACHE.clear()


def switch_account(account_id: str) -> dict:
    """Chuyển ngay sang một tài khoản đã nhớ bằng 1 click."""
    safe_id = _safe_account_id(account_id)
    reg = _read_accounts_registry()
    meta = reg.get("accounts", {}).get(safe_id)
    token_path = _account_token_path(safe_id)
    if not meta or not _token_file_valid(token_path):
        raise YouTubeError("Không tìm thấy phiên đăng nhập đã lưu của tài khoản này.")
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    tmp = f"{config.TOKEN_FILE}.{threading.get_ident()}.tmp"
    shutil.copyfile(token_path, tmp)
    os.replace(tmp, config.TOKEN_FILE)
    meta["last_used"] = datetime.now().isoformat(timespec="seconds")
    reg["active_id"] = safe_id
    _write_accounts_registry(reg)
    invalidate_caches()
    return meta


def remove_saved_account(account_id: str) -> bool:
    """Xóa một tài khoản khỏi danh sách đã nhớ (nếu đang active thì giữ logout)."""
    safe_id = _safe_account_id(account_id)
    reg = _read_accounts_registry()
    if safe_id not in reg.get("accounts", {}):
        return False
    del reg["accounts"][safe_id]
    token_path = _account_token_path(safe_id)
    if os.path.exists(token_path):
        try:
            os.remove(token_path)
        except OSError:
            pass
    if reg.get("active_id") == safe_id:
        reg["active_id"] = None
    _write_accounts_registry(reg)
    return True


def build_youtube():
    """Khởi tạo client YouTube Data API v3."""
    creds = load_credentials()
    return googleapiclient.discovery.build(
        "youtube", "v3", credentials=creds, cache_discovery=False
    )


def get_channel_info(force_refresh: bool = False):
    """Lấy thông tin kênh hiện tại (tên, id, số video) — có cache 60s cho web mượt."""
    now = time.monotonic()
    if not force_refresh:
        with _CHANNEL_CACHE_LOCK:
            if _CHANNEL_CACHE["data"] is not None and (now - _CHANNEL_CACHE["ts"]) < _CHANNEL_CACHE_TTL:
                return dict(_CHANNEL_CACHE["data"])

    youtube = build_youtube()
    resp = youtube.channels().list(
        part="snippet,statistics", mine=True
    ).execute()
    items = resp.get("items", [])
    if not items:
        return {"title": "Unknown", "id": None, "videoCount": 0}
    it = items[0]
    info = {
        "title": it["snippet"]["title"],
        "id": it["id"],
        "videoCount": it["statistics"].get("videoCount", 0),
    }
    with _CHANNEL_CACHE_LOCK:
        _CHANNEL_CACHE["ts"] = now
        _CHANNEL_CACHE["data"] = dict(info)
    return info


_TRENDS_CACHE = {}
_TRENDS_CACHE_LOCK = threading.Lock()
_TRENDS_CACHE_TTL = 600  # 10 phút


def get_trending_video_titles(region_code: str = "VN", limit: int = 20) -> list:
    """Lấy tiêu đề video phổ biến gần đây (có TTL cache 10 phút tiết kiệm quota)."""
    cache_key = (region_code, limit)
    now = time.monotonic()
    with _TRENDS_CACHE_LOCK:
        cached = _TRENDS_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _TRENDS_CACHE_TTL:
            return list(cached[1])

    youtube = build_youtube()
    response = youtube.videos().list(
        part="snippet",
        chart="mostPopular",
        regionCode=region_code,
        hl="vi",
        maxResults=min(max(limit, 1), 50),
    ).execute()
    titles = [
        item.get("snippet", {}).get("title", "").strip()
        for item in response.get("items", [])
        if item.get("snippet", {}).get("title", "").strip()
    ]
    with _TRENDS_CACHE_LOCK:
        _TRENDS_CACHE[cache_key] = (now, titles)
    return list(titles)


def _parse_rfc3339(value: str):
    """Parse chuỗi RFC3339/ISO (có thể có 'Z') thành datetime aware."""
    from datetime import datetime
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def list_channel_videos(limit: int = 50, include_private: bool = False,
                        force_refresh: bool = False) -> list:
    """Liệt kê video của kênh hiện tại (có TTL cache 60s cho trang Video mở tức thì).

    Nếu limit=None hoặc limit <= 0: tải ĐẦY ĐỦ toàn bộ video trong danh sách
    tải lên của kênh (phân trang hết playlist `uploads`).

    Tách rõ 3 trạng thái:
      - status="posted"    : video đã đăng (công khai/không công khai)
      - status="scheduled" : video đã đặt lịch nhưng chưa tới giờ đăng
      - status="private"   : video riêng tư chưa đặt lịch (nếu include_private=True)
    """
    from datetime import datetime, timezone

    global _LAST_VIDEOS_WARNING
    cache_key = (limit, bool(include_private))
    now_mono = time.monotonic()
    if not force_refresh:
        with _VIDEOS_CACHE_LOCK:
            cached = _VIDEOS_CACHE.get(cache_key)
            if cached and (now_mono - cached[0]) < _VIDEOS_CACHE_TTL:
                return [dict(v) for v in cached[1]]

    youtube = build_youtube()
    try:
        resp = youtube.channels().list(
            part="contentDetails", mine=True
        ).execute()
    except HttpError as exc:
        if _is_quota_exceeded(exc):
            # Fallback về cache RAM hoặc cache đĩa để trang VIDEOS vẫn mở được thay vì trắng trang
            with _VIDEOS_CACHE_LOCK:
                stale = _VIDEOS_CACHE.get(cache_key)
                if stale and stale[1]:
                    _LAST_VIDEOS_WARNING = QUOTA_EXCEEDED_MSG
                    return [dict(v) for v in stale[1]]
            disk_cached = _read_videos_disk_cache()
            if disk_cached:
                _LAST_VIDEOS_WARNING = QUOTA_EXCEEDED_MSG
                return disk_cached
            raise QuotaExceededError(QUOTA_EXCEEDED_MSG) from exc
        raise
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

    fetch_all = limit is None or limit <= 0
    video_ids = []
    page_token = None
    while fetch_all or len(video_ids) < limit:
        batch_size = 50 if fetch_all else min(50, limit - len(video_ids))
        page = youtube.playlistItems().list(
            part="contentDetails",
            playlistId=uploads,
            maxResults=batch_size,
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
            part="snippet,status,statistics", id=",".join(chunk)
        ).execute()
        for it in vres.get("items", []):
            snippet = it.get("snippet", {})
            status = it.get("status", {})
            stats = it.get("statistics", {}) or {}
            publish_at = status.get("publishAt")
            published_at = snippet.get("publishedAt")
            privacy = status.get("privacyStatus", "")

            publish_dt = _parse_rfc3339(publish_at)
            # Video riêng tư có publishAt luôn là video đang đặt lịch trên YouTube
            # (tránh sót nếu đồng hồ máy tính lệch múi giờ/ngày so với server YouTube).
            if publish_dt and (publish_dt > now or privacy == "private"):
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
            thumbs = snippet.get("thumbnails") or {}
            thumb_url = (
                (thumbs.get("medium") or {}).get("url")
                or (thumbs.get("default") or {}).get("url")
                or ""
            )
            videos.append({
                "id": it.get("id"),
                "title": snippet.get("title", "(không tiêu đề)"),
                "time": ref_time,
                "status": state,
                "privacy": privacy,
                "views": int(stats.get("viewCount") or 0),
                "thumbnail": thumb_url,
                "url": f"https://www.youtube.com/watch?v={it.get('id')}",
            })

    min_dt = datetime.min.replace(tzinfo=timezone.utc)
    videos.sort(key=lambda v: _parse_rfc3339(v["time"]) or min_dt)
    _LAST_VIDEOS_WARNING = None
    with _VIDEOS_CACHE_LOCK:
        _VIDEOS_CACHE[cache_key] = (now_mono, [dict(v) for v in videos])
    if limit is None or limit <= 0:
        _write_videos_disk_cache(videos)
    return videos


def delete_channel_video(video_id: str) -> None:
    """Xóa vĩnh viễn một video thuộc kênh đã xác thực."""
    if not video_id:
        raise YouTubeError("Thiếu ID video cần xóa.")
    youtube = build_youtube()
    try:
        youtube.videos().delete(id=video_id).execute()
        invalidate_caches()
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


def update_video_title(video_id: str, new_title: str) -> str:
    """Đổi tiêu đề của 1 video đã đăng trên YouTube (giữ nguyên mô tả, tags, danh mục)."""
    cleaned = " ".join(str(new_title or "").split())[:100].strip()
    if not video_id or not cleaned:
        raise YouTubeError("Thiếu ID video hoặc tiêu đề mới hợp lệ.")
    youtube = build_youtube()
    try:
        res = youtube.videos().list(part="snippet", id=video_id).execute()
        items = res.get("items", [])
        if not items:
            raise YouTubeError("Không tìm thấy video trên YouTube để cập nhật.")
        snippet = dict(items[0].get("snippet") or {})
        snippet["title"] = cleaned
        # YouTube videos().update yêu cầu categoryId khi cập nhật snippet
        if not snippet.get("categoryId"):
            snippet["categoryId"] = getattr(config, "DEFAULT_CATEGORY", "22")
        youtube.videos().update(
            part="snippet",
            body={"id": video_id, "snippet": snippet},
        ).execute()
        _update_cached_video_title(video_id, cleaned)
        return cleaned
    except HttpError as exc:
        if _is_quota_exceeded(exc):
            raise QuotaExceededError(QUOTA_EXCEEDED_MSG) from exc
        status = getattr(exc.resp, "status", None)
        if status == 403:
            raise YouTubeError(
                "YouTube từ chối cập nhật tiêu đề. Hãy đăng nhập lại để cấp đủ quyền quản lý kênh."
            ) from exc
        raise YouTubeError(f"Không cập nhật được tiêu đề: {exc}") from exc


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

    # Chunk 16 MB (bội số của 256 KB theo chuẩn Google Resumable Upload) giảm ~3.2x round-trip HTTP
    media = MediaFileUpload(path, chunksize=16 * 1024 * 1024, resumable=True)

    request = youtube.videos().insert(
        part="snippet,status", body=body, media_body=media
    )

    with _upload_semaphore:
        video_id = _resumable_upload(request, progress_cb=progress_cb)

    invalidate_caches()
    return video_id, f"https://www.youtube.com/watch?v={video_id}"


def set_video_thumbnail(video_id: str, thumb_path: str) -> None:
    """Đặt ảnh thumbnail tùy chỉnh cho video YouTube vừa đăng."""
    if not video_id or not thumb_path or not os.path.isfile(thumb_path):
        raise YouTubeError("Thiếu video ID hoặc file thumbnail hợp lệ.")
    ext = os.path.splitext(thumb_path)[1].lower()
    mime = {
        ".png": "image/png",
        ".webp": "image/webp",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(ext, "image/jpeg")
    youtube = build_youtube()
    media = MediaFileUpload(thumb_path, mimetype=mime, resumable=False)
    try:
        youtube.thumbnails().set(videoId=video_id, media_body=media).execute()
    except HttpError as exc:
        status = getattr(exc.resp, "status", None)
        if status == 403:
            raise YouTubeError(
                "Kênh YouTube chưa bật quyền đặt thumbnail tùy chỉnh "
                "(cần xác minh số điện thoại trong YouTube Studio)."
            ) from exc
        raise YouTubeError(f"Không đặt được thumbnail: {exc}") from exc


def _resumable_upload(request, progress_cb=None, max_retries: int = 4) -> str:
    """Thực hiện upload resumable kèm exponential backoff + jitter khi lỗi tạm."""
    response = None
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            retries = 0
        except HttpError as exc:
            status_code = getattr(getattr(exc, "resp", None), "status", None)
            try:
                payload = json.loads(exc.content.decode("utf-8"))
            except (AttributeError, UnicodeDecodeError, json.JSONDecodeError):
                payload = None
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
            if status_code in (500, 502, 503, 504) and retries < max_retries:
                delay = min(16.0, (2 ** retries) + random.uniform(0.1, 0.8))
                retries += 1
                time.sleep(delay)
                continue
            raise
        except (OSError, TimeoutError, ConnectionError):
            if retries >= max_retries:
                raise
            delay = min(16.0, (2 ** retries) + random.uniform(0.1, 0.8))
            retries += 1
            time.sleep(delay)
            continue
        if status:
            pct = int(status.progress() * 100)
            print(f"Đang tải lên... {pct}%")
            if progress_cb:
                try:
                    progress_cb(pct)
                except Exception:  # noqa: BLE001 - không để lỗi callback làm hỏng upload
                    pass
    return response["id"]