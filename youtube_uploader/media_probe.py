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
    """Trả về metadata video: duration, width, height, aspect, format kind."""
    ffprobe = find_ffprobe()
    if not ffprobe:
        return {"duration": None, "width": None, "height": None,
                "aspect": None, "kind": "unknown", "note": "ffprobe không có"}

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

    # Thời lượng: ưu tiên định dạng level, rồi stream video
    duration = None
    fmt = data.get("format", {})
    if fmt.get("duration"):
        try:
            duration = float(fmt["duration"])
        except ValueError:
            duration = None

    # Xác định loại
    kind, reason = classify(width, height, duration)
    aspect = ratio_text(width, height)
    return {
        "duration": duration,
        "duration_text": _fmt_duration(duration),
        "width": width,
        "height": height,
        "aspect": aspect,
        "kind": kind,
        "reason": reason,
    }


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

    frames = []
    for timestamp in timestamps:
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
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and proc.stdout:
            frames.append(proc.stdout)
    return frames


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