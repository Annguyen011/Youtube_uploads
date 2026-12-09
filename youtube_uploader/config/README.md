# config/

Thư mục này chứa thông tin xác thực Google Cloud của riêng bạn.

## Cần thêm 2 file (không có sẵn trong git)

### 1. `client_secrets.json` — tự tải từ Google Cloud Console
Sau khi tạo **OAuth client ID** kiểu *Desktop app*, tải file JSON và đặt vào đây.

Mẫu cấu trúc file:
```json
{
  "installed": {
    "client_id": "YOUR_CLIENT_ID.apps.googleusercontent.com",
    "project_id": "YOUR_PROJECT_ID",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
    "client_secret": "YOUR_CLIENT_SECRET",
    "redirect_uris": ["http://localhost"]
  }
}
```

### 2. `token.json` — tự sinh
File này được tạo tự động sau khi bạn bấm **Kết nối tài khoản YouTube** lần đầu
trong web app. Không cần tạo tay. **Không chia sẻ file này.**

Xem hướng dẫn đầy đủ ở `README.md` ở gốc dự án.