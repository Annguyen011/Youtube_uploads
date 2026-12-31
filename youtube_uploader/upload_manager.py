"""Hàng đợi upload nhiều video chạy nền.

- Nhận một batch gồm nhiều video, xử lý SONG SONG có giới hạn
  (config.UPLOAD_CONCURRENCY) để đăng 100-200 video một lúc vẫn ổn.
- Trả về ngay cho trình duyệt (không giữ request HTTP quá lâu).
- Theo dõi tiến trình từng video + toàn batch để hiển thị realtime.
- Áp dụng tùy chọn upload: chỉ đăng Short/Long, tự xóa file tạm.
- Lưu trạng thái batch ra jobs/batches/*.json để xem lại sau khi restart.
"""
import copy
import errno
import json
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import ai_engine
import app_settings
import config
import media_probe
import yt_upload
from scheduler import scheduler

_lock = threading.Lock()
_save_lock = threading.Lock()
_batches = {}
_executor = None
_executor_lock = threading.Lock()
_loaded = False
_logger = logging.getLogger(__name__)

_FINISHED = ("done", "error", "skipped")


def cleanup_upload(path: str) -> None:
    """Xóa file video đã đăng; chỉ xóa thư mục cha rỗng nếu là thư mục tạm trong UPLOAD_DIR."""
    try:
        os.remove(path)
    except FileNotFoundError:
        return
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    upload_root = os.path.abspath(config.UPLOAD_DIR)
    try:
        in_upload_dir = os.path.commonpath([upload_root, parent]) == upload_root and parent != upload_root
    except ValueError:
        in_upload_dir = False
    if not in_upload_dir:
        return
    try:
        os.rmdir(parent)
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY):
            _logger.warning(
                "Đã xóa video nhưng không xóa được thư mục tạm %s: %s",
                parent, exc,
            )


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            workers = max(1, int(getattr(config, "UPLOAD_CONCURRENCY", 3)))
            _executor = ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="upload"
            )
        return _executor


# ---------------------------------------------------------------------------
# Lưu / đọc batch
# ---------------------------------------------------------------------------
def _batch_file(batch_id: str) -> str:
    return os.path.join(config.BATCH_DIR, f"{batch_id}.json")


def _save_batch(batch: dict) -> None:
    """Ghi trạng thái batch ra đĩa (an toàn khi nhiều thread cùng ghi)."""
    with _save_lock:
        # Luôn ghi bản mới nhất trong bộ nhớ để tránh ghi đè bằng snapshot cũ.
        with _lock:
            fresh = _batches.get(batch.get("id"))
            snap = copy.deepcopy(fresh) if fresh else batch
        try:
            os.makedirs(config.BATCH_DIR, exist_ok=True)
            final = _batch_file(snap["id"])
            tmp = f"{final}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(snap, f, ensure_ascii=False, indent=2)
            os.replace(tmp, final)
        except OSError:
            pass


def _prune_batches(keep: int = 60) -> None:
    try:
        files = [f for f in os.listdir(config.BATCH_DIR) if f.endswith(".json")]
    except OSError:
        return
    if len(files) <= keep:
        return
    files.sort(key=lambda f: os.path.getmtime(os.path.join(config.BATCH_DIR, f)))
    for f in files[: len(files) - keep]:
        try:
            os.remove(os.path.join(config.BATCH_DIR, f))
        except OSError:
            pass


def init() -> None:
    """Nạp lại các batch đã lưu; đánh dấu batch dở dang bị gián đoạn."""
    global _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
    try:
        names = [f for f in os.listdir(config.BATCH_DIR) if f.endswith(".json")]
    except OSError:
        return
    for name in names:
        try:
            with open(os.path.join(config.BATCH_DIR, name), "r",
                      encoding="utf-8") as f:
                batch = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(batch, dict) or "id" not in batch:
            continue
        changed = False
        for item in batch.get("items", []):
            if item.get("status") in ("pending", "uploading"):
                item["status"] = "error"
                item["error"] = "Ứng dụng bị dừng khi đang xử lý video này."
                changed = True
        _recompute(batch)
        if changed:
            _save_batch(batch)
        with _lock:
            _batches[batch["id"]] = batch


# ---------------------------------------------------------------------------
# Tính tiến trình
# ---------------------------------------------------------------------------
def _recompute(batch: dict) -> dict:
    total = batch.get("total") or 1
    finished = 0
    frac = 0.0
    ok = fail = skipped = 0
    for item in batch["items"]:
        status = item.get("status", "pending")
        if status == "done":
            ok += 1
            finished += 1
        elif status == "error":
            fail += 1
            finished += 1
        elif status == "skipped":
            skipped += 1
            finished += 1
        elif status == "uploading":
            frac += (item.get("pct") or 0) / 100.0
    batch["ok"] = ok
    batch["fail"] = fail
    batch["skipped"] = skipped
    batch["completed"] = finished
    batch["overall_pct"] = min(100.0, (finished + frac) / total * 100.0)
    batch["done"] = finished >= batch.get("total", 0)
    batch["status"] = "done" if batch["done"] else "running"
    return batch


# ---------------------------------------------------------------------------
# Xử lý từng video
# ---------------------------------------------------------------------------
def _process_item(batch_id: str, idx: int) -> None:
    halt_reason = None
    with _lock:
        batch = _batches.get(batch_id)
        if not batch:
            return
        item = batch["items"][idx]
        if item.get("status") in _FINISHED:
            return
        halt_reason = batch.get("halt_reason")
        if not halt_reason:
            item["status"] = "uploading"
            item["pct"] = 0
            mode = batch.get("mode", "now")
            options = dict(batch.get("options") or {})
            snapshot = copy.deepcopy(item)

    if halt_reason:
        _finish_item(
            batch_id,
            idx,
            "skipped",
            error="Không thử đăng vì batch đã dừng sau khi YouTube báo chạm "
                  "giới hạn upload. Hãy thử lại sau.",
        )
        return

    path = snapshot["path"]
    meta = snapshot.get("meta") or {}
    upload_filter = options.get("filter", "all")
    delete_after = bool(options.get("delete_after"))

    def on_progress(pct, _bid=batch_id, _idx=idx):
        with _lock:
            b = _batches.get(_bid)
            if not b:
                return
            it = b["items"][_idx]
            it["pct"] = pct
            _recompute(b)

    try:
        # Lọc theo tùy chọn "chỉ đăng Short / chỉ đăng video Long".
        # Video bị bỏ qua KHÔNG được upload nên KHÔNG xóa file.
        probe = None
        if upload_filter != "all":
            probe = media_probe.probe_video(path)
            kind = probe.get("kind")
            if kind != upload_filter:
                want = "Short" if upload_filter == "short" else "video Long"
                got = app_settings.kind_label(kind)
                _finish_item(batch_id, idx, "skipped",
                             error=f"Bỏ qua — đang chỉ đăng {want}, "
                                   f"video này là {got}.")
                return

        # Tùy chọn dùng AI tự tạo tiêu đề ngay lúc đăng (chỉ cho video chưa ghi tiêu đề tay)
        if options.get("use_ai") and not snapshot.get("has_manual_title"):
            try:
                if probe is None:
                    probe = media_probe.probe_video(path)
                ai_status = ai_engine.ai_config_status()
                frames = []
                audio = b""
                if ai_status.get("provider") == "gemini" and ai_status.get("has_key"):
                    frames = media_probe.extract_video_frames(path, probe.get("duration"))
                    audio = media_probe.extract_video_audio(path, probe.get("duration"))
                embedded = (probe.get("embedded_meta") or "").strip()
                desc = meta.get("description", "")
                eff_desc = f"{desc} | {embedded}".strip(" |") if (desc and embedded) else (desc or embedded)
                ai_title, _ = ai_engine.generate_title_with_status(
                    probe,
                    snapshot.get("filename") or os.path.basename(path),
                    meta.get("tags", []),
                    eff_desc,
                    video_frames=frames,
                    language=options.get("ai_language"),
                    video_audio=audio,
                    title_style=options.get("title_style"),
                )
                if ai_title:
                    meta["title"] = ai_title
                    with _lock:
                        b = _batches.get(batch_id)
                        if b and idx < len(b["items"]):
                            b["items"][idx]["title"] = ai_title
                            b["items"][idx]["meta"]["title"] = ai_title
            except Exception as exc:  # noqa: BLE001
                _logger.warning("Không tạo được tiêu đề AI lúc đăng (%s): %s", path, exc)

        if mode == "local":
            if not snapshot.get("schedule"):
                raise yt_upload.YouTubeError("Thiếu ngày giờ đăng cho video này.")
            scheduler.add_job(path, snapshot["schedule"], meta)
            _finish_item(batch_id, idx, "done")
        else:
            publish_at = snapshot.get("schedule") if mode == "yt" else None
            if mode == "yt" and not publish_at:
                raise yt_upload.YouTubeError("Thiếu ngày giờ đăng cho video này.")
            vid, url = yt_upload.upload_video(
                path,
                meta.get("title", ""),
                meta.get("description", ""),
                meta.get("tags", []),
                meta.get("privacy", "public"),
                publish_at=publish_at,
                progress_cb=on_progress,
            )

            # Xử lý thumbnail (tự làm hoặc tự động tạo từ video) trước khi xóa file video
            thumb_warning = None
            thumb_mode = options.get("thumbnail_mode", "none")
            custom_thumb = snapshot.get("thumb_path") or options.get("shared_thumb_path")
            generated_thumb = None
            try:
                if thumb_mode == "custom" and custom_thumb and os.path.isfile(custom_thumb):
                    yt_upload.set_video_thumbnail(vid, custom_thumb)
                elif thumb_mode == "auto":
                    os.makedirs(config.UPLOAD_DIR, exist_ok=True)
                    generated_thumb = os.path.join(
                        config.UPLOAD_DIR, f"auto_thumb_{batch_id}_{idx}.jpg"
                    )
                    media_probe.generate_auto_thumbnail(
                        path,
                        title=meta.get("title", ""),
                        badge_text=options.get("thumb_badge", ""),
                        out_path=generated_thumb,
                    )
                    yt_upload.set_video_thumbnail(vid, generated_thumb)
            except Exception as exc:  # noqa: BLE001
                thumb_warning = f"Đã đăng video nhưng lỗi thumbnail: {exc}"
                _logger.warning("%s (%s)", thumb_warning, vid)
            finally:
                if generated_thumb and os.path.exists(generated_thumb):
                    try:
                        os.remove(generated_thumb)
                    except OSError:
                        pass
                # Chỉ xóa file thumbnail riêng từng video nếu nằm trong UPLOAD_DIR
                per_item_thumb = snapshot.get("thumb_path")
                if per_item_thumb and os.path.exists(per_item_thumb):
                    try:
                        cleanup_upload(per_item_thumb)
                    except OSError:
                        pass

            cleanup_warning = None
            deleted = False
            cleanup_status = "kept"
            if delete_after:
                try:
                    cleanup_upload(path)
                    deleted = True
                    cleanup_status = "deleted"
                except OSError as exc:
                    cleanup_status = "error"
                    cleanup_warning = (
                        "Upload thành công nhưng không xóa được file tạm; "
                        f"file vẫn được giữ lại: {exc}"
                    )
                    _logger.warning("%s (%s)", cleanup_warning, path)
            combined_warning = " | ".join(w for w in (thumb_warning, cleanup_warning) if w) or None
            _finish_item(
                batch_id, idx, "done", error=combined_warning, url=url,
                deleted=deleted, cleanup_status=cleanup_status,
            )
    except yt_upload.UploadLimitExceeded as exc:
        with _lock:
            batch = _batches.get(batch_id)
            if batch:
                batch["halt_reason"] = str(exc)
        _finish_item(batch_id, idx, "error", error=str(exc))
    except Exception as exc:  # noqa: BLE001 - giữ lỗi để người dùng xem
        _finish_item(batch_id, idx, "error", error=str(exc))


def _finish_item(batch_id: str, idx: int, status: str,
                 error=None, url=None, deleted: bool = False,
                 cleanup_status: str = "kept") -> None:
    with _lock:
        batch = _batches.get(batch_id)
        if not batch:
            return
        item = batch["items"][idx]
        item["status"] = status
        if status == "done":
            item["pct"] = 100
        if error is not None:
            item["error"] = error
        if url:
            item["url"] = url
        item["deleted"] = bool(deleted)
        item["cleanup_status"] = cleanup_status
        _recompute(batch)
        snapshot = copy.deepcopy(batch)
    _save_batch(snapshot)


# ---------------------------------------------------------------------------
# API công khai
# ---------------------------------------------------------------------------
def create_batch(items: list, mode: str, options: dict = None) -> str:
    """Tạo batch và bắt đầu xử lý nền. items: danh sách dict video."""
    init()
    batch_id = datetime.now().strftime("%Y%m%d%H%M%S%f")
    batch = {
        "id": batch_id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "status": "running",
        "done": False,
        "mode": mode,
        "total": len(items),
        "completed": 0,
        "overall_pct": 0.0,
        "ok": 0,
        "fail": 0,
        "skipped": 0,
        "options": options or {},
        "items": items,
    }
    _recompute(batch)
    with _lock:
        _batches[batch_id] = batch
    _save_batch(copy.deepcopy(batch))
    _prune_batches()

    executor = _get_executor()
    for idx in range(len(items)):
        executor.submit(_process_item, batch_id, idx)
    return batch_id


def batch_progress(batch_id: str):
    """Trả về tiến trình gọn để hiển thị realtime (lightweight)."""
    init()
    with _lock:
        batch = _batches.get(batch_id)
        if not batch:
            return None
        items = batch.get("items", [])
        cleanup_enabled = (
            bool((batch.get("options") or {}).get("delete_after"))
            and batch.get("mode", "now") != "local"
        )
        cleanup_total = (
            sum(1 for it in items if it.get("status") == "done")
            if cleanup_enabled else 0
        )
        cleanup_deleted = sum(
            1 for it in items
            if it.get("deleted") or it.get("cleanup_status") == "deleted"
        )
        cleanup_failed = sum(
            1 for it in items if it.get("cleanup_status") == "error"
        )
        return {
            "id": batch["id"],
            "status": batch["status"],
            "done": batch.get("done", False),
            "mode": batch.get("mode", "now"),
            "created_at": batch.get("created_at"),
            "total": batch.get("total", 0),
            "completed": batch.get("completed", 0),
            "ok": batch.get("ok", 0),
            "fail": batch.get("fail", 0),
            "skipped": batch.get("skipped", 0),
            "overall_pct": round(batch.get("overall_pct", 0.0), 1),
            "cleanup_enabled": cleanup_enabled,
            "cleanup_total": cleanup_total,
            "cleanup_deleted": cleanup_deleted,
            "cleanup_failed": cleanup_failed,
            "files": [
                {
                    "name": it.get("filename", ""),
                    "title": it.get("title", ""),
                    "status": it.get("status", "pending"),
                    "pct": it.get("pct", 0),
                    "error": it.get("error"),
                    "url": it.get("url"),
                    "deleted": bool(it.get("deleted")),
                    "cleanup_status": it.get("cleanup_status", "pending"),
                }
                for it in items
            ],
        }


def get_batch(batch_id: str):
    """Trả về bản đầy đủ của batch (cho trang chi tiết)."""
    init()
    with _lock:
        batch = _batches.get(batch_id)
        return copy.deepcopy(batch) if batch else None


def list_batches(limit: int = 50) -> list:
    """Danh sách batch gần nhất (mới nhất trước)."""
    init()
    with _lock:
        batches = [copy.deepcopy(b) for b in _batches.values()]
    batches.sort(key=lambda b: b.get("created_at", ""), reverse=True)
    return [
        {
            "id": b["id"],
            "created_at": b.get("created_at"),
            "status": b.get("status", "done"),
            "mode": b.get("mode", "now"),
            "total": b.get("total", 0),
            "ok": b.get("ok", 0),
            "fail": b.get("fail", 0),
            "skipped": b.get("skipped", 0),
            "overall_pct": round(b.get("overall_pct", 0.0), 1),
            "done": b.get("done", False),
        }
        for b in batches[:limit]
    ]
