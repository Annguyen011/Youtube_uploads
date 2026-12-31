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


_BOLD_FONT_CANDIDATES = (
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/google-noto-vf/NotoSans[wght].ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)


def _load_bold_font(size: int):
    from PIL import ImageFont
    for path in _BOLD_FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _clean_thumb_headline(title: str) -> str:
    """Lấy phần tiêu đề chính gọn gàng (bỏ hashtag) để vẽ nổi bật trên thumbnail."""
    text = re.sub(r"#\S+", "", str(title or "")).strip()
    text = re.sub(r"\s{2,}", " ", text).strip(" -–—|:")
    words = text.split()
    if len(words) > 9:
        text = " ".join(words[:9])
    return text.upper()


def generate_auto_thumbnail(video_path: str, title: str = "",
                            badge_text: str = "", out_path: str = None) -> bytes:
    """Tự động tạo thumbnail YouTube 1280x720 sắc nét từ khung hình đẹp nhất + chữ nổi bật.

    - Chọn khung hình có độ tương phản/chi tiết cao nhất trong 3 mốc (18%, 45%, 72%).
    - Tăng nhẹ tương phản + màu sắc, phủ dải tối phía dưới, vẽ badge & chữ tiếng Việt có viền đậm.
    - Trả về bytes JPEG (< 2 MB, đúng chuẩn YouTube). Nếu truyền `out_path` thì ghi luôn ra file.
    """
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageStat

    probe = probe_video(video_path)
    duration = probe.get("duration") or 0
    ffmpeg = shutil.which("ffmpeg")

    def _grab_hd(ts):
        if not ffmpeg:
            return None
        cmd = [
            ffmpeg, "-v", "error", "-ss", f"{ts:.3f}", "-i", video_path,
            "-frames:v", "1", "-q:v", "3",
            "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=15, check=False)
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        return None

    timestamps = (
        [duration * r for r in (0.18, 0.45, 0.72)]
        if duration and duration > 0
        else [0.5]
    )
    with ThreadPoolExecutor(max_workers=min(3, len(timestamps))) as pool:
        raw_frames = [b for b in pool.map(_grab_hd, timestamps) if b]

    best_img = None
    best_score = -1.0
    for raw in raw_frames:
        try:
            im = Image.open(BytesIO(raw)).convert("RGB")
            gray = im.convert("L")
            edge = gray.filter(ImageFilter.FIND_EDGES)
            score = ImageStat.Stat(gray).stddev[0] + ImageStat.Stat(edge).mean[0] * 1.5
            if score > best_score:
                best_score = score
                best_img = im
        except Exception:  # noqa: BLE001
            continue

    W, H = 1280, 720
    if best_img is None:
        canvas = Image.new("RGB", (W, H), (18, 20, 26))
    else:
        # Nếu là video dọc (Short), làm nền mờ tràn khung 16:9 + đặt ảnh sắc nét ở giữa
        if best_img.height > best_img.width:
            bg = ImageOps.fit(best_img, (W, H), method=Image.Resampling.LANCZOS)
            bg = bg.filter(ImageFilter.GaussianBlur(radius=22))
            bg = ImageEnhance.Brightness(bg).enhance(0.55)
            fg_h = H
            fg_w = max(1, int(best_img.width * (fg_h / best_img.height)))
            fg = best_img.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
            canvas = bg
            canvas.paste(fg, ((W - fg_w) // 2, 0))
        else:
            canvas = ImageOps.fit(best_img, (W, H), method=Image.Resampling.LANCZOS)
        canvas = ImageEnhance.Contrast(canvas).enhance(1.12)
        canvas = ImageEnhance.Color(canvas).enhance(1.14)

    # Lớp phủ gradient tối phía dưới để chữ nổi bật cực rõ trên mọi nền
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    grad_top = int(H * 0.42)
    for y in range(grad_top, H):
        alpha = int(215 * ((y - grad_top) / max(1, H - grad_top)) ** 1.35)
        odraw.line([(0, y), (W, y)], fill=(10, 12, 16, alpha))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    # Badge góc trên trái (VD: 100 NGÀY / SINH TỒN)
    badge = (badge_text or "").strip().upper()
    if badge:
        bfont = _load_bold_font(38)
        bbox = draw.textbbox((0, 0), badge, font=bfont)
        bw = (bbox[2] - bbox[0]) + 40
        bh = (bbox[3] - bbox[1]) + 22
        draw.rounded_rectangle([(44, 38), (44 + bw, 38 + bh)], radius=12, fill=(217, 45, 32))
        draw.text((64, 46), badge, font=bfont, fill=(255, 255, 255))

    # Chữ tiêu đề lớn phía dưới (tối đa 2 dòng, viền đen dày)
    headline = _clean_thumb_headline(title)
    if headline:
        font = _load_bold_font(68)
        max_w = W - 96
        words = headline.split()
        lines = []
        cur = ""
        for w in words:
            cand = (cur + " " + w).strip()
            if draw.textlength(cand, font=font) <= max_w or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
                if len(lines) == 1:
                    pass
        if cur:
            lines.append(cur)
        lines = lines[:2]
        line_h = 84
        start_y = H - 46 - len(lines) * line_h
        for idx, line in enumerate(lines):
            y = start_y + idx * line_h
            # Đổ bóng nhẹ + viền đen đậm
            draw.text((52, y + 4), line, font=font, fill=(0, 0, 0))
            draw.text(
                (48, y), line, font=font,
                fill=(255, 255, 255) if idx == 0 else (254, 224, 92),
                stroke_width=6, stroke_fill=(12, 14, 18),
            )

    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=90, optimize=True)
    jpeg_bytes = buf.getvalue()
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(jpeg_bytes)
    return jpeg_bytes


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