"""Bộ lập lịch upload cục bộ: xếp hàng video và tự upload đúng giờ.

Khi không thể đặt lịch trực tiếp bằng YouTube (ví dụ video công khai),
người dùng có thể chọn "Lập lịch cục bộ". Job được lưu vào jobs.json và
một luồng nền sẽ upload đúng thời điểm đã chọn.

Lưu ý: ứng dụng phải luôn chạy (không tắt terminal) thì lịch mới chạy.
Để đặt lịch mạnh mẽ hơn (kể cả khi app tắt), nên dùng đặt lịch qua API
YouTube của trang upload.
"""
import copy
import errno
import json
import logging
import os
import threading
import time
from datetime import datetime

import config

_logger = logging.getLogger(__name__)


class Scheduler:
    def __init__(self, jobs_file: str = None):
        self.jobs_file = jobs_file or config.JOBS_FILE
        self._lock = threading.Lock()
        self._jobs = self._load()
        self._thread = None
        self._stop = threading.Event()
        self._uploading = set()  # job_id đang thực thi

    # ---------- I/O ----------
    def _load(self) -> dict:
        try:
            with open(self.jobs_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self) -> None:
        import os
        os.makedirs(os.path.dirname(self.jobs_file), exist_ok=True)
        with open(self.jobs_file, "w", encoding="utf-8") as f:
            json.dump(self._jobs, f, ensure_ascii=False, indent=2)

    # ---------- Quản lý job ----------
    def add_job(self, path: str, run_at: str, meta: dict) -> str:
        """Thêm một job. run_at dạng ISO 8601. Trả về job_id."""
        job = {
            "id": datetime.now().strftime("%Y%m%d%H%M%S%f"),
            "path": path,
            "run_at": run_at,
            "meta": meta,
            "status": "scheduled",  # scheduled | uploading | done | error
            "error": None,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        with self._lock:
            self._jobs[job["id"]] = job
            self._save()
        return job["id"]

    def get_jobs(self) -> list:
        with self._lock:
            jobs = copy.deepcopy(list(self._jobs.values()))
        jobs.sort(key=lambda j: j["run_at"])
        return jobs

    def get(self, job_id: str):
        with self._lock:
            return copy.deepcopy(self._jobs.get(job_id))

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            if job_id in self._jobs:
                del self._jobs[job_id]
                self._save()
                return True
        return False

    def _update(self, job_id: str, **fields) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._jobs[job_id].update(fields)
                self._save()

    # ---------- Vòng lặp chờ ----------
    def start(self) -> None:
        """Khởi động luồng nền theo dõi các job đã lên lịch."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        # Khởi động lại những job 'uploading' dang dở thành lỗi
        now = datetime.now().isoformat(timespec="seconds")
        for job in list(self._jobs.values()):
            if job["status"] == "uploading":
                self._update(job["id"], status="error",
                             error="Ứng dụng bị dừng khi đang upload.")

        while not self._stop.is_set():
            now = datetime.now().isoformat(timespec="seconds")
            due = [j for j in self.get_jobs()
                   if j["status"] == "scheduled" and j["run_at"] <= now]
            for job in due:
                self._execute(job)
            self._stop.wait(15)  # kiểm tra mỗi 15 giây

    def _execute(self, job) -> None:
        if job["id"] in self._uploading:
            return
        self._uploading.add(job["id"])
        self._update(job["id"], status="uploading")
        try:
            # Import ở đây để tránh phụ thuộc vòng khi khởi động app
            import yt_upload

            meta = job["meta"]
            vid, url = yt_upload.upload_video(
                job["path"],
                meta.get("title", ""),
                meta.get("description", ""),
                meta.get("tags", []),
                meta.get("privacy", "public"),
                meta.get("category", "22"),
            )
            self._update(job["id"], status="done", video_id=vid, url=url)
            print(f"[Scheduler] Upload hoàn tất: {url}")

            # Tự xóa file tạm sau khi đăng thành công. Ưu tiên tùy chọn đã lưu
            # theo từng job (checkbox ở trang Upload), nếu không có thì dùng
            # cấu hình chung ở trang Thiết lập.
            try:
                delete_after = meta.get("delete_after")
                if delete_after is None:
                    import app_settings
                    delete_after = app_settings.read_settings().get("delete_after_upload")
                if delete_after:
                    try:
                        os.remove(job["path"])
                    except FileNotFoundError:
                        pass
                    else:
                        parent = os.path.dirname(job["path"])
                        try:
                            os.rmdir(parent)
                        except OSError as exc:
                            if exc.errno not in (errno.ENOENT, errno.ENOTEMPTY):
                                _logger.warning(
                                    "Đã upload thành công nhưng không xóa được "
                                    "thư mục tạm %s: %s",
                                    parent, exc,
                                )
            except OSError as exc:
                warning = (
                    "Upload thành công nhưng không xóa được file tạm; "
                    f"file vẫn được giữ lại: {exc}"
                )
                self._update(job["id"], error=warning)
                _logger.warning("%s (%s)", warning, job["path"])
        except Exception as exc:  # noqa: BLE001 - ghi lại lỗi để người dùng xem
            self._update(job["id"], status="error", error=str(exc))
            print(f"[Scheduler] Upload lỗi: {exc}")
        finally:
            self._uploading.discard(job["id"])


# Singleton dùng chung toàn app
scheduler = Scheduler()