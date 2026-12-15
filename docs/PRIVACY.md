# Chính sách Bảo vệ Dữ liệu & Quyền riêng tư — Hệ thống OGK

> **Dự án:** Người Bạn Đồng Hành (OGK — Child Device & Network Protection System)  
> **Căn cứ tham chiếu:** Nghị định 13/2023/NĐ-CP về Bảo vệ dữ liệu cá nhân  
> **Nguyên tắc thiết kế:** *"Công cụ đồng hành minh bạch, không phải phần mềm theo dõi lén"* (Tối thiểu hóa dữ liệu, mã hóa tại chỗ, trẻ được thông báo và có quyền kiểm soát).

---

## Phần 1: Bảng Dữ liệu – Mục đích – Thời hạn – Người xem (Dành cho Phụ huynh & Kiểm định)

Mọi dữ liệu trong hệ thống chỉ lưu tại **máy chủ gia đình/nội bộ (`ogk_system.db`)** và **bộ nhớ đệm khóa ACL của Agent (`%ProgramData%\OGKAgent\agent_cache.db`)** — **không gửi về bất kỳ máy chủ bên thứ ba nào**.

| Nhóm dữ liệu / Bảng | Trường dữ liệu cụ thể | Mục đích sử dụng | Phạm vi & Biện pháp tối thiểu hóa | Thời hạn lưu trữ | Người xem được phép |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Tài khoản Phụ huynh** (`parents`) | `username`, `hashed_password`, `role`, `failed_login_count`, `locked_until` | Xác thực đăng nhập quản trị, chống dò mật khẩu (khóa `15` phút sau `5` lần sai) | Mật khẩu băm bằng **`Argon2id`**; không lưu mật khẩu gốc | Trong suốt vòng đời tài khoản (tới khi xóa/reset hệ thống) | Chỉ máy chủ xác thực; mật khẩu băm không trả ra API |
| **Hồ sơ & Chính sách trẻ** (`children`, `policies`) | `name`/`child_name`, `age`, `lock_password_hash`, `daily_quota_*`, `schedule_matrix`, `blocked_*`, `allowed_*`, `safesearch_enabled`, `data_generation` | Thiết lập hạn mức thời gian, lịch tuần 7×48, danh sách ứng dụng/tên miền chặn và cho phép | Tên trẻ mã hóa tại tầng DB bằng **`AES-256-GCM`** (`EncryptedString`); mã PIN mở khóa băm **`Argon2id`**; chính sách ký **`HMAC-SHA256`** | Trong suốt vòng đời hồ sơ trẻ | Phụ huynh sở hữu trẻ; Trẻ xem thông tin hạn mức/lịch/chính sách của mình trên Cổng học tập (`/child`) và HUD |
| **Thiết bị kết nối** (`devices`, `enrollment_codes`) | `id`, `fingerprint`, `name`, `policy_key`, `ui_present`, `last_seen` | Định danh thiết bị Windows được ghép đôi, xác thực chữ ký chính sách và cảnh báo nếu tắt khay UI | `policy_key` mã hóa **`AES-256-GCM`**; mã ghép đôi 8 ký tự hết hạn sau `10` phút và tự đánh dấu đã dùng (`is_used`) | Tới khi phụ huynh gỡ thiết bị | Phụ huynh sở hữu trẻ |
| **Thời lượng sử dụng theo ngày** (`agent_daily_usage`, `web_daily_usage`) | `child_id`, `day`, `device_id`, `used_seconds` | Theo dõi tổng thời gian dùng thiết bị và Cổng học tập mỗi ngày để thực thi quota | Đo bằng `time.monotonic()`; tự dừng khi khóa màn hình hoặc nhàn rỗi `≥ 300` giây | **90 ngày** (`RETENTION_DAYS = 90`, xóa định kỳ bởi `purge_older_than` hoặc xóa ngay qua `purge-child`) | Phụ huynh sở hữu trẻ; Trẻ xem số phút đã dùng/còn lại trên HUD & Cổng học tập |
| **Sự kiện hoạt động & vi phạm** (`device_events`) | `ts`, `device_id`, `child_id`, `type`, `subject`, `duration_sec`, `policy_id`, `idempotency_key` | Thống kê ứng dụng/tên miền cấp 2, cảnh báo hết giờ, phát hiện `clock_tamper` và hành vi bị chặn | Chỉ lưu **tên tệp `.exe`** hoặc **tên miền cấp 2** (vd `wikipedia.org`, `tiktok.com`); **không** lưu nội dung tìm kiếm hay URL đầy đủ; gộp trùng lặp theo `idempotency_key` | **90 ngày** (hoặc xóa ngay bằng nút Xóa dữ liệu trẻ) | Phụ huynh sở hữu trẻ; Trẻ xem các mốc vi phạm/thông báo liên quan tới mình |
| **Nhật ký truy cập Cổng học tập** (`access_history_logs`) | `child_id`, `device_id`, `ts`, `target_name`, `target_type`, `status` | Ghi nhận trang web/ứng dụng cho phép hoặc bị chặn từ Cổng học tập web | **Che từ khóa tìm kiếm:** Khi `target_type == "Tìm kiếm"`, cả Frontend (`child.js`) và Backend (`child_portal.py`) chuẩn hóa `target_name = "google.com"`, **không** lưu chuỗi tìm kiếm nguyên văn | **90 ngày** (hoặc xóa ngay bằng `purge-child`) | Phụ huynh sở hữu trẻ |
| **Phiên chia sẻ màn hình** (`monitoring_sessions`) | `child_id`, `device_id`, `start_time`, `end_time`, `duration_sec`, `status` | Ghi nhận minh bạch thời điểm bắt đầu/kết thúc và thời lượng phụ huynh xem màn hình của trẻ | **Không lưu khung hình hay video màn hình** vào cơ sở dữ liệu; chỉ chuyển tiếp luồng ảnh tạm thời khi trẻ bấm **Đồng ý** trên trình duyệt | **90 ngày** (chỉ metadata phiên) | Phụ huynh sở hữu trẻ; Trẻ thấy trạng thái chia sẻ và có nút dừng bất kỳ lúc nào |
| **Yêu cầu thêm giờ & điều chỉnh** (`time_requests`, `daily_time_adjustments`) | `requested_minutes`, `reason`, `status`, `granted_minutes`, `minutes` | Xử lý xin thêm giờ từ HUD/khay/Cổng học tập và bù trừ thời gian trong ngày | Giới hạn độ dài chuỗi (`<= 255` ký tự) | **90 ngày** | Phụ huynh sở hữu trẻ và Trẻ gửi yêu cầu |
| **Chat trực tiếp 2 chiều (HUD ↔ Dashboard)** | `message_id`, `sender`, `text`, `timestamp` | Nhắn tin trực tiếp giữa Ba Mẹ và Con trong phiên làm việc | Chuyển tiếp tức thời qua WebSocket, **không lưu vĩnh viễn vào bảng SQLite trên server**; HUD chỉ giữ tối đa `40` tin trong RAM phiên hiện tại | Trong RAM của phiên đang mở (mất khi đóng/tải lại) | Phụ huynh sở hữu trẻ và Trẻ đang mở HUD/Cổng học tập |
| **Nhật ký kiểm toán** (`audit_logs`) | `ts`, `child_id`, `actor_role`, `actor_name`, `client_ip`, `action`, `old_value`, `new_value` | Minh bạch mọi tác động nhạy cảm (đổi chính sách, khóa máy, xóa dữ liệu, `clock_tamper`, đổi PIN) | Ghi rõ ai tác động, khi nào, giá trị trước/sau | **90 ngày** | Phụ huynh sở hữu trẻ; Trẻ xem nhật ký tác động tới tài khoản của mình |
| **Bộ nhớ đệm cục bộ trên máy trẻ** (`%ProgramData%\OGKAgent\agent_cache.db`) | `access_token`, `refresh_token`, `policy_key`, `policy_json`, `data_generation`, `events_queue` | Duy trì bảo vệ khi mất mạng và chống hạ cấp chính sách (anti-rollback) | `access_token`, `refresh_token`, `policy_key` mã hóa bằng **Windows DPAPI** (`CryptProtectData`); thư mục khóa ACL chỉ `SYSTEM`, `Administrators` và `OGKChild` (chỉ đọc với cấu hình cần thiết) | Xóa hàng đợi sau khi đẩy bù thành công hoặc khi nhận `purge_cache` / `data_generation` mới | Chỉ tiến trình dịch vụ `LocalSystem` (`OGKChildAgent`) |

### Những dữ liệu hệ thống CAM KẾT KHÔNG THU THẬP
1. ❌ **Không Keylogger:** Agent chỉ gọi `GetLastInputInfo()` để lấy thời gian nhàn rỗi (`idle_sec`), không đọc ký tự phím hay clipboard.
2. ❌ **Không lưu URL đầy đủ & từ khóa tìm kiếm:** DNS Proxy chỉ xử lý tên miền cấp 2 (`registrable_domain`); Cổng học tập che mọi truy vấn `Tìm kiếm` thành `"google.com"`.
3. ❌ **Không chụp lén hoặc lưu trữ hình ảnh/video màn hình:** Chia sẻ màn hình chỉ chạy qua `getDisplayMedia()` trên trình duyệt khi trẻ chủ động đồng thuận và không ghi ra ổ đĩa hay DB.
4. ❌ **Quyền được xóa (`DELETE /data/purge-child/{child_id}`):** Tăng `data_generation`, xóa sạch 8 bảng lịch sử hoạt động của trẻ trên server và gửi lệnh `purge_cache` xuống Agent để loại bỏ hàng đợi sự kiện cũ.

---

## Phần 2: Phiên bản Dành cho Trẻ Đọc (Minh bạch & Thân thiện)

Chào em! 👋 Trên chiếc máy tính này có cài chương trình **Người Bạn Đồng Hành (OGK)** để hỗ trợ em học tập cân bằng và an toàn hơn khi lên mạng. Dưới đây là mọi điều em có quyền biết:

### 1. Chương trình đang làm những gì trên máy của em?
* ⏰ **Tính giờ sử dụng máy:** Chỉ tính thời gian khi màn hình tài khoản của em đang mở và em đang thao tác. Nếu em rời máy quá **5 phút** hoặc khóa màn hình, đồng hồ sẽ **tự dừng đếm**.
* 🪟 **Bảng đồng hồ công khai:** Em luôn nhìn thấy biểu tượng ở khay hệ thống và **Bảng giờ OGK** ở góc trên bên phải màn hình để biết rõ mình còn bao nhiêu phút, lịch nghỉ ra sao, và có thể nhắn tin thẳng với Ba Mẹ hoặc bấm **Xin thêm 15 phút**.
* ⏳ **Cảnh báo trước khi hết giờ:** Trước khi hết giờ **10 phút, 5 phút và 1 phút**, bảng giờ sẽ nhắc em. Khi hết giờ, em vẫn có **60 giây ân hạn** để lưu bài làm trước khi máy tự khóa.
* 🛡️ **Lọc trang web không phù hợp:** Chặn các trang có nội dung xấu, cờ bạc hoặc ngoài giờ theo quy định của Ba Mẹ, đồng thời tự bật **Tìm kiếm an toàn (SafeSearch)** trên Google, YouTube và Bing.

### 2. Ba Mẹ xem được gì và KHÔNG xem được gì?
* ✅ **Ba Mẹ có thể xem:** Tổng thời gian em dùng máy trong ngày, tên ứng dụng/tên miền trang web chính em đã mở (như `wikipedia.org`, `roblox.com`), hoặc khi có lỗi chỉnh đồng hồ hệ thống.
* 🙈 **Ba Mẹ KHÔNG xem được nội dung riêng tư:**
  * Không đọc được em đang gõ chữ gì, mật khẩu gì hay đang làm bài tập gì.
  * Không lưu các từ khóa em đã gõ tìm kiếm (chỉ ghi chung là đã vào `google.com`).
  * **Chia sẻ màn hình cần sự đồng ý của em:** Máy không tự quay lén màn hình. Chỉ khi Ba Mẹ gửi yêu cầu và em bấm **Đồng ý**, màn hình mới được chia sẻ, và em có thể bấm **Dừng** bất cứ lúc nào.
* 🗑️ **Xóa lịch sử:** Ba Mẹ có thể xóa sạch toàn bộ lịch sử hoạt động trước đó của em bất kỳ lúc nào.
