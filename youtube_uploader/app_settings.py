"""Tùy chọn upload của ứng dụng (lưu ở config/settings.json).

Gồm:
  - delete_after_upload : tự xóa file video tạm sau khi đăng thành công
  - upload_filter       : "all" (mặc định) | "short" (chỉ Short) | "long" (chỉ Long)
"""
import json
import os

import config

DEFAULTS = {
    "delete_after_upload": False,
    "upload_filter": "all",
}  # fmt: skip

VALID_FILTERS = ("all", "short", "long")


def read_settings() -> dict:
    """Đọc tùy chọn, tự điền mặc định và chuẩn hóa giá trị hợp lệ."""
    data = {}
    try:
        with open(config.SETTINGS_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, json.JSONDecodeError):
        data = {}

    settings = dict(DEFAULTS)
    settings.update(data)
    if settings.get("upload_filter") not in VALID_FILTERS:
        settings["upload_filter"] = "all"
    settings["delete_after_upload"] = bool(settings.get("delete_after_upload"))
    return settings


def write_settings(delete_after_upload: bool, upload_filter: str) -> None:
    """Lưu tùy chọn upload."""
    if upload_filter not in VALID_FILTERS:
        upload_filter = "all"
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    data = {
        "delete_after_upload": bool(delete_after_upload),
        "upload_filter": upload_filter,
    }
    tmp = config.SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, config.SETTINGS_FILE)


def filter_label(upload_filter: str) -> str:
    return {
        "short": "chỉ đăng Short (dọc, ≤ 3 phút)",
        "long": "chỉ đăng video Long",
    }.get(upload_filter, "đăng tất cả video")


def kind_label(kind: str) -> str:
    return {"short": "Short", "long": "Long"}.get(kind, "không xác định")
