# Vận hành bộ đóng gói OGK

Hướng dẫn này dành cho người đóng gói hoặc kiểm tra từng tiến trình. Để cài lần đầu bằng điện thoại và máy Windows, bắt đầu ở [hướng dẫn cài đặt](README_DEPLOY.md).

## Build và kiểm tra bộ cài

Cần Windows x64 và Python 3.11+ để build. Từ thư mục gốc chạy:

```powershell
python -m pip install -r server/requirements.txt -r agent/requirements.txt dnslib pyinstaller
python build_release.py --force
```

Kết quả là thư mục `dist_package` và `dist/OGK_Deploy_Package_x64.zip`. Gói chạy trên Windows 10/11 x64 mà không cần Python. `SHA256SUMS.txt` liệt kê mã băm của từng tệp trong gói. Ví dụ kiểm một file từ PowerShell:

```powershell
Get-FileHash .\agent_service.exe -Algorithm SHA256
```

Giữ các tệp của cùng một lần build. `install_service.bat` gọi `install_service.ps1` trong cùng thư mục.

## Kiểm tra Server, Agent và khay

| Mục | Cách kiểm tra |
|---|---|
| Server | `Start_App.bat --server-only` chạy máy chủ cục bộ mặc định. Với HTTPS qua LAN, dùng các biến TLS rồi chạy `ogk_server.exe` trực tiếp theo hướng dẫn cài đặt. |
| Agent | `sc.exe query OGKChildAgent` trong terminal admin cần báo `STATE : 4 RUNNING`. Dùng `sc.exe qfailure OGKChildAgent` để kiểm tra cấu hình phục hồi. |
| Ghép đôi | `& "$env:ProgramFiles\OGKAgent\agent_service.exe" status` cho biết địa chỉ server và trạng thái ghép. |
| Khay | Đăng nhập đúng tài khoản trẻ được cấu hình và kiểm tra biểu tượng OGK gần đồng hồ. |
| Cache | Cấu hình và SQLite cục bộ nằm trong `%ProgramData%\OGKAgent`. |
| Log | Lỗi khởi động Agent có thể ghi trong `%ProgramData%\OGKAgent\logs\agent_error.log`. |

Để chạy máy chủ kèm một Agent có sẵn ở chế độ debug, dùng `Start_App.bat --with-agent` trong môi trường thử. Khi máy đã cài Windows Service, kiểm tra bằng Service để giữ nguyên luồng chạy thực tế.

## Kiểm tra DNS

1. Chạy `dns_proxy.exe` cạnh `blocklist.json` trên máy trẻ và giữ cửa sổ chạy.
2. Chạy `nslookup -type=A www.google.com 127.0.0.1`. Kết quả SafeSearch mong đợi là `216.239.38.120`.
3. Khi proxy phản hồi, ghi lại DNS cũ rồi đặt DNS của card đang dùng về `127.0.0.1`. Để trống DNS dự phòng trong lượt thử.
4. Chạy lại `nslookup -type=A www.google.com` và `nslookup example.com` mà không chỉ định resolver. Kiểm tra resolver mặc định là `127.0.0.1` và tên miền thường vẫn phân giải.
5. Nếu cổng UDP 53 đang bị dùng, xác định tiến trình đang lắng nghe trước khi thay đổi dịch vụ. Trên máy thử cá nhân, địa chỉ `127.0.2.2` có thể do Cloudflare WARP đặt.
6. Sau khi thử, khôi phục DNS cũ trước khi đóng proxy. Windows Service của Agent và tiến trình DNS được quản lý riêng.

## Dừng và gỡ cài đặt

- Dừng tạm thời bằng `Stop-Service OGKChildAgent` trong PowerShell admin, đóng khay và dừng Server bằng **Ctrl + C**. Trạng thái ghép đôi được giữ lại.
- Gỡ Agent bằng `uninstall_service.bat` chạy với quyền quản trị. Giữ Server hoạt động để xác thực tài khoản phụ huynh. Khôi phục DNS nếu đã đổi trong lượt thử.
