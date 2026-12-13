#!/usr/bin/env bash
ROOT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$ROOT_DIR"

APP_DIR="$ROOT_DIR/youtube_uploader"
APP_PORT=5000
LOG_FILE="/tmp/yt_uploader.log"

listener_pids() {
  if command -v lsof >/dev/null 2>&1; then
    lsof -tiTCP:"$APP_PORT" -sTCP:LISTEN 2>/dev/null || true
    return
  fi

  if [ -r /proc/net/tcp ]; then
    python3 -c '
import glob
import os
import sys

port = format(int(sys.argv[1]), "04X")
inodes = set()
for table in ("/proc/net/tcp", "/proc/net/tcp6"):
    try:
        rows = open(table, encoding="ascii").read().splitlines()[1:]
    except OSError:
        continue
    for row in rows:
        columns = row.split()
        if columns[1].rsplit(":", 1)[-1].upper() == port and columns[3] == "0A":
            inodes.add(columns[9])

for fd in glob.glob("/proc/[0-9]*/fd/*"):
    try:
        target = os.readlink(fd)
    except OSError:
        continue
    if any(target == "socket:[" + inode + "]" for inode in inodes):
        print(fd.split("/")[2])
' "$APP_PORT" | sort -u
    return
  fi
}

# Dừng instance cũ của chính ứng dụng, để tránh Flask phục vụ template mới
# bằng một route table đã cũ. Không chạm tiến trình thuộc ứng dụng khác.
PIDS="$(listener_pids)"
if [ -n "$PIDS" ]; then
  while IFS= read -r pid; do
    [ -n "$pid" ] || continue
    PROCESS_CWD=""
    if [ -e "/proc/$pid/cwd" ]; then
      PROCESS_CWD="$(readlink "/proc/$pid/cwd" 2>/dev/null || true)"
    elif command -v lsof >/dev/null 2>&1; then
      PROCESS_CWD="$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')"
    fi
    PROCESS_ARGS="$(ps -p "$pid" -o args= 2>/dev/null || true)"

    if [ "$PROCESS_CWD" != "$APP_DIR" ] || [[ "$PROCESS_ARGS" != *app.py* ]]; then
      echo "Cổng $APP_PORT đang được PID $pid dùng bởi ứng dụng khác; không dừng tiến trình đó." >&2
      exit 1
    fi

    kill "$pid" || {
      echo "Không thể dừng instance cũ (PID $pid)." >&2
      exit 1
    }
    for i in $(seq 1 10); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 1
    done
    if kill -0 "$pid" 2>/dev/null; then
      echo "Instance cũ (PID $pid) chưa dừng; hãy dừng nó thủ công rồi thử lại." >&2
      exit 1
    fi
  done <<< "$PIDS"
fi

nohup ./run.sh >"$LOG_FILE" 2>&1 &
APP_PID=$!

# Chờ server khởi động rồi mở trình duyệt
READY=0
for i in $(seq 1 30); do
  if curl --fail --silent "http://localhost:$APP_PORT" >/dev/null 2>&1; then
    READY=1
    break
  fi
  if ! kill -0 "$APP_PID" 2>/dev/null; then break; fi
  sleep 1
done

if [ "$READY" -ne 1 ]; then
  echo "Ứng dụng chưa khởi động được. Nhật ký lỗi:" >&2
  tail -n 30 "$LOG_FILE" >&2
  exit 1
fi

xdg-open "http://localhost:$APP_PORT" >/dev/null 2>&1 &
