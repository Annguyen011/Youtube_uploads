"""Web app upload & lập lịch video YouTube (Flask)."""
import gzip
import os
import json
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional
from zoneinfo import ZoneInfo

from flask import (Flask, Response, flash, jsonify, redirect, render_template,
                   request, send_from_directory, stream_with_context, url_for)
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


def is_cloud_mode() -> bool:
    """True khi app đang chạy public trên cloud (Render/Railway/Docker với PORT)."""
    return bool(
        os.environ.get("RENDER")
        or os.environ.get("RAILWAY_ENVIRONMENT")
        or os.environ.get("PUBLIC_MODE") in ("1", "true", "yes")
    )


@app.context_processor
def inject_globals():
    """Cung cấp biến chung cho mọi template."""
    import yt_upload as yt
    saved_accounts, active_account_id = yt.list_saved_accounts()
    active_account = next((a for a in saved_accounts if a.get("active")), None)
    cloud = is_cloud_mode()
    try:
        css_v = int(os.path.getmtime(os.path.join(config.BASE_DIR, "static", "style.css")))
    except OSError:
        css_v = 1
    return {
        "yt_upload": yt,
        "cloud_mode": cloud,
        "css_version": css_v,
        "disconnect_available": (not cloud) and ("disconnect" in app.view_functions),
        "saved_accounts": saved_accounts,
        "active_account_id": active_account_id,
        "active_account": active_account,
    }

# Lưu code_verifier (PKCE) theo state, phía server. Dùng dict này thay vì chỉ
# cookie session, vì người dùng có thể mở app bằng 127.0.0.1 nhưng redirect URI
# là localhost (2 host khác nhau -> cookie session không được gửi kèm).
_oauth_pending = {}

ALLOWED_EXT = {"mp4", "mov", "avi", "mkv", "webm", "flv", "mpg", "mpeg", "wmv"}
ALLOWED_THUMB_EXT = {"jpg", "jpeg", "png", "webp"}


def allowed_thumb(name: str) -> bool:
    return "." in name and name.rsplit(".", 1)[1].lower() in ALLOWED_THUMB_EXT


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
    custom_redirect = os.environ.get("OAUTH_REDIRECT_URI", "").strip()
    if custom_redirect:
        flow.redirect_uri = custom_redirect
    elif request.host and not request.host.startswith(("localhost", "127.0.0.1")):
        proto = request.headers.get("X-Forwarded-Proto", request.scheme or "https")
        flow.redirect_uri = f"{proto}://{request.host}/oauth2callback"
    else:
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
    """Dừng toàn bộ ứng dụng để server không tiếp tục chạy ngầm (chỉ dùng khi chạy local)."""
    if is_cloud_mode():
        return jsonify({"error": "Không hỗ trợ tắt server ở chế độ web online."}), 403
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
            title_styles=ai_engine.TITLE_STYLES,
            default_language=ai_status.get("language", "vi"),
            ai_status=ai_status,
            uploaded_filenames=_collect_uploaded_filenames(),
        )
    return _handle_upload_form()


def _handle_upload_form():
    files = [f for f in request.files.getlist("video") if f and f.filename]
    local_paths = [p.strip() for p in request.form.getlist("local_paths") if p and p.strip()]
    upload_id = (request.form.get("upload_id", "") or "").strip()
    is_ajax = bool(upload_id)

    def ajax_error(msg, status=400):
        if is_ajax:
            return jsonify({"error": msg}), status
        flash(msg, "error")
        return redirect(url_for("upload"))

    if not files and not local_paths:
        return ajax_error("Bạn chưa chọn tệp video.")

    for f in files:
        if not allowed_file(f.filename):
            return ajax_error(
                f"Định dạng không hỗ trợ: {f.filename}. "
                "Dùng mp4, mov, avi, mkv, webm, flv, wmv."
            )

    for lp in local_paths:
        if not os.path.isfile(lp):
            return ajax_error(f"Không tìm thấy tệp trên máy: {lp}")
        if not allowed_file(os.path.basename(lp)):
            return ajax_error(f"Định dạng không hỗ trợ: {os.path.basename(lp)}")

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

    total = len(local_paths) if local_paths else len(files)
    settings = app_settings.read_settings()
    upload_filter = request.form.get(
        "upload_filter", settings.get("upload_filter", "all")
    )
    if upload_filter not in app_settings.VALID_FILTERS:
        return ajax_error("Vui lòng chọn loại video hợp lệ.")

    # Tùy chọn xóa file cho lần đăng này (checkbox trên trang Upload).
    # Nếu form cũ không gửi trường này thì lấy theo cấu hình ở trang Thiết lập.
    if "delete_after_upload" in request.form:
        delete_after = request.form.get("delete_after_upload") in (
            "1", "on", "true", "yes",
        )
    else:
        delete_after = bool(settings.get("delete_after_upload", False))

    # Tùy chọn dùng AI tự tạo tiêu đề ngay lúc đăng cho các video chưa có tiêu đề thủ công
    use_ai_on_upload = request.form.get("use_ai_on_upload") in (
        "1", "on", "true", "yes",
    )
    ai_language = (request.form.get("ai_language") or "").strip() or None
    title_style = (request.form.get("title_style") or "auto").strip() or "auto"

    # Tùy chọn thumbnail: "none" | "custom" (tải lên tự làm) | "auto" (tự động tạo từ video)
    thumbnail_mode = (request.form.get("thumbnail_mode") or "none").strip()
    if thumbnail_mode not in ("none", "custom", "auto"):
        thumbnail_mode = "none"
    thumb_badge = (request.form.get("thumb_badge") or "").strip()[:24]

    shared_thumb_path = None
    shared_thumb_file = request.files.get("shared_thumbnail")
    if thumbnail_mode == "custom" and shared_thumb_file and shared_thumb_file.filename:
        if not allowed_thumb(shared_thumb_file.filename):
            return ajax_error("Ảnh thumbnail phải là jpg, jpeg, png hoặc webp.")
        tdir = tempfile.mkdtemp(dir=config.UPLOAD_DIR)
        tname = secure_filename(shared_thumb_file.filename) or "thumb.jpg"
        shared_thumb_path = os.path.join(tdir, tname)
        shared_thumb_file.save(shared_thumb_path)

    local_thumb_paths = request.form.getlist("local_thumb_paths")

    def _save_row_thumb(idx: int):
        if thumbnail_mode != "custom":
            return None
        tf = request.files.get(f"thumb_{idx}")
        if tf and tf.filename and allowed_thumb(tf.filename):
            tdir = tempfile.mkdtemp(dir=config.UPLOAD_DIR)
            tname = secure_filename(tf.filename) or f"thumb_{idx}.jpg"
            tpath = os.path.join(tdir, tname)
            tf.save(tpath)
            return tpath
        if idx < len(local_thumb_paths):
            ltp = (local_thumb_paths[idx] or "").strip()
            if ltp and not is_cloud_mode() and os.path.isfile(ltp) and allowed_thumb(os.path.basename(ltp)):
                return os.path.abspath(ltp)
        return None

    items = []
    if local_paths:
        # Chế độ thư mục gốc trên máy: zero-copy, upload thẳng từ file thật & xóa được file gốc!
        for i, real_path in enumerate(local_paths):
            orig_name = os.path.basename(real_path)
            raw_title = (titles[i] if i < len(titles) else "").strip()
            has_manual_title = bool(raw_title)
            title = raw_title if raw_title else os.path.splitext(orig_name)[0][:100]
            title = ai_engine.clean_title(title)

            schedule_dt = (schedules[i] if i < len(schedules) else "").strip()
            meta = {
                "title": title,
                "description": description,
                "tags": tags,
                "privacy": privacy,
                "delete_after": delete_after,
            }
            item = {
                "filename": orig_name,
                "title": title,
                "has_manual_title": has_manual_title,
                "path": os.path.abspath(real_path),
                "thumb_path": _save_row_thumb(i),
                "is_local_original": True,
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
                    item["status"] = "error"
                    item["error"] = str(e)
            items.append(item)
    else:
        # Lưu tất cả video chọn qua trình duyệt xuống thư mục tạm rồi đưa vào hàng đợi nền.
        for i, file in enumerate(files):
            filename = secure_filename(file.filename)
            if not filename:
                ext = os.path.splitext(file.filename)[1].lower()
                filename = f"video_{i}{ext}"
            raw_title = (titles[i] if i < len(titles) else "").strip()
            has_manual_title = bool(raw_title)
            title = raw_title if raw_title else os.path.splitext(filename)[0][:100]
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
                "has_manual_title": has_manual_title,
                "path": saved_path,
                "thumb_path": _save_row_thumb(i),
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
                    item["status"] = "error"
                    item["error"] = str(e)
            items.append(item)

    options = {
        "filter": upload_filter,
        "delete_after": delete_after,
        "use_ai": use_ai_on_upload,
        "ai_language": ai_language,
        "title_style": title_style,
        "thumbnail_mode": thumbnail_mode,
        "thumb_badge": thumb_badge,
        "shared_thumb_path": shared_thumb_path,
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


@app.route("/api/upload-stream/<batch_id>")
def upload_progress_stream(batch_id: str):
    """Server-Sent Events (SSE) đẩy tiến trình upload & xóa file realtime siêu mượt."""
    def event_stream():
        last_payload = None
        for _ in range(3600):
            data = upload_manager.batch_progress(batch_id)
            if not data:
                yield "event: notfound\ndata: {}\n\n"
                return
            encoded = json.dumps(data, ensure_ascii=False)
            if encoded != last_payload:
                yield f"data: {encoded}\n\n"
                last_payload = encoded
            if data.get("done"):
                return
            time.sleep(0.25)

    return Response(
        stream_with_context(event_stream()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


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


_HASHTAG_RE = re.compile(r"#[^\s#]+")


def _norm_title_key(title: str) -> str:
    """Chuẩn hóa phần tiêu đề chính để so trùng (bỏ qua mọi #hashtag vì hashtag trùng nhau là bình thường)."""
    without_hashtags = _HASHTAG_RE.sub(" ", str(title or ""))
    return " ".join(without_hashtags.lower().split())


def _annotate_duplicate_titles(videos: list) -> tuple:
    """Đánh dấu các video bị trùng tiêu đề trên kênh; trả về (dup_videos, dup_groups)."""
    counts = {}
    for v in videos:
        key = _norm_title_key(v.get("title", ""))
        if key:
            counts[key] = counts.get(key, 0) + 1
    dup_videos = 0
    dup_keys = set()
    for v in videos:
        key = _norm_title_key(v.get("title", ""))
        c = counts.get(key, 0)
        v["is_duplicate"] = c >= 2
        v["dup_count"] = c
        if c >= 2:
            dup_videos += 1
            dup_keys.add(key)
    return dup_videos, len(dup_keys)


@app.route("/videos")
def channel_videos_page():
    """Trang quản lý, chỉnh sửa tiêu đề, chống trùng & xóa ĐẦY ĐỦ video của kênh."""
    if not yt_upload.is_authenticated():
        flash("Vui lòng kết nối YouTube trước.", "error")
        return redirect(url_for("index"))
    force_refresh = request.args.get("refresh") in ("1", "true", "yes")
    try:
        videos = yt_upload.list_channel_videos(
            limit=None, include_private=True, force_refresh=force_refresh
        )
        error = None
    except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
        videos, error = [], str(exc)
    quota_warning = yt_upload.get_last_videos_warning() if not error else None
    dup_videos, dup_groups = _annotate_duplicate_titles(videos)
    orphans, orphan_bytes = _scan_orphan_uploads()
    return render_template(
        "videos.html", videos=videos, error=error,
        quota_warning=quota_warning,
        duplicate_count=dup_videos,
        duplicate_groups=dup_groups,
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


@app.route("/api/videos/<video_id>/update-title", methods=["POST"])
def api_video_update_title(video_id: str):
    """Cập nhật tiêu đề mới cho 1 video đã đăng trên YouTube."""
    if not yt_upload.is_authenticated():
        return jsonify({"ok": False, "error": "Chưa kết nối YouTube."}), 401
    payload = request.get_json(silent=True) or request.form
    new_title = ai_engine.clean_title((payload.get("title") or "").strip(), limit=100)
    if not new_title:
        return jsonify({"ok": False, "error": "Tiêu đề không được để trống."}), 400
    try:
        updated = yt_upload.update_video_title(video_id, new_title)
        return jsonify({"ok": True, "video_id": video_id, "title": updated})
    except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


def _generate_unique_rewrite(current_title: str, existing_keys: set,
                             index_hint: int = 2, keys_lock=None,
                             return_ai_flag: bool = False):
    """Dùng AI viết lại 1 tiêu đề mới sắc sảo và bảo đảm phần nội dung chính KHÔNG trùng existing_keys (hashtag có thể trùng)."""
    is_short = "#short" in current_title.lower()
    hashtags = _HASHTAG_RE.findall(current_title)
    core_title = " ".join(_HASHTAG_RE.sub(" ", current_title).split()) or current_title.strip()
    probe = {"kind": "short" if is_short else "long", "duration": 45 if is_short else 600, "aspect": "9:16" if is_short else "16:9"}
    avoid_hint = (
        f"Tiêu đề hiện tại bị TRÙNG phần nội dung chính trên kênh: '{core_title}'. "
        "Hãy viết lại phần tiêu đề chính theo góc nhìn/hook hoàn toàn KHÁC BIỆT, sắc sảo hơn, "
        "KHÔNG được giống hoặc lặp lại nguyên văn tiêu đề cũ "
        "(các #hashtag như #Shorts có thể giữ nguyên hoặc trùng nhau bình thường)."
    )
    titles, ai_used = ai_engine.suggest_titles_with_status(
        probe, core_title, tags=[], description=avoid_hint,
        video_frames=None, trends=None,
    )
    ranked = ai_engine.rank_titles(titles, kind=probe["kind"])

    def _try_claim(cand_title: str) -> Optional[str]:
        key = _norm_title_key(cand_title)
        if not key:
            return None
        if keys_lock is not None:
            with keys_lock:
                if key not in existing_keys:
                    existing_keys.add(key)
                    return cand_title
            return None
        if key not in existing_keys:
            existing_keys.add(key)
            return cand_title
        return None

    for cand in ranked:
        claimed = _try_claim(cand)
        if claimed:
            return (claimed, bool(ai_used)) if return_ai_flag else claimed

    # Fallback chắc chắn không trùng phần tiêu đề chính, vẫn giữ lại hashtag gốc
    tag_suffix = (" " + " ".join(hashtags)) if hashtags else ""
    max_core = max(20, 88 - len(tag_suffix))
    base = ai_engine.clean_title(core_title, limit=max_core)
    for n in range(index_hint, index_hint + 100):
        cand = ai_engine.clean_title(f"{base} (Phần {n}){tag_suffix}", limit=100)
        claimed = _try_claim(cand)
        if claimed:
            return (claimed, False) if return_ai_flag else claimed
    fallback = ai_engine.clean_title(f"{base} - Bản {index_hint}{tag_suffix}", limit=100)
    _try_claim(fallback)
    return (fallback, False) if return_ai_flag else fallback


def _collect_duplicate_tasks(videos: list) -> tuple:
    """Gom nhóm video trùng (bỏ qua #hashtag), giữ video nhiều view nhất mỗi nhóm, trả về (tasks, existing_keys)."""
    groups = {}
    existing_keys = set()
    for v in videos:
        k = _norm_title_key(v.get("title", ""))
        if not k:
            continue
        existing_keys.add(k)
        groups.setdefault(k, []).append(v)

    tasks = []
    for _, items in groups.items():
        if len(items) < 2:
            continue
        items_sorted = sorted(items, key=lambda x: (-int(x.get("views") or 0), x.get("time") or ""))
        for idx, vid_item in enumerate(items_sorted[1:], start=2):
            tasks.append((vid_item, idx))
    return tasks, existing_keys


@app.route("/api/videos/suggest-unique-title", methods=["POST"])
def api_video_suggest_unique_title():
    """Gợi ý tiêu đề mới (không trùng với bất kỳ video nào khác trên kênh)."""
    if not yt_upload.is_authenticated():
        return jsonify({"ok": False, "error": "Chưa kết nối YouTube."}), 401
    payload = request.get_json(silent=True) or request.form
    current_title = (payload.get("title") or "").strip()
    if not current_title:
        return jsonify({"ok": False, "error": "Thiếu tiêu đề gốc."}), 400
    try:
        videos = yt_upload.list_channel_videos(limit=None, include_private=True)
        existing_keys = {_norm_title_key(v.get("title", "")) for v in videos}
    except Exception:  # noqa: BLE001
        existing_keys = {_norm_title_key(current_title)}
    suggestion = _generate_unique_rewrite(current_title, existing_keys)
    return jsonify({"ok": True, "title": suggestion})


@app.route("/api/videos/fix-duplicates", methods=["POST"])
def api_videos_fix_duplicates():
    """Tự động đổi tiêu đề đa luồng cho tất cả video bị trùng (giữ lại video có nhiều view nhất mỗi nhóm)."""
    if not yt_upload.is_authenticated():
        return jsonify({"ok": False, "error": "Chưa kết nối YouTube."}), 401
    try:
        videos = yt_upload.list_channel_videos(limit=None, include_private=True)
    except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    tasks, existing_keys = _collect_duplicate_tasks(videos)
    if not tasks:
        return jsonify({"ok": True, "updated_count": 0, "updated": [], "errors": []})

    keys_lock = threading.Lock()
    updated_items = []
    errors = []

    def _run_one(task):
        vid_item, idx = task
        new_title = _generate_unique_rewrite(
            vid_item["title"], existing_keys, index_hint=idx, keys_lock=keys_lock
        )
        saved_title = yt_upload.update_video_title(vid_item["id"], new_title)
        return {
            "id": vid_item["id"],
            "old_title": vid_item["title"],
            "new_title": saved_title,
        }

    workers = min(6, max(1, len(tasks)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(_run_one, t): t for t in tasks}
        for fut in as_completed(future_map):
            vid_item, _ = future_map[fut]
            try:
                updated_items.append(fut.result())
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{vid_item['title']}: {exc}")

    return jsonify({
        "ok": True,
        "updated_count": len(updated_items),
        "updated": updated_items,
        "errors": errors,
    })


@app.route("/api/videos/fix-duplicates/stream", methods=["POST"])
def api_videos_fix_duplicates_stream():
    """Chạy đa luồng AI tạo lại tiêu đề & cập nhật trực tiếp lên YouTube, stream tiến độ theo thời gian thực (NDJSON)."""
    if not yt_upload.is_authenticated():
        return jsonify({"ok": False, "error": "Chưa kết nối YouTube."}), 401
    try:
        videos = yt_upload.list_channel_videos(limit=None, include_private=True)
    except (yt_upload.YouTubeError, yt_upload.HttpError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    tasks, existing_keys = _collect_duplicate_tasks(videos)
    total = len(tasks)
    # 3 luồng song song: nhanh gấp ~3 lần mà không bị chặn RPM (429) từ AI miễn phí & YouTube API
    workers = min(3, max(1, total))

    def _event_stream():
        t0 = time.monotonic()
        yield json.dumps({
            "type": "start",
            "total": total,
            "workers": workers,
        }, ensure_ascii=False) + "\n"

        if total == 0:
            yield json.dumps({
                "type": "done",
                "total": 0,
                "updated_count": 0,
                "error_count": 0,
                "elapsed": 0.0,
            }, ensure_ascii=False) + "\n"
            return

        ev_queue = queue.Queue()
        keys_lock = threading.Lock()
        state_lock = threading.Lock()
        stop_event = threading.Event()
        state = {"done": 0, "updated": 0, "errors": 0, "quota_stopped": False}

        def _worker(vid_item, idx):
            if stop_event.is_set():
                return
            ev_queue.put({
                "type": "working",
                "id": vid_item["id"],
                "old_title": vid_item["title"],
            })
            try:
                new_title, ai_used = _generate_unique_rewrite(
                    vid_item["title"], existing_keys, index_hint=idx,
                    keys_lock=keys_lock, return_ai_flag=True,
                )
                if stop_event.is_set():
                    return
                saved_title = yt_upload.update_video_title(vid_item["id"], new_title)
                with state_lock:
                    state["done"] += 1
                    state["updated"] += 1
                    snap = dict(state)
                ev_queue.put({
                    "type": "updated",
                    "id": vid_item["id"],
                    "old_title": vid_item["title"],
                    "new_title": saved_title,
                    "ai_used": ai_used,
                    "done": snap["done"],
                    "total": total,
                    "updated_count": snap["updated"],
                    "error_count": snap["errors"],
                })
            except yt_upload.QuotaExceededError as exc:
                first_stop = not stop_event.is_set()
                stop_event.set()
                with state_lock:
                    state["done"] += 1
                    state["errors"] += 1
                    state["quota_stopped"] = True
                    snap = dict(state)
                if first_stop:
                    ev_queue.put({
                        "type": "quota_exceeded",
                        "message": str(exc),
                        "done": snap["done"],
                        "total": total,
                        "updated_count": snap["updated"],
                        "error_count": snap["errors"],
                    })
            except Exception as exc:  # noqa: BLE001
                with state_lock:
                    state["done"] += 1
                    state["errors"] += 1
                    snap = dict(state)
                ev_queue.put({
                    "type": "error",
                    "id": vid_item["id"],
                    "old_title": vid_item["title"],
                    "error": str(exc),
                    "done": snap["done"],
                    "total": total,
                    "updated_count": snap["updated"],
                    "error_count": snap["errors"],
                })

        def _coordinator():
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_worker, vid_item, idx) for vid_item, idx in tasks]
                for fut in as_completed(futs):
                    try:
                        fut.result()
                    except Exception:  # noqa: BLE001
                        pass
            ev_queue.put(None)

        bg = threading.Thread(target=_coordinator, daemon=True)
        bg.start()

        while True:
            item = ev_queue.get()
            if item is None:
                break
            yield json.dumps(item, ensure_ascii=False) + "\n"

        yield json.dumps({
            "type": "done",
            "total": total,
            "updated_count": state["updated"],
            "error_count": state["errors"],
            "quota_stopped": state["quota_stopped"],
            "elapsed": round(time.monotonic() - t0, 1),
        }, ensure_ascii=False) + "\n"

    return Response(
        stream_with_context(_event_stream()),
        mimetype="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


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
        title_style = (request.form.get("title_style", "") or "auto").strip() or "auto"
        ai_status = ai_engine.ai_config_status()
        trends, trend_error = _title_trends(ai_status)
        frames = []
        audio = b""
        if ai_status.get("provider") == "gemini" and ai_status.get("has_key"):
            frames = media_probe.extract_video_frames(
                tmp_path, probe.get("duration"), max_frames=5
            )
            audio = media_probe.extract_video_audio(
                tmp_path, probe.get("duration")
            )
        titles, ai_generated = ai_engine.suggest_titles_with_status(
            probe, filename, tags, effective_desc,
            video_frames=frames, trends=trends, language=language,
            video_audio=audio, title_style=title_style,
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
    title_style = (request.form.get("title_style", "") or "auto").strip() or "auto"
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
            audio = b""
            if ai_status.get("provider") == "gemini" and ai_status.get("has_key"):
                frames = media_probe.extract_video_frames(
                    tmp_path, probe.get("duration")
                )
                audio = media_probe.extract_video_audio(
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
                video_audio=audio, title_style=title_style,
            )
            entry.update({
                "title": title,
                "title_score": ai_engine.score_title(title, kind=probe.get("kind") or "short"),
                "visual_analysis": ai_generated and bool(frames),
                "audio_analysis": ai_generated and bool(audio),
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


@app.route("/api/local-folder/pick", methods=["POST"])
def api_local_folder_pick():
    """Mở hộp thoại chọn thư mục gốc của hệ điều hành (chỉ khả dụng khi chạy local)."""
    if is_cloud_mode():
        return jsonify({"ok": False, "error": "Chế độ chọn thư mục máy chỉ hỗ trợ khi chạy local."}), 403
    folder = ""
    try:
        if shutil.which("zenity"):
            proc = subprocess.run(
                ["zenity", "--file-selection", "--directory",
                 "--title=Chọn thư mục chứa video YouTube"],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if proc.returncode == 0:
                folder = proc.stdout.strip()
        elif shutil.which("kdialog"):
            proc = subprocess.run(
                ["kdialog", "--getexistingdirectory", os.path.expanduser("~")],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if proc.returncode == 0:
                folder = proc.stdout.strip()
        elif shutil.which("osascript"):
            proc = subprocess.run(
                ["osascript", "-e", 'POSIX path of (choose folder with prompt "Chọn thư mục chứa video")'],
                capture_output=True, text=True, timeout=120, check=False,
            )
            if proc.returncode == 0:
                folder = proc.stdout.strip()
        else:
            return jsonify({
                "ok": False,
                "error": "Không tìm thấy hộp thoại chọn thư mục hệ thống. Hãy dán đường dẫn thư mục vào ô bên cạnh.",
            }), 400
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "Hết thời gian chọn thư mục."}), 408
    if not folder:
        return jsonify({"ok": False, "cancelled": True})
    return jsonify({"ok": True, "folder": folder})


@app.route("/api/local-folder/scan", methods=["POST"])
def api_local_folder_scan():
    """Quét trực tiếp các video trong thư mục trên máy (zero-copy, siêu nhanh)."""
    if is_cloud_mode():
        return jsonify({"ok": False, "error": "Chế độ quét thư mục máy chỉ hỗ trợ khi chạy local."}), 403
    payload = request.get_json(silent=True) or request.form
    folder = os.path.expanduser((payload.get("folder") or "").strip())
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "Đường dẫn thư mục không tồn tại."}), 400

    video_paths = []
    for entry in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
        if entry.is_file() and allowed_file(entry.name):
            video_paths.append(os.path.abspath(entry.path))

    if not video_paths:
        return jsonify({"ok": False, "error": "Không tìm thấy tệp video nào trong thư mục này."}), 400

    def _probe_one(p):
        probe = media_probe.probe_video(p)
        return {
            "path": p,
            "filename": os.path.basename(p),
            "kind": probe.get("kind"),
            "format_label": ("📱 Short" if probe.get("kind") == "short"
                             else ("🎬 Long" if probe.get("kind") == "long" else "—")),
            "duration_text": probe.get("duration_text"),
            "aspect": probe.get("aspect"),
            "width": probe.get("width"),
            "height": probe.get("height"),
        }

    with ThreadPoolExecutor(max_workers=min(8, len(video_paths))) as pool:
        items = list(pool.map(_probe_one, video_paths))

    return jsonify({"ok": True, "folder": os.path.abspath(folder), "files": items})


_LOCAL_THUMB_CACHE = {}
_LOCAL_THUMB_LOCK = threading.Lock()


def _parse_folder_metadata(folder: str, video_filenames: list) -> dict:
    """Đọc tùy chọn tiêu đề & ảnh bìa sẵn có trong thư mục (titles.txt, manifest*.json, *_thumb.*)."""
    import re

    stems = {fn: os.path.splitext(fn)[0] for fn in video_filenames}
    stem_to_fn = {st.lower(): fn for fn, st in stems.items()}
    fn_lower_to_fn = {fn.lower(): fn for fn in video_filenames}

    titles_map = {}
    thumbs_map = {}
    sources = []

    def _match_video(key: str):
        k = (key or "").strip().strip("[]():=-|").strip()
        if not k:
            return None
        kl = os.path.basename(k).lower()
        if kl in fn_lower_to_fn:
            return fn_lower_to_fn[kl]
        ks = os.path.splitext(kl)[0]
        if ks in stem_to_fn:
            return stem_to_fn[ks]
        for st_low, orig_fn in stem_to_fn.items():
            if st_low and (st_low in kl or kl in st_low):
                return orig_fn
        return None

    # 1. Đọc manifest*.json / metadata*.json (VD: manifest_finish.json)
    try:
        json_files = sorted(
            e.path for e in os.scandir(folder)
            if e.is_file() and e.name.lower().endswith(".json")
            and any(k in e.name.lower() for k in ("manifest", "meta", "title"))
        )
    except OSError:
        json_files = []

    def _walk_json(obj):
        if isinstance(obj, dict):
            # Trường hợp dict là map { "short_3_1.mp4": "Tiêu đề..." }
            for k, v in obj.items():
                if isinstance(v, str) and len(v.strip()) >= 3:
                    matched = _match_video(k)
                    if matched and matched not in titles_map and not v.lower().endswith((".mp4", ".png", ".jpg", ".jpeg", ".webp")):
                        titles_map[matched] = v.strip()
            # Trường hợp dict là 1 item { "file": "...", "title": "...", "thumbnail": "..." }
            file_ref = (
                obj.get("filename") or obj.get("file") or obj.get("video")
                or obj.get("video_file") or obj.get("output") or obj.get("path") or ""
            )
            title_val = obj.get("title") or obj.get("youtube_title") or ""
            thumb_val = obj.get("thumbnail") or obj.get("thumb") or obj.get("thumbnail_file") or ""
            if isinstance(file_ref, str) and file_ref:
                matched = _match_video(file_ref)
                if matched:
                    if isinstance(title_val, str) and title_val.strip() and matched not in titles_map:
                        titles_map[matched] = title_val.strip()
                    if isinstance(thumb_val, str) and thumb_val.strip() and matched not in thumbs_map:
                        cand = thumb_val if os.path.isabs(thumb_val) else os.path.join(folder, thumb_val)
                        if os.path.isfile(cand) and allowed_thumb(os.path.basename(cand)):
                            thumbs_map[matched] = os.path.abspath(cand)
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _walk_json(v)
        elif isinstance(obj, list):
            for it in obj:
                if isinstance(it, (dict, list)):
                    _walk_json(it)

    for jf in json_files:
        try:
            with open(jf, "r", encoding="utf-8") as f:
                data = json.load(f)
            before = len(titles_map)
            _walk_json(data)
            if len(titles_map) > before:
                sources.append(os.path.basename(jf))
        except (OSError, json.JSONDecodeError):
            continue

    # 2. Đọc file .txt riêng từng video (VD: short_3_1.txt)
    for fn, st in stems.items():
        if fn in titles_map:
            continue
        sidecar = os.path.join(folder, f"{st}.txt")
        if os.path.isfile(sidecar):
            try:
                first_line = next((ln.strip() for ln in open(sidecar, encoding="utf-8") if ln.strip()), "")
                if first_line:
                    titles_map[fn] = first_line
                    if f"{st}.txt" not in sources:
                        sources.append(f"{st}.txt")
            except OSError:
                pass

    # 3. Đọc titles.txt / title.txt trong thư mục
    for tname in ("titles.txt", "title.txt"):
        tpath = os.path.join(folder, tname)
        if not os.path.isfile(tpath):
            continue
        try:
            raw_lines = [ln.strip() for ln in open(tpath, encoding="utf-8").read().splitlines()]
        except OSError:
            continue
        before = len(titles_map)
        current_video = None
        unmatched_lines = []
        for ln in raw_lines:
            if not ln or ln.startswith("#") or set(ln) <= {"-", "=", "_", "*"}:
                continue
            # Dạng header "[short_3_1.mp4]" hoặc "=== short_3_1 ==="
            m_hdr = re.match(r"^[\[\(=\s]*([A-Za-z0-9_.-]+(?:\.mp4|\.mov|\.mkv)?)[\]\)=\s:]*$", ln)
            if m_hdr:
                mv = _match_video(m_hdr.group(1))
                if mv:
                    current_video = mv
                    continue
            # Dạng "short_3_1.mp4: Tiêu đề" hoặc "short_3_1 | Tiêu đề" hoặc "short_3_1 = Tiêu đề"
            m_kv = re.match(r"^([^:|=\t]{2,64})\s*[:|=]\s*(.+)$", ln)
            if m_kv:
                mv = _match_video(m_kv.group(1))
                if mv:
                    val = m_kv.group(2).strip()
                    if val and mv not in titles_map:
                        titles_map[mv] = val
                    current_video = None
                    continue
            if current_video and current_video not in titles_map:
                # Dòng nội dung ngay dưới header video
                cleaned = re.sub(r"^(?:title|tiêu đề)\s*[:=-]\s*", "", ln, flags=re.IGNORECASE).strip()
                if cleaned:
                    titles_map[current_video] = cleaned
                    current_video = None
                    continue
            # Dòng văn bản thường (bỏ số thứ tự đầu dòng nếu có)
            plain = re.sub(r"^\d+[.)]\s*", "", ln).strip()
            if plain:
                unmatched_lines.append(plain)

        # Fallback nếu titles.txt chỉ là danh sách dòng thuần theo đúng thứ tự file
        if len(titles_map) == before and unmatched_lines:
            remaining = [fn for fn in video_filenames if fn not in titles_map]
            for fn, txt in zip(remaining, unmatched_lines):
                titles_map[fn] = txt

        if len(titles_map) > before:
            sources.append(tname)

    # 4. Tìm ảnh bìa khớp sẵn trong thư mục (short_3_1_thumb.png, thumbnail_upload.jpg, thumbnail.png...)
    try:
        img_files = [
            e.name for e in os.scandir(folder)
            if e.is_file() and allowed_thumb(e.name)
        ]
    except OSError:
        img_files = []
    img_lower = {name.lower(): os.path.abspath(os.path.join(folder, name)) for name in img_files}

    # Ảnh chung ưu tiên cho video long (thumbnail_upload.jpg > thumbnail.png > thumbnail.jpg)
    default_long_thumb = None
    for cand in ("thumbnail_upload.jpg", "thumbnail_upload.png", "thumbnail.png", "thumbnail.jpg", "thumbnail.jpeg", "thumbnail.webp"):
        if cand in img_lower:
            default_long_thumb = img_lower[cand]
            break

    for fn, st in stems.items():
        if fn in thumbs_map:
            continue
        st_l = st.lower()
        found = None
        for suffix in ("_thumb", "-thumb", "_thumbnail", ""):
            for ext in (".png", ".jpg", ".jpeg", ".webp"):
                key = f"{st_l}{suffix}{ext}"
                if key in img_lower:
                    found = img_lower[key]
                    break
            if found:
                break
        if not found and default_long_thumb and st_l.startswith("long"):
            found = default_long_thumb
        if found:
            thumbs_map[fn] = found

    return {
        "titles": {fn: ai_engine.clean_title(t) for fn, t in titles_map.items()},
        "thumbnails": thumbs_map,
        "sources": sources,
    }


@app.route("/api/local-folder/read-metadata", methods=["POST"])
def api_local_folder_read_metadata():
    """Đọc tùy chọn tiêu đề (titles.txt / manifest*.json) & ảnh bìa sẵn trong thư mục."""
    if is_cloud_mode():
        return jsonify({"ok": False, "error": "Chỉ hỗ trợ khi chạy local."}), 403
    payload = request.get_json(silent=True) or {}
    folder = os.path.expanduser((payload.get("folder") or "").strip())
    filenames = [str(f) for f in (payload.get("filenames") or []) if f]
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "Thư mục không tồn tại."}), 400
    if not filenames:
        return jsonify({"ok": False, "error": "Chưa có video nào trong danh sách."}), 400

    meta = _parse_folder_metadata(folder, filenames)
    return jsonify({"ok": True, **meta})


@app.route("/api/local-folder/thumb-file")
def api_local_folder_thumb_file():
    """Trả về ảnh thumbnail sẵn có trong thư mục máy để xem trước trên trang Upload."""
    if is_cloud_mode():
        return jsonify({"ok": False, "error": "Chỉ hỗ trợ khi chạy local."}), 403
    path = (request.args.get("path") or "").strip()
    if not path or not os.path.isfile(path) or not allowed_thumb(os.path.basename(path)):
        return jsonify({"ok": False, "error": "Không tìm thấy ảnh thumbnail."}), 404
    return send_from_directory(os.path.dirname(os.path.abspath(path)), os.path.basename(path))


@app.route("/api/local-folder/thumb")
def api_local_folder_thumb():
    """Trả về ảnh JPEG cảnh đầu của video trong thư mục máy để nhận diện nhanh."""
    if is_cloud_mode():
        return jsonify({"ok": False, "error": "Chỉ hỗ trợ khi chạy local."}), 403
    path = (request.args.get("path") or "").strip()
    if not path or not os.path.isfile(path) or not allowed_file(os.path.basename(path)):
        return jsonify({"ok": False, "error": "Không tìm thấy video."}), 404

    try:
        st = os.stat(path)
        ckey = (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    except OSError:
        return jsonify({"ok": False, "error": "Không đọc được file."}), 404

    with _LOCAL_THUMB_LOCK:
        cached = _LOCAL_THUMB_CACHE.get(ckey)
    if cached:
        return Response(cached, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return jsonify({"ok": False, "error": "Thiếu ffmpeg."}), 500

    probe = media_probe.probe_video(path)
    dur = probe.get("duration") or 0
    seek = min(3.0, max(0.5, dur * 0.05)) if dur > 0 else 0.5
    cmd = [
        ffmpeg, "-v", "error", "-ss", f"{seek:.2f}", "-i", path,
        "-frames:v", "1",
        "-vf", "scale=360:360:force_original_aspect_ratio=decrease",
        "-q:v", "5", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=12, check=False)
        data = proc.stdout if proc.returncode == 0 else b""
    except (OSError, subprocess.TimeoutExpired):
        data = b""
    if not data:
        return jsonify({"ok": False, "error": "Không trích được ảnh xem trước."}), 500

    with _LOCAL_THUMB_LOCK:
        if len(_LOCAL_THUMB_CACHE) > 256:
            _LOCAL_THUMB_CACHE.clear()
        _LOCAL_THUMB_CACHE[ckey] = data
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.route("/api/local-folder/analyze", methods=["POST"])
def api_local_folder_analyze():
    """Tạo tiêu đề AI song song (nghe âm thanh + xem khung hình) trực tiếp trên file gốc."""
    payload = request.get_json(silent=True) or {}
    paths = [p for p in (payload.get("paths") or []) if isinstance(p, str) and os.path.isfile(p)]
    if not paths:
        return jsonify({"ok": False, "error": "Không có file hợp lệ để tạo tiêu đề."}), 400

    tags = parse_tags(payload.get("tags") or "")
    description = (payload.get("description") or "").strip()
    language = (payload.get("language") or "").strip() or None
    title_style = (payload.get("title_style") or "auto").strip() or "auto"
    ai_status = ai_engine.ai_config_status()
    trends, trend_error = _title_trends(ai_status)

    def _run_one(p):
        fname = os.path.basename(p)
        entry = {"path": p, "filename": fname}
        try:
            probe = media_probe.probe_video(p)
            frames = []
            audio = b""
            if ai_status.get("provider") == "gemini" and ai_status.get("has_key"):
                frames = media_probe.extract_video_frames(p, probe.get("duration"))
                audio = media_probe.extract_video_audio(p, probe.get("duration"))
            embedded = (probe.get("embedded_meta") or "").strip()
            effective_desc = (
                f"{description} | {embedded}".strip(" |")
                if (description and embedded)
                else (description or embedded)
            )
            title, ai_generated = ai_engine.generate_title_with_status(
                probe, fname, tags, effective_desc,
                video_frames=frames, trends=trends, language=language,
                video_audio=audio, title_style=title_style,
            )
            entry.update({
                "title": title,
                "title_score": ai_engine.score_title(title, kind=probe.get("kind") or "short"),
                "visual_analysis": ai_generated and bool(frames),
                "audio_analysis": ai_generated and bool(audio),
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
        except Exception as exc:  # noqa: BLE001
            entry["error"] = str(exc)
        return entry

    workers = min(8, len(paths))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_run_one, paths))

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


@app.route("/api/local-folder/analyze-one", methods=["POST"])
def api_local_folder_analyze_one():
    """Gợi ý 5 góc tiêu đề viral (nghe âm thanh + xem 5 khung hình) cho 1 file gốc trên máy."""
    payload = request.get_json(silent=True) or {}
    path = (payload.get("path") or "").strip()
    if not path or not os.path.isfile(path):
        return jsonify({"ok": False, "error": "Không tìm thấy file trên máy."}), 400
    tags = parse_tags(payload.get("tags") or "")
    description = (payload.get("description") or "").strip()
    language = (payload.get("language") or "").strip() or None
    title_style = (payload.get("title_style") or "auto").strip() or "auto"
    ai_status = ai_engine.ai_config_status()
    trends, trend_error = _title_trends(ai_status)
    probe = media_probe.probe_video(path)
    frames = []
    audio = b""
    if ai_status.get("provider") == "gemini" and ai_status.get("has_key"):
        frames = media_probe.extract_video_frames(path, probe.get("duration"), max_frames=5)
        audio = media_probe.extract_video_audio(path, probe.get("duration"))
    embedded = (probe.get("embedded_meta") or "").strip()
    effective_desc = (
        f"{description} | {embedded}".strip(" |")
        if (description and embedded)
        else (description or embedded)
    )
    titles, ai_generated = ai_engine.suggest_titles_with_status(
        probe, os.path.basename(path), tags, effective_desc,
        video_frames=frames, trends=trends, language=language,
        video_audio=audio, title_style=title_style,
    )
    kind = probe.get("kind") or "short"
    return jsonify({
        "ok": True,
        "filename": os.path.basename(path),
        "probe": probe,
        "titles": titles,
        "scored_titles": [
            {"title": t, "score": ai_engine.score_title(t, kind=kind)}
            for t in (titles or [])
        ],
        "visual_analysis": ai_generated and bool(frames),
        "audio_analysis": ai_generated and bool(audio),
        "trend_count": len(trends),
        "trend_error": trend_error,
    })


@app.route("/api/thumbnail/preview", methods=["POST"])
def api_thumbnail_preview():
    """Tạo và trả về ảnh xem trước thumbnail tự động (JPEG) cho 1 video."""
    title = (request.form.get("title") or "").strip()
    badge = (request.form.get("badge") or "").strip()[:24]
    local_path = (request.form.get("local_path") or "").strip()

    tmp_path = None
    try:
        if local_path and not is_cloud_mode() and os.path.isfile(local_path):
            src = local_path
        else:
            file = request.files.get("video")
            if not file or not file.filename:
                return jsonify({"ok": False, "error": "Chưa có video để tạo thumbnail."}), 400
            tmp_path = media_probe.save_temp_upload(file)
            src = tmp_path
        jpeg_bytes = media_probe.generate_auto_thumbnail(
            src, title=title, badge_text=badge
        )
        return Response(jpeg_bytes, mimetype="image/jpeg")
    except Exception as exc:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(exc)}), 500
    finally:
        if tmp_path:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                os.rmdir(os.path.dirname(tmp_path))
            except OSError:
                pass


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


# Đường cong hoạt động người xem YouTube nền (0..100) theo giờ 0..23
# Tách ngày thường (T2-T6) và cuối tuần (T7-CN)
_WEEKDAY_CURVE = [
    18, 12, 8, 6, 7, 14, 28, 45, 52, 48, 50, 66,
    72, 60, 50, 48, 55, 68, 82, 92, 96, 86, 62, 36,
]
_WEEKEND_CURVE = [
    26, 18, 12, 8, 8, 14, 26, 46, 68, 86, 98, 94,
    84, 74, 68, 66, 72, 80, 88, 95, 100, 90, 70, 44,
]
_DAY_LABELS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]


@app.route("/api/audience-activity")
def api_audience_activity():
    """Trả về ma trận 7x24 (T2..CN x 00:00..23:00) mức độ người xem & top giờ vàng gợi ý.

    Tự kết hợp dữ liệu lượt xem thực tế từ các video đã đăng trên kênh (nếu có)
    với đường cong khung giờ vàng chuẩn theo múi giờ đã chọn.
    """
    tz_name = request.args.get("timezone", "Asia/Ho_Chi_Minh")
    tz = _resolve_tz(tz_name)

    # Khởi tạo ma trận 7 ngày x 24 giờ từ đường cong chuẩn
    grid = [
        list(_WEEKEND_CURVE if day >= 5 else _WEEKDAY_CURVE)
        for day in range(7)
    ]
    real_views = [[[] for _ in range(24)] for _ in range(7)]
    sample_videos = 0

    if yt_upload.is_authenticated():
        try:
            videos = yt_upload.list_channel_videos(limit=None, include_private=False)
            for v in videos:
                views = int(v.get("views") or 0)
                dt = yt_upload._parse_rfc3339(v.get("time"))
                if not dt:
                    continue
                local_dt = dt.astimezone(tz)
                real_views[local_dt.weekday()][local_dt.hour].append(views)
                sample_videos += 1
        except Exception as exc:  # noqa: BLE001
            app.logger.warning("Không tải được dữ liệu lượt xem kênh cho heatmap: %s", exc)

    # Tính trung bình lượt xem thực tế từng ô và pha trộn với đường cong chuẩn
    avg_views_grid = [[None for _ in range(24)] for _ in range(7)]
    all_avgs = []
    for d in range(7):
        for h in range(24):
            arr = real_views[d][h]
            if arr:
                avg_v = int(sum(arr) / len(arr))
                avg_views_grid[d][h] = avg_v
                all_avgs.append(avg_v)

    has_channel_data = sample_videos >= 8 and bool(all_avgs) and max(all_avgs) > 0
    if has_channel_data:
        max_v = max(all_avgs)
        for d in range(7):
            for h in range(24):
                if avg_views_grid[d][h] is not None:
                    real_score = min(100, int(round((avg_views_grid[d][h] / max_v) * 100)))
                    # Pha trộn 65% dữ liệu thực kênh + 35% chuẩn khung giờ vàng để mượt
                    grid[d][h] = int(round(real_score * 0.65 + grid[d][h] * 0.35))

    # Gán level 0..4 để tô màu tím 5 bậc giống YouTube Studio
    cells = []
    flat = []
    for d in range(7):
        row = []
        for h in range(24):
            score = grid[d][h]
            if score >= 85:
                level = 4
            elif score >= 68:
                level = 3
            elif score >= 48:
                level = 2
            elif score >= 28:
                level = 1
            else:
                level = 0
            cell = {
                "day": d,
                "day_label": _DAY_LABELS[d],
                "hour": h,
                "time": f"{h:02d}:00",
                "score": score,
                "level": level,
                "avg_views": avg_views_grid[d][h],
            }
            row.append(cell)
            flat.append(cell)
        cells.append(row)

    # Top 6 khung giờ vàng (ưu tiên rải đều các ngày khác nhau nếu điểm gần nhau)
    flat.sort(key=lambda c: c["score"], reverse=True)
    top_slots = []
    seen_days = {}
    for c in flat:
        if seen_days.get(c["day"], 0) >= 2:
            continue
        top_slots.append(c)
        seen_days[c["day"]] = seen_days.get(c["day"], 0) + 1
        if len(top_slots) >= 6:
            break

    return jsonify({
        "ok": True,
        "timezone": tz_name,
        "has_channel_data": has_channel_data,
        "sample_videos": sample_videos,
        "source_note": (
            f"Dữ liệu kết hợp từ hiệu suất thực tế {sample_videos} video trên kênh bạn"
            if has_channel_data
            else "Biểu đồ khung giờ vàng YouTube theo múi giờ đã chọn (sẽ tự cá nhân hóa khi kênh có nhiều video hơn)"
        ),
        "days": _DAY_LABELS,
        "grid": cells,
        "top_slots": top_slots,
    })


@app.route("/channel-videos")
def channel_videos():
    """Danh sách video đã đăng / đã đặt lịch để chọn mốc lên lịch tự động."""
    if not yt_upload.is_authenticated():
        return jsonify({"error": "Chưa đăng nhập tài khoản YouTube."}), 401
    force_refresh = request.args.get("refresh") in ("1", "true", "yes")
    try:
        videos = yt_upload.list_channel_videos(
            limit=200, include_private=False, force_refresh=force_refresh
        )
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
    host = os.environ.get("APP_HOST") or ("0.0.0.0" if os.environ.get("PORT") else config.APP_HOST)
    port = int(os.environ.get("PORT") or config.APP_PORT)
    print("=" * 60)
    print("  KINO STUDIO — YouTube Uploader & AI Title Studio")
    print(f"  Mở trình duyệt: http://{host}:{port}")
    print("=" * 60)
    try:
        from waitress import serve
        print("  Engine: Waitress Production WSGI (16 threads)")
        serve(
            app,
            host=host,
            port=port,
            threads=16,
            channel_timeout=600,
            max_request_body_size=10 * 1024 * 1024 * 1024,
        )
    except ImportError:
        app.run(host=host, port=port, debug=False,
                threaded=True, use_reloader=False)