# KINO STUDIO — YouTube Uploader & AI Title Studio

<p align="left">
  🌐 <strong>Ngôn ngữ / Language:</strong> <strong>🇻🇳 Tiếng Việt</strong> · <a href="README.en.md">🇬🇧 English</a>
</p>

<p align="left">
  <a href="https://github.com/Annguyen011/Youtube_uploads/stargazers"><img src="https://img.shields.io/github/stars/Annguyen011/Youtube_uploads?style=flat-square&logo=github&label=Stars&color=F59E0B" alt="GitHub Stars"></a>
  <a href="https://github.com/Annguyen011/Youtube_uploads/network/members"><img src="https://img.shields.io/github/forks/Annguyen011/Youtube_uploads?style=flat-square&logo=github&label=Forks&color=3B82F6" alt="GitHub Forks"></a>
  <a href="https://github.com/Annguyen011/Youtube_uploads/commits/main"><img src="https://img.shields.io/github/last-commit/Annguyen011/Youtube_uploads?style=flat-square&label=Updated&color=16A34A" alt="Last Commit"></a>
  <a href="https://github.com/Annguyen011/Youtube_uploads/issues"><img src="https://img.shields.io/github/issues/Annguyen011/Youtube_uploads?style=flat-square&label=Issues&color=E5484D" alt="GitHub Issues"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/AI-Gemini%20%7C%20Groq%20%7C%20OpenRouter-8B5CF6?style=flat-square" alt="Free AI APIs">
</p>

<p align="left">
  <a href="https://kino-studio-youtube-uploader.onrender.com"><img src="https://img.shields.io/badge/🌐_Mở_Web_App_Online-kino--studio.onrender.com-D92D20?style=for-the-badge" alt="Mở Web App Online"></a>
  <a href="http://localhost:5000"><img src="https://img.shields.io/badge/▶_Chạy_Local-localhost:5000-18181B?style=for-the-badge" alt="Mở Web Local"></a>
  <a href="https://render.com/deploy?repo=https://github.com/Annguyen011/Youtube_uploads"><img src="https://img.shields.io/badge/☁_Deploy_Bản_Riêng-Render-16A34A?style=for-the-badge" alt="Deploy to Render"></a>
</p>

> **Dùng ngay không cần cài đặt**: 👉 **[https://kino-studio-youtube-uploader.onrender.com](https://kino-studio-youtube-uploader.onrender.com)**
> *(Gói Render miễn phí tự ngủ sau 15 phút không truy cập và thức dậy trong ~20–30 giây. Nếu muốn dùng chế độ **chọn thư mục gốc trên máy & xóa thẳng file gốc**, hãy chạy local bằng `./start.sh`.)*

![KINO STUDIO — Giao diện Sáng (Warm Paper) & Tối (Dimmed Slate)](docs/images/kino-studio-banner.jpg)

**KINO STUDIO** là ứng dụng web dành cho nhà sáng tạo YouTube giúp **đăng hàng loạt Shorts & Video dài**, tự lọc bỏ video Long, **nghe âm thanh + xem khung hình để tạo tiêu đề viral đa ngôn ngữ bằng API AI miễn phí**, tự tạo hoặc tải ảnh bìa (Thumbnail), **lên lịch theo Lịch đăng hằng tuần & Biểu đồ nhiệt giờ vàng 7×24**, quản lý/xóa toàn bộ video trên kênh và chuyển đổi nhiều kênh YouTube chỉ bằng **1 click**.

---

## Mục lục

1. [Quy trình tự động 4 bước](#1-quy-trình-tự-động-4-bước)
2. [AI tạo tiêu đề & Tự động tạo Thumbnail](#2-ai-tạo-tiêu-đề--tự-động-tạo-thumbnail)
3. [Lịch đăng hằng tuần & Biểu đồ nhiệt giờ vàng 7×24](#3-lịch-đăng-hằng-tuần--biểu-đồ-nhiệt-giờ-vàng-724)
4. [Cài đặt & Chạy nhanh (dưới 2 phút)](#4-cài-đặt--chạy-nhanh-dưới-2-phút)
5. [Hướng dẫn thiết lập YouTube & AI miễn phí (chi tiết từng bước)](#5-hướng-dẫn-thiết-lập-youtube--ai-miễn-phí-chi-tiết-từng-bước)
6. [Hướng dẫn sử dụng chế độ Cơ bản vs Nâng cao](#6-hướng-dẫn-sử-dụng-chế-độ-cơ-bản-vs-nâng-cao)
7. [Cấu trúc dự án & Kiểm thử](#7-cấu-trúc-dự-án--kiểm-thử)

---

## 1. Quy trình tự động 4 bước

![KINO STUDIO — Quy trình tự động 4 bước](docs/images/kino-studio-workflow.jpg)

- **Bước 01 — Chọn video & Lọc Short/Long**: Hỗ trợ kéo-thả file trên trình duyệt hoặc **Chọn thư mục trực tiếp trên máy** (zero-copy nhanh gấp 10×, hiện ảnh cảnh đầu của từng video, tự phân biệt Short dọc `9:16` và Long ngang `16:9`, nút lọc bỏ video Long và bỏ video đã đăng).
- **Bước 02 — Tạo tiêu đề AI đa luồng & Gắn Thumbnail**: Chạy song song đa luồng, tự bỏ qua video đã ghi tiêu đề tay, hỗ trợ nạp tùy chọn `titles.txt`, `manifest_finish.json` và ảnh `*_thumb.png` sẵn trong thư mục.
- **Bước 03 — Upload song song & Lập lịch thông minh**: Upload đa luồng (`Resumable Upload` 16 MB/chunk, tự thử lại khi lỗi mạng tạm), tiến trình realtime qua **Server-Sent Events (SSE)** kèm tên lửa bay ngang có lửa & khói.
- **Bước 04 — Tự xóa file đã đăng & Quản lý đa kênh**: Tự động xóa từng file ngay khi đăng xong kèm thanh tiến trình dọn file riêng; hỗ trợ nhớ nhiều kênh YouTube để chuyển nhanh 1 click trên thanh header.

---

## 2. AI tạo tiêu đề & Tự động tạo Thumbnail

![KINO STUDIO — AI Title Audio+Vision & Auto Thumbnail Engine](docs/images/kino-studio-ai-thumb.jpg)

- **Nghe âm thanh + Xem 5 khung hình (Google Gemini)**: Trích âm thanh mono nén nhẹ (~150 KB) + khung hình trong bộ nhớ để Gemini hiểu trọn vẹn lời thoại, cốt truyện và cú twist thật sự trong video.
- **Bộ chọn phong cách tiêu đề ngay trên trang Upload**:
  - `🤖 Tự động` (AI tự nhận diện thể loại video)
  - `🏕️ Sinh tồn / Thử thách 100 ngày` (tối ưu cho dòng 100 Days Survival)
  - `🧠 Tâm lý học & Sức khỏe`, `💡 Mẹo vặt / Kiến thức`, `🎭 Kể chuyện / Drama`, `📈 Tài chính / Công nghệ`, hoặc `⚙️ Prompt tùy chỉnh`.
- **Đa ngôn ngữ bản xứ (17 ngôn ngữ)**: Tiếng Việt, English, 日本語, 한국어, 中文, Español, Français, Deutsch… kèm **huy hiệu chấm điểm CTR (0–100)**, nút **`✨ 5 góc`** trên từng video và gợi ý từ khóa/hashtag tăng đề xuất.
- **3 chế độ Thumbnail**: Mặc định YouTube • **Tải lên ảnh tự làm** (chung hoặc riêng từng video) • **Tự động tạo ảnh `1280×720`** từ khung hình sắc nét nhất + badge góc trên (`100 NGÀY`, `SINH TỒN`…) + chữ tiếng Việt viền đậm, có nút xem trước ngay trước khi đăng.

---

## 3. Lịch đăng hằng tuần & Biểu đồ nhiệt giờ vàng 7×24

![KINO STUDIO — Lịch đăng hằng tuần & Biểu đồ nhiệt giờ vàng 7x24](docs/images/kino-studio-schedule.jpg)

- **Lịch đăng hằng tuần (Tách riêng Shorts & Video dài)**:
  - Mặc định theo lịch tăng trưởng chuẩn **4 video/tuần** (**T2** `19:00` Shorts • **T4** `19:30` Shorts • **T6** `19:00` Shorts • **CN** `10:00` Video dài), hiển thị thống kê tháng (`4 Dài • 12 Shorts • 16 Tổng`).
  - Bấm vào từng ngày để xoay vòng `Shorts → Dài → Nghỉ` và sửa giờ trực tiếp; chọn mốc bắt đầu (**Tuần này**, **Tuần sau**, **+2/3 tuần**, **Từ ngày bất kỳ**, **Sau video đã đăng**, **Sau video đã đặt lịch**).
- **Biểu đồ nhiệt 7×24 người xem hoạt động**:
  - Hiển thị mức độ đông người xem theo 7 ngày × 24 giờ (kết hợp dữ liệu lượt xem thực tế của kênh bạn + giờ vàng theo múi giờ).
  - Bấm **✨ Tự xếp vào giờ vàng đông nhất** hoặc chọn 1 video rồi **bấm trực tiếp vào bất kỳ ô giờ nào trên biểu đồ** để gán lịch ngay lập tức.

---

## 4. Cài đặt & Chạy nhanh (dưới 2 phút)

### Yêu cầu hệ thống
- **Python 3.10+**
- **FFmpeg & FFprobe**:
  - Ubuntu / Debian: `sudo apt update && sudo apt install -y python3-venv ffmpeg`
  - Fedora: `sudo dnf install -y python3 ffmpeg`
  - Arch Linux: `sudo pacman -S python ffmpeg`
  - macOS: `brew install python ffmpeg`
  - Windows: Cài [Python](https://www.python.org/downloads/) *(tick Add Python to PATH)* và [FFmpeg](https://www.gyan.dev/ffmpeg/builds/).

### Linux / macOS
```bash
git clone https://github.com/Annguyen011/Youtube_uploads.git
cd Youtube_uploads
chmod +x start.sh run.sh
./start.sh
```
> `./start.sh` tự tạo môi trường ảo `.venv`, cài thư viện (`Flask`, `Waitress`, `Pillow`, Google API), khởi động server **Waitress 16 luồng** và mở trình duyệt tại **`http://localhost:5000`**.
> Nếu muốn chạy trực tiếp trong terminal để xem log: dùng `./run.sh`.

### Windows (PowerShell)
```powershell
git clone https://github.com/Annguyen011/Youtube_uploads.git
cd Youtube_uploads\youtube_uploader
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```
Mở trình duyệt tại **`http://localhost:5000`**.

---

## 5. Hướng dẫn thiết lập YouTube & AI miễn phí (chi tiết từng bước)

### Bước A — Kết nối YouTube (chỉ làm 1 lần duy nhất)
1. Vào [Google Cloud Console](https://console.cloud.google.com/) → Tạo Project mới → Bật **YouTube Data API v3**.
2. Vào **APIs & Services → OAuth consent screen** → Chọn **External** → Thêm email Gmail của bạn vào mục **Test users**.
3. Vào **Credentials → Create Credentials → OAuth client ID** → Chọn **Desktop app** (hoặc Web application, thêm Redirect URI `http://localhost:5000/oauth2callback` và nếu dùng bản online thì thêm `https://<ten-app>.onrender.com/oauth2callback`) → Tải file `client_secrets.json`.
4. Mở **`/setup`** → Chọn file (hoặc dán nội dung) `client_secrets.json` → Bấm **Lưu**.
5. Từ lần sau, chỉ cần bấm **🔗 Đăng nhập bằng Google (1 chạm)** để thêm bao nhiêu kênh YouTube tùy thích (chuyển đổi giữa các kênh ngay trên thanh menu trên cùng).

### Bước B — Gắn API AI miễn phí (khuyên dùng Google Gemini)
Vào **TITLE STUDIO & SETTINGS (`/setup#ai-hub`)**, chọn 1 nhà cung cấp miễn phí, dán key và bấm **🔌 Kiểm tra API Key**:

| Nhà cung cấp | Miễn phí | Nghe audio & xem hình video | Link lấy API Key |
|---|:---:|:---:|---|
| **Google Gemini** *(Khuyên dùng)* | Có | **Có (Audio + 5 khung hình)** | [aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey) |
| **Groq** *(Siêu nhanh)* | Có | Không | [console.groq.com/keys](https://console.groq.com/keys) |
| **OpenRouter** *(Nhiều model `:free`)* | Có | Không | [openrouter.ai/keys](https://openrouter.ai/keys) |
| **GitHub Models** *(GPT-4o Mini)* | Có | Không | [github.com/settings/tokens](https://github.com/settings/tokens) |

---

## 6. Hướng dẫn sử dụng chế độ Cơ bản vs Nâng cao

Ngay góc trên phải trang **UPLOADER (`/upload`)** có công tắc chuyển 2 chế độ (tự lưu lựa chọn):
- **⚡ Cơ bản (Cho người mới)**: Gọn gàng đúng 3 bước: Chọn video → Tạo tiêu đề → Đăng ngay / Đặt lịch.
- **🎛️ Nâng cao (Đầy đủ chuyên sâu)**: Mở toàn bộ **Lịch đăng hằng tuần**, **Biểu đồ nhiệt giờ vàng 7×24**, **Thumbnail tự làm / tự tạo**, **Phong cách AI (Sinh tồn 100 ngày, Tự động…)**, **Đa ngôn ngữ**, **Tags & Từ khóa tăng đề xuất**, **Nạp sẵn `titles.txt` / `manifest_finish.json` / `*_thumb.png`** và phím tắt **`Ctrl+K` / `⌘K`** mở bảng lệnh nhanh.

---

## 7. Cấu trúc dự án & Kiểm thử

```text
.
├── start.sh                 # Khởi động nền & tự mở trình duyệt (Linux)
├── run.sh                   # Chạy trực tiếp trên terminal
├── Dockerfile               # Đóng gói Docker kèm Python 3.12 + FFmpeg + fonts-dejavu
├── render.yaml              # Cấu hình Deploy 1-click miễn phí trên Render
├── docs/images/             # Ảnh minh họa giao diện & quy trình
└── youtube_uploader/
    ├── app.py               # Flask + Waitress WSGI (16 threads), SSE, Gzip & APIs
    ├── yt_upload.py         # OAuth đa kênh, upload 16MB/chunk, thumbnail & quản lý video
    ├── ai_engine.py         # AI đa ngôn ngữ, Audio+Vision Gemini, phong cách 100 ngày, CTR score
    ├── media_probe.py       # Probe Short/Long, trích audio/khung hình song song, Auto-Thumbnail
    ├── upload_manager.py    # Hàng đợi upload nền & tiến trình xóa file gốc/tạm
    ├── scheduler.py         # Bộ lập lịch upload cục bộ
    ├── templates/           # Giao diện KINO STUDIO (Warm Paper & Dimmed Dark)
    ├── static/style.css     # Hệ thống giao diện + Lucian micro-UI suite
    └── tests/               # 38 unit tests (unittest)
```

### Chạy kiểm thử
```bash
cd youtube_uploader
.venv/bin/python -m unittest discover -s tests -q
```

### Bảo mật
Toàn bộ file nhạy cảm (`youtube_uploader/config/*.json`, `youtube_uploader/config/tokens/`, `youtube_uploader/jobs/*.json`, `youtube_uploader/uploads/`) đã được loại trừ trong `.gitignore` và **không bao giờ** đẩy lên GitHub.
