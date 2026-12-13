"""
OGK Tray UI — biểu tượng khay hệ thống chạy trong phiên đăng nhập của trẻ (KT-1, F5-6).

- Luôn hiển thị biểu tượng OGK để trẻ biết máy đang được quản lý (không có chế độ ẩn).
- Cảnh báo khi hết hạn mức và thực thi khóa Windows trong phiên của tài khoản trẻ được cấu hình.
- Tooltip cho biết thời gian còn lại; menu chuột phải chỉ có mục mở Cổng học tập trên trình duyệt.
- Mỗi giây gửi trạng thái phiên (nhàn rỗi, ứng dụng đang dùng, màn hình khóa) tới Agent Service qua named pipe.

Chạy: `python tray_ui.py` (install_service.bat đăng ký tự khởi động khi người dùng đăng nhập).
"""

import ctypes
import json
import os
import sys
import threading
import time
import webbrowser

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

import pywintypes
import win32api
import win32con
import win32gui
import win32security
import win32ts

import settings
import win_session

WM_TRAY = win32con.WM_USER + 20
WM_STATUS_CHANGED = win32con.WM_APP + 1
WM_WTSSESSION_CHANGE = 0x02B1
WM_TASKBARCREATED = win32gui.RegisterWindowMessage("TaskbarCreated")
TIMER_ENSURE_TRAY = 1
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
MENU_PORTAL = 1001
MENU_REQUEST_TIME = 1002
MENU_TOGGLE_HUD = 1003
BASE_TIP = "OGK Người Bạn Đồng Hành — máy đang được ba mẹ quản lý"


def tooltip_text(status: dict) -> str:
    if status.get("paused"):
        extra = "Ba mẹ đang cho tạm nghỉ giới hạn"
    elif status.get("schedule_lock"):
        extra = "Đang trong giờ nghỉ theo lịch của ba mẹ"
    elif status.get("quota_grace_left"):
        extra = f"Hết giờ · còn {status['quota_grace_left']} giây để lưu bài"
    elif status.get("quota_lock"):
        extra = "Đã hết thời gian sử dụng hôm nay"
    elif status.get("state") == "locked":
        extra = "Đang khóa trong Cổng học tập"
    elif status.get("offline_expired"):
        extra = f"Mất kết nối máy chủ {status.get('offline_days', '')} ngày · đang giữ chính sách"
    elif "remaining_min" in status:
        extra = f"Còn {status['remaining_min']} phút hôm nay"
    else:
        return BASE_TIP
    return f"{BASE_TIP}\n{extra}"[:127]


class TrayApp:
    def __init__(self):
        self.hwnd = None
        self.status = {}
        self._icon = None
        self._tray_added = False
        self._ready = threading.Event()
        self._session_locked = threading.Event()
        self._session_lock_known = False
        self._session_notifications = False
        self._warning_window = None
        self._hud = None
        self._pending_time_request = None
        self._pending_chats: list[dict] = []
        self._req_lock = threading.Lock()
        self.on_request_time = None
        self.on_send_chat = None

    def start_hud(self):
        if self._hud is None:
            from hud_widget import ChildHudWidget
            self._hud = ChildHudWidget(
                on_request_time=lambda: self._submit_time_request("Bé xin thêm 15 phút từ bảng giờ OGK"),
                on_open_portal=lambda: webbrowser.open(settings.SERVER_URL + "/child"),
                on_send_chat=self._submit_chat_message,
            ).start()
            if self.status:
                self._hud.update_status(self.status)
        return self._hud

    def start_in_thread(self, with_hud: bool = False):
        threading.Thread(target=self.run, name="OGKTray", daemon=True).start()
        self._ready.wait(5)
        if with_hud:
            self.start_hud()
        return self

    def alive(self) -> bool:
        return bool(self.hwnd) and bool(win32gui.IsWindow(self.hwnd))

    def _ensure_tray_icon(self) -> bool:
        """Đăng ký (hoặc khôi phục) biểu tượng khay khi Explorer vừa khởi tạo xong."""
        if not self.hwnd or not self._icon:
            return False
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        try:
            win32gui.Shell_NotifyIcon(
                win32gui.NIM_ADD, (self.hwnd, 0, flags, WM_TRAY, self._icon, tooltip_text(self.status)),
            )
            self._tray_added = True
            return True
        except pywintypes.error:
            return False

    def _on_timer(self, hwnd, msg, timer_id, lparam):
        if timer_id == TIMER_ENSURE_TRAY:
            if self._tray_added or self._ensure_tray_icon():
                try:
                    win32gui.KillTimer(hwnd, TIMER_ENSURE_TRAY)
                except pywintypes.error:
                    pass
        return 0

    def _on_taskbar_created(self, hwnd, msg, wparam, lparam):
        self._tray_added = False
        self._ensure_tray_icon()
        return 0

    def run(self):
        wc = win32gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = f"OGKTrayWindow{os.getpid()}"
        wc.lpfnWndProc = {WM_TRAY: self._on_tray, win32con.WM_COMMAND: self._on_command,
                          WM_STATUS_CHANGED: self._on_warning_status,
                          WM_WTSSESSION_CHANGE: self._on_session_change,
                          WM_TASKBARCREATED: self._on_taskbar_created,
                          win32con.WM_TIMER: self._on_timer,
                          win32con.WM_DESTROY: self._on_destroy}
        atom = win32gui.RegisterClass(wc)
        self.hwnd = win32gui.CreateWindow(atom, "OGK", 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
        self._icon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
        try:
            win32ts.WTSRegisterSessionNotification(self.hwnd, win32ts.NOTIFY_FOR_THIS_SESSION)
            self._session_notifications = True
        except pywintypes.error:
            pass
        if not self._ensure_tray_icon():
            try:
                win32gui.SetTimer(self.hwnd, TIMER_ENSURE_TRAY, 1000, None)
            except pywintypes.error:
                pass
        self._ready.set()
        win32gui.PumpMessages()

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        try:
            win32gui.KillTimer(hwnd, TIMER_ENSURE_TRAY)
        except pywintypes.error:
            pass
        if self._session_notifications:
            win32ts.WTSUnRegisterSessionNotification(hwnd)
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
        except pywintypes.error:
            pass
        self._tray_added = False
        win32gui.PostQuitMessage(0)
        return 0

    def _on_session_change(self, hwnd, msg, event, session_id):
        if event == WTS_SESSION_LOCK:
            self._session_locked.set()
            self._session_lock_known = True
            self._on_warning_status(hwnd, msg, 0, 0)
        elif event == WTS_SESSION_UNLOCK:
            self._session_locked.clear()
            self._session_lock_known = True
        return 0

    def _on_warning_status(self, hwnd, msg, wparam, lparam):
        status = self.status
        seconds = status.get("quota_grace_left")
        if not seconds or status.get("schedule_lock") or self._session_locked.is_set():
            if self._warning_window:
                win32gui.DestroyWindow(self._warning_window)
                self._warning_window = None
            return 0

        text = f"OGK · Hết giờ sử dụng. Em còn {seconds} giây để lưu bài."
        if self._warning_window:
            win32gui.SetWindowText(self._warning_window, text)
            return 0

        try:
            monitor = win32api.MonitorFromPoint((0, 0))
            left, top, right, bottom = win32api.GetMonitorInfo(monitor)["Work"]
            width, height, margin = 420, 52, 16
            self._warning_window = win32gui.CreateWindowEx(
                win32con.WS_EX_TOPMOST | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE,
                "Static", text, win32con.WS_POPUP | win32con.WS_BORDER | win32con.SS_CENTER | win32con.SS_CENTERIMAGE,
                max(left, right - width - margin), max(top, bottom - height - margin), width, height,
                hwnd, 0, win32api.GetModuleHandle(None), None,
            )
            win32gui.ShowWindow(self._warning_window, win32con.SW_SHOWNOACTIVATE)
        except pywintypes.error:
            pass  # Cảnh báo ở tooltip và thông báo Windows vẫn có thể hoạt động.
        return 0

    def session_state(self) -> dict:
        state = win_session.collect_state()
        if self._session_lock_known:
            state["locked"] = self._session_locked.is_set()
        return state

    def lock_session(self, username, timeout=1.5, *, valid_until=None):
        """Chỉ báo thành công khi Windows xác nhận phiên đã khóa."""
        if not self.alive() or not self._session_notifications:
            return "tray_unavailable"
        try:
            expected_sid, _, _ = win32security.LookupAccountName(None, username)
            current_sid, _, _ = win32security.LookupAccountName(None, win32api.GetUserNameEx(2))
            if (current_sid != expected_sid
                    or win32ts.ProcessIdToSessionId(os.getpid()) != win32ts.WTSGetActiveConsoleSessionId()):
                return "tray_unavailable"
        except pywintypes.error:
            return "tray_unavailable"
        if valid_until is not None:
            timeout = min(timeout, valid_until - time.monotonic())
            if timeout <= 0:
                return "unconfirmed"
        if self._session_locked.is_set():
            return "applied"
        if not win_session.user32.LockWorkStation():
            return "windows_rejected"
        return "applied" if self._session_locked.wait(timeout) else "unconfirmed"

    def _on_tray(self, hwnd, msg, wparam, lparam):
        if lparam in (win32con.WM_RBUTTONUP, win32con.WM_LBUTTONUP):
            menu = win32gui.CreatePopupMenu()
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_PORTAL, "Mở Cổng học tập của em")
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_REQUEST_TIME, "Xin thêm 15 phút")
            if self._hud is not None:
                win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_TOGGLE_HUD, "Thu gọn / Mở bảng giờ OGK")
            x, y = win32gui.GetCursorPos()
            win32gui.SetForegroundWindow(hwnd)
            win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN, x, y, 0, hwnd, None)
            win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        return 0

    def pop_time_request(self):
        with self._req_lock:
            req = self._pending_time_request
            self._pending_time_request = None
            return req

    def _submit_time_request(self, reason: str = "Bé xin thêm 15 phút từ khay hệ thống"):
        req = {"requested_minutes": 15, "reason": reason}
        if self.on_request_time:
            self.on_request_time(req["requested_minutes"], req["reason"])
        else:
            with self._req_lock:
                self._pending_time_request = req

    def pop_chat_messages(self) -> list[dict]:
        with self._req_lock:
            chats = list(self._pending_chats)
            self._pending_chats.clear()
            return chats

    def _submit_chat_message(self, payload: dict):
        if not isinstance(payload, dict):
            return
        text = str(payload.get("text") or "").strip()[:1000]
        if not text:
            return
        chat = {
            "message_id": str(payload.get("message_id") or "")[:64],
            "sender": "child",
            "text": text,
            "timestamp": str(payload.get("timestamp") or time.strftime("%H:%M:%S %d/%m/%Y")),
        }
        if self.on_send_chat:
            self.on_send_chat(chat)
        else:
            with self._req_lock:
                if len(self._pending_chats) >= 20:
                    self._pending_chats.pop(0)
                self._pending_chats.append(chat)

    def notify_chat_message(self, payload: dict):
        """Nhận tin nhắn hai chiều từ service và cập nhật HUD + thông báo khay khi ba mẹ nhắn."""
        if not isinstance(payload, dict):
            return
        sender = str(payload.get("sender") or "parent")
        text = str(payload.get("text") or "").strip()
        if not text:
            return
        if self._hud is not None:
            self._hud.push_chat_message(
                sender=sender,
                text=text,
                timestamp=str(payload.get("timestamp") or ""),
                message_id=str(payload.get("message_id") or ""),
            )
        if sender == "parent" and self.hwnd:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                    self.hwnd, 0, win32gui.NIF_INFO, 0, 0, "",
                    text[:250], 0, "Tin nhắn từ Ba Mẹ (OGK)", win32gui.NIIF_INFO,
                ))
            except pywintypes.error:
                pass

    def _on_command(self, hwnd, msg, wparam, lparam):
        cmd = win32api.LOWORD(wparam)
        if cmd == MENU_PORTAL:
            webbrowser.open(settings.SERVER_URL + "/child")
        elif cmd == MENU_REQUEST_TIME:
            self._submit_time_request("Bé xin thêm 15 phút từ khay hệ thống")
            if self._hud is not None:
                self._hud.push_notice("✓ Đã gửi yêu cầu xin thêm 15 phút tới ba mẹ.", alert=False)
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                    self.hwnd, 0, win32gui.NIF_INFO, 0, 0, "",
                    "Đã gửi yêu cầu xin thêm 15 phút tới ba mẹ.", 0, "OGK Người Bạn Đồng Hành", win32gui.NIIF_INFO,
                ))
            except pywintypes.error:
                pass
        elif cmd == MENU_TOGGLE_HUD and self._hud is not None:
            self._hud.toggle_collapse()
        return 0

    def notify_blocked_domain(self, domain: str, reason: str = ""):
        """Hiển thị thông báo khay hệ thống khi chặn tên miền (trẻ luôn thấy lý do chặn)."""
        if not self.hwnd:
            return
        reason_labels = {
            "inappropriate": "Nội dung không phù hợp",
            "social_media": "Mạng xã hội",
            "games": "Trò chơi",
            "entertainment": "Giải trí",
            "education": "Giáo dục",
            "custom": "Danh sách chặn của ba mẹ",
            "category": "Nhóm nội dung bị hạn chế",
        }
        detail = reason_labels.get(reason, reason or "Quy định của ba mẹ")
        message = f"Đã chặn {domain} ({detail})."[:255]
        if self._hud is not None:
            self._hud.push_notice(f"🌐 {message}", alert=True)
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                self.hwnd, 0, win32gui.NIF_INFO, 0, 0, "",
                message, 0, "OGK đã chặn trang web", win32gui.NIIF_WARNING,
            ))
        except pywintypes.error:
            pass

    def notify_blocked_app(self, app_name: str, reason: str = ""):
        """Hiển thị thông báo khay hệ thống khi dừng ứng dụng bị cấm (không chặn im lặng)."""
        if not self.hwnd:
            return
        detail = reason or "Ứng dụng nằm trong danh sách ba mẹ đã giới hạn"
        message = f"Đã đóng {app_name}: {detail}."[:255]
        if self._hud is not None:
            self._hud.push_notice(f"🧩 {message}", alert=True)
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                self.hwnd, 0, win32gui.NIF_INFO, 0, 0, "",
                message, 0, "OGK đã dừng ứng dụng", win32gui.NIIF_WARNING,
            ))
        except pywintypes.error:
            pass

    def set_status(self, status: dict):
        """Cập nhật tooltip và báo một lần khi bắt đầu thời gian lưu bài."""
        previous = self.status
        self.status = dict(status)
        if self._hud is not None:
            self._hud.update_status(self.status)
        if not self.hwnd:
            return
        if status.get("quota_grace_left") or previous.get("quota_grace_left"):
            win32gui.PostMessage(self.hwnd, WM_STATUS_CHANGED, 0, 0)
        text = tooltip_text(status)
        if not self._tray_added:
            self._ensure_tray_icon()
        try:
            if text != tooltip_text(previous):
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY,
                                          (self.hwnd, 0, win32gui.NIF_TIP, WM_TRAY, self._icon, text))
            grace_left = status.get("quota_grace_left")
            if (grace_left and not status.get("schedule_lock")
                    and (previous.get("schedule_lock") or not previous.get("quota_grace_left"))):
                win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (
                    self.hwnd, 0, win32gui.NIF_INFO, 0, 0, "",
                    f"Em còn {grace_left} giây để lưu bài.", 0, "Đã hết thời gian sử dụng", win32gui.NIIF_WARNING,
                ))
        except pywintypes.error:
            pass


def pipe_loop(app: TrayApp):
    """Đồng bộ trạng thái phiên và phản hồi lệnh khóa cho Agent Service."""
    import win32pipe

    lock_result = None
    last_status = time.monotonic()
    while True:
        payload = {"state": app.session_state(), "lock_result": lock_result}
        if time_req := app.pop_time_request():
            payload["time_request"] = time_req
        if chats := app.pop_chat_messages():
            payload["chat_messages"] = chats
        request = json.dumps(payload).encode("utf-8")
        try:
            raw = win32pipe.CallNamedPipe(settings.PIPE_NAME, request, 65536, 2000)
            reply = json.loads(raw.decode("utf-8"))
            lock_result = None
            if "status" in reply:
                app.set_status(reply["status"])
                last_status = time.monotonic()
            for item in reply.get("notifications") or ():
                if not isinstance(item, dict):
                    continue
                if item.get("domain"):
                    app.notify_blocked_domain(item["domain"], item.get("reason", ""))
                elif item.get("app"):
                    app.notify_blocked_app(item["app"], item.get("reason", ""))
                elif isinstance(item.get("chat"), dict):
                    app.notify_chat_message(item["chat"])
            if command := reply.get("lock"):
                status = app.lock_session(command["user"], valid_until=command["deadline"])
                lock_result = {"id": command["id"], "status": status}
                continue
        except (pywintypes.error, ValueError):
            pass  # Service chưa chạy hoặc đang khởi động lại
        if app.status and time.monotonic() - last_status >= 4:
            app.set_status({})
        time.sleep(1)


def _enable_dpi_awareness() -> None:
    """Bật Per-Monitor DPI Awareness để biểu tượng khay và HUD hiển thị sắc nét."""
    try:
        user32 = ctypes.windll.user32
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
                return
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _acquire_single_instance_mutex(name: str = "Local\\OGKTraySingleInstance"):
    """Giữ mutex theo phiên đăng nhập để không mở trùng nhiều tiến trình ogk_tray."""
    import win32event
    import winerror

    handle = win32event.CreateMutex(None, False, name)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        win32api.CloseHandle(handle)
        return None
    return handle


def _is_target_child_session() -> bool:
    """Chỉ chạy biểu tượng khay/HUD trong đúng phiên Windows của trẻ đã cấu hình."""
    if settings.LOCK_WINDOWS_USER:
        try:
            expected_sid, _, _ = win32security.LookupAccountName(None, settings.LOCK_WINDOWS_USER)
            current_sid, _, _ = win32security.LookupAccountName(None, win32api.GetUserNameEx(2))
            return current_sid == expected_sid
        except pywintypes.error:
            return False
    # Khi đã cài Agent (%ProgramData%\OGKAgent tồn tại) nhưng không đọc được agent_config.json -> phiên admin/user khác.
    return not os.path.exists(settings.DATA_DIR)


def main():
    _enable_dpi_awareness()
    if not _is_target_child_session():
        return
    _mutex = _acquire_single_instance_mutex()
    if _mutex is None:
        return
    app = TrayApp().start_in_thread(with_hud=True)
    pipe_loop(app)


if __name__ == "__main__":
    main()
