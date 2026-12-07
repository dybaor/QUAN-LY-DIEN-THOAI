# KỊCH BẢN QUAY DEMO TỪNG BƯỚC (MACBOOK + LAPTOP `OGKChild` + IPHONE)

> **Chuẩn bị trước khi bấm nút Quay:**
> - **MacBook:** Đang chạy Terminal Server HTTPS (`https://192.168.1.189:8000`). *(Không đụng vào cửa sổ này trong lúc quay, hoặc đặt MacBook mở Camera hướng vào màn hình Laptop lúc quay cảnh Khóa màn hình Windows).*
> - **iPhone (Phụ huynh):** Đang mở Safari tại `https://192.168.1.189:8000/`, thấy badge **Agent trực tuyến**.
> - **Laptop Windows (Trẻ — đang đăng nhập user `OGKChild`):** Thấy **Bảng giờ OGK** góc trên phải và icon khay hệ thống. Mở sẵn **Chrome** vào `https://192.168.1.189:8000/child` (đã ghép đôi Cổng học tập).
> - **Bật quay màn hình đồng thời:**
>   - Trên **Laptop (`OGKChild`)**: mở **OBS Studio** (hoặc bấm `Win + Alt + R` dùng Xbox Game Bar) bắt đầu quay màn hình Laptop.
>   - Trên **iPhone**: vuốt mở Trung tâm điều khiển → bấm **Ghi màn hình (Screen Recording)** bắt đầu quay màn hình iPhone.

---

## BƯỚC 1: GIỚI THIỆU TỔNG QUAN & BẢNG GIỜ OGK (0:00 – 0:45)
1. **Trên Laptop (`OGKChild`):**
   - Chỉ chuột vào **Bảng giờ OGK** nền sáng góc trên phải (cho thấy tên hồ sơ, đồng hồ đếm ngược, thanh tiến độ `Đã dùng / Hạn mức`, dòng `Lịch`, trạng thái `● Đã kết nối máy chủ`).
   - Bấm nút **`—`** để thu gọn thành thanh mini pill `[OGK · xx:xx · +15p · ⤢]` → bấm **`⤢`** mở lại.
   - Di chuột xuống **khay hệ thống (góc dưới phải)** vào icon OGK để thấy tooltip minh bạch.
2. **Trên iPhone:**
   - Lướt nhẹ phần đầu Dashboard: cho thấy giao diện Mobile gọn (4 thẻ KPI + vòng tiến độ SVG + `Agent trực tuyến`).

---

## BƯỚC 2: ĐỒNG BỘ CHÍNH SÁCH TỨC THÌ & CHẶN APP THEO SHA-256 (0:45 – 2:00)
1. **Trên Laptop (`OGKChild`):**
   - Mở CMD gõ lệnh lấy mã SHA-256 của Notepad:
     ```cmd
     certutil -hashfile C:\Windows\System32\notepad.exe SHA256
     ```
   - Chép `C:\Windows\System32\notepad.exe` ra Desktop rồi đổi tên thành **`game.exe`**.
2. **Trên iPhone:**
   - Kéo tới mục **Ứng dụng & Web** (hoặc bấm tab **Ứng dụng & Web**) → thêm `notepad.exe` + dán chuỗi SHA-256 vào **Danh sách chặn** → bấm **Lưu**.
3. **Trên Laptop (`OGKChild`):**
   - Thử mở **Notepad** → cửa sổ vừa bật lên đã **bị đóng ngay**, khay hệ thống bật thông báo và **Bảng giờ OGK** hiện lý do chặn.
   - Mở tiếp **`game.exe`** vừa đổi tên ngoài Desktop → **cũng bị đóng ngay lập tức** (chứng minh nhận diện bằng SHA-256, đổi tên không qua mặt được).
4. **Trên iPhone:**
   - Đổi `notepad.exe` sang **Danh sách luôn cho phép (`allowed_apps`)** → Lưu.
5. **Trên Laptop (`OGKChild`):**
   - Mở lại `notepad.exe` → chạy bình thường (ngoại lệ luôn thắng danh sách chặn).

---

## BƯỚC 3: LỌC WEBSITE DNS PROXY, SAFESEARCH & CHỐNG VƯỢT RÀO (2:00 – 3:15)
1. **Trên iPhone:**
   - Trong mục **Ứng dụng & Web**, đảm bảo đang bật **SafeSearch**, bật nhóm chặn (ví dụ `inappropriate`, `social_media`), thêm `example.org` vào **Tên miền bị chặn** → Lưu.
2. **Trên Laptop (`OGKChild`):**
   - Mở **CMD**, gõ lần lượt 3 lệnh:
     ```cmd
     nslookup -type=A www.google.com
     nslookup example.org
     nslookup khanacademy.org
     ```
     *(Cho thấy Google trả IP SafeSearch `216.239.38.120`, `example.org` bị chặn `NXDOMAIN`, `khanacademy.org` giáo dục phân giải bình thường).*
   - Mở **Chrome** truy cập `khanacademy.org` (vào bình thường), rồi truy cập `example.org` hoặc `tiktok.com` (không vào được, kèm thông báo trên Tray + Bảng giờ OGK).
   - Mở **Task Manager** (hoặc gõ `sc stop OGKChildAgent` trong CMD) → cho thấy user `OGKChild` không tắt được Service (`Access is denied`).

---

## BƯỚC 4: XIN THÊM 15 PHÚT & CHẾ ĐỘ TẠM NGHỈ (3:15 – 4:10)
1. **Trên Laptop (`OGKChild`):**
   - Bấm ngay nút **`+ Xin thêm 15p`** trên **Bảng giờ OGK** → nút chuyển thành `✓ Đã gửi (30s)`.
2. **Trên iPhone:**
   - Vào mục **Duyệt xin thêm giờ** → bấm **Đồng ý (+15 phút)**.
   - Quan sát trên Laptop: đồng hồ Bảng giờ OGK tự cộng thêm +15 phút ngay lập tức.
3. **Trên iPhone:**
   - Bấm **Quản lý & Điều khiển ▾** → chọn **`⏸️ Tạm nghỉ giới hạn 2 giờ`**.
   - Quan sát trên Laptop: Bảng giờ OGK đổi badge xanh dương **`Tạm nghỉ`**, `/child` hiện banner tạm nghỉ.
   - Bấm lại **Quản lý & Điều khiển ▾** → chọn **`▶️ Kết thúc tạm nghỉ`**.

---

## BƯỚC 5: ÂN HẠN 60 GIÂY & KHÓA PHIÊN WINDOWS `< 5 GIÂY` (4:10 – 5:20)
> **Lưu ý quay cảnh này:** Lúc Windows chuyển sang màn hình khóa, phần mềm quay trên Laptop sẽ bị ngắt/đen màn hình. **Hãy dùng Camera trên MacBook (hoặc quay từ ngoài)** chĩa thẳng vào màn hình Laptop (và cầm iPhone giơ kế bên hoặc bấm trên iPhone) cho đoạn này!

1. **Test ân hạn 60 giây lưu bài:**
   - Trên **iPhone**, đặt hạn mức hôm nay chỉ còn **1–2 phút** (hoặc dùng nút trừ giờ `-15p` / `-30p` cho về sát `0` phút) → Lưu.
   - Đợi đồng hồ chạm `0`: **Bảng giờ OGK** chuyển khung đỏ **`HẾT GIỜ · LƯU BÀI NGAY`** đếm ngược từ **`00:60`** về **`00:00`** → hết 60 giây Windows tự khóa màn hình (**Lock Screen**).
   - Trên **iPhone**, cộng thêm `15 phút` rồi bấm **Mở khóa cổng học tập** → đăng nhập lại vào `OGKChild` trên Laptop.
2. **Test Khóa ngay `< 5 giây`:**
   - Trên **Laptop (`OGKChild`)**, mở sẵn 1 cửa sổ bình thường.
   - Trên **iPhone**, bấm **Quản lý & Điều khiển ▾** → **`🔒 Khóa ngay phiên Windows`** (vừa bấm vừa đếm 1..2..3) → Laptop lập tức bật màn hình khóa Windows trong `< 5 giây`.
   - Bấm **`🔓 Mở khóa cổng học tập`** trên iPhone rồi đăng nhập lại `OGKChild`.

---

## BƯỚC 6: CỔNG HỌC TẬP `/child`, MINH BẠCH & SHARE SCREEN TOÀN MÀN HÌNH (5:20 – 6:30)
1. **Trên Laptop (`OGKChild`), tại tab Chrome `https://192.168.1.189:8000/child`:**
   - Bấm **`📋 Hôm nay em đã dùng gì`** → lướt cho thấy card tổng quan sáng, số phút đã dùng/còn lại, danh sách ứng dụng & trang web (chỉ lưu tên miền gốc, không lưu full URL) → đóng lại.
   - Bấm **`📜 Ba mẹ đã thay đổi gì`** → cho thấy nhật ký kiểm toán ghi đầy đủ các thao tác vừa nãy (cộng giờ, khóa máy, tạm nghỉ, sửa chính sách...) → đóng lại.
   - Bấm **`💬 Nhắn tin cho Ba Mẹ`** → gửi 1 tin nhắn *"Con làm xong bài rồi ạ!"* và nhận tin trả lời từ iPhone.
2. **Test Share Screen toàn màn hình:**
   - Trên **iPhone**, bấm **Quản lý & Điều khiển ▾** → **`👁️ Yêu cầu xem màn hình`**.
   - Trên **Laptop (`OGKChild`)**, hiện popup xin phép → bấm **`✓ Đồng ý chia sẻ`** → hộp thoại Chrome hiện ra ở tab **Toàn màn hình** → chọn màn hình → bấm **Chia sẻ**.
   - Trên **iPhone**, cho thấy màn hình Laptop đang truyền trực tiếp theo thời gian thực → sau 5 giây trên Laptop bấm **`Dừng chia sẻ`**.

---

## BƯỚC 7: KẾT THÚC & DỌN DẸP SAU KHI QUAY XONG
1. Bấm dừng quay màn hình trên **Laptop**, **iPhone** và **MacBook**.
2. Ghép các đoạn video trong CapCut (trái = Laptop `OGKChild`, phải = iPhone Phụ huynh; đoạn Lock Screen thì chèn clip camera MacBook quay ngoài).
3. Khi cần tắt OGK trên Laptop để làm việc bình thường:
   - Trên Laptop bấm `Win + L` quay về nick **`admin`** → OGK tự tắt Tray & tự nhả DNS/Firewall ngay lập tức!
   - Hoặc chuột phải `dist_package\uninstall_service.bat` → **Run as administrator** để gỡ hẳn khi cần.
