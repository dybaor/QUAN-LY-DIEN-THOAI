# HƯỚNG DẪN SETUP & KỊCH BẢN TEST / QUAY DEMO ĐẦY ĐỦ (MÔ HÌNH 3 THIẾT BỊ)

Tài liệu này hướng dẫn từng bước triển khai và kiểm thử toàn diện hệ thống **Người Bạn Đồng Hành (OGK)** theo đúng nhánh mới nhất **`0312`** với bộ 3 thiết bị:
- **MacBook:** Chạy **OGK-Server (HTTPS)** xuyên suốt và hỗ trợ quay/theo dõi Dashboard.
- **Điện thoại (iOS / Android):** Đóng vai **Phụ huynh** điều khiển từ xa qua Wi-Fi LAN.
- **Máy Windows (`OGKChild`):** Đóng vai **Máy của trẻ** (Windows Service + Bảng giờ OGK góc trên phải + Tray UI + DNS Proxy + Cổng học tập `/child`).

> **Nguyên tắc chung:** Cả 3 thiết bị phải kết nối **cùng 1 mạng Wi-Fi LAN**. Toàn bộ thao tác cài đặt dưới đây sử dụng gói phát hành trong `dist_package/` và mã nguồn ở nhánh `0312`.

---

## PHẦN 1: SETUP TỪNG THIẾT BỊ

### 1.1. Trên MacBook — Bật OGK-Server HTTPS
1. Tải mã nguồn nhánh `0312` từ GitHub:
   ```bash
   cd ~/Downloads
   git clone -b 0312 https://github.com/dybaor/QUAN-LY-DIEN-THOAI.git OGK-0312
   cd OGK-0312
   ```
   *(Nếu tải file ZIP nhánh `0312` từ GitHub, giải nén rồi `cd` vào thư mục vừa giải nén.)*

2. Chạy launcher một lần để tự tạo `.venv` và cài thư viện backend *(yêu cầu Python 3.11+ — nếu MacBook đang dùng Python 3.9 mặc định và báo không tìm thấy `uvicorn>=0.46.0`, chạy `brew install python@3.12` hoặc cài Python 3.12 từ `python.org`, xóa `.venv` bằng `rm -rf .venv` rồi chạy lại)*:
   ```bash
   chmod +x Start_App.command
   ./Start_App.command --server-only
   ```
   Chờ đến khi Terminal báo `Đã sẵn sàng tại http://127.0.0.1:8000` thì nhấn **`Ctrl + C`** để dừng tạm, chuyển sang chế độ HTTPS LAN.

3. Tạo CA nội bộ & chứng chỉ TLS khớp với IP Wi-Fi của MacBook (tương thích mọi phiên bản LibreSSL/OpenSSL trên macOS):
   ```bash
   MAC_IP=$(ipconfig getifaddr en0 || ipconfig getifaddr en1)
   echo "IP MacBook: $MAC_IP"
   mkdir -p ~/ogk-tls && cd ~/ogk-tls

   cat > ca.cnf <<EOF
   [req]
   prompt = no
   distinguished_name = dn
   [dn]
   CN = OGK LAN CA
   [v3_ca]
   basicConstraints = critical,CA:TRUE
   keyUsage = critical,keyCertSign,cRLSign
   EOF

   cat > srv.cnf <<EOF
   [v3_srv]
   subjectAltName = IP:$MAC_IP
   basicConstraints = critical,CA:FALSE
   extendedKeyUsage = serverAuth
   EOF

   openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 365 -keyout ca-key.pem -out ca.pem -config ca.cnf -extensions v3_ca
   openssl req -new -newkey rsa:2048 -nodes -keyout server-key.pem -out server.csr -subj "/CN=$MAC_IP"
   openssl x509 -req -in server.csr -CA ca.pem -CAkey ca-key.pem -CAcreateserial -out server.pem -days 90 -sha256 -extfile srv.cnf -extensions v3_srv
   openssl x509 -in ca.pem -outform DER -out ogk-ca.cer

   echo "=== VAN TAY SHA-256 (64 ky tu hex) ==="
   openssl x509 -in server.pem -noout -fingerprint -sha256 | cut -d= -f2 | tr -d ':'
   ```
   > **Lưu lại 2 thứ từ bước này:**
   > 1. Địa chỉ Server: `https://<IP-MacBook>:8000` (ví dụ `https://192.168.1.15:8000`).
   > 2. Chuỗi vân tay **64 ký tự hex** vừa in ra.
   > 3. File công khai `~/ogk-tls/ogk-ca.cer` (chỉ copy file này sang Điện thoại và Windows, giữ nguyên `ca-key.pem` & `server-key.pem` trên MacBook).

4. Khởi động OGK-Server HTTPS:
   ```bash
   cd ~/Downloads/OGK-0312
   OGK_HOST="$MAC_IP" OGK_PORT=8000 OGK_SSL_CERTFILE=~/ogk-tls/server.pem OGK_SSL_KEYFILE=~/ogk-tls/server-key.pem .venv/bin/python server/run_server.py
   ```
   Giữ nguyên cửa sổ Terminal này chạy suốt quá trình test.
   - Nếu macOS hỏi quyền mạng / Firewall, bấm **Allow**.

---

### 1.2. Trên Điện thoại — Cấu hình Dashboard Phụ huynh
1. Gửi file `ogk-ca.cer` từ MacBook sang Điện thoại (dùng AirDrop với iPhone rất nhanh).
2. Cài & bật tin cậy chứng chỉ CA:
   - **iPhone/iPad:** Mở tệp `ogk-ca.cer` → *Cài đặt → Đã tải về hồ sơ → Cài đặt* → sau đó vào *Cài đặt → Cài đặt chung → Giới thiệu → Cài đặt tin cậy chứng chỉ* và **Bật tin cậy toàn phần** cho `OGK LAN CA`.
   - **Android:** Vào *Cài đặt → Bảo mật / Mã hóa & thông tin đăng nhập → Cài đặt chứng chỉ → Chứng chỉ CA* → chọn `ogk-ca.cer`.
3. Mở trình duyệt trên Điện thoại, truy cập **`https://<IP-MacBook>:8000/`**.
4. Tại màn hình khởi tạo lần đầu:
   - Tạo **tài khoản phụ huynh** (mật khẩu ≥ 10 ký tự).
   - Tạo **hồ sơ trẻ đầu tiên** (tên bé, tuổi `6-11`, mã PIN mở khóa 4–6 chữ số).
5. Vào mục **Thiết bị của trẻ → Tạo mã ghép đôi** → giữ lấy **mã 8 ký tự** (có hiệu lực 10 phút).

---

### 1.3. Trên Máy Windows — Cài Agent cho tài khoản `OGKChild`

#### Bước A: Đảm bảo máy sạch bản cũ (nếu trước đây từng cài OGK)
Mở **PowerShell bằng quyền Administrator** ở tài khoản `admin` và kiểm tra/dọn nếu cần:
```powershell
sc.exe stop OGKChildAgent 2>$null
sc.exe delete OGKChildAgent 2>$null
Get-Process ogk_tray, agent_service, dns_proxy -ErrorAction SilentlyContinue | Stop-Process -Force
Remove-ItemProperty -Path "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run" -Name OGKTray -ErrorAction SilentlyContinue
Remove-Item -LiteralPath "$env:ProgramFiles\OGKAgent" -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath "$env:ProgramData\OGKAgent" -Recurse -Force -ErrorAction SilentlyContinue
```

#### Bước B: Cài chứng chỉ `ogk-ca.cer` trên Windows
1. Chép file `ogk-ca.cer` từ MacBook sang máy Windows.
2. Nhấp đúp `ogk-ca.cer` → **Install Certificate...** → chọn **Local Machine** → **Place all certificates in the following store** → Browse → **Trusted Root Certification Authorities** → **Next → Finish**.
   *(Bước này giúp Chrome/Edge trong máy trẻ truy cập `https://<IP-MacBook>:8000/child` không bị chặn WebSocket `wss://` và Share Screen).*

#### Bước C: Cài OGK Agent Service bằng gói `dist_package`
1. Kiểm tra máy đã có tài khoản Windows chuẩn (Standard User) tên **`OGKChild`** (không thuộc nhóm Administrators).
2. Vào thư mục `dist_package/` (từ nhánh `0312`), chuột phải **`install_service.bat`** → **Run as administrator**.
3. Nhập lần lượt 4 thông tin khi bộ cài hỏi:
   - **OGK server URL:** `https://<IP-MacBook>:8000`
   - **Server certificate SHA-256 fingerprint:** dán chuỗi 64 ký tự hex ở mục 1.1
   - **Local Windows account of the child:** `OGKChild`
   - **One-time pairing code:** mã 8 ký tự vừa tạo trên Điện thoại
4. Sau khi báo `OGK Agent is running...`:
   - Kiểm tra nhanh bằng PowerShell Admin: `sc.exe query OGKChildAgent` phải trả **`STATE : 4 RUNNING`**.
   - Bấm **`Win + L`** → đăng nhập vào tài khoản **`OGKChild`**.
   - Ngay khi vào desktop `OGKChild`:
     - Góc trên bên phải hiện **Bảng giờ OGK** (nền sáng).
     - Khay hệ thống (góc dưới phải) có biểu tượng **OGK**.
     - Trên Điện thoại thấy thiết bị báo **Agent trực tuyến**.
5. *(Khuyên làm nếu muốn demo quay Cổng học tập trên trình duyệt):*
   - Trên Điện thoại, bấm **Mở Cổng học tập trên thiết bị khác** / tạo **mã ghép đôi Cổng học tập** 8 ký tự mới.
   - Trên máy Windows (`OGKChild`), mở Chrome vào **`https://<IP-MacBook>:8000/child`** và nhập mã ghép đôi đó.

---

## PHẦN 2: KỊCH BẢN TEST & QUAY DEMO ĐẦY ĐỦ (12 CA KIỂM THỬ)

> **Mẹo quay video demo (5–7 phút):**
> - Quay màn hình máy Windows bằng OBS (hoặc dùng camera Điện thoại/MacBook quay màn hình laptop ở các cảnh khóa máy/reboot).
> - Quay màn hình Điện thoại (lưu lại thao tác của phụ huynh) rồi ghép Picture-in-Picture hoặc chia đôi 2 khung Trái (Windows trẻ) – Phải (Điện thoại phụ huynh).

### Ca 1 — Minh bạch & Bảng giờ OGK (kiểu quán net) + Chống chạy ẩn (`F5-6`)
- **Thao tác:**
  1. Ở desktop `OGKChild`, quan sát **Bảng giờ OGK** nền sáng góc trên phải: kiểm tra tên hồ sơ, đồng hồ đếm ngược, thanh tiến độ `Đã dùng / Hạn mức`, dòng `Lịch`, trạng thái `● Đã kết nối máy chủ`.
  2. Bấm nút **`—`** để thu gọn thành thanh mini pill `[OGK · xx:xx · +15p · ⤢]`, sau đó bấm **`⤢`** để mở lại.
  3. Di chuột vào biểu tượng khay hệ thống OGK → thấy tooltip hiển thị thời gian còn lại.
  4. *(Test F5-6 nếu cần đo cho báo cáo):* Ở phiên `admin` khác, tắt `ogk_tray.exe` quá **120 giây** (`UI_MISSING_LIMIT_SEC`) → trên Điện thoại phụ huynh nhận thông báo Agent tạm dừng giám sát do mất giao diện khay (chứng minh không chạy ẩn lén). Mở lại khay/đăng nhập lại `OGKChild` để tiếp tục.

### Ca 2 — Ghép đôi & Đồng bộ chính sách tức thời < 5 giây (`F4`)
- **Thao tác:** Trên Điện thoại, đổi hạn mức ngày thường từ `120` phút thành `90` phút → bấm **Lưu**.
- **Kết quả mong đợi:** Trong vòng **< 5 giây** (qua WebSocket), **Bảng giờ OGK** và `/child` trên Windows tự cập nhật hạn mức mới là `90 phút` mà không cần khởi động lại máy.

### Ca 3 — Chặn ứng dụng theo mã băm SHA-256 & `allowed_apps` ưu tiên (`F2-1`, `F2-2`)
- **Thao tác:**
  1. Trên máy Windows, tính SHA-256 của `notepad.exe`:
     ```cmd
     certutil -hashfile C:\Windows\System32\notepad.exe SHA256
     ```
  2. Trên Điện thoại, vào mục **Ứng dụng & Web**, thêm `notepad.exe` kèm chuỗi SHA-256 vừa lấy vào **Danh sách chặn** → Lưu.
  3. Thử mở Notepad trong `OGKChild`. Sau đó copy `C:\Windows\System32\notepad.exe` ra Desktop đổi tên thành **`game.exe`** (hoặc `winword.exe`) rồi mở lại.
  4. Thêm tiếp chính app đó (hoặc app khác như `calc.exe`) vào **Danh sách luôn cho phép (`allowed_apps`)** → Lưu → mở lại.
- **Kết quả mong đợi:**
  - Cả `notepad.exe` lẫn bản đã đổi tên `game.exe` đều bị kết thúc ngay lập tức (không qua mặt được SHA-256).
  - **Không chặn im lặng:** Khay hệ thống bật thông báo và **Bảng giờ OGK** hiện dòng đỏ lý do đóng ứng dụng; `/child` ghi sự kiện `blocked_app`.
  - Khi đưa vào `allowed_apps`, ứng dụng mở bình thường (quyền cho phép luôn thắng quyền chặn).

### Ca 4 — Lọc Website bằng DNS Proxy 2 lớp, SafeSearch & Ngoại lệ (`F2-3`, `F2-4`, `M1`)
- **Chuẩn bị test DNS chuẩn:** Trên Điện thoại bật danh mục chặn (`inappropriate`, `social_media`), bật **SafeSearch**, thêm 1 tên miền thử nghiệm vào `blocked_domains` (ví dụ `example.org`) và 1 tên miền vào `allowed_domains` (ví dụ `facebook.com` hoặc giữ nguyên danh mục chặn, chọn tên miền trong `blocklist.json` ở nhóm giáo dục/giải trí để thử ngoại lệ). *(Tuyệt đối dùng tên miền an toàn / tên miền mô phỏng trong `dns_proxy/blocklist.json` theo quy định đồ án).*
- **Thao tác trên máy Windows (`OGKChild`):**
  1. Mở Command Prompt thử:
     ```cmd
     nslookup -type=A www.google.com
     nslookup -type=A www.youtube.com
     nslookup example.org
     nslookup khanacademy.org
     ```
  2. Mở Chrome truy cập `khanacademy.org` (giáo dục) và truy cập tên miền nằm trong danh mục chặn (ví dụ `tiktok.com` nếu đang chặn `social_media`, hoặc `casino-sample-test.com` trong `inappropriate`) và một tên miền đã thêm vào `allowed_domains`.
  3. Mở Wireshark trên Windows (bắt interface Loopback `127.0.0.1` filter `dns`) để lấy ảnh chụp gói tin cho mục **M1** của báo cáo!
- **Kết quả mong đợi:**
  - `www.google.com` trả về `forcesafesearch.google.com` (`216.239.38.120`); `www.youtube.com` trả về `restrict.youtube.com` (`216.239.38.119`).
  - Tên miền thuộc danh mục/blocklist trả `NXDOMAIN` (trình duyệt không vào được) kèm thông báo lý do trên **Tray + Bảng giờ OGK**, chỉ ghi **SLD** (`tiktok.com`, không ghi URL đầy đủ) về Dashboard.
  - `khanacademy.org` (20+ trang giáo dục) và tên miền trong `allowed_domains` truy cập bình thường (0 dương tính giả).

### Ca 5 — Kiểm thử chống vượt rào trên Windows (`M3`)
Thực hiện từng kỹ thuật trong phiên `OGKChild` (Standard User) để ghi kết quả cho mục **M3**:
1. **Đổi DNS thủ công sang `8.8.8.8`:** Vào Settings mạng / `ncpa.cpl` → tài khoản Standard User bị hỏi UAC Admin không đổi được (hoặc nếu Admin đổi thử khi Agent đang chạy → sau chu kỳ watchdog `DNS Watchdog`, Agent tự kéo về lại `127.0.0.1` + Firewall rule chặn port `53` trực tiếp).
2. **Bật DNS-over-HTTPS (DoH) trên Chrome/Edge:** Kiểm tra `edge://policy` hoặc `chrome://policy` thấy `DnsOverHttpsMode = off`; Firewall chặn port `853` (DoT) và IP resolver DoH công cộng (`1.1.1.1`, `8.8.8.8`, `9.9.9.9`).
3. **Thử `taskkill /f /im agent_service.exe` hoặc `sc stop OGKChildAgent` dưới user `OGKChild`:** Bị từ chối (`Access is denied`).
4. **Thử mở `C:\ProgramData\OGKAgent\agent_cache.db` dưới user `OGKChild`:** Bị chặn quyền ACL (`Access is denied`).

### Ca 6 — Xin thêm 15 phút từ máy trẻ & Duyệt từ Điện thoại (`F1`, `F4`)
- **Thao tác:**
  1. Trên **Bảng giờ OGK** góc trên phải của Windows, bấm nút **`+ Xin thêm 15p`** → thấy nút chuyển thành `✓ Đã gửi (30s)` (khóa spam).
  2. Trên **Điện thoại**, mở mục **Duyệt xin thêm giờ** → bấm **Đồng ý (+15 phút)**.
- **Kết quả mong đợi:** Thời gian còn lại trên Bảng giờ OGK và `/child` tăng thêm 15 phút trong vòng vài giây.

### Ca 7 — Hạn mức ngày, Cảnh báo 10/5/1 phút & Ân hạn 60 giây lưu bài (`F1-1`, `F1-4`)
- **Thao tác:**
  1. Trên Điện thoại, đặt hạn mức hôm nay bằng `(đã dùng + 2 phút)` (ví dụ đã dùng 1 phút → đặt hạn mức `3 phút`) để demo nhanh.
  2. Quan sát cảnh báo **còn 1 phút** → khi chạm `00:00`, **Bảng giờ OGK** (nếu đang thu gọn sẽ tự bung ra) chuyển sang khung đỏ **`HẾT GIỜ · LƯU BÀI NGAY`** đếm ngược từ **`00:60`** xuống **`00:00`**.
  3. Hết 60 giây ân hạn, Windows tự động khóa màn hình (**Lock Screen**).
  4. *(Mở lại để test tiếp):* Trên Điện thoại bấm **Cộng thêm 15 phút** (hoặc **Mở khóa**) → đăng nhập lại vào `OGKChild`.

### Ca 8 — Lịch tuần `7×48` & Khóa ngoài khung giờ (`F1-2`)
- **Thao tác:**
  1. Trên Điện thoại, vào **Thời gian biểu**, đặt **khung 30 phút hiện tại** thành **Giờ nghỉ** (màu xám/dấu `−`) → bấm **Lưu lịch**.
- **Kết quả mong đợi:** Trong vòng **≤ 5 giây**, phiên Windows `OGKChild` bị khóa ngay lập tức (không chờ ân hạn 60s), `/child` hiển thị màn hình khóa giờ nghỉ; trên **Bảng giờ OGK** hiển thị `Lịch: Giờ nghỉ đến ...`. Sau đó đổi lại ô đó thành **Cho phép** (`✓`) để mở lại máy.

### Ca 9 — Lệnh khẩn "Khóa ngay" & Chế độ "Tạm nghỉ 2 giờ" (`F4`)
- **Thao tác:**
  1. Trên Điện thoại, bấm **⚙ Quản lý & Điều khiển → Khóa ngay phiên Windows** → bấm đồng hồ đo từ lúc nhấn tới khi Windows hiện Lock Screen (yêu cầu **< 5 giây**).
  2. Đăng nhập lại sau khi bấm **Mở khóa**, thử bấm **⏸ Tạm nghỉ 2 giờ** → quan sát **Bảng giờ OGK** chuyển sang badge xanh dương **`Tạm nghỉ`** và đồng hồ không bị trừ phút nào trong lúc sử dụng; sau đó tắt chế độ tạm nghỉ.

### Ca 10 — Chống chỉnh lùi đồng hồ (`F1-5`, `M6`)
- **Thao tác:**
  1. Với quyền `OGKChild` (Standard User), thử đổi giờ hệ thống → Windows chặn không cho đổi.
  2. Nếu thử test bằng quyền Admin lùi đồng hồ Windows lại **3 giờ** trong lúc Agent đang chạy → kiểm tra:
     - Quota trên **Bảng giờ OGK** **không tăng thêm** (vì `ScreenTimeTracker` dùng `time.monotonic()`).
     - Trên Dashboard phụ huynh & AuditLog ghi nhận sự kiện vi phạm **`clock_tamper`** (*Phát hiện chỉnh đồng hồ hệ thống*). Nhớ chỉnh lại đúng giờ hiện tại sau khi test!

### Ca 11 — Minh bạch với trẻ, Chat 2 chiều & Share Screen toàn màn hình (`F3`, `NT5`)
- **Thao tác trên `/child` (Chrome trong Windows `OGKChild`):**
  1. Bấm **`📋 Hôm nay em đã dùng gì`**: kiểm tra thẻ sáng hiển thị đúng số phút `Đã dùng / Hạn mức / Còn lại`, thanh tiến độ, danh sách ứng dụng và trang web đã truy cập/bị chặn.
  2. Bấm **`📜 Ba mẹ đã thay đổi gì`**: kiểm tra timeline hiển thị rõ mọi thao tác vừa test ở trên (cộng giờ, đổi chính sách, yêu cầu xem màn hình, khóa máy...) kèm thời gian và người thực hiện.
  3. Gửi tin nhắn chat từ `/child` ↔ Điện thoại phụ huynh.
  4. Trên Điện thoại, bấm **Yêu cầu xem màn hình** → trên Windows trẻ hiện hộp thoại xin phép → trẻ bấm **✓ Đồng ý chia sẻ** → Chrome mở hộp thoại chọn **Toàn màn hình** → trên Điện thoại phụ huynh thấy trực tiếp toàn bộ màn hình desktop Windows theo thời gian thực → trẻ bấm **Dừng chia sẻ** để chứng minh quyền chủ động của trẻ.

### Ca 12 — Khả năng chịu lỗi (M5), Đo hiệu năng (M4), Xuất báo cáo & Gỡ cài đặt (`F3-4`, `F4-MR1`)
1. **Mất mạng & Đồng bộ bù không đếm trùng (M5):**
   - Ngắt Wi-Fi trên máy Windows trong 2–3 phút, vẫn dùng máy + mở web bị chặn (thấy DNS Proxy & Agent vẫn hoạt động từ cache; Bảng giờ OGK báo `Ngoại tuyến`).
   - Bật lại Wi-Fi → sau tối đa 60s Heartbeat, sự kiện tự đồng bộ bù lên Dashboard phụ huynh mà **không bị đếm trùng** (`idempotency_key`).
2. **Đo hiệu năng 30 mẫu cho báo cáo (M4):**
   - Có thể chạy script benchmark có sẵn trên Windows để thu 30+ mẫu p50/p95 DNS:
     ```powershell
     python dns_proxy\benchmark_m4.py
     ```
   - Kết hợp Task Manager ghi nhận CPU/RAM của `agent_service.exe` và `ogk_tray.exe` lúc rảnh và lúc mở nhiều tab/app.
3. **Xuất báo cáo & Xóa dữ liệu (F3-4):**
   - Trên Dashboard phụ huynh, bấm **Xuất CSV** để tải file báo cáo tuần `ogk_bao_cao_tre_*.csv` (kiểm tra mở bằng Excel hiển thị chuẩn tiếng Việt).
   - Bấm **Xóa toàn bộ dữ liệu của con tôi** → kiểm tra lịch sử trên Server & Cổng học tập sạch hoàn toàn (kể cả khi Agent đồng bộ lại sau đó không làm sống lại dữ liệu cũ).
4. **Gỡ cài đặt hợp pháp (F4-MR1):**
   - Đăng nhập lại tài khoản `admin` trên Windows, chuột phải **`dist_package\uninstall_service.bat`** → **Run as administrator**.
   - Nhập đúng tài khoản & mật khẩu phụ huynh → xác nhận Service `OGKChildAgent`, key tự khởi động `OGKTray`, Firewall rules, `hosts` và DNS gốc đều được khôi phục sạch sẽ; trên Dashboard ghi nhận sự kiện `agent_uninstalled`.
   - *(Nếu đã lỡ tắt Server trên MacBook trước khi gỡ, dùng khối lệnh PowerShell Admin khôi phục trong mục dọn tay để xóa Service, Firewall và trả DNS về DHCP).*
