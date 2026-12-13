<div align="center">

# YouTube Video Uploader

**Ứng dụng web chạy trên máy cá nhân để upload, quản lý và lên lịch video YouTube.**

Giao diện tiếng Việt · Hỗ trợ nhiều video · Theo dõi tiến trình · Lên lịch tự động

<br>

**Bắt đầu nhanh**

```bash
./run.sh
```

Sau đó mở **http://localhost:5000**

</div>

---

## Mục lục

- [Tính năng](#tính-năng)
- [Yêu cầu](#yêu-cầu)
- [Cài đặt và chạy](#cài-đặt-và-chạy)
- [Kết nối tài khoản YouTube](#kết-nối-tài-khoản-youtube)
- [Hướng dẫn sử dụng](#hướng-dẫn-sử-dụng)
- [AI gợi ý tiêu đề](#ai-gợi-ý-tiêu-đề)
- [Dữ liệu và quyền riêng tư](#dữ-liệu-và-quyền-riêng-tư)
- [Kiểm thử](#kiểm-thử)
- [Cấu trúc thư mục](#cấu-trúc-thư-mục)
- [Khắc phục sự cố](#khắc-phục-sự-cố)

## Tính năng

| Tính năng | Mô tả |
|---|---|
| Upload nhiều video | Chọn nhiều tệp và theo dõi tiến trình của từng video |
| Ba cách đăng | Đăng ngay, đặt lịch trên YouTube hoặc xếp lịch cục bộ |
| Lên lịch tự động | Xếp video theo các mốc `07:00`, `11:00`, `17:00`, `21:00` |
| Chọn múi giờ và mốc bắt đầu | Chọn ngày bắt đầu hoặc nối tiếp video đã đăng/đặt lịch |
| Lọc loại video | Chỉ đăng Shorts, chỉ đăng video dài hoặc đăng tất cả |
| Gợi ý tiêu đề | Dùng bộ tạo offline hoặc kết nối nhà cung cấp AI |
| Quản lý video | Xem video trên kênh và xóa video khi cần |
| Tiến trình nền | Theo dõi batch hiện tại và xem lại các phiên trước |
| Quản lý lịch cục bộ | Xem, xóa từng lịch hoặc chọn nhiều lịch chờ để xóa |
| Tự xóa sau khi đăng | Mặc định xóa riêng từng tệp ngay khi upload thành công; giữ nguyên tệp lỗi hoặc bị bỏ qua |

## Yêu cầu

- Linux hoặc macOS với Bash. Trên Windows, chạy trong WSL hoặc môi trường Bash tương thích.
- Python **3.9 trở lên** và `venv`.
- Tài khoản Google/YouTube.
- `ffmpeg` và `ffprobe` được khuyến nghị để nhận diện Short/video dài và trích khung hình cho Gemini. Các tính năng cần chúng sẽ không hoạt động đầy đủ nếu thiếu công cụ này.
- Kết nối Internet khi cài thư viện, xác thực Google, upload video hoặc gọi nhà cung cấp AI.

## Cài đặt và chạy

1. Tải hoặc clone project về máy.
2. Từ thư mục ngoài cùng của project, chạy:

   ```bash
   ./run.sh
   ```

3. Mở [http://localhost:5000](http://localhost:5000).
4. Lần chạy đầu tiên, script tự tạo `youtube_uploader/.venv` và cài các gói trong `youtube_uploader/requirements.txt`.
5. Hoàn tất [kết nối tài khoản YouTube](#kết-nối-tài-khoản-youtube) trong trang **Thiết lập**.

Nếu hệ thống báo không thể thực thi script, cấp quyền chạy một lần:

```bash
chmod +x run.sh
./run.sh
```

`./start.sh` sẽ tự khởi động lại instance cũ của chính ứng dụng nếu cổng 5000 đang bị chiếm. Script không dừng tiến trình của ứng dụng khác.

Để dừng ứng dụng, quay lại cửa sổ terminal đang chạy và nhấn `Ctrl+C`.
Bạn cũng có thể nhấn **Ngắt kết nối** trên thanh menu hoặc tại trang **Thiết lập**.
Nút này dừng toàn bộ server Flask và các tác vụ nền, nên ứng dụng sẽ không tiếp tục chạy ngầm.

> Ứng dụng mặc định chỉ lắng nghe trên `localhost:5000`. Đây là Flask development server, phù hợp để chạy cá nhân trên máy của bạn; không nên đưa trực tiếp ra Internet hoặc dùng như dịch vụ production.

## Kết nối tài khoản YouTube

Thiết lập OAuth một lần trong trang **⚙️ Thiết lập**:

1. Mở [Google Cloud Console](https://console.cloud.google.com/) và tạo hoặc chọn một project.
2. Bật **YouTube Data API v3**.
3. Cấu hình OAuth consent screen. Nếu ứng dụng đang ở chế độ kiểm thử, thêm tài khoản Google của bạn vào **Test users**.
4. Tạo OAuth client ID loại **Desktop app** và tải JSON credentials.
5. Trong ứng dụng, dán nội dung file credentials vào trang **Thiết lập** rồi lưu. Hoặc đặt file là:

   ```text
   youtube_uploader/config/client_secrets.json
   ```

6. Nhấn **Kết nối tài khoản YouTube** và hoàn tất xác thực trong trình duyệt. Mở app tại `http://localhost:5000`.

Ứng dụng cần quyền YouTube để upload và quản lý video; thao tác xóa video là vĩnh viễn. Token đăng nhập được lưu cục bộ tại `youtube_uploader/config/token.json`. **Không gửi token hoặc credentials cho người khác, và không commit chúng lên Git.**

## Hướng dẫn sử dụng

### Upload và tiêu đề

1. Vào **Upload video mới** và chọn một hoặc nhiều tệp video.
2. (Tùy chọn) Chọn **Kiểm tra Short/Long** để xem định dạng nhận diện.
3. (Tùy chọn) Bấm **Tạo tiêu đề cho tất cả**; có thể chỉnh lại tiêu đề từng video trước khi upload.
4. Nhập mô tả, tags, chọn chế độ hiển thị và loại video cần đăng.
5. Chọn cách đăng và bắt đầu upload.

Ứng dụng nhận diện Short theo video dọc có thời lượng tối đa 3 phút; các video còn lại được xem là video dài. Bộ lọc loại video áp dụng riêng cho batch hiện tại; video không phù hợp sẽ được bỏ qua và tệp của nó được giữ lại.

### Chọn cách đăng

- **Đăng ngay**: gửi video lên YouTube ngay sau khi xử lý.
- **Đặt lịch YouTube**: YouTube quản lý thời điểm công khai. Video đặt lịch phải ở chế độ **Riêng tư** trước thời điểm phát hành. Khả năng đặt lịch phụ thuộc trạng thái và điều kiện của kênh/YouTube.
- **Lập lịch cục bộ**: ứng dụng giữ tệp trên máy và upload đến giờ đã đặt. Máy tính và ứng dụng phải tiếp tục hoạt động; lịch cục bộ không chạy khi ứng dụng đã tắt.

Với lịch tự động, chọn múi giờ và ngày bắt đầu. Các video lần lượt được xếp tại `07:00 → 11:00 → 17:00 → 21:00`, mỗi mốc một video; sau mốc 21:00 mới chuyển sang ngày tiếp theo. Có thể bắt đầu theo ngày đã chọn hoặc nối tiếp sau video đã đăng/đã đặt lịch.

### Theo dõi, quản lý lịch và video

- Bảng tiến trình nổi ở góc dưới bên phải hiển thị trạng thái upload; có thể thu nhỏ hoặc mở lại.
- Mục **Tiến trình** lưu danh sách các batch upload và chi tiết từng video.
- Mục **Lịch upload** quản lý các lịch cục bộ đang chờ. Chỉ lịch chờ mới có thể xóa; xóa lịch sẽ không upload video đó.
- Mục **Video của tôi** hiển thị video trên kênh và cho phép xóa. Xóa video trên YouTube là thao tác không thể hoàn tác.

### Tệp sau khi upload

Tùy chọn **Tự xóa riêng từng file ngay khi video đó đăng thành công** được bật mặc định. Mỗi tệp chỉ bị xóa sau khi YouTube xác nhận chính video đó upload thành công; video lỗi hoặc bị bỏ qua do bộ lọc được giữ lại. Với lịch cục bộ, tệp được giữ cho đến khi job upload thành công.

## AI gợi ý tiêu đề

Chọn nhà cung cấp tại **Thiết lập → AI gợi ý tiêu đề**:

| Nhà cung cấp | Cần API key | Ghi chú |
|---|:---:|---|
| Heuristic | Không | Tạo tiêu đề dựa trên thông tin video, không gọi AI bên ngoài |
| Groq | Có | API tương thích OpenAI |
| OpenRouter | Có | Truy cập các model qua OpenRouter |
| DeepSeek | Có | API tương thích OpenAI |
| Google Gemini | Có | Có thể dùng tối đa ba khung hình đại diện khi có `ffmpeg` |
| OpenAI | Có | API tương thích OpenAI |

Khi dùng AI bên ngoài, ứng dụng có thể gửi tên tệp, metadata, mô tả/tags và một số tiêu đề thịnh hành làm ngữ cảnh. Với Gemini, ứng dụng có thể gửi tối đa ba ảnh khung hình đã thu nhỏ; **không gửi toàn bộ tệp video đến nhà cung cấp AI**. API key được lưu trong `youtube_uploader/config/ai.json`. Chỉ cấu hình nhà cung cấp nếu bạn đồng ý với cách dữ liệu được xử lý bởi dịch vụ đó.

AI chỉ tạo gợi ý, không đảm bảo độ chính xác, lượt xem hay hiệu quả của tiêu đề. Hãy xem lại tiêu đề trước khi đăng.

## Dữ liệu và quyền riêng tư

Dữ liệu ứng dụng được lưu cục bộ:

| Đường dẫn | Nội dung |
|---|---|
| `youtube_uploader/config/client_secrets.json` | OAuth client credentials |
| `youtube_uploader/config/token.json` | Token đăng nhập YouTube |
| `youtube_uploader/config/ai.json` | Nhà cung cấp AI và API key |
| `youtube_uploader/config/settings.json` | Tùy chọn upload |
| `youtube_uploader/jobs/jobs.json` | Các lịch upload cục bộ |
| `youtube_uploader/jobs/batches/` | Trạng thái các batch upload |
| `youtube_uploader/uploads/` | Video tạm và video đang chờ lịch |

Các file riêng tư, môi trường ảo và video được loại khỏi Git bằng `.gitignore`. Dù vậy, hãy luôn kiểm tra `git status` và nội dung được stage trước khi commit/push. Không tải credentials, token, API key, video cá nhân hoặc dữ liệu lịch sử lên repository.

**Sao lưu:** nếu cần chuyển máy, sao lưu dữ liệu phù hợp một cách an toàn; đặc biệt giữ lại `config/`, `jobs/` và `uploads/`. Không chia sẻ bản sao có credentials hoặc video riêng tư.

## Kiểm thử

Chạy bộ kiểm thử từ thư mục ngoài cùng:

```bash
cd youtube_uploader
.venv/bin/python -m unittest discover -s tests -v
```

Kiểm tra cú pháp Python:

```bash
.venv/bin/python -m py_compile app.py yt_upload.py upload_manager.py
```

## Cấu trúc thư mục

```text
.
├── README.md                 # Hướng dẫn project
├── .gitignore                # Loại trừ dữ liệu riêng tư và file sinh ra
├── run.sh                    # Điểm chạy duy nhất ở thư mục ngoài cùng
└── youtube_uploader/
    ├── app.py                # Ứng dụng Flask và các route
    ├── ai_engine.py          # Tạo tiêu đề và tích hợp nhà cung cấp AI
    ├── app_settings.py       # Tùy chọn upload
    ├── config.py             # Đường dẫn và cấu hình chung
    ├── media_probe.py        # Nhận diện loại video và trích khung hình
    ├── scheduler.py          # Hàng đợi lịch upload cục bộ
    ├── upload_manager.py     # Xử lý batch nền và tiến trình
    ├── yt_upload.py          # OAuth và YouTube Data API
    ├── requirements.txt      # Thư viện Python
    ├── templates/            # Giao diện HTML
    ├── static/               # CSS và tài nguyên giao diện
    ├── tests/                # Kiểm thử tự động
    ├── config/               # Credentials và cấu hình riêng
    ├── jobs/                 # Dữ liệu lịch và batch
    └── uploads/              # Video tạm/đang chờ
```

## Khắc phục sự cố

### `ModuleNotFoundError` hoặc thiếu thư viện

Đảm bảo chạy `./run.sh` từ thư mục gốc. Script sẽ tạo môi trường ảo và cài dependency nếu chưa có. Nếu môi trường ảo bị lỗi, đóng ứng dụng và cài lại dependency trong `youtube_uploader/.venv`; không xóa thư mục dữ liệu `config/`, `jobs/` hoặc `uploads/`.

### Không nhận diện được Short/video dài

Cài `ffmpeg` (bao gồm `ffprobe`) và đảm bảo các lệnh `ffmpeg`/`ffprobe` có trong `PATH`, sau đó khởi động lại ứng dụng.

### OAuth báo `redirect_uri_mismatch` hoặc không kết nối được

Mở ứng dụng bằng đúng địa chỉ `http://localhost:5000`, kiểm tra loại OAuth client là **Desktop app**, trạng thái OAuth consent screen và danh sách Test users trong Google Cloud.

### Upload bị YouTube từ chối

Đọc thông báo hiển thị trong tiến trình. Lỗi hạn mức hoặc giới hạn upload do YouTube áp dụng cho tài khoản/kênh không thể được khắc phục bằng cách gửi lại liên tục; kiểm tra YouTube Studio và thử lại khi tài khoản được phép upload. Tệp bị lỗi được giữ lại để có thể xử lý sau.

---

<div align="center">

Chạy cục bộ trên máy của bạn · Giao diện tiếng Việt

</div>
