#!/usr/bin/env bash
ROOT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$ROOT_DIR"
nohup ./run.sh >/tmp/yt_uploader.log 2>&1 &
# Chờ server khởi động rồi mở trình duyệt
for i in $(seq 1 30); do
  if curl -s http://localhost:5000 >/dev/null 2>&1; then break; fi
  sleep 1
done
xdg-open http://localhost:5000 >/dev/null 2>&1 &
