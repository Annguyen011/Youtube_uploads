#!/usr/bin/env bash
# Khởi động ứng dụng YouTube từ thư mục gốc.
set -e

ROOT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
APP_DIR="$ROOT_DIR/youtube_uploader"
VENV_DIR="$APP_DIR/.venv"

if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "Tạo môi trường ảo và cài các thư viện cần thiết..."
  python3 -m venv "$VENV_DIR"
  "$VENV_DIR/bin/python" -m pip install --upgrade pip
  "$VENV_DIR/bin/python" -m pip install -r "$APP_DIR/requirements.txt"
fi

echo "Đang chạy app... Mở trình duyệt tại: http://localhost:5000"
cd "$APP_DIR"
exec "$VENV_DIR/bin/python" app.py