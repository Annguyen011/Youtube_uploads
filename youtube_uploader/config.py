"""Cấu hình toàn cục cho ứng dụng upload video YouTube."""
import os

# Directory gốc của dự án
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Chứa client_secrets.json (bạn tự tải từ Google Cloud Console)
CONFIG_DIR = os.path.join(BASE_DIR, "config")
CLIENT_SECRETS_FILE = os.path.join(CONFIG_DIR, "client_secrets.json")

# File lưu token OAuth sau khi đăng nhập (tài khoản đang hoạt động)
TOKEN_FILE = os.path.join(CONFIG_DIR, "token.json")

# Lưu danh sách nhiều tài khoản/kênh đã đăng nhập để chuyển nhanh
ACCOUNTS_FILE = os.path.join(CONFIG_DIR, "accounts.json")
TOKENS_DIR = os.path.join(CONFIG_DIR, "tokens")

# Nơi lưu video tạm khi upload xong có thể xóa hoặc giữ
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")

# Lưu trạng thái các job được lập lịch cục bộ
JOBS_FILE = os.path.join(BASE_DIR, "jobs", "jobs.json")

# Cấu hình AI gợi ý tiêu đề (provider + api key), lưu ở trang Thiết lập
AI_CONFIG_FILE = os.path.join(CONFIG_DIR, "ai.json")

# Mẫu prompt tiêu đề do người dùng lưu (tên + nội dung + ngôn ngữ)
PROMPT_TEMPLATES_FILE = os.path.join(CONFIG_DIR, "prompt_templates.json")

# Tùy chọn upload (tự xóa file sau khi đăng, chỉ đăng Short/Long)
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")

# Số video upload SONG SONG tối đa khi đăng nhiều video một lúc.
# 4 là mức cân bằng tốt giữa tốc độ và giới hạn an toàn của YouTube API.
UPLOAD_CONCURRENCY = 4

# Nơi lưu trạng thái các batch upload nền (để xem lại / phục hồi sau restart)
BATCH_DIR = os.path.join(BASE_DIR, "jobs", "batches")

# Các scope cần thiết cho phép upload + quản lý video
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]

# Danh mục mặc định: 22 = People & Blogs
DEFAULT_CATEGORY = "22"

# Khoảng thời gian tối thiểu (giờ) để YouTube chấp nhận đặt lịch publishAt
MIN_SCHEDULED_HOURS = 1

# Port mặc định của web app
APP_HOST = "localhost"
APP_PORT = 5000

def ensure_dirs():
    """Tạo các thư mục cần thiết nếu chưa tồn tại."""
    for d in (CONFIG_DIR, UPLOAD_DIR, os.path.dirname(JOBS_FILE), BATCH_DIR):
        os.makedirs(d, exist_ok=True)