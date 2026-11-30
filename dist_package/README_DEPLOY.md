# Cài đặt và sử dụng OGK trên Windows

**Bắt đầu ở đây nếu bạn mới tải dự án.** Phụ huynh dùng trình duyệt trên điện thoại. Máy Windows của trẻ chạy Agent và biểu tượng khay. Server có thể chạy trên chính máy Windows đó hoặc trên một máy riêng cùng mạng LAN.

## 1. Tải đúng gói và giải nén

- **Từ GitHub:** mở [nhánh Phú-2911](https://github.com/dybaor/QUAN-LY-DIEN-THOAI/tree/Ph%C3%BA-2911), chọn **Code → Download ZIP**, giải nén rồi mở thư mục con `dist_package`.
- **Nếu bạn đã nhận `OGK_Deploy_Package_x64.zip`:** giải nén và mở thư mục chứa trực tiếp `ogk_server.exe`. File ZIP này do `build_release.py` tạo trong `dist` khi đóng gói từ mã nguồn.

Thư mục cần dùng chứa `ogk_server.exe`, `agent_service.exe`, `ogk_tray.exe`, `install_service.bat` và `install_service.ps1`. Giữ nguyên các tệp cùng nhau. Gói Windows 10/11 x64 chạy bằng file thực thi có sẵn và không cần cài Python.

### Chỉ muốn xem giao diện trên cùng một máy

Nhấp đúp `Start_App.bat` **trong bộ đã giải nén**. Dashboard mặc định mở tại `http://127.0.0.1:8000/` và Cổng học tập tại `http://127.0.0.1:8000/child`. Để thử ghép Agent, điều khiển Windows hoặc mở dashboard bằng điện thoại, tiếp tục phần HTTPS bên dưới.

Nếu launcher báo địa chỉ đang được web cũ sử dụng, đóng cửa sổ Server cũ rồi chạy lại `Start_App.bat` trong bộ vừa giải nén.

## 2. Bật Server HTTPS cho điện thoại

### Lấy địa chỉ IP của máy chủ

Kết nối Windows và điện thoại cùng mạng Wi-Fi. Giao diện web tải một số thư viện qua Internet. Trên **máy chạy Server**, mở thư mục chứa `ogk_server.exe`. Bấm thanh địa chỉ File Explorer, gõ `powershell` rồi Enter. Chạy `ipconfig` và xem **IPv4 Address** của card Wi-Fi hoặc Ethernet đang kết nối.

Trong chính cửa sổ PowerShell đó, chạy khối sau. Khi được hỏi, nhập IPv4 vừa tìm được, ví dụ `192.168.1.20`.

```powershell
$ogkFolder = (Get-Location).Path
if (-not (Test-Path -LiteralPath (Join-Path $ogkFolder 'ogk_server.exe') -PathType Leaf)) {
    throw 'Hãy mở PowerShell từ thư mục chứa ogk_server.exe.'
}
$ogkIp = (Read-Host 'IPv4 của máy chạy Server').Trim()
$parsedIp = $null
if (-not [Net.IPAddress]::TryParse($ogkIp, [ref]$parsedIp) -or
    $parsedIp.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or
    [Net.IPAddress]::IsLoopback($parsedIp) -or $parsedIp.Equals([Net.IPAddress]::Any)) {
    throw 'Nhập IPv4 của card mạng LAN, ví dụ 192.168.1.20.'
}
$ogkIp = $parsedIp.ToString()
$tlsFolder = Join-Path $env:LOCALAPPDATA "OGK-TLS\$ogkIp"
```

### Chuẩn bị chứng chỉ

Nếu nhóm đã có chứng chỉ HTTPS khớp với IP và tệp khóa riêng, dùng lại chúng. Hai biến môi trường ở phần bật Server cần trỏ tới hai tệp đó. Nếu đang thiết lập lần đầu, dùng OpenSSL trên **máy chủ** để tạo CA nội bộ và chứng chỉ Server. Kiểm tra bằng `openssl version`. Nếu Windows báo không tìm thấy lệnh, cần cài OpenSSL hoặc xin bộ chứng chỉ đã chuẩn bị từ thành viên phụ trách Server.

Chạy khối sau **một lần cho mỗi IP**. Tệp cấu hình OpenSSL được tạo trong thư mục làm việc nên dùng được cả khi máy thiếu `openssl.cnf` mặc định.

```powershell
New-Item -ItemType Directory -Path $tlsFolder -Force | Out-Null
Set-Location -LiteralPath $tlsFolder
if ((Test-Path 'server.pem') -or (Test-Path 'server-key.pem') -or
    (Test-Path 'ca.pem') -or (Test-Path 'ca-key.pem')) {
    throw 'Thư mục đã có chứng chỉ hoặc khóa. Dùng lại bộ chứng chỉ nếu đã tạo thành công.'
}
@('[req]', 'distinguished_name = dn', '[dn]', 'CN = Common Name') |
    Set-Content -Encoding ascii ogk-req.cnf
$env:OPENSSL_CONF = Join-Path $tlsFolder 'ogk-req.cnf'

openssl req -config ogk-req.cnf -x509 -newkey rsa:2048 -nodes -sha256 -days 365 -keyout ca-key.pem -out ca.pem -subj "/CN=OGK LAN CA" -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
if ($LASTEXITCODE -ne 0) { throw 'Không tạo được CA.' }
openssl req -config ogk-req.cnf -new -newkey rsa:2048 -nodes -keyout server-key.pem -out server.csr -subj "/CN=$ogkIp"
if ($LASTEXITCODE -ne 0) { throw 'Không tạo được yêu cầu chứng chỉ Server.' }
@("subjectAltName=IP:$ogkIp", 'basicConstraints=critical,CA:FALSE', 'extendedKeyUsage=serverAuth') |
    Set-Content -Encoding ascii server-ext.cnf
openssl x509 -req -in server.csr -CA ca.pem -CAkey ca-key.pem -CAcreateserial -out server.pem -days 90 -sha256 -extfile server-ext.cnf
if ($LASTEXITCODE -ne 0) { throw 'Không ký được chứng chỉ Server.' }
openssl x509 -in ca.pem -outform DER -out ogk-ca.cer
if ($LASTEXITCODE -ne 0) { throw 'Không xuất được chứng chỉ CA.' }
openssl verify -CAfile ca.pem -verify_ip $ogkIp server.pem
if ($LASTEXITCODE -ne 0) { throw 'Chứng chỉ Server chưa hợp lệ cho IP này.' }
```

Dòng cuối cần hiện **`server.pem: OK`**. Nếu một lần tạo dang dở để lại tệp, giữ các tệp đó riêng, đặt `$tlsFolder = Join-Path $env:LOCALAPPDATA "OGK-TLS\$ogkIp-moi"` rồi chạy lại khối tạo chứng chỉ. Chuyển cho điện thoại **tệp công khai `ogk-ca.cer`**. Giữ các tệp khóa `ca-key.pem` và `server-key.pem` trên máy chủ. [OpenSSL req](https://docs.openssl.org/master/man1/openssl-req/) · [OpenSSL x509](https://docs.openssl.org/master/man1/openssl-x509/)

### Lấy vân tay và chạy Server

Chạy trong **cùng cửa sổ PowerShell**. Nếu dùng chứng chỉ đã chuẩn bị sẵn ở nơi khác, sửa hai dòng `OGK_SSL_CERTFILE` và `OGK_SSL_KEYFILE` thành đường dẫn thật trước khi chạy.

```powershell
$env:OGK_HOST = $ogkIp
$env:OGK_PORT = '8000'
$env:OGK_SSL_CERTFILE = Join-Path $tlsFolder 'server.pem'
$env:OGK_SSL_KEYFILE = Join-Path $tlsFolder 'server-key.pem'

$line = openssl x509 -in $env:OGK_SSL_CERTFILE -noout -fingerprint -sha256
if ($LASTEXITCODE -ne 0) { throw 'Không đọc được chứng chỉ Server.' }
$pin = (($line -split '=', 2)[1] -replace ':', '').Trim()
if ($pin -notmatch '^[0-9A-Fa-f]{64}$') { throw 'Vân tay phải có đúng 64 ký tự.' }
$pin | Set-Clipboard
Write-Host "Vân tay đã chép vào clipboard: $pin"

Set-Location -LiteralPath $ogkFolder
.\ogk_server.exe
```

Khi thấy địa chỉ HTTPS và dòng Uvicorn báo đã chạy, giữ cửa sổ đó mở. Nếu Windows Firewall chặn điện thoại, cho phép **TCP 8000** từ mạng LAN thử nghiệm. Lần sau, chạy lại khối nhập IPv4 và khối bật Server để dùng lại bộ chứng chỉ đã tạo. Nếu IP của máy chủ thay đổi, URL và chứng chỉ phải khớp với IP mới.

## 3. Mở dashboard trên điện thoại

1. Nếu dùng CA nội bộ, cài `ogk-ca.cer` làm chứng chỉ CA tin cậy trên điện thoại. Trên iPhone, sau khi cài chứng chỉ, vào **Cài đặt → Cài đặt chung → Giới thiệu → Cài đặt tin cậy chứng chỉ**. Trên Android, tìm mục **Cài đặt chứng chỉ** và chọn loại **CA** nếu thiết bị hỗ trợ. [Apple](https://support.apple.com/en-us/102390) · [Google Pixel](https://support.google.com/pixelphone/answer/2844832)
2. Mở trình duyệt trên điện thoại, vào địa chỉ in trong cửa sổ Server, ví dụ `https://192.168.1.20:8000/`. Địa chỉ `127.0.0.1` trên điện thoại trỏ về điện thoại.
3. Lần đầu, tạo tài khoản phụ huynh, hồ sơ trẻ và mã PIN của Cổng học tập. Trên dashboard, chọn **Thiết bị của trẻ → Tạo mã ghép đôi** khi đã sẵn sàng cài Agent. Mã gồm 8 ký tự, dùng một lần và hết hạn sau 10 phút.

## 4. Cài Agent trên máy Windows của trẻ

1. Tạo hoặc chọn một **tài khoản Windows cục bộ tiêu chuẩn** cho trẻ. Ví dụ, trong **Settings → Accounts → Other users → Add account**, chọn thêm người dùng không có tài khoản Microsoft và đặt tên `OGKChild`. Tên này thuộc Windows, còn tên hồ sơ trẻ thuộc dashboard.
2. Mở thư mục giải nén trên máy trẻ. Nhấp phải **`install_service.bat`** và chọn **Run as administrator**. Nếu chỉ thấy **Run with PowerShell**, bật hiển thị đuôi tệp và kiểm tra bạn đã chọn đúng tệp `.bat`. Có thể mở **Administrator: Command Prompt**, dùng `cd /d "đường-dẫn-thư-mục-giải-nén"` rồi chạy `install_service.bat`.
3. Điền lần lượt các ô bộ cài hỏi.

| Bộ cài hỏi | Ví dụ |
|---|---|
| Server URL | `https://192.168.1.20:8000`, địa chỉ đã mở dashboard |
| Server certificate SHA-256 fingerprint | 64 ký tự lấy từ `server.pem` ở bước 2. Nếu lấy trực tiếp từ OpenSSL, chép phần sau dấu `=` |
| Local Windows account of the child | `OGKChild`, tên tài khoản Windows tiêu chuẩn |
| One-time pairing code | Mã 8 ký tự mới tạo trên dashboard |

Bộ cài đăng ký Windows Service `OGKChildAgent` và lưu cấu hình. Đăng nhập Windows bằng `OGKChild` để biểu tượng khay OGK xuất hiện. Nếu Server chạy bằng tài khoản khác trên cùng máy, dùng **Switch user** để giữ Server hoạt động khi chuyển sang trẻ.

Nếu cần Cổng học tập, mở địa chỉ Server cộng `/child` trên máy trẻ và dùng **mã ghép đôi mới**. Dashboard phụ huynh dùng địa chỉ gốc.

## 5. Xác nhận cài thành công

- Trong PowerShell hoặc Command Prompt quyền admin, chạy `sc.exe query OGKChildAgent`. Dịch vụ cần ở trạng thái **`STATE : 4 RUNNING`**.
- Trong phiên đăng nhập của trẻ, kiểm tra thấy biểu tượng OGK ở khay và thiết bị **Agent online** trong mục **Thiết bị của trẻ** trên dashboard. Hai dấu hiệu này kiểm tra Agent và khay độc lập với kết nối của trang dashboard.
- Mở Notepad ở phiên trẻ rồi bấm **Khóa ngay phiên Windows** trên điện thoại. Windows cần hiện màn hình khóa và dashboard cần báo **Đã áp dụng khóa Windows**. Nếu đo để nghiệm thu, bấm giờ từ lúc gửi lệnh đến lúc Windows hiện màn hình khóa.
- Sau khi khởi động lại máy trẻ, Agent và khay cần tự chạy khi đăng nhập. Nếu Server chạy thủ công trên cùng máy, mở lại Server trước khi kiểm tra Agent online.

## 6. Thử DNS nếu cần

Trên máy trẻ, chạy trực tiếp `dns_proxy.exe` từ thư mục có `blocklist.json` và giữ tiến trình mở. Kiểm tra proxy trước:

```bat
nslookup -type=A www.google.com 127.0.0.1
```

Khi thấy địa chỉ SafeSearch `216.239.38.120`, ghi lại DNS hiện tại của bộ điều hợp đang dùng. Mở `ncpa.cpl`, vào **Wi-Fi hoặc Ethernet → Properties → Internet Protocol Version 4 (TCP/IPv4)** và đặt DNS chính là `127.0.0.1`. Để trống DNS dự phòng trong lượt thử. Sau đó kiểm tra DNS mặc định:

```bat
nslookup -type=A www.google.com
nslookup example.com
```

Kết quả cần thấy địa chỉ resolver `127.0.0.1`, Google trả địa chỉ SafeSearch và `example.com` vẫn phân giải được. Nếu DNS trở về `127.0.2.2`, kiểm tra Cloudflare WARP hoặc cấu hình DNS do máy quản lý. Trên máy thử cá nhân đang dùng WARP, ngắt WARP rồi đặt lại DNS thử nghiệm. [Tài liệu Cloudflare](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/troubleshooting/diagnostic-logs/)

## 7. Tắt hoặc gỡ OGK

1. Nếu đã đổi DNS, **khôi phục cấu hình DNS cũ trước khi đóng `dns_proxy.exe`**. Nếu cấu hình cũ dùng DNS tự động, chọn **Obtain DNS server address automatically**.
2. Mở PowerShell bằng quyền Administrator trên máy trẻ. Dừng Agent và khay:

   ```powershell
   Stop-Service OGKChildAgent
   Get-Process ogk_tray -ErrorAction SilentlyContinue | Stop-Process
   ```

3. Trên máy chủ, nhấn **Ctrl + C** trong cửa sổ Server để dừng. Dừng tạm thời giữ ghép đôi, và Agent vẫn đặt tự chạy cùng Windows.
4. Để gỡ Agent, giữ Server truy cập được và chạy `uninstall_service.bat` bằng quyền quản trị. Làm theo yêu cầu xác thực tài khoản phụ huynh.

## Xử lý lỗi thường gặp

| Hiện tượng | Kiểm tra |
|---|---|
| PowerShell không tìm thấy `ogk_server.exe` | Mở PowerShell từ thư mục giải nén có chính file này. Kiểm tra bằng `Test-Path .\ogk_server.exe -PathType Leaf`. |
| `Can't open ... openssl.cnf` | Dùng bước tạo `ogk-req.cnf` và tùy chọn `-config` ở trên. |
| Điện thoại không mở dashboard | Kiểm tra cùng Wi-Fi, URL đúng IP và cổng, Server còn chạy, firewall cho LAN truy cập và điện thoại tin cậy CA. |
| `Expected 64 hexadecimal characters` | Dán toàn bộ vân tay SHA-256 của chứng chỉ Server. Dòng nhập chỉ cần phần sau dấu `=`. |
| `FAILED 1060`, `FAILED 1053` hoặc Agent ngoại tuyến | Kiểm tra `sc.exe query OGKChildAgent` và phiên bản gói. Nếu đang dùng bản cũ gặp 1053, thay `agent_service.exe` trong `C:\Program Files\OGKAgent` bằng file từ nhánh hiện tại rồi chạy `sc.exe start OGKChildAgent` bằng quyền admin. Ghép lại chỉ khi Agent chưa lưu được ghép đôi. |
| Thông tin Agent vẫn chưa rõ | Từ PowerShell admin, chạy `& "$env:ProgramFiles\OGKAgent\agent_service.exe" status` để xem URL và trạng thái ghép đôi. |
| DNS trực tiếp không phản hồi | Kiểm tra `dns_proxy.exe` vẫn đang chạy và lắng nghe UDP `127.0.0.1:53`. Giữ DNS cũ cho tới khi truy vấn trực tiếp thành công. |

## Kịch bản demo sau khi cài

1. **Khóa ngay:** dùng Notepad ngoài Cổng học tập, gửi lệnh từ điện thoại và ghi độ trễ tới màn hình khóa Windows. Tiêu chí của đề là trong 5 giây.
2. **Quota và lịch:** thử từ trạng thái còn giờ. Khi hết quota, quan sát đếm ngược 60 giây để lưu bài. Kiểm tra khóa khi vào giờ nghỉ theo lịch bằng một lượt riêng.
3. **Xin thêm giờ:** trong Cổng học tập, chọn **Xin thêm giờ**. Trên dashboard, vào **Duyệt xin thêm giờ** để duyệt yêu cầu.
4. **Chặn ứng dụng:** chọn tệp thực thi trong dashboard, tính SHA-256 và lưu chính sách. Thử mở ứng dụng trên máy trẻ, rồi xem sự kiện và giải thích trong Cổng học tập.
5. **DNS và minh bạch:** kiểm tra DNS mặc định, xem **Hôm nay em đã dùng gì**, rồi nếu có demo chia sẻ màn hình, để trẻ chọn chia sẻ và tự dừng.
