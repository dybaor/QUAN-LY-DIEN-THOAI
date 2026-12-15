# Khai báo Sử dụng Công cụ AI & Nhật ký Kỹ thuật (AI Usage & Engineering Log)

> **Dự án:** Người Bạn Đồng Hành (OGK System — Nhánh `0312`)  
> **Mục đích tài liệu:** Kê khai trung thực các công cụ AI đã hỗ trợ trong quá trình phát triển, phạm vi sử dụng cụ thể theo từng phân hệ và phương pháp nhóm đã kiểm chứng lại bằng kiểm thử tự động và thực nghiệm trên máy thật.

---

## 1. Công cụ AI đã sử dụng

* **Công cụ chính:** Trợ lý lập trình AI **Google Antigravity (mô hình Gemini)** tích hợp trong môi trường phát triển.
* **Vai trò của AI:** Hỗ trợ viết mã khung, tra cứu Windows API/PyInstaller, đề xuất cấu trúc giao diện, phân tích lỗi thực nghiệm trên máy thật, viết bổ sung test hồi quy và tổng hợp tài liệu kỹ thuật.
* **Vai trò của thành viên nhóm:** Thiết kế kiến trúc tổng thể, xác định yêu cầu bảo mật/quyền riêng tư (Nghị định 13/2023), triển khai mô hình 3 thiết bị thật (`MacBook Air` HTTPS Server + `Laptop Windows 11 Pro` Agent Service + `Điện thoại`), trực tiếp thao tác đo đạc, phát hiện lỗi thực tế (UI, DPI, mất mạng khi reboot, đổi múi giờ, hành vi Windows 11) và nghiệm thu toàn bộ sản phẩm.

---

## 2. Chi tiết Phần việc có AI Hỗ trợ & Cách Nhóm đã Kiểm chứng

| Phân hệ / Hạng mục | Nội dung AI hỗ trợ | Cách nhóm đã kiểm chứng lại thực tế |
| :--- | :--- | :--- |
| **Backend API & Bảo mật** (`server/app/`) | Gợi ý cấu trúc router FastAPI (`auth.py`, `commands.py`, `policy_events.py`, `child_portal.py`), wrapper `AES-256-GCM` (`EncryptedString`), `Argon2id`, ký chính sách `HMAC-SHA256`, che từ khóa tìm kiếm trong `access_history_logs`. | Đọc kiểm tra toàn bộ logic phân quyền `authorize_child`, kiểm thử cô lập đa phiên và kiểm thử vòng đời dữ liệu qua `tests/test_security.py`, `tests/test_isolation_and_regressions.py`, `tests/test_policy_api.py`. |
| **Windows Agent Service & Chống vượt rào** (`agent/main_service.py`, `enforcer.py`, `tracker.py`, `blocker.py`, `ui_bridge.py`) | Tra cứu API Windows (`CreateNamedPipe`, `ImpersonateNamedPipeClient`, `GetLastInputInfo`, `LockWorkStation`, `WTSEnumerateSessions`), xử lý `SvcShutdown` và tự phục hồi DNS/Firewall khi boot lại, logic đối chiếu `time.monotonic()` & SHA-256. | Kiểm thử đơn vị & tích hợp (`test_agent_core.py`, `test_blocker.py`, `test_windows_lock.py`, `test_mandatory_features.py`); đo thực tế trên `Windows 11 Pro` (`OGKChild` chạy `sc stop`, `taskkill /F` 3 lần tự hồi phục TB `8.75s`, khóa hết quota 3 phút + tự khóa lại sau `3,92s`, `Set-Date -3h` ghi nhận `clock_tamper`, thử đổi tên `.exe` tắt sau `0.567s`). |
| **DNS Proxy cục bộ & SafeSearch** (`dns_proxy/proxy_server.py`, `safesearch.py`, `network_dns.py`, `blocklist.json`) | Gợi ý cấu trúc `ThreadingUDPServer` / `ThreadingTCPServer`, ánh xạ SafeSearch CNAME, dọn và thay thế danh sách domain mẫu trong `blocklist.json` (`242` tên miền sạch, không chứa domain người lớn thật). | Chạy `dns_proxy/benchmark_m4.py` (`N=30` mẫu: `p50=0.26ms`, `p95=228.67ms`; đối chứng 30 domain sạch `p50=193.14ms`), kiểm thử 50 tên miền (`24/25` chặn, `0/25` dương tính giả), kiểm chứng Chrome trên `OGKChild` (khóa *Use secure DNS*, Google & YouTube bật SafeSearch). *(Lưu ý: 3 ảnh Wireshark chưa chụp vì máy chưa cài Wireshark).* |
| **Giao diện Web & HUD nổi** (`server/static/`, `server/templates/`, `agent/hud_widget.py`, `tray_ui.py`) | Đề xuất giao diện Apple Liquid Glass trên Web và HUD Tkinter, xử lý lỗi DPI 125% (`SetProcessDpiAwarenessContext`), bo góc DWM trên đúng `GA_ROOT`, mutex `Local\OGKTraySingleInstance`, retry icon khay `TaskbarCreated`, chặn chạy khay ở phiên `admin`. | Chạy `node --test tests/ui_behavior.test.cjs` (**`54/54` pass**); mở trực tiếp kiểm tra trên màn hình `OGKChild` (`1920x1080`, `120 DPI`), thử Sign out → Sign in `OGKChild` và `admin` để xác nhận không mở trùng HUD và hết hiện popup trên `admin`. |
| **Bộ kiểm thử & Đóng gói** (`tests/`, `build_release.py`, `dist_package/`) | Sinh test hồi quy bổ sung cho các bug thực tế phát hiện được và đồng bộ script đóng gói PyInstaller + `SHA256SUMS.txt`. | Chạy toàn bộ **`pytest`** sau lần sửa cuối đạt **`109/109` pass** và **`ui_behavior.test.cjs`** đạt **`54/54` pass**; dựng thành công `dist_package/` qua `build_release.py` và triển khai thật qua `install_service.bat`. |
| **Tài liệu dự án** (`docs/PRIVACY.md`, `THREATMODEL.md`, `AI_USAGE.md`, báo cáo kết quả) | Tổng hợp bảng dữ liệu, phân tích STRIDE/ASVS và biên tập kết quả thực nghiệm từ log đo thật. | Nhóm đối chiếu chéo từng con số, bảng DB trong `models.py`, đường dẫn mã nguồn và kết quả đo trên máy thật; mục nào chưa làm (Wireshark, Safe Mode, boot USB) đều ghi rõ **"Chưa thực hiện"**, không suy diễn số liệu. |

---

## 3. Nhật ký các Lỗi Thực tế đã Phát hiện & Khắc phục

| STT | Hiện tượng phát hiện khi test thật | Nguyên nhân gốc rễ | Giải pháp đã triển khai & kiểm chứng |
| :---: | :--- | :--- | :--- |
| **1** | **Mất mạng khi tắt máy bật lại và đăng nhập thẳng vào `admin`** | `OGKChildAgentService` chưa nhận `SERVICE_ACCEPT_SHUTDOWN` nên chưa kịp trả DNS `127.0.0.1` về DNS gốc trước khi tắt máy; khi khởi động lại vào `admin`, `AgentEngine` không vào phiên trẻ nên bỏ qua bước khôi phục `original_dns.json`. | Thêm `SvcShutdown()` và hàm `_cleanup_stale_dns_protection()` chạy lúc khởi động Service & trong `_step()` (`agent/main_service.py`), đã kiểm chứng qua `test_stale_dns_and_firewall_restored_on_boot_into_admin`. |
| **2** | **Chép `notepad.exe` / `charmap.exe` rời `System32` bị thoát ngay khi test đổi tên `.exe`** | Cơ chế AppExecutionAlias và phụ thuộc thư mục `.mui` trên Windows 11 làm bản sao độc lập thoát ngay (`exit_code=0`). | Đối với bài thử đổi tên `.exe`, dùng tệp PE tự chạy độc lập (`ping.exe` → `ping_goc.exe` → `game.exe`), `ProcessBlocker` tắt theo SHA-256 trong `0.567s`. |
| **3** | **Mở 2 popup HUD, bị mờ 125% DPI & viền đen 4 góc bo** | Thiếu khóa tiến trình đơn cho `ogk_tray.exe`, chưa bật DPI Awareness trên màn hình `120 DPI`, và gọi `DwmSetWindowAttribute`/`SetWindowRgn` nhầm vào HWND con (`root.winfo_id()`) thay vì `GA_ROOT`. | Thêm mutex `Local\OGKTraySingleInstance`, bật `Per-Monitor DPI Awareness`, scale layout theo DPI (`425×580` px) và bo góc phần cứng DWM trên đúng `GA_ROOT` (`DWMWA_BORDER_COLOR`). |
| **4** | **Sign out → Sign in lại `OGKChild` bị mất icon khay** | `HKLM\Run` khởi chạy `ogk_tray.exe` trước khi Explorer dựng xong Notification Area khiến `Shell_NotifyIcon(NIM_ADD)` thất bại làm luồng khay thoát sớm. | Thêm retry đăng ký khay mỗi giây bằng `WM_TIMER` và bắt thông điệp `TaskbarCreated` (`agent/tray_ui.py`). |
| **5** | **Đăng nhập lại tài khoản `admin` vẫn hiện popup OGK (`--:--`)** | `agent_config.json` khóa quyền đọc đối với token chưa nâng quyền của `admin`, làm `LOCK_WINDOWS_USER` rỗng khiến `tray_ui.main()` không tự thoát. | Bổ sung `_is_target_child_session()` kiểm tra nếu thư mục `%ProgramData%\OGKAgent` đã tồn tại nhưng không đọc được cấu hình thì thoát ngay (`agent/tray_ui.py`). |
