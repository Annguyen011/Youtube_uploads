# KINO STUDIO — YouTube Uploader & AI Title Studio

<p align="left">
  <a href="http://localhost:5000"><img src="https://img.shields.io/badge/▶_Mở_Web_Local-localhost:5000-D92D20?style=for-the-badge" alt="Mở Web Local"></a>
  <a href="https://render.com/deploy?repo=https://github.com/Annguyen011/Youtube_uploads"><img src="https://img.shields.io/badge/☁_Deploy_Web_Online_Miễn_Phí-Render-18181B?style=for-the-badge" alt="Deploy to Render"></a>
  <a href="https://codespaces.new/Annguyen011/Youtube_uploads"><img src="https://img.shields.io/badge/⚡_Chạy_Ngay_Trên_Trình_Duyệt-GitHub_Codespaces-16A34A?style=for-the-badge" alt="Open in GitHub Codespaces"></a>
</p>

> **Mở nhanh Web App**:
> - **Đã chạy `./start.sh` trên máy**: Bấm thẳng **[http://localhost:5000](http://localhost:5000)** *(khuyên dùng — có đủ chế độ chọn thư mục gốc, xóa thẳng file video gốc & nhanh gấp 10×)*.
> - **Muốn có link web online mở mọi nơi**: Bấm nút **Deploy Web Online Miễn Phí (Render)** ở trên (đã cấu hình sẵn `Dockerfile` + `render.yaml` kèm `ffmpeg` & Waitress), sau khi deploy xong nhớ thêm Redirect URI `https://<ten-app>.onrender.com/oauth2callback` vào Google Cloud Console.
> - **Chạy ngay trên trình duyệt không cần cài gì**: Bấm **Open in GitHub Codespaces** → chạy `./run.sh` trong terminal là mở web ngay.

![KINO STUDIO — Giao diện Sáng (Warm Paper) & Tối (Obsidian Edit Suite)](docs/images/kino-studio-banner.jpg)

Ứng dụng web chạy **local trên máy cá nhân** giúp đăng hàng loạt video **YouTube Shorts / Long**, lọc chỉ giữ Short, tạo **tiêu đề viral đa ngôn ngữ bằng API AI miễn phí**, quản lý & xóa video trực tiếp trên kênh và chuyển đổi nhiều tài khoản YouTube chỉ bằng **1 click**.

---

## Quy trình hoạt động 4 bước

![KINO STUDIO — Quy trình tự động 4 bước](docs/images/kino-studio-workflow.jpg)

---

## Tính năng nổi bật

- **Upload hàng loạt tốc độ cao**: Đăng song song nhiều video cùng lúc (`Resumable Upload` 16 MB/chunk, tự thử lại khi gặp lỗi mạng tạm thời), đặt lịch YouTube hoặc lập lịch cục bộ theo 4 khung giờ vàng (`07:00`, `11:00`, `17:00`, `21:00`).
- **Lọc chỉ đăng Short (bỏ video Long)**: Kiểm tra định dạng bằng `ffprobe`, loại nhanh video Long ngay trên trình duyệt hoặc tự bỏ qua khi đăng.
- **Tự xóa file tạm kèm thanh tiến trình riêng**: Sau khi upload đạt `100%`, tự xóa từng file tạm đã đăng thành công và hiển thị thanh loading dọn file rõ ràng.
- **AI tạo tiêu đề thông minh, đa ngôn ngữ (API miễn phí)**:
  - Hỗ trợ **Google Gemini** *(khuyên dùng — miễn phí & xem trực tiếp khung hình video)*, **Groq**, **OpenRouter**, **GitHub Models**, DeepSeek, OpenAI và chế độ Heuristic offline.
  - Tự nhận diện thể loại video, đọc thêm metadata nhúng trong file MP4/MOV/MKV, chạy đa luồng song song, **tự bỏ qua các video đã ghi tiêu đề thủ công**.
  - Chấm điểm sức hút **CTR (0–100)** trực tiếp trên từng ô tiêu đề, nút **`✨ 5 góc`** để chọn nhanh 5 phương án tiêu đề cho riêng từng video, kèm gợi ý từ khóa & hashtag tăng đề xuất.
  - Tích hợp **LRU Cache + Exponential Backoff** giúp phản hồi nhanh và tránh lỗi giới hạn tốc độ.
- **Nhớ nhiều tài khoản & chuyển nhanh 1 click**: Đăng nhập 1 chạm, tự ghi nhớ nhiều kênh YouTube để chuyển qua lại ngay trên thanh menu mà không cần đăng nhập lại.
- **Quản lý & xóa đầy đủ toàn bộ video trên YouTube**: Tải toàn bộ danh sách video của kênh kèm ảnh thu nhỏ, lượt xem, tìm kiếm nhanh, lọc trạng thái (**Đã đăng / Đã đặt lịch / Riêng tư**), xóa lẻ hoặc xóa hàng loạt, và dọn file tạm dư thừa trong `uploads/`.
- **Giao diện KINO STUDIO (Sáng / Tối)**: Thiết kế sắc nét tối ưu tiếng Việt (`Be Vietnam Pro` + `JetBrains Mono`), hỗ trợ **Warm Paper** (sáng) và **Obsidian Edit Suite** (tối).

---

## Yêu cầu hệ thống

- **Python 3.10+**
- **FFmpeg & FFprobe** (để kiểm tra Short/Long và trích khung hình cho Gemini)
  - Ubuntu / Debian: `sudo apt update && sudo apt install -y python3-venv ffmpeg`
  - Fedora: `sudo dnf install -y python3 ffmpeg`
  - Arch Linux: `sudo pacman -S python ffmpeg`
  - macOS: `brew install python ffmpeg`
  - Windows: Cài [Python](https://www.python.org/downloads/) (nhớ tick *Add Python to PATH*) và [FFmpeg](https://www.gyan.dev/ffmpeg/builds/).

---

## Cài đặt & Chạy nhanh (dưới 2 phút)

### Linux / macOS

```bash
git clone https://github.com/Annguyen011/Youtube_uploads.git
cd Youtube_uploads
chmod +x start.sh run.sh
./start.sh
```

> `./start.sh` tự tạo môi trường ảo `.venv`, cài toàn bộ thư viện trong `requirements.txt`, khởi động server và tự mở trình duyệt tại **`http://localhost:5000`**.
> Nếu muốn chạy trực tiếp trong terminal (xem log realtime): dùng `./run.sh`.

### Windows (PowerShell)

```powershell
git clone https://github.com/Annguyen011/Youtube_uploads.git
cd Youtube_uploads\youtube_uploader
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Sau đó mở trình duyệt tại **`http://localhost:5000`**.

---

## Thiết lập ban đầu (chỉ làm 1 lần)

### 1. Kết nối YouTube (1 lần duy nhất cho cả app)
1. Vào [Google Cloud Console](https://console.cloud.google.com/) → Tạo Project mới → Bật **YouTube Data API v3**.
2. Vào **APIs & Services → OAuth consent screen** → Chọn **External** → Thêm email của bạn vào mục **Test users**.
3. Vào **Credentials → Create Credentials → OAuth client ID** → Chọn **Desktop app** (hoặc Web application với Redirect URI `http://localhost:5000/oauth2callback`) → Tải file `client_secrets.json`.
4. Mở `http://localhost:5000/setup` → Chọn file (hoặc dán nội dung) `client_secrets.json` → Bấm **Lưu**.
5. Từ lần sau, bạn chỉ cần bấm **🔗 Đăng nhập bằng Google (1 chạm)** để thêm bao nhiêu kênh/tài khoản tùy thích.

### 2. Gắn API AI miễn phí tạo tiêu đề viral
Vào **Thiết lập & AI (`/setup#ai-hub`)**, chọn 1 trong các nguồn miễn phí sau, dán key và bấm **🔌 Kiểm tra API Key**:

| Nhà cung cấp | Miễn phí | Xem khung hình video | Lấy API Key |
|---|:---:|:---:|---|
| **Google Gemini** *(Khuyên dùng)* | Có | Có (5 khung hình) | [aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey) |
| **Groq** *(Siêu nhanh)* | Có | Không | [console.groq.com/keys](https://console.groq.com/keys) |
| **OpenRouter** *(Nhiều model `:free`)* | Có | Không | [openrouter.ai/keys](https://openrouter.ai/keys) |
| **GitHub Models** *(GPT-4o Mini)* | Có | Không | [github.com/settings/tokens](https://github.com/settings/tokens) |

---

## Cấu trúc dự án

```text
.
├── start.sh                 # Khởi động nền & tự mở trình duyệt (Linux)
├── run.sh                   # Chạy trực tiếp trên terminal
├── README.md
└── youtube_uploader/
    ├── app.py               # Flask web server, routes, gzip & API endpoints
    ├── yt_upload.py         # OAuth đa tài khoản, upload 16MB/chunk, quản lý video
    ├── ai_engine.py         # Engine AI đa ngôn ngữ, prompt Top 0.0001%, cache & chấm điểm CTR
    ├── media_probe.py       # Phân loại Short/Long, đọc metadata & trích khung hình song song
    ├── upload_manager.py    # Hàng đợi upload nền & tiến trình xóa file tạm
    ├── scheduler.py         # Bộ lập lịch upload cục bộ
    ├── templates/           # Giao diện HTML (KINO STUDIO)
    ├── static/style.css     # Hệ thống giao diện Light/Dark
    └── tests/               # Bộ unit test (unittest)
```

---

## Chạy kiểm thử (Unit Tests)

```bash
cd youtube_uploader
.venv/bin/python -m unittest discover -s tests -q
```

## Bảo mật

Toàn bộ dữ liệu nhạy cảm (`youtube_uploader/config/*.json`, `youtube_uploader/config/tokens/`, `youtube_uploader/jobs/*.json`, `youtube_uploader/uploads/`) đều đã được loại trừ trong `.gitignore` và **không bao giờ** bị đẩy lên GitHub.
