"""Phân tích video bằng ffprobe: xác định thời lượng, tỉ lệ khung hình,
và tự nhận diện định dạng YouTube (Short hay Long).

YouTube Shorts: video dọc (dọc > ngang) và thời lượng <= 180 giây.
Ngược lại là video dạng Long (thường).
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

_PROBE_CACHE = OrderedDict()
_PROBE_CACHE_LOCK = threading.Lock()
_PROBE_CACHE_MAX = 512

SHORT_MAX_SECONDS = 180  # YouTube hiện cho phép Shorts tối đa 3 phút
MIN_VERTICAL_RATIO = 1.0  # cao >= rộng (9:16 => 0.5625, ngang thường > 1)

_OEMBED_TITLES = [
    "Short", "short", "Long", "long", "Vertical", "vertical",
]


def find_ffprobe() -> str:
    """Trả về đường dẫn ffprobe hoặc rỗng nếu không có."""
    path = shutil.which("ffprobe")
    return path or ""


def probe_video(path: str) -> dict:
    """Trả về metadata video (có LRU cache theo kích thước & mtime để tránh gọi lặp)."""
    ffprobe = find_ffprobe()
    if not ffprobe:
        return {"duration": None, "width": None, "height": None,
                "aspect": None, "kind": "unknown", "note": "ffprobe không có"}

    cache_key = None
    try:
        st = os.stat(path)
        cache_key = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
        with _PROBE_CACHE_LOCK:
            cached = _PROBE_CACHE.get(cache_key)
            if cached is not None:
                _PROBE_CACHE.move_to_end(cache_key)
                return dict(cached)
    except OSError:
        cache_key = None

    cmd = [ffprobe, "-v", "quiet", "-print_format", "json",
           "-show_format", "-show_streams", path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception as exc:  # noqa: BLE001
        return {"duration": None, "width": None, "height": None,
                "aspect": None, "kind": "unknown", "note": str(exc)}
    if proc.returncode != 0:
        return {"duration": None, "width": None, "height": None,
                "aspect": None, "kind": "unknown", "note": proc.stderr[:200]}

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"duration": None, "width": None, "height": None,
                "aspect": None, "kind": "unknown", "note": "Không đọc được"}

    # Lấy stream video đầu tiên
    width = height = None
    for st in data.get("streams", []):
        if st.get("codec_type") == "video":
            width = st.get("width")
            height = st.get("height")
            break

    # Thời lượng & metadata nhúng (title/comment/description trong container MP4/MOV/MKV)
    duration = None
    fmt = data.get("format", {})
    if fmt.get("duration"):
        try:
            duration = float(fmt["duration"])
        except ValueError:
            duration = None

    fmt_tags = fmt.get("tags") or {}
    meta_parts = []
    for k in ("title", "description", "comment", "synopsis"):
        val = (fmt_tags.get(k) or fmt_tags.get(k.upper()) or "").strip()
        if val and val not in meta_parts:
            meta_parts.append(val)
    embedded_meta = " | ".join(meta_parts)[:240]

    # Xác định loại
    kind, reason = classify(width, height, duration)
    aspect = ratio_text(width, height)
    result = {
        "duration": duration,
        "duration_text": _fmt_duration(duration),
        "width": width,
        "height": height,
        "aspect": aspect,
        "kind": kind,
        "reason": reason,
        "embedded_meta": embedded_meta,
    }
    if cache_key is not None:
        with _PROBE_CACHE_LOCK:
            _PROBE_CACHE[cache_key] = dict(result)
            _PROBE_CACHE.move_to_end(cache_key)
            while len(_PROBE_CACHE) > _PROBE_CACHE_MAX:
                _PROBE_CACHE.popitem(last=False)
    return result


def extract_video_frames(path: str, duration: float = None,
                         max_frames: int = 3) -> list:
    """Trích tối đa `max_frames` khung hình JPEG đại diện (mở đầu, giữa, cao trào, kết)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []

    if duration and duration > 0:
        if max_frames >= 5:
            ratios = (0.08, 0.28, 0.50, 0.72, 0.90)
        elif max_frames == 4:
            ratios = (0.10, 0.35, 0.65, 0.88)
        else:
            ratios = (0.20, 0.50, 0.80)[:max(1, max_frames)]
        timestamps = [duration * ratio for ratio in ratios]
    else:
        timestamps = [0.5]

    def _grab(timestamp):
        cmd = [
            ffmpeg, "-v", "error", "-ss", f"{timestamp:.3f}", "-i", path,
            "-frames:v", "1",
            "-vf", "scale=640:640:force_original_aspect_ratio=decrease",
            "-q:v", "6", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, timeout=15, check=False
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        return None

    if len(timestamps) <= 1:
        one = _grab(timestamps[0])
        return [one] if one else []

    # Trích song song các khung hình bằng fast-seek để nhanh gấp ~2.5-3 lần
    with ThreadPoolExecutor(max_workers=min(len(timestamps), 5)) as pool:
        results = list(pool.map(_grab, timestamps))
    return [frame for frame in results if frame]


def extract_video_audio(path: str, duration: float = None,
                        max_seconds: int = 90) -> bytes:
    """Trích âm thanh mono nén nhẹ (MP3 16kHz 32kbps, tối đa 90s) trong bộ nhớ.

    Giúp Gemini NGHE toàn bộ lời thoại / câu chuyện trong video thay vì chỉ
    đoán từ ảnh tĩnh và tên file. Trả về b"" nếu video không có âm thanh.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return b""
    clip_len = max_seconds
    if duration and duration > 0:
        clip_len = min(max_seconds, int(duration) + 1)
    cmd = [
        ffmpeg, "-v", "error", "-i", path,
        "-vn", "-t", str(clip_len),
        "-ac", "1", "-ar", "16000", "-b:a", "32k",
        "-f", "mp3", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=20, check=False)
        if proc.returncode == 0 and proc.stdout and len(proc.stdout) <= 4 * 1024 * 1024:
            return proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return b""
    return b""


def classify(width, height, duration) -> tuple:
    """Phân loại Short/Long. Trả về (kind, reason)."""
    # Thiếu dữ liệu -> không xác định
    if not width or not height or duration is None:
        return "unknown", "không đủ dữ liệu video"

    vertical = height > 0 and (height / width) >= MIN_VERTICAL_RATIO
    if vertical and duration <= SHORT_MAX_SECONDS:
        return "short", (f"Video dọc ({width}x{height}) dưới "
                         f"{SHORT_MAX_SECONDS} giây")
    if not vertical and duration <= SHORT_MAX_SECONDS:
        return "long", (f"Video ngang ({width}x{height}) — ngang nên là video dài "
                        f"dù chưa tới {SHORT_MAX_SECONDS} giây")
    return "long", f"Video thời lượng dài ({_fmt_duration(duration)})"


def ratio_text(width, height) -> str:
    if not width or not height:
        return "?"
    gcd = _gcd(width, height)
    return f"{width // gcd}:{height // gcd}"


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a or 1


def _fmt_duration(seconds) -> str:
    if seconds is None:
        return "?"
    m, s = divmod(int(seconds), 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}h{m}m{s}s"
    return f"{m}m{s}s"


def save_temp_upload(file_storage) -> str:
    """Lưu file upload vào thư mục tạm, trả về đường dẫn (để probe)."""
    import config
    os.makedirs(config.UPLOAD_DIR, exist_ok=True)
    dirpath = tempfile.mkdtemp(dir=config.UPLOAD_DIR)
    ext = os.path.splitext(file_storage.filename or "")[1] or ".mp4"
    path = os.path.join(dirpath, f"probe{ext}")
    file_storage.save(path)
    return path