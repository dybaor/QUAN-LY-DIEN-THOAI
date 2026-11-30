# OGK AGENT — WINDOWS SERVICE + BIỂU TƯỢNG KHAY HỆ THỐNG

Để cài lần đầu trên máy trẻ, dùng bộ đóng gói và làm theo [hướng dẫn cài đặt](../README_DEPLOY.md). Phần dưới dùng khi phát triển Agent từ mã nguồn.

Agent gồm hai tiến trình:

- **`main_service.py`**: Windows Service `OGKChildAgent` (LocalSystem, tự khởi động lại sau 5 giây). Service đếm giờ, chặn ứng dụng, thực thi hạn mức và lịch, đồng bộ với máy chủ.
- **`tray_ui.py`**: biểu tượng khay chạy trong phiên đăng nhập của trẻ. Khay chỉ gửi trạng thái phiên (nhàn rỗi, ứng dụng đang dùng, màn hình khóa) cho Service qua named pipe `\\.\pipe\OGKAgentUI`, hiển thị thời gian còn lại ở tooltip và có mục mở Cổng học tập.

Nút **Khóa ngay phiên Windows** yêu cầu tiến trình khay trong phiên đăng nhập của trẻ khóa Windows. Dashboard hiển thị kết quả theo từng Agent. Khi hết quota trong lúc đang sử dụng, khay thông báo và cho trẻ 60 giây để lưu bài. Khi bắt đầu khung giờ nghỉ theo lịch tuần, Agent yêu cầu khóa phiên ngay. Nếu trẻ đăng nhập lại khi giới hạn vẫn còn hiệu lực, Agent khóa lại. Sau giờ nghỉ, trẻ đăng nhập theo cơ chế của Windows nếu vẫn còn quota.

## Tính năng

| Mã | Mô tả | File |
| --- | --- | --- |
| KT-2 | Ghép đôi bằng mã 8 ký tự + fingerprint (MachineGuid), nhận device_id, token, khóa ký | `enrollment.py` |
| KT-3 | Heartbeat 60 giây gửi `quota_used`, nhận `server_time` | `ws_client.py` |
| KT-4 | WebSocket `/ws/agent` (Bearer token): khóa ngay, mở khóa, +giờ, xóa cache | `ws_client.py`, `main_service.py` |
| KT-5 | Cache SQLite WAL, hàng đợi sự kiện có `idempotency_key`, chạy được khi mất mạng | `local_cache.py` |
| F1-2/F1-4 | Lịch 7×48 khung 30 phút, cảnh báo 10/5/1 phút và ân hạn quota 60 giây. Khay thực thi khóa Windows trong phiên trẻ được cấu hình. | `enforcer.py`, `tray_ui.py` |
| F1-3/F1-5 | Không đếm khi màn hình khóa hoặc nhàn rỗi > 5 phút; phát hiện chỉnh đồng hồ bằng monotonic và giờ máy chủ | `tracker.py` |
| F2-1/F2-2 | Chặn ứng dụng theo SHA-256 (chỉ băm file đúng kích thước nên dừng < 1 giây), ghi `blocked_app`; máy chủ báo lý do cho trẻ trong Cổng học tập | `blocker.py` |
| F4-2 | Chỉ nạp chính sách có chữ ký HMAC-SHA256 hợp lệ, từ chối bản cũ hơn | `ws_client.py` |
| F5-3 | TLS 1.2+, ghim chứng chỉ (`OGK_CERT_SHA256`), refresh token xoay vòng | `transport.py` |
| F5-4 | Token và khóa ký mã hóa AES-256-GCM; khóa AES bảo vệ bằng DPAPI | `secure_store.py` |
| F5-6 | Không thấy khay hệ thống quá 2 phút thì tạm dừng giám sát và báo phụ huynh | `ui_bridge.py`, `main_service.py` |
| F4-MR1 | Gỡ cài đặt bắt buộc có tài khoản phụ huynh, ghi log | `uninstall_agent.py` |

## Cấu hình

Đặt bằng biến môi trường hoặc trong `%ProgramData%\OGKAgent\agent_config.json`:

| Biến | Ý nghĩa |
| --- | --- |
| `OGK_SERVER_URL` | Địa chỉ máy chủ. Mặc định `http://127.0.0.1:8000`; bắt buộc `https://` nếu không phải máy này |
| `OGK_CERT_SHA256` | Vân tay SHA-256 của chứng chỉ máy chủ để ghim chứng chỉ |
| `OGK_CA_BUNDLE` | File CA riêng (tùy chọn) |
| `OGK_LOCK_WINDOWS_USER` | Tài khoản Windows chuẩn của trẻ được phép nhận lệnh khóa, ví dụ `TEN-MAY\OGKChild`. Khóa Windows chỉ áp dụng khi tài khoản này đang ở phiên console. |

Với Windows Service đã cài, quản trị viên thêm trường `lock_windows_user` vào `%ProgramData%\OGKAgent\agent_config.json`, giữ các trường cấu hình hiện có rồi khởi động lại Service. Trong JSON, viết tên dạng `"TEN-MAY\\OGKChild"`. Nếu chạy Agent ở chế độ debug, có thể đặt `OGK_LOCK_WINDOWS_USER` trong terminal trước khi chạy Agent.

## Sử dụng

```powershell
pip install -r agent/requirements.txt
python agent/main_service.py enroll ABCD1234   # mã tạo trên Dashboard > Thiết bị của trẻ
python agent/main_service.py debug              # chạy trực tiếp kèm biểu tượng khay (hoặc Start_App.bat --with-agent)
python agent/main_service.py status
```

Cài từ mã nguồn làm Windows Service trong terminal Administrator sau khi đã cấu hình thông tin Server:

```powershell
.\agent\install_service.bat     # nhập mã ghép đôi, cài service và biểu tượng khay
.\agent\uninstall_service.bat   # yêu cầu tài khoản phụ huynh
```
