# Mô hình Đe dọa & Đánh giá An toàn Hệ thống (STRIDE & OWASP ASVS)

> **Dự án:** Người Bạn Đồng Hành (OGK System — Nhánh `0312`)  
> **Phương pháp luận:** Microsoft STRIDE Threat Modeling + Đối chiếu Checklist OWASP ASVS v4.0 (Level 1 / chọn lọc Level 2)  
> **Phạm vi:** Tài khoản trẻ Windows (`OGKChild` + `ogk_tray.exe`), Windows Service (`OGKChildAgent` dưới `LocalSystem`), DNS Proxy (`127.0.0.1:53`), Kênh truyền HTTPS/WSS có ghim chứng chỉ, Máy chủ FastAPI & SQLite WAL (`ogk_system.db`).

---

## 1. Sơ đồ Ranh giới Tin cậy (Trust Boundaries)

```text
  [Trình duyệt / Ứng dụng của trẻ (Standard User: OGKChild, User Session)]
         |  (1) DNS UDP/TCP 127.0.0.1:53           ^  (2) Named Pipe \\.\pipe\OGKAgentUI
         v                                         |      (SDDL: SY/BA Full, IU RW + Impersonate)
  [== Trust Boundary 1: Standard User Space <---> NT AUTHORITY\LocalSystem (Session 0) ==]
         |                                         v
         +---> [LocalDNSProxyServer] <---> [OGKChildAgent Service + ProcessBlocker + TimeEnforcer]
                                                   |  (Đọc/ghi %ProgramData%\OGKAgent\agent_cache.db - DPAPI)
                                                   v
  [== Trust Boundary 2: Windows Child PC <---> Mạng LAN / Wi-Fi (Untrusted Network) ==]
                                                   |  HTTPS (TLS 1.2+) + WSS (Pinned CERT_SHA256)
                                                   |  Bearer JWT (15m/30d) + Chính sách HMAC-SHA256
                                                   v
         [Phụ huynh / Dashboard] <--- HTTPS/Cookie+CSRF ---> [OGK-Server (FastAPI/Uvicorn)]
                                                                      |
                                                                      v
                                                         [SQLite WAL + AES-256-GCM + Argon2id]
```

---

## 2. Bảng Phân tích STRIDE (10 Mối đe dọa Cụ thể)

| ID | Nhóm STRIDE | Mối đe dọa cụ thể | Bề mặt / Điểm yếu tiềm ẩn | Biện pháp giảm thiểu đã triển khai trong mã nguồn | Trạng thái & Giới hạn thực tế đã kiểm chứng |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **T1** | **S — Spoofing** | Thiết bị lạ trong LAN giả mạo Agent gửi sự kiện giả hoặc giả mạo phụ huynh gửi lệnh khóa máy | Endpoint `/enroll/verify`, `/heartbeat`, `/commands/send`, `/ws/agent` | Ghép đôi 1 lần bằng mã 8 ký tự (hết hạn `10` phút) kèm `fingerprint` để cấp cặp JWT (`access` 15 phút, `refresh` 30 ngày lưu `jti` thu hồi trong `revoked_tokens`). Dashboard dùng Cookie `HttpOnly` (`auth_sessions`) + token `X-CSRF-Token` và kiểm tra quyền sở hữu `authorize_child()`. | Đã kiểm chứng qua `tests/test_security.py` và `tests/test_isolation_and_regressions.py` (`109/109` pytest pass). |
| **T2** | **S — Spoofing** | Kẻ tấn công trong mạng LAN dựng máy chủ giả mạo (MITM HTTPS/WSS) bằng chứng chỉ tự ký khác | Kết nối LAN Wi-Fi giữa Windows Agent và MacBook Server | Triển khai **Certificate Pinning**: `agent_config.json` lưu `cert_sha256` của chứng chỉ server; mọi request HTTPS và `PinnedWebSocketConnection` đều đối chiếu đúng vân tay SHA-256 DER của peer trước khi tin cậy (`agent/transport.py`). Khởi chạy ngoài `localhost` bắt buộc bật HTTPS. | Đã kiểm chứng thực tế trên mô hình MacBook HTTPS ↔ Laptop Windows; sai vân tay hoặc thiếu HTTPS bị từ chối kết nối. |
| **T3** | **T — Tampering** | Trẻ chỉnh lùi đồng hồ Windows (3 giờ) hoặc sửa đổi cache cục bộ để gian lận hạn mức | Đồng hồ hệ thống Windows, `%ProgramData%\OGKAgent\agent_cache.db` | Đếm giờ bằng `time.monotonic()`; `ScreenTimeTracker.check_clock_tamper()` phát hiện lệch lùi `> 60s` và `check_server_time()` đối chiếu `server_epoch` (ngưỡng `120s`) để sinh sự kiện `clock_tamper`. Thư mục `%ProgramData%\OGKAgent` khóa ACL (`icacls`) chặn đọc/ghi từ tài khoản thường; token/khóa trong SQLite mã hóa bằng **Windows DPAPI** (`CryptProtectData`). | Đã test thật trên Windows 11: `Set-Date -3h` giữ nguyên `used_seconds` và ghi nhận `"Phát hiện chỉnh đồng hồ hệ thống"`. **Giới hạn đã ghi nhận:** Windows cho phép Standard User đổi Múi giờ (`UTC+7 → UTC+6`), không đổi UTC epoch nên `used_seconds` vẫn đúng nhưng làm lệch giờ địa phương hiển thị/lịch khung giờ nếu chưa khóa `SeTimeZonePrivilege`. |
| **T4** | **T — Tampering** | Trẻ đổi tên tệp thực thi bị cấm (vd `ping.exe` / app cấm → `game.exe`) hoặc phát lại chính sách cũ (`policy` rollback) | Bộ lọc tiến trình theo tên file; phản hồi `/agent/policy` | `ProcessBlocker` kiểm tra mã băm nhị phân **SHA-256** (kèm kích thước tệp, có danh sách ngoại lệ `allowed_apps`). Chính sách tải về phải có chữ ký **HMAC-SHA256** theo khóa `policy_key` riêng từng thiết bị, kiểm tra đơn điệu `version` và `data_generation` chống phát lại. | Đã kiểm chứng thực nghiệm: đổi tên `ping_goc.exe` → `game.exe` bị tắt sau **`0.567s`** (`exit_code=15`), ghi nhận `blocked_app`. |
| **T5** | **R — Repudiation** | Phụ huynh hoặc trẻ phủ nhận việc đổi chính sách, khóa máy, xóa dữ liệu hoặc vi phạm thời gian | Lịch sử thao tác trên Dashboard và đồng bộ sự kiện offline | Server ghi bảng `audit_logs` bất biến cho các hành động nhạy cảm (chính sách, PIN, khóa/mở khóa, `clock_tamper`, `data_purged`) kèm `actor_role`, `client_ip`, `old_value`/`new_value`. Trẻ xem được nhật ký liên quan của mình. Sự kiện Agent dùng `idempotency_key` duy nhất. | Đã kiểm chứng qua `tests/test_security.py` và đối chiếu `audit_logs` thực tế khi test `clock_tamper`. |
| **T6** | **I — Information Disclosure** | Lộ dữ liệu nhạy cảm nếu đánh cắp được `ogk_system.db`, hoặc lộ nội dung tìm kiếm / màn hình riêng tư | CSDL SQLite trên server, bảng `access_history_logs`, `monitoring_sessions`, lưu lượng LAN | Mã hóa `Child.name`, `Policy.child_name`, `Device.policy_key` bằng **`AES-256-GCM`** (`EncryptedString`). Che truy vấn tìm kiếm trong `access_history_logs` về `"google.com"` tại cả `child.js` và `child_portal.py`. Chia sẻ màn hình chỉ chạy khi trẻ bấm Đồng ý và không lưu khung hình vào DB. | Đã kiểm chứng bằng code review và test hồi quy trong `tests/test_isolation_and_regressions.py`. |
| **T7** | **D — Denial of Service** | Trẻ tự dừng dịch vụ bảo vệ (`sc stop OGKChildAgent`, `taskkill`) hoặc ngắt kết nối mạng để vô hiệu hóa kiểm soát | Windows Service Control Manager, kết nối Wi-Fi/Server gián đoạn | Service chạy dưới **`LocalSystem`**, DACL chỉ cấp quyền dừng `WP` cho `SY` và `BA`; `sc qfailure` cấu hình tự khởi động lại sau `5000 ms`; khi mất mạng/server, `TimeEnforcer` tiếp tục đếm giờ và khóa phiên từ cache cục bộ (`OFFLINE_POLICY_MAX_DAYS=7`, `fail_closed`); `Auth` áp dụng rate-limit `20 req/min/IP` và khóa `15` phút sau `5` lần sai. | Đã đo thực tế trên máy thật: `sc stop` dưới `OGKChild` trả `Access is denied`; `taskkill` dịch vụ tự khôi phục trung bình **`8.75s`**; mất Wi-Fi vẫn đếm giờ và tự nối lại trong **`2,5–3s`**. |
| **T8** | **D — Denial of Service** | Lỗi cấu hình DNS/Firewall sót lại sau khi tắt/khởi động lại máy làm mất hoàn toàn kết nối mạng khi đăng nhập tài khoản `admin` | Hệ thống chuyển hướng DNS `127.0.0.1:53` và Firewall port 53/853 khi Windows tắt máy đột ngột | Triển khai 3 lớp tự phục hồi trong [main_service.py](file:///c:/Users/admin/Downloads/QUAN-LY-DIEN-THOAI-main/QUAN-LY-DIEN-THOAI-main/agent/main_service.py): (1) `SvcShutdown()` chấp nhận `SERVICE_ACCEPT_SHUTDOWN` để khôi phục DNS/Firewall trước khi tắt Windows; (2) `_cleanup_stale_dns_protection()` chạy lúc Service khởi động; (3) `_step()` dọn nốt `original_dns.json` nếu đang ở phiên không phải trẻ. | Đã phát hiện khi test thực tế lúc reboot vào thẳng `admin`, đã sửa và kiểm chứng qua `test_stale_dns_and_firewall_restored_on_boot_into_admin`. |
| **T9** | **E — Elevation of Privilege** | Trẻ lợi dụng Named Pipe `\\.\pipe\OGKAgentUI` hoặc chạy giả lập `ogk_tray.exe` để đánh lừa Service `LocalSystem` (mở khóa / đọc trạng thái trái phép) | Cầu nối IPC giữa phiên người dùng (`Session > 0`) và Service (`Session 0`) | Pipe `\\.\pipe\OGKAgentUI` dùng cờ `PIPE_REJECT_REMOTE_CLIENTS`, SDDL `D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)`, và gọi `ImpersonateNamedPipeClient` để kiểm tra **SID thực của token gọi pipe phải khớp đúng `OGKChild` VÀ nằm tại Active Console Session (`session != 0`)**. `ogk_tray.exe` kiểm tra SID và khóa mutex `Local\OGKTraySingleInstance`. | Đã kiểm chứng qua `tests/test_windows_lock.py` (`13/13` pass) và kiểm tra thực tế trên phiên `admin` vs `OGKChild`. |
| **T10** | **E / Bypass — Vượt rào mạng** | Trẻ đổi DNS Windows thủ công, bật DoH trên trình duyệt, dùng VPN/Proxy hoặc gõ thẳng địa chỉ IP để vượt bộ lọc DNS Proxy | Cài đặt card mạng Windows, Chrome/Edge Secure DNS, kết nối trực tiếp IP | `OGKChild` là Standard User nên bị UAC chặn đổi DNS trong `ncpa.cpl`. Agent tắt DoH trình duyệt qua chính sách (`configure_browser_doh_policies(disable=True)`), chặn DoH canary (`use-application-dns.net`, `mask.icloud.com` → `NXDOMAIN`), chặn cổng DoT `853` qua Firewall và danh sách domain VPN/DoH. | Đã thử thực tế trên `OGKChild`: `ncpa.cpl` đòi Admin; Chrome khóa *Use secure DNS*. **Giới hạn đã kiểm chứng:** Truy cập thẳng bằng IP (vd `http://1.1.1.1`) vẫn vào được do DNS Proxy chỉ chặn ở tầng phân giải tên miền. |

---

## 3. Checklist OWASP ASVS (Đối chiếu Kỹ thuật Thực tế)

| Nhóm ASVS | Yêu cầu kiểm soát | Biện pháp hiện có trong OGK | Tình trạng |
| :--- | :--- | :--- | :---: |
| **V2.1 / V2.4** | Mật khẩu tối thiểu mạnh, lưu bằng hàm băm kháng GPU (`Argon2id`) | `PASSWORD_MIN_LENGTH = 10`; mật khẩu phụ huynh và PIN trẻ băm bằng `argon2-cffi` (`PasswordHasher()` — `Argon2id`) trong `server/app/security.py`. | ✅ Đạt |
| **V2.2** | Chống brute-force đăng nhập / nhập PIN | Rate limit `20` lần/phút/IP (`LOGIN_RATE_PER_MINUTE`) và khóa tài khoản/PIN `15` phút sau `5` lần sai (`MAX_FAILED_LOGINS`). | ✅ Đạt |
| **V3.2 / V3.3** | Token phiên sinh ngẫu nhiên an toàn, hủy được phía server khi đăng xuất | Cookie `HttpOnly` lưu JWT/session hash trong bảng `auth_sessions` có cột `revoked_at` và `expires_at`; Refresh JWT Agent lưu `jti` trong `revoked_tokens`. | ✅ Đạt |
| **V4.1 / V4.2** | Kiểm soát truy cập theo vai trò (`Parent` vs `Child` vs `Device`) và cô lập tài nguyên (IDOR) | Tách riêng `require_parent`, `require_child`, `require_device`; mọi truy vấn theo `child_id` đi qua `authorize_child(db, principal, child_id)`. | ✅ Đạt |
| **V4.3** | CSRF cho các thao tác ghi trên trình duyệt | Cookie phiên đi kèm token CSRF kiểm tra qua header `X-CSRF-Token` trong `deps.py` và wrapper `fetch` phía frontend. | ✅ Đạt |
| **V5.1 / V5.3** | Xác thực đầu vào & chống SQLi / XSS | Pydantic schema giới hạn kiểu, biên (`ge`, `le`, `max_length`), chuẩn hóa tên miền (`normalize_domain_list`); SQLAlchemy ORM tham số hóa truy vấn; `innerText`/`textContent` và chuẩn hóa HTML phía giao diện. | ✅ Đạt |
| **V6.2 / V6.4** | Bảo vệ dữ liệu nhạy cảm khi lưu trữ (At-Rest Encryption & Secret Management) | Khóa bí mật sinh ngẫu nhiên trong `ogk_secrets.json` (`0600`), không hardcode; cột nhạy cảm dùng `AES-256-GCM`; cache Agent dùng Windows **DPAPI** (`CryptProtectData`). | ✅ Đạt |
| **V7.1 / V7.4** | Không lộ thông tin nhạy cảm trong log / lỗi & kiểm toán bảo mật | Che từ khóa tìm kiếm về `"google.com"`; không ghi token/password vào log; ghi `AuditLog` mọi thay đổi chính sách/khóa/xóa dữ liệu. | ✅ Đạt |
| **V9.1 / V9.2** | Bảo mật kênh truyền (TLS & xác thực chứng chỉ server) | Bắt buộc HTTPS khi `OGK_HOST` khác `localhost`; Agent ghim chứng chỉ server qua `CERT_SHA256` cho cả REST và WSS (`PinnedWebSocketConnection`). | ✅ Đạt |
| **V14.2 / V1.1** | Tách biệt đặc quyền & toàn vẹn gói phát hành | Service chạy `LocalSystem`, UI khay chạy trong phiên `OGKChild` (Standard User), giao tiếp qua Named Pipe kiểm tra impersonated SID; gói phát hành có `SHA256SUMS.txt`. | ✅ Đạt |
