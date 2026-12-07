r"""Cầu nối giữa lõi Agent và biểu tượng khay hệ thống (KT-1).

- `PipeBridge`: dùng khi Agent chạy là Windows Service (phiên 0, không có màn hình). Service mở named pipe
  `\\.\pipe\OGKAgentUI`; tiến trình khay (`tray_ui.py`) trong phiên của trẻ gọi mỗi giây để gửi trạng thái phiên
  (nhàn rỗi, ứng dụng đang dùng, màn hình khóa) và nhận trạng thái hiển thị ở tooltip.
- `LocalBridge`: dùng khi chạy `main_service.py debug` ngay trong phiên người dùng.

Cầu nối chuyển lệnh khóa Windows và phản hồi giữa Service và tiến trình khay của trẻ.
Cầu nối cũng cho biết khay có đang hiện diện không để Agent tự dừng giám sát khi mất UI (F5-6).
"""

import json
import threading
import time
from concurrent.futures import Future, TimeoutError
from typing import Callable, Optional

import settings


class UIBridge:
    on_time_request: Optional[Callable[[int, str], None]] = None
    on_chat_send: Optional[Callable[[dict], None]] = None

    def state(self) -> Optional[dict]:
        raise NotImplementedError

    def present(self) -> bool:
        raise NotImplementedError

    def is_child_active_session(self) -> bool:
        return True

    def publish_status(self, status: dict) -> None:
        """Thông tin hiển thị ở tooltip khay (thời gian còn lại, trạng thái tạm nghỉ...)."""

    def notify_blocked_domain(self, domain: str, reason: str = "") -> None:
        """Đẩy thông báo chặn tên miền ra khay hệ thống."""

    def notify_blocked_app(self, app_name: str, reason: str = "") -> None:
        """Đẩy thông báo dừng ứng dụng ra khay hệ thống."""

    def notify_chat_message(self, payload: dict) -> None:
        """Đẩy tin nhắn chat thời gian thực xuống HUD của trẻ."""

    def lock_session(self, command_id: str, *, valid_until: Optional[float] = None) -> str:
        raise NotImplementedError


class LocalBridge(UIBridge):
    def __init__(self, tray=None):
        import win_session
        self._win = win_session
        self.tray = tray
        if self.tray:
            self.tray.on_request_time = self._dispatch_time_request
            self.tray.on_send_chat = self._dispatch_chat_send

    def _dispatch_time_request(self, minutes: int, reason: str):
        if self.on_time_request:
            threading.Thread(target=self.on_time_request, args=(minutes, reason), daemon=True).start()

    def _dispatch_chat_send(self, payload: dict):
        if self.on_chat_send:
            threading.Thread(target=self.on_chat_send, args=(payload,), daemon=True).start()

    def state(self):
        return self.tray.session_state() if self.tray else self._win.collect_state()

    def present(self):
        return self.tray is None or self.tray.alive()

    def publish_status(self, status):
        if self.tray:
            self.tray.set_status(status)

    def notify_blocked_domain(self, domain: str, reason: str = "") -> None:
        if self.tray:
            self.tray.notify_blocked_domain(domain, reason)

    def notify_blocked_app(self, app_name: str, reason: str = "") -> None:
        if self.tray:
            self.tray.notify_blocked_app(app_name, reason)

    def notify_chat_message(self, payload: dict) -> None:
        if self.tray:
            self.tray.notify_chat_message(payload)

    def lock_session(self, command_id, *, valid_until=None):
        if not settings.LOCK_WINDOWS_USER:
            return "not_configured"
        if not self.tray or not self.tray.alive():
            return "tray_unavailable"
        if valid_until is not None and valid_until <= time.monotonic():
            return "unconfirmed"
        return self.tray.lock_session(settings.LOCK_WINDOWS_USER, valid_until=valid_until)


class PipeBridge(UIBridge):
    def __init__(self, pipe_name: str = settings.PIPE_NAME):
        self.pipe_name = pipe_name
        self._status = {}
        self._state: Optional[dict] = None
        self._last_seen = 0.0
        self._last_child_active = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pending_lock = None
        self._lock_sent = False
        self._notifications: list[dict] = []

    def state(self):
        with self._lock:
            return dict(self._state) if self._state and self.present() else None

    def present(self):
        return bool(self._last_seen) and time.monotonic() - self._last_seen < settings.UI_MISSING_LIMIT_SEC

    def is_child_active_session(self) -> bool:
        if not settings.LOCK_WINDOWS_USER:
            return True
        return bool(self._last_child_active) and time.monotonic() - self._last_child_active < 4.0

    def publish_status(self, status):
        with self._lock:
            self._status = dict(status)

    def notify_blocked_domain(self, domain: str, reason: str = "") -> None:
        with self._lock:
            if len(self._notifications) >= 20:
                self._notifications.pop(0)
            self._notifications.append({"domain": domain, "reason": reason})

    def notify_blocked_app(self, app_name: str, reason: str = "") -> None:
        with self._lock:
            if len(self._notifications) >= 30:
                self._notifications.pop(0)
            self._notifications.append({"app": app_name, "reason": reason})

    def notify_chat_message(self, payload: dict) -> None:
        with self._lock:
            if len(self._notifications) >= 30:
                self._notifications.pop(0)
            self._notifications.append({"chat": dict(payload)})

    def lock_session(self, command_id, *, valid_until=None):
        if not settings.LOCK_WINDOWS_USER:
            return "not_configured"
        with self._lock:
            if self._pending_lock is not None:
                return "busy"
            now = time.monotonic()
            deadline = now + 3.2 if valid_until is None else min(now + 3.2, valid_until)
            if deadline <= now:
                return "unconfirmed"
            result = Future()
            self._pending_lock = (command_id, result, deadline)
            self._lock_sent = False
        try:
            return result.result(timeout=max(0, deadline - time.monotonic()))
        except TimeoutError:
            return "unconfirmed" if self._lock_sent else "tray_unavailable"
        finally:
            with self._lock:
                self._pending_lock = None

    def handle_request(self, raw: bytes, can_lock: bool = False) -> bytes:
        try:
            request = json.loads(raw.decode("utf-8"))
        except ValueError:
            request = {}
        if not isinstance(request, dict):
            request = {}
        with self._lock:
            if settings.LOCK_WINDOWS_USER and not can_lock:
                return b'{}'
            if can_lock:
                self._last_child_active = time.monotonic()
            if isinstance(request.get("state"), dict):
                self._state = request["state"]
            time_req = request.get("time_request")
            if isinstance(time_req, dict) and self.on_time_request:
                minutes = int(time_req.get("requested_minutes") or 15)
                reason = str(time_req.get("reason") or "Bé xin thêm thời gian từ khay hệ thống")[:255]
                threading.Thread(target=self.on_time_request, args=(minutes, reason), daemon=True).start()
            chat_items = request.get("chat_messages")
            if not isinstance(chat_items, list):
                chat_items = [request.get("chat_message")] if isinstance(request.get("chat_message"), dict) else []
            if self.on_chat_send:
                for chat in chat_items:
                    if isinstance(chat, dict) and str(chat.get("text") or "").strip():
                        threading.Thread(target=self.on_chat_send, args=(chat,), daemon=True).start()
            self._last_seen = time.monotonic()
            reply = {"status": dict(self._status)}
            if self._notifications:
                reply["notifications"] = list(self._notifications)
                self._notifications.clear()
            if can_lock and self._pending_lock:
                command_id, result, deadline = self._pending_lock
                ack = request.get("lock_result")
                if (self._lock_sent and not result.done() and isinstance(ack, dict)
                        and ack.get("id") == command_id
                        and ack.get("status") in ("applied", "windows_rejected", "unconfirmed", "tray_unavailable")):
                    result.set_result(ack["status"])
                elif not self._lock_sent and time.monotonic() < deadline:
                    reply["lock"] = {"id": command_id, "deadline": deadline, "user": settings.LOCK_WINDOWS_USER}
                    self._lock_sent = True
        return json.dumps(reply, ensure_ascii=False).encode("utf-8")

    def _can_lock(self, handle):
        if not settings.LOCK_WINDOWS_USER:
            return False
        import pywintypes
        import win32api
        import win32con
        import win32security
        import win32ts

        try:
            expected_sid, _, _ = win32security.LookupAccountName(None, settings.LOCK_WINDOWS_USER)
            win32security.ImpersonateNamedPipeClient(handle)
            try:
                token = win32security.OpenThreadToken(win32api.GetCurrentThread(), win32con.TOKEN_QUERY, True)
                try:
                    sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
                    session = win32security.GetTokenInformation(token, win32security.TokenSessionId)
                finally:
                    token.Close()
                return sid == expected_sid and session == win32ts.WTSGetActiveConsoleSessionId() and session != 0
            finally:
                win32security.RevertToSelf()
        except pywintypes.error:
            return False

    def start(self):
        self._thread = threading.Thread(target=self._serve, name="OGKPipeServer", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _serve(self):
        import pywintypes
        import win32file
        import win32pipe
        import win32security

        # SYSTEM & Administrators toàn quyền; người dùng đăng nhập tương tác (IU) được đọc/ghi.
        descriptor = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            "D:(A;;GA;;;SY)(A;;GA;;;BA)(A;;GRGW;;;IU)", win32security.SDDL_REVISION_1)
        attributes = win32security.SECURITY_ATTRIBUTES()
        attributes.SECURITY_DESCRIPTOR = descriptor
        while not self._stop.is_set():
            handle = None
            try:
                handle = win32pipe.CreateNamedPipe(
                    self.pipe_name, win32pipe.PIPE_ACCESS_DUPLEX,
                    win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT
                    | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
                    1, 65536, 65536, 0, attributes)
                win32pipe.ConnectNamedPipe(handle, None)
                _, data = win32file.ReadFile(handle, 65536)
                win32file.WriteFile(handle, self.handle_request(data, self._can_lock(handle)))
                win32file.FlushFileBuffers(handle)
            except pywintypes.error:
                time.sleep(0.5)
            finally:
                if handle is not None:
                    try:
                        win32pipe.DisconnectNamedPipe(handle)
                    except pywintypes.error:
                        pass
                    win32file.CloseHandle(handle)
