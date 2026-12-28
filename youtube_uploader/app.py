"""Web app upload & lập lịch video YouTube (Flask)."""
import gzip
import os
import json
import signal
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Optional
from zoneinfo import ZoneInfo

from flask import (Flask, flash, jsonify, redirect, render_template, request,
                   send_from_directory, url_for)
from werkzeug.utils import secure_filename

import config
import yt_upload
import ai_engine
import media_probe
import app_settings
import upload_manager
from scheduler import scheduler

# Múi giờ Việt Nam (Hồ Chí Minh, UTC+7) cho các mốc giờ đăng nhanh
HCM_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

config.ensure_dirs()
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "upload-video-yt-secret")
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 86400


@app.after_request
def optimize_http_response(response):
    """Nén gzip cho HTML/JSON/CSS/JS lớn để trang web tải siêu mượt."""
    if (
        response.status_code == 200
        and not response.direct_passthrough
        and "gzip" in request.headers.get("Accept-Encoding", "").lower()
        and "Content-Encoding" not in response.headers
    ):
        ctype = (response.content_type or "").lower()
        if any(t in ctype for t in ("text/", "application/json", "application/javascript")):
            body = response.get_data()
            if len(body) >= 1024:
                compressed = gzip.compress(body, compresslevel=5)
                response.set_data(compressed)
                response.headers["Content-Encoding"] = "gzip"
                response.headers["Content-Length"] = str(len(compressed))
                response.headers["Vary"] = "Accept-Encoding"
    return response


@app.context_processor
def inject_globals():
    """Cung cấp biến chung cho mọi template."""
    import yt_upload as yt
    saved_accounts, active_account_id = yt.list_saved_accounts()
    active_account = next((a for a in saved_accounts if a.get("active")), None)
    return {
        "yt_upload": yt,
        "disconnect_available": "disconnect" in app.view_functions,
        "saved_accounts": saved_accounts,
        "active_account_id": active_account_id,
        "active_account": active_account,
    }

# Lưu code_verifier (PKCE) theo state, phía server. Dùng dict này thay vì chỉ
# cookie session, vì người dùng có thể mở app bằng 127.0.0.1 nhưng redirect URI
# là localhost (2 host khác nhau -> cookie session không được gửi kèm).
_oauth_pending = {}

ALLOWED_EXT = {"mp4", "mov", "avi", "mkv", "webm", "flv", "mpg", "mpeg", "wmv"}


def parse_tags(raw: str) -> list:
    return [t.strip() for t in raw.split(",") if t.strip()]


def _title_trends(ai_status: dict) -> tuple:
    """Lấy xu hướng YouTube nếu đang dùng AI bên ngoài."""
    if ai_status.get("kind") == "heuristic" or not ai_status.get("has_key"):
        return [], None
    if not yt_upload.is_authenticated():
        return [], "Chưa kết nối YouTube nên không có dữ liệu xu hướng."
    try:
        return yt_upload.get_trending_video_titles(), None
    except Exception as exc:  # noqa: BLE001
        app.logger.warning("Không lấy được xu hướng YouTube: %s", exc)
        return [], "Không tải được xu hướng YouTube; tiêu đề vẫn được tạo."


def _title_generation_warning(ai_status: dict, ai_generated: bool,
                             frames: list) -> Optional[str]:
    if ai_status.get("kind") == "heuristic":
        return None
    if not ai_status.get("has_key"):
        return "Chưa có API key cho nguồn AI; đang dùng tiêu đề dự phòng."
    if not ai_generated:
        return "AI không tạo được tiêu đề; đã dùng tiêu đề dự phòng."
    if ai_status.get("provider") == "gemini" and not frames:
        return "Không trích được khung hình; Gemini chỉ nhận metadata."
    return None


def allowed_file(name: str) -> bool:
    return "." in name and name.rsplit(".", 1)[1].lower() in ALLOWED_EXT


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    if not yt_upload.is_authenticated():
        return render_template("index.html", authed=False, channel=None)
    try:
        channel = yt_upload.get_channel_info()
        # Tự ghi nhớ tài khoản đang đăng nhập để lần sau chuyển nhanh 1 click
        yt_upload.remember_current_account(channel)
    except yt_upload.YouTubeError as e:
        return render_template("index.html", authed=True, channel=None, error=str(e))
    jobs = scheduler.get_jobs()
    return render_template(
        "index.html", authed=True, channel=channel, jobs=jobs
    )

@app.route("/setup", methods=["GET", "POST"])
def setup():
    """Trang thiết lập: dán client_secrets.json, xem trạng thái kết nối."""
    if request.method == "POST":
        action = request.form.get("action", "save_secrets")

        if action == "connect":
            return redirect(url_for("login_start"))
        if action == "logout":
            return redirect(url_for("logout"))

        # Lưu tùy chọn upload (tự xóa file / chỉ đăng Short-Long)
        if action == "settings":
            app_settings.write_settings(
                delete_after_upload=bool(request.form.get("delete_after_upload")),
                upload_filter=request.form.get("upload_filter", "all"),
            )
            flash("Đã lưu tùy chọn upload!", "success")
            return redirect(url_for("setup"))

        # Lưu cấu hình AI gợi ý tiêu đề
        if action == "ai":
            provider = (request.form.get("ai_provider", "heuristic")
                        or "heuristic")
            api_key = (request.form.get("ai_api_key", "") or "").strip()
            prompt = (request.form.get("ai_prompt", "") or "").strip()
            language = (request.form.get("ai_language", "vi") or "vi").strip()
            model = (request.form.get("ai_model", "") or "").strip()

            # Nếu ô key để trống (mặc định) -> GIỮ NGUYÊN key đã lưu, không ghi đè
            if not api_key:
                api_key = ai_engine.read_ai_config().get("api_key", "")

            ai_engine.write_ai_config(provider, api_key, prompt, language, model=model)
            flash("Đã lưu cấu hình AI!", "success")
            return redirect(url_for("setup"))

        # Lưu ngôn ngữ cho tiêu đề AI
        if action == "ai_language":
            language = (request.form.get("ai_language", "vi") or "vi").strip()
            cfg = ai_engine.read_ai_config()
            ai_engine.write_ai_config(
                cfg.get("provider", "heuristic"),
                cfg.get("api_key", ""),
                cfg.get("prompt", ""),
                language,
            )
            flash("Đã lưu ngôn ngữ tiêu đề!", "success")
            return redirect(url_for("setup"))

        # Lưu mẫu prompt (Prompt Builder)
        if action == "prompt_template_save":
            name = (request.form.get("template_name", "") or "").strip()
            prompt = (request.form.get("template_prompt", "") or "").strip()
            language = (request.form.get("template_language", "vi") or "vi").strip()
            description = (request.form.get("template_description", "") or "").strip()

            if not name:
                flash("Vui lòng nhập tên mẫu prompt.", "error")
                return redirect(url_for("setup"))
            if not prompt:
                flash("Vui lòng nhập nội dung prompt.", "error")
                return redirect(url_for("setup"))

            ai_engine.save_prompt_template(name, prompt, language, description)
            flash(f"Đã lưu mẫu prompt '{name}'!", "success")
            return redirect(url_for("setup"))

        # Xóa mẫu prompt
        if action == "prompt_template_delete":
            name = (request.form.get("template_name", "") or "").strip()
            if name and ai_engine.delete_prompt_template(name):
                flash(f"Đã xóa mẫu prompt '{name}'.", "success")
            else:
                flash("Không tìm thấy mẫu prompt để xóa.", "error")
            return redirect(url_for("setup"))

        # Mặc định: lưu client_secrets.json vừa dán hoặc tải file lên
        uploaded_secret = request.files.get("client_secrets_file")
        raw = request.form.get("client_secrets", "").strip()
        if uploaded_secret and uploaded_secret.filename:
            raw = uploaded_secret.read().decode("utf-8", errors="replace").strip()
        if not raw:
            flash("Vui lòng chọn file hoặc dán nội dung client_secrets.json.", "error")
            return redirect(url_for("setup"))
        try:
            data = json.loads(raw)
            if "installed" not in data and "web" not in data:
                raise ValueError("File JSON phải chứa khóa 'installed' hoặc 'web'.")
            os.makedirs(config.CONFIG_DIR, exist_ok=True)
            with open(config.CLIENT_SECRETS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            flash("Đã lưu client_secrets.json! Giờ bấm nút bên dưới để kết nối YouTube.", "success")
        except Exception as e:  # noqa: BLE001
            flash(f"Lỗi định dạng JSON: {e}", "error")
        return redirect(url_for("setup"))

    status = yt_upload.setup_status()
    ai_status = ai_engine.ai_config_status()
    channel, error = None, None
    if status["authed"]:
        try:
            channel = yt_upload.get_channel_info()
        except yt_upload.YouTubeError as e:
            error = str(e)
    return render_template(
        "setup.html", status=status, channel=channel, error=error,
        existing="", ai_status=ai_status, presets=ai_engine.PROMPT_PRESETS,
        providers=ai_engine.PROVIDERS,
        upload_settings=app_settings.read_settings(),
        languages=ai_engine.LANGUAGES,
        prompt_templates=ai_engine.read_prompt_templates(),
    )


@app.route("/api/prompt_template/<name>")
def get_prompt_template(name: str):
    """API lấy chi tiết một mẫu prompt theo tên."""
    template = ai_engine.get_prompt_template(name)
    if template:
        return jsonify({"ok": True, "template": template})
    return jsonify({"ok": False, "error": "Không tìm thấy mẫu prompt"}), 404


@app.route("/api/ai/test", methods=["POST"])
def api_ai_test():
    """Kiểm tra nhanh kết nối API key AI miễn phí/trả phí."""
    payload = request.get_json(silent=True) or request.form
    provider = (payload.get("provider") or "heuristic").strip()
    api_key = (payload.get("api_key") or "").strip()
    model = (payload.get("model") or "").strip()
    ok, message, sample = ai_engine.test_ai_connection(
        provider, api_key=api_key, model=model
    )
    return jsonify({"ok": ok, "message": message, "sample": sample})


@app.route("/api/ai/optimize-title", methods=["POST"])
def api_ai_optimize_title():
    """Tối ưu nhanh một tiêu đề hoặc ý tưởng video thành 5 phương án viral."""
    payload = request.get_json(silent=True) or request.form
    raw_title = (payload.get("title") or "").strip()
    if not raw_title:
        return jsonify({"ok": False, "error": "Hãy nhập tiêu đề hoặc ý tưởng video."}), 400
    language = (payload.get("language") or "").strip() or None
    kind = (payload.get("kind") or "short").strip()
    tags_raw = payload.get("tags") or ""
    tags = parse_tags(tags_raw) if isinstance(tags_raw, str) else list(tags_raw)
    description = (payload.get("description") or "").strip()
    result = ai_engine.optimize_title_ideas(
        raw_title, language=language, kind=kind, tags=tags, description=description
    )
    return jsonify(result)


@app.route("/login")
def login_start():
    try:
        flow = _build_flow()
        # access_type=offline => nhận refresh_token để app "nhớ đăng nhập"
        # (tự gia hạn phiên, không cần nhập lại). switch=1 => cho phép
        # chọn lại tài khoản/kênh nếu 1 email có nhiều kênh.
        prompt = "select_account consent" if request.args.get("switch") else "consent"
        auth_url, state = flow.authorization_url(prompt=prompt,
                                                 access_type="offline")
        # Lưu code_verifier (PKCE) theo state, phía server
        _oauth_pending[state] = getattr(flow, "code_verifier", None)
        return redirect(auth_url)
    except FileNotFoundError:
        flash("Thiếu client_secrets.json. Hãy dán nó vào trang Thiết lập.", "error")
        return redirect(url_for("setup"))


@app.route("/oauth2callback")
def oauth_callback():
    state_param = request.args.get("state")
    code = request.args.get("code")
    code_verifier = _oauth_pending.pop(state_param, None) if state_param else None

    if not state_param or not code or not code_verifier:
        flash("Không thể xác thực. Vui lòng thử lại từ đầu.", "error")
        return redirect(url_for("index"))

    try:
        flow = _build_flow()
        # Khôi phục code_verifier PKCE — nếu thiếu Google sẽ báo
        # "Missing code verifier".
        flow.code_verifier = code_verifier
        # fetch_token() trả về OAuth2Token (mapping); để lấy Credentials có
        # sẵn to_json(), phải dùng flow.credentials.
        flow.fetch_token(code=code)
        creds = flow.credentials
        yt_upload.save_credentials(creds, sync_active=False)
        saved = yt_upload.remember_current_account()
        if saved and saved.get("title"):
            flash(f"Đã kết nối & lưu tài khoản '{saved['title']}'!", "success")
        else:
            flash("Đã kết nối tài khoản YouTube thành công!", "success")
    except Exception as e:  # noqa: BLE001
        flash(f"Lỗi khi xác thực: {e}", "error")
    return redirect(url_for("index"))


def _build_flow():
    """Tạo một flow OAuth InstalledApp (Desktop app) cho callback của chúng ta."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(
        config.CLIENT_SECRETS_FILE, config.SCOPES
    )
    flow.redirect_uri = "http://localhost:5000/oauth2callback"
    return flow


@app.route("/logout")
def logout():
    if os.path.exists(config.TOKEN_FILE):
        os.remove(config.TOKEN_FILE)
    yt_upload.invalidate_caches()
    flash("Đã đăng xuất. Các tài khoản đã nhớ vẫn được giữ để đăng nhập lại nhanh.", "success")
    return redirect(url_for("index"))


@app.route("/accounts/switch/<account_id>", methods=["POST"])
def account_switch(account_id: str):
    """Chuyển nhanh sang một tài khoản YouTube đã nhớ."""
    try:
        meta = yt_upload.switch_account(account_id)
        flash(f"Đã chuyển sang tài khoản '{meta.get('title', account_id)}'!", "success")
    except yt_upload.YouTubeError as exc:
        flash(str(exc), "error")
    next_url = request.referrer or url_for("index")
    return redirect(next_url)


@app.route("/accounts/remove/<account_id>", methods=["POST"])
def account_remove(account_id: str):
    """Quên một tài khoản khỏi danh sách đã nhớ."""
    if yt_upload.remove_saved_account(account_id):
        flash("Đã xóa tài khoản khỏi danh sách ghi nhớ.", "success")
    else:
        flash("Không tìm thấy tài khoản đã lưu.", "error")
    next_url = request.referrer or url_for("index")
    return redirect(next_url)


@app.route("/disconnect", methods=["POST"])
def disconnect():
    """Dừng toàn bộ ứng dụng để server không tiếp tục chạy ngầm."""
    def stop_server():
        os.kill(os.getpid(), signal.SIGTERM)

    timer = threading.Timer(0.5, stop_server)
    timer.daemon = True
    timer.start()
    return render_template("disconnected.html")


def _collect_uploaded_filenames() -> list:
    """Lấy danh sách tên file đã upload thành công (status='done') từ các batch."""
    seen = set()
    for b_meta in upload_manager.list_batches(limit=200):
        batch = upload_manager.get_batch(b_meta["id"])
        if not batch:
            continue
        for item in batch.get("items", []):
            if item.get("status") == "done" and item.get("filename"):
                seen.add(item["filename"])
    return sorted(seen)


def _scan_orphan_uploads() -> tuple:
    """Tìm các file tạm trong uploads/ không còn thuộc job đang chờ hay lỗi."""
    protected = set()
    for job in scheduler.get_jobs():
        if job.get("status") in ("scheduled", "uploading", "error"):
            if job.get("path"):
                protected.add(os.path.abspath(job["path"]))
    for b_meta in upload_manager.list_batches(limit=200):
        batch = upload_manager.get_batch(b_meta["id"])
        if not batch:
            continue
        for item in batch.get("items", []):
            if item.get("status") in ("pending", "uploading", "error"):
                if item.get("path"):
                    protected.add(os.path.abspath(item["path"]))

    orphans = []
    total_bytes = 0
    if not os.path.isdir(config.UPLOAD_DIR):
        return orphans, total_bytes
    for root, _, files in os.walk(config.UPLOAD_DIR):
        for fname in files:
            full = os.path.abspath(os.path.join(root, fname))
            if full not in protected:
                try:
                    total_bytes += os.path.getsize(full)
                except OSError:
                    pass
                orphans.append(full)
    return orphans, total_bytes


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if not yt_upload.is_authenticated():
        flash("Vui lòng đăng nhập tài khoản YouTube trước.", "error")
        return redirect(url_for("index"))

    if request.method == "GET":
        ai_status = ai_engine.ai_config_status()
        return render_template(
            "upload.html", timezones=TIMEZONES,
            upload_settings=app_settings.read_settings(),
            languages=ai_engine.LANGUAGES,
            default_language=ai_status.get("language", "vi"),
            ai_status=ai_status,
            uploaded_filenames=_collect_uploaded_filenames(),
        )
    return _handle_upload_form()


def _handle_upload_form():
    files = [f for f in request.files.getlist("video") if f and f.filename]
    upload_id = (request.form.get("upload_id", "") or "").strip()
    is_ajax = bool(upload_id)

    def ajax_error(msg, status=400):
        if is_ajax:
            return jsonify({"error": msg}), status
        flash(msg, "error")
        return redirect(url_for("upload"))

    if not files:
        return ajax_error("Bạn chưa chọn tệp video.")

    for f in files:
        if not allowed_file(f.filename):
            return ajax_error(
                f"Định dạng không hỗ trợ: {f.filename}. "
                "Dùng mp4, mov, avi, mkv, webm, flv, wmv."
            )

    schedule_mode = request.form.get("schedule_mode", "now")
    description = request.form.get("description", "").strip()
    tags = parse_tags(request.form.get("tags", ""))
    privacy = request.form.get("privacy", "public")
    timezone = request.form.get("timezone", "Asia/Ho_Chi_Minh")
    titles = request.form.getlist("titles")        # theo thứ tự file
    schedules = request.form.getlist("schedules")  # lịch theo từng file

    if schedule_mode == "yt" and privacy != "private":
        return ajax_error(
            "Đặt lịch bằng YouTube yêu cầu chế độ hiển thị Riêng tư. "
            "Hãy chọn Riêng tư rồi thử lại."
        )

    total = len(files)
    settings = app_settings.read_settings()
    upload_filter = request.form.get(
        "upload_filter", settings.get("upload_filter", "all")
    )
    if upload_filter not in app_settings.VALID_FILTERS:
        return ajax_error("Vui lòng chọn loại video hợp lệ.")

    # Tùy chọn xóa file tạm cho lần đăng này (checkbox trên trang Upload).
    # Nếu form cũ không gửi trường này thì lấy theo cấu hình ở trang Thiết lập.
    if "delete_after_upload" in request.form:
        delete_after = request.form.get("delete_after_upload") in (
            "1", "on", "true", "yes",
        )
    else:
        delete_after = bool(settings.get("delete_after_upload", False))

    # Lưu tất cả video xuống đĩa rồi đưa vào hàng đợi xử lý nền. Nhờ vậy
    # request trả về rất nhanh, đăng được 100-200 video một lúc.
    items = []
    for i, file in enumerate(files):
        filename = secure_filename(file.filename)
        if not filename:
            ext = os.path.splitext(file.filename)[1].lower()
            filename = f"video_{i}{ext}"
        title = (titles[i] if i < len(titles) else "").strip()
        if not title:
            title = os.path.splitext(filename)[0][:100]
        title = ai_engine.clean_title(title)

        save_dir = tempfile.mkdtemp(dir=config.UPLOAD_DIR)
        saved_path = os.path.join(save_dir, filename)
        file.save(saved_path)

        schedule_dt = (schedules[i] if i < len(schedules) else "").strip()
        meta = {
            "title": title,
            "description": description,
            "tags": tags,
            "privacy": privacy,
            "delete_after": delete_after,
        }
        item = {
            "filename": file.filename,
            "title": title,
            "path": saved_path,
            "schedule": None,
            "meta": meta,
            "status": "pending",
            "pct": 0,
            "error": None,
            "url": None,
        }
        if schedule_mode in ("yt", "local"):
            try:
                if not schedule_dt:
                    raise ValueError("Thiếu ngày giờ đăng cho video này.")
                if schedule_mode == "yt":
                    item["schedule"] = _to_rfc3339(schedule_dt, timezone)
                else:
                    item["schedule"] = _local_to_iso(schedule_dt, timezone)
            except Exception as e:  # noqa: BLE001
                # Lịch không hợp lệ -> không đăng. Giữ lại file để người dùng
                # có thể sửa lịch và thử lại (chỉ xóa khi đăng thành công).
                item["status"] = "error"
                item["error"] = str(e)
        items.append(item)

    options = {
        "filter": upload_filter,
        "delete_after": delete_after,
    }
    batch_id = upload_manager.create_batch(items, schedule_mode, options)
    progress_url = url_for("batch_detail", batch_id=batch_id)

    if is_ajax:
        return jsonify({
            "ok": True,
            "batch_id": batch_id,
            "total": total,
            "url": progress_url,
        })

    label = {"yt": "lên lịch qua YouTube",
             "local": "lập lịch cục bộ"}.get(schedule_mode, "upload")
    flash(f"Đã đưa {total} video vào hàng đợi {label}. "
          "Theo dõi tiến trình bên dưới.", "success")
    return redirect(progress_url)


@app.route("/upload-progress/<batch_id>")
def upload_progress(batch_id: str):
    """Trả về tiến trình batch realtime cho thanh chạy phía client."""
    data = upload_manager.batch_progress(batch_id)
    if not data:
        return jsonify({"error": "not found"}), 404
    return jsonify(data)


@app.route("/progress")
def progress_list():
    """Danh sách các phiên upload gần đây."""
    return render_template("progress.html", batches=upload_manager.list_batches())


@app.route("/progress/<batch_id>")
def batch_detail(batch_id: str):
    """Chi tiết tiến trình một phiên upload nhiều video."""
    batch = upload_manager.get_batch(batch_id)
    if not batch:
        flash("Không tìm thấy phiên upload.", "error")
        return redirect(url_for("progress_list"))
    return render_template("batch.html", batch=batch)


@app.route("/videos")
def channel_videos_page():
    """Trang quản lý, xóa ĐẦY ĐỦ toàn bộ video của kênh đã kết nối."""
    if not yt_upload.is_authenticated():
        flash("Vui lòng kết nối YouTube trước.", "error")
        return redirect(url_for("index"))
    try:
        videos = yt_upload.list_channel_videos(limit=None, include_private=True)
        error = None
    except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
        videos, error = [], str(exc)
    orphans, orphan_bytes = _scan_orphan_uploads()
    return render_template(
        "videos.html", videos=videos, error=error,
        orphan_count=len(orphans),
        orphan_mb=round(orphan_bytes / (1024 * 1024), 1),
    )


@app.route("/videos/<video_id>/delete", methods=["POST"])
def channel_video_delete(video_id: str):
    """Xóa video thuộc danh sách upload của kênh hiện tại."""
    if not yt_upload.is_authenticated():
        flash("Vui lòng kết nối YouTube trước.", "error")
        return redirect(url_for("index"))
    try:
        videos = yt_upload.list_channel_videos(limit=None, include_private=True)
        if not any(video["id"] == video_id for video in videos):
            flash(
                "Không tìm thấy video trong danh sách của kênh hiện tại.",
                "error",
            )
            return redirect(url_for("channel_videos_page"))
        yt_upload.delete_channel_video(video_id)
        flash("Đã xóa video khỏi YouTube.", "success")
    except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
        flash(f"Không thể xóa video: {exc}", "error")
    return redirect(url_for("channel_videos_page"))


@app.route("/videos/delete-selected", methods=["POST"])
def channel_videos_delete_selected():
    """Xóa hàng loạt các video đã chọn thuộc kênh hiện tại."""
    if not yt_upload.is_authenticated():
        flash("Vui lòng kết nối YouTube trước.", "error")
        return redirect(url_for("index"))
    video_ids = list(dict.fromkeys(request.form.getlist("video_ids")))
    if not video_ids:
        flash("Hãy chọn ít nhất một video để xóa.", "error")
        return redirect(url_for("channel_videos_page"))
    try:
        owned_ids = {
            video["id"]
            for video in yt_upload.list_channel_videos(limit=None, include_private=True)
        }
    except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
        flash(f"Không thể tải danh sách video để xác minh: {exc}", "error")
        return redirect(url_for("channel_videos_page"))

    deleted = 0
    errors = 0
    for video_id in video_ids:
        if video_id not in owned_ids:
            errors += 1
            continue
        try:
            yt_upload.delete_channel_video(video_id)
            deleted += 1
        except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
            app.logger.warning("Không xóa được video %s: %s", video_id, exc)
            errors += 1

    if deleted:
        msg = f"Đã xóa {deleted}/{len(video_ids)} video khỏi YouTube."
        if errors:
            msg += f" ({errors} video không xóa được hoặc không thuộc kênh.)"
        flash(msg, "success" if not errors else "warning")
    else:
        flash("Không có video nào được xóa.", "error")
    return redirect(url_for("channel_videos_page"))


@app.route("/cleanup-uploads", methods=["POST"])
def cleanup_uploads():
    """Xóa an toàn các file video tạm mồ côi trong uploads/."""
    orphans, orphan_bytes = _scan_orphan_uploads()
    removed = 0
    for path in orphans:
        try:
            upload_manager.cleanup_upload(path)
            removed += 1
        except OSError as exc:
            app.logger.warning("Không xóa được file tạm %s: %s", path, exc)
    mb = round(orphan_bytes / (1024 * 1024), 1)
    if removed:
        flash(f"Đã dọn {removed} file video tạm (~{mb} MB).", "success")
    else:
        flash("Không có file tạm dư thừa nào cần dọn.", "success")
    return redirect(url_for("channel_videos_page"))


@app.route("/analyze", methods=["POST"])
def analyze():
    """Phân tích video (Short/Long) + gợi ý tiêu đề AI. Trả về JSON."""
    file = request.files.get("video")
    if not file or not file.filename:
        return jsonify({"error": "Chưa chọn tệp video."}), 400

    filename = file.filename
    # Lưu tạm để probe
    tmp_path = media_probe.save_temp_upload(file)
    try:
        probe = media_probe.probe_video(tmp_path)
        tags = parse_tags(request.form.get("tags", ""))
        description = request.form.get("description", "").strip()
        embedded = (probe.get("embedded_meta") or "").strip()
        effective_desc = (
            f"{description} | {embedded}".strip(" |")
            if (description and embedded)
            else (description or embedded)
        )
        language = (request.form.get("language", "") or "").strip() or None
        ai_status = ai_engine.ai_config_status()
        trends, trend_error = _title_trends(ai_status)
        frames = []
        if ai_status.get("provider") == "gemini" and ai_status.get("has_key"):
            frames = media_probe.extract_video_frames(
                tmp_path, probe.get("duration"), max_frames=5
            )
        titles, ai_generated = ai_engine.suggest_titles_with_status(
            probe, filename, tags, effective_desc,
            video_frames=frames, trends=trends, language=language,
        )
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": str(e)}), 500
    finally:
        # Dọn file + thư mục tạm (mkdtemp tạo 1 thư mục riêng)
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            os.rmdir(os.path.dirname(tmp_path))
        except OSError:
            pass

    probe = probe or {}
    visual_warning = _title_generation_warning(
        ai_status, ai_generated, frames
    )
    kind = probe.get("kind", "short")
    return jsonify({
        "ok": True,
        "filename": filename,
        "probe": probe,
        "titles": titles,
        "scored_titles": [
            {"title": t, "score": ai_engine.score_title(t, kind=kind)}
            for t in (titles or [])
        ],
        "ai": ai_status,
        "visual_analysis": ai_generated and bool(frames),
        "warning": visual_warning,
        "trend_count": len(trends),
        "trend_error": trend_error,
        "format_label": ("📱 YouTube Short" if probe.get("kind") == "short"
                         else ("🎬 Video dài (Long)"
                               if probe.get("kind") == "long" else "—")),
    })


@app.route("/analyze-batch", methods=["POST"])
def analyze_batch():
    """Phân tích nhiều video + sinh 1 tiêu đề cho MỖI video. Trả về JSON."""
    files = [f for f in request.files.getlist("video") if f and f.filename]
    if not files:
        return jsonify({"error": "Chưa chọn video."}), 400

    tags = parse_tags(request.form.get("tags", ""))
    description = request.form.get("description", "").strip()
    language = (request.form.get("language", "") or "").strip() or None
    ai_status = ai_engine.ai_config_status()
    trends, trend_error = _title_trends(ai_status)

    # Lưu tất cả file tạm trong request thread trước (FileStorage không an toàn đa luồng)
    saved_jobs = []
    for file in files:
        tmp_path = media_probe.save_temp_upload(file)
        saved_jobs.append((file.filename, tmp_path))

    def _process_one(job):
        fname, tmp_path = job
        entry = {"filename": fname}
        try:
            probe = media_probe.probe_video(tmp_path)
            frames = []
            if ai_status.get("provider") == "gemini" and ai_status.get("has_key"):
                frames = media_probe.extract_video_frames(
                    tmp_path, probe.get("duration")
                )
            embedded = (probe.get("embedded_meta") or "").strip()
            effective_desc = (
                f"{description} | {embedded}".strip(" |")
                if (description and embedded)
                else (description or embedded)
            )
            title, ai_generated = ai_engine.generate_title_with_status(
                probe, fname, tags, effective_desc,
                video_frames=frames, trends=trends, language=language,
            )
            entry.update({
                "title": title,
                "title_score": ai_engine.score_title(title, kind=probe.get("kind") or "short"),
                "visual_analysis": ai_generated and bool(frames),
                "kind": probe.get("kind"),
                "format_label": ("📱 Short" if probe.get("kind") == "short"
                                 else ("🎬 Long" if probe.get("kind") == "long" else "—")),
                "duration_text": probe.get("duration_text"),
                "aspect": probe.get("aspect"),
                "width": probe.get("width"),
                "height": probe.get("height"),
            })
            warning = _title_generation_warning(ai_status, ai_generated, frames)
            if warning:
                entry["warning"] = warning
        except Exception as e:  # noqa: BLE001
            entry["error"] = str(e)
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                os.rmdir(os.path.dirname(tmp_path))
            except OSError:
                pass
        return entry

    # Xử lý song song (multitask) tối đa 8 luồng để tạo hàng loạt tiêu đề nhanh gấp nhiều lần
    workers = min(8, max(1, len(saved_jobs)))
    if workers == 1:
        results = [_process_one(saved_jobs[0])]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_process_one, saved_jobs))

    generated_titles = [r.get("title", "") for r in results if r.get("title")]
    dominant_kind = "short" if sum(1 for r in results if r.get("kind") == "short") >= len(results) / 2 else "long"
    discover = ai_engine.suggest_discoverability_keywords(
        language=language, kind=dominant_kind, titles=generated_titles
    )

    return jsonify({
        "ok": True,
        "results": results,
        "workers_used": workers,
        "suggested_tags": discover["tags"],
        "suggested_hashtags": discover["hashtags"],
        "ai": ai_status,
        "trend_count": len(trends),
        "trend_error": trend_error,
    })


@app.route("/probe-batch", methods=["POST"])
def probe_batch():
    """Chỉ kiểm tra Short/Long cho nhiều video (KHÔNG gọi AI). Trả về JSON."""
    files = [f for f in request.files.getlist("video") if f and f.filename]
    if not files:
        return jsonify({"error": "Chưa chọn video."}), 400

    results = []
    for file in files:
        entry = {"filename": file.filename}
        tmp_path = media_probe.save_temp_upload(file)
        try:
            probe = media_probe.probe_video(tmp_path)
            entry.update({
                "kind": probe.get("kind"),
                "format_label": ("📱 Short" if probe.get("kind") == "short"
                                 else ("🎬 Long" if probe.get("kind") == "long" else "—")),
                "duration_text": probe.get("duration_text"),
                "aspect": probe.get("aspect"),
                "width": probe.get("width"),
                "height": probe.get("height"),
            })
        except Exception as e:  # noqa: BLE001
            entry["error"] = str(e)
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                os.rmdir(os.path.dirname(tmp_path))
            except OSError:
                pass
        results.append(entry)

    return jsonify({"ok": True, "results": results})


@app.route("/channel-videos")
def channel_videos():
    """Danh sách video đã đăng / đã đặt lịch để chọn mốc lên lịch tự động."""
    if not yt_upload.is_authenticated():
        return jsonify({"error": "Chưa đăng nhập tài khoản YouTube."}), 401
    try:
        videos = yt_upload.list_channel_videos()
    except yt_upload.YouTubeError as e:
        return jsonify({"error": str(e)}), 500
    except Exception as e:  # noqa: BLE001
        app.logger.exception("Không lấy được danh sách video")
        return jsonify({"error": str(e)}), 500

    # Gộp thêm các video đang chờ trong lịch cục bộ (chưa có trên YouTube)
    for job in scheduler.get_jobs():
        if job.get("status") != "scheduled":
            continue
        meta = job.get("meta", {})
        videos.append({
            "id": "local:" + job["id"],
            "title": meta.get("title", "(không tiêu đề)"),
            "time": job.get("run_at"),
            "status": "scheduled",
            "url": None,
        })
    return jsonify({"ok": True, "videos": videos})


@app.route("/jobs")
def jobs_list():
    jobs = scheduler.get_jobs()
    return render_template("jobs.html", jobs=jobs)


@app.route("/jobs/<job_id>/delete", methods=["POST"])
def job_delete(job_id: str):
    job = scheduler.get(job_id)
    if job and job.get("status") == "scheduled" and scheduler.delete_job(job_id):
        flash(f"Đã xóa job #{job_id}.", "success")
    else:
        flash("Không tìm thấy lịch chờ hoặc lịch này không thể xóa.", "error")
    return redirect(url_for("jobs_list"))


@app.route("/jobs/delete-selected", methods=["POST"])
def jobs_delete_selected():
    job_ids = list(dict.fromkeys(request.form.getlist("job_ids")))
    if not job_ids:
        flash("Hãy chọn ít nhất một lịch đang chờ để xóa.", "error")
        return redirect(url_for("jobs_list"))

    deleted = 0
    for job_id in job_ids:
        job = scheduler.get(job_id)
        if job and job.get("status") == "scheduled" and scheduler.delete_job(job_id):
            deleted += 1

    if deleted:
        flash(f"Đã xóa {deleted}/{len(job_ids)} lịch đang chờ.", "success")
    else:
        flash("Không có lịch đang chờ nào được chọn để xóa.", "error")
    return redirect(url_for("jobs_list"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
# Danh sách múi giờ cho người dùng chọn (mặc định Hồ Chí Minh)
TIMEZONES = {
    "Asia/Ho_Chi_Minh": "Hồ Chí Minh (UTC+7)",
    "Asia/Bangkok": "Bangkok (UTC+7)",
    "Asia/Jakarta": "Jakarta (UTC+7)",
    "Asia/Singapore": "Singapore (UTC+8)",
    "Asia/Tokyo": "Tokyo (UTC+9)",
    "Asia/Seoul": "Seoul (UTC+9)",
    "Australia/Sydney": "Sydney (UTC+10)",
    "Europe/London": "London (UTC+0)",
    "Europe/Paris": "Paris (UTC+1)",
    "America/New_York": "New York (UTC-5)",
    "America/Los_Angeles": "Los Angeles (UTC-8)",
    "UTC": "UTC (UTC+0)",
}


def _resolve_tz(name: str):
    """Trả về ZoneInfo của múi giờ, fallback về HCM nếu không hợp lệ."""
    if name and name in TIMEZONES:
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001
            pass
    return HCM_TZ


def _to_tz_dt(dt_str: str, tz):
    """Chuyển 'YYYY-MM-DDTHH:MM' (hoặc ISO) sang datetime theo múi giờ tz."""
    from datetime import datetime
    dt = datetime.fromisoformat(dt_str)
    return dt.replace(tzinfo=tz)


def _ensure_future(dt, tz):
    """Nếu thời gian đã qua, tự dời sang ngày kế tiếp (cùng giờ)."""
    from datetime import datetime, timedelta
    if dt <= datetime.now(tz):
        return dt + timedelta(days=1)
    return dt


def _to_rfc3339(dt_str: str, tz_name: str = None) -> str:
    """Chuyển ngày giờ (theo múi giờ chọn) sang RFC3339 cho publishAt YouTube."""
    tz = _resolve_tz(tz_name)
    dt = _ensure_future(_to_tz_dt(dt_str, tz), tz)
    return dt.strftime("%Y-%m-%dT%H:%M:%S%z")


def _local_to_iso(dt_str: str, tz_name: str = None) -> str:
    """Chuyển ngày giờ (theo múi giờ chọn) sang ISO có timezone."""
    tz = _resolve_tz(tz_name)
    dt = _ensure_future(_to_tz_dt(dt_str, tz), tz)
    return dt.isoformat()


if __name__ == "__main__":
    upload_manager.init()
    scheduler.start()
    print("=" * 60)
    print("  App Upload & Lập lịch YouTube")
    print(f"  Mở trình duyệt: http://{config.APP_HOST}:{config.APP_PORT}")
    print("=" * 60)
    app.run(host=config.APP_HOST, port=config.APP_PORT, debug=True,
            threaded=True, use_reloader=False)