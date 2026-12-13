"""Cửa sổ nổi OGK phong cách Apple Liquid Glass ở góc trên bên phải màn hình cho trẻ.

Thiết kế kính mờ bo góc hiện đại đồng bộ với giao diện Web:
- Độ mờ xuyên thấu tự nhiên (-alpha) kết hợp cắt vùng bo góc Win32 (SetWindowRgn).
- Viền sáng phản chiếu (specular rim), thẻ Hero đếm ngược ánh xanh ngọc và nút capsule bóng nhẹ.
- Chế độ thu gọn (mini glass capsule) & mở rộng tích hợp chat trực tiếp 2 chiều kiểu phòng máy.
"""

from collections import deque
import ctypes
import queue
import threading
import time
from typing import Callable, Optional
from uuid import uuid4

FULL_WIDTH = 340
MINI_WIDTH = 236
MARGIN = 16
REQUEST_COOLDOWN_SEC = 30.0
CHAT_HISTORY_LIMIT = 40
GLASS_WINDOW_ALPHA = 0.96
GLASS_OUTER_BG = "#f6fbff"
GLASS_CARD_BG = "#f6fbff"
GLASS_HEADER_BG = "#e8f3fb"
FONT_FAMILY = "Segoe UI"


def format_countdown(seconds: Optional[int]) -> str:
    """Định dạng giây còn lại thành MM:SS hoặc HH:MM:SS."""
    if seconds is None:
        return "--:--"
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def hud_view_model(status: dict) -> dict:
    """Chuyển trạng thái từ service thành dữ liệu hiển thị cho HUD Liquid Glass."""
    status = dict(status or {})
    child_name = (status.get("child_name") or "").strip()
    title = f"{child_name} · OGK" if child_name else "OGK Đồng Hành"

    quota_min = int(status.get("quota_min") or 0)
    used_min = int(status.get("used_min") or 0)
    remaining_min = status.get("remaining_min")
    remaining_sec = status.get("remaining_sec")
    grace_left = status.get("quota_grace_left")
    online = bool(status.get("server_online"))
    next_sched = (status.get("next_schedule_text") or "").strip()

    if grace_left:
        timer_text = format_countdown(grace_left)
        subtitle = f"Hết giờ · còn {grace_left}s để lưu bài"
        badge_text, badge_fg, badge_bg = "Sắp khóa", "#be123c", "#ffe4e6"
        hero_bg, hero_border, timer_fg, bar_fg = "#fff1f2", "#fecdd3", "#be123c", "#f43f5e"
        urgent_grace = True
    elif status.get("paused"):
        timer_text = "Tạm nghỉ"
        subtitle = "Ba mẹ đang tạm mở giới hạn"
        badge_text, badge_fg, badge_bg = "Tạm nghỉ", "#4338ca", "#e0e7ff"
        hero_bg, hero_border, timer_fg, bar_fg = "#eef2ff", "#c7d2fe", "#3730a3", "#6366f1"
        urgent_grace = False
    elif status.get("schedule_lock"):
        timer_text = "Giờ nghỉ"
        subtitle = next_sched or "Đang ngoài khung giờ sử dụng"
        badge_text, badge_fg, badge_bg = "Đang nghỉ", "#b45309", "#fef3c7"
        hero_bg, hero_border, timer_fg, bar_fg = "#fffbeb", "#fde68a", "#b45309", "#f59e0b"
        urgent_grace = False
    elif status.get("quota_lock"):
        timer_text = "00:00"
        subtitle = "Đã hết thời gian hôm nay"
        badge_text, badge_fg, badge_bg = "Hết giờ", "#be123c", "#ffe4e6"
        hero_bg, hero_border, timer_fg, bar_fg = "#fff1f2", "#fecaca", "#be123c", "#f43f5e"
        urgent_grace = False
    elif status.get("state") == "locked":
        timer_text = "Đang khóa"
        subtitle = "Ba mẹ đang khóa thiết bị"
        badge_text, badge_fg, badge_bg = "Đã khóa", "#be123c", "#ffe4e6"
        hero_bg, hero_border, timer_fg, bar_fg = "#fff1f2", "#fecaca", "#be123c", "#f43f5e"
        urgent_grace = False
    elif remaining_sec is not None:
        timer_text = format_countdown(remaining_sec)
        low_time = remaining_min is not None and int(remaining_min) <= 10
        subtitle = f"Đã dùng {used_min}/{quota_min}p hôm nay" if quota_min else "Thời gian còn lại hôm nay"
        if low_time:
            badge_text, badge_fg, badge_bg = "Sắp hết giờ", "#c2410c", "#ffedd5"
            hero_bg, hero_border, timer_fg, bar_fg = "#fff7ed", "#fed7aa", "#c2410c", "#f97316"
        else:
            badge_text, badge_fg, badge_bg = "Hoạt động", "#047857", "#d1fae5"
            hero_bg, hero_border, timer_fg, bar_fg = "#e7f8f2", "#ffffff", "#065f46", "#10b981"
        urgent_grace = False
    elif remaining_min is not None:
        timer_text = format_countdown(int(remaining_min) * 60)
        subtitle = f"Đã dùng {used_min}/{quota_min}p hôm nay" if quota_min else "Thời gian còn lại hôm nay"
        badge_text, badge_fg, badge_bg = "Hoạt động", "#047857", "#d1fae5"
        hero_bg, hero_border, timer_fg, bar_fg = "#e7f8f2", "#ffffff", "#065f46", "#10b981"
        urgent_grace = False
    else:
        timer_text = "--:--"
        subtitle = "Đang đồng bộ chính sách..."
        badge_text, badge_fg, badge_bg = "Đang tải", "#475569", "#e2e8f0"
        hero_bg, hero_border, timer_fg, bar_fg = "#eff6fb", "#ffffff", "#334155", "#94a3b8"
        urgent_grace = False

    if quota_min > 0 and remaining_min is not None:
        progress_ratio = max(0.0, min(1.0, float(remaining_min) / float(quota_min)))
    elif grace_left or status.get("quota_lock"):
        progress_ratio = 0.0
    else:
        progress_ratio = 1.0

    conn_text = "Đã kết nối" if online else "Ngoại tuyến"
    conn_fg = "#059669" if online else "#64748b"
    return {
        "title": title,
        "timer_text": timer_text,
        "subtitle": subtitle,
        "schedule_text": next_sched,
        "badge_text": badge_text,
        "badge_fg": badge_fg,
        "badge_bg": badge_bg,
        "hero_bg": hero_bg,
        "hero_border": hero_border,
        "timer_fg": timer_fg,
        "bar_fg": bar_fg,
        "progress_ratio": progress_ratio,
        "conn_text": conn_text,
        "conn_fg": conn_fg,
        "is_online": online,
        "urgent_grace": urgent_grace,
    }


def _rounded_rect_coords(x1: float, y1: float, x2: float, y2: float, r: float) -> list[float]:
    """Tọa độ đa giác làm trơn góc cho Canvas.create_polygon(..., smooth=True)."""
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1, x1 + r, y1,
        x2 - r, y1, x2 - r, y1,
        x2, y1,
        x2, y1 + r, x2, y1 + r,
        x2, y2 - r, x2, y2 - r,
        x2, y2,
        x2 - r, y2, x2 - r, y2,
        x1 + r, y2, x1 + r, y2,
        x1, y2,
        x1, y2 - r, x1, y2 - r,
        x1, y1 + r, x1, y1 + r,
        x1, y1,
    ]


def _draw_rounded_rect(canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kwargs):
    return canvas.create_polygon(_rounded_rect_coords(x1, y1, x2, y2, r), smooth=True, **kwargs)


class _RoundedPillButton:
    """Nút capsule Liquid Glass vẽ trên Canvas kèm viền sáng phản chiếu phía trên."""

    def __init__(self, parent, width: int, height: int, text: str, command: Callable[[], None],
                 *, bg: str, hover_bg: str, fg: str, border: str = "", gloss_color: str = "",
                 radius: int = 16, font_size: int = 9, bold: bool = True, surface_bg: str = GLASS_CARD_BG):
        import tkinter as tk
        self._command = command
        self._bg = bg
        self._hover_bg = hover_bg
        self._fg = fg
        self._border = border or bg
        self._disabled = False
        self._hovering = False
        self.canvas = tk.Canvas(
            parent, width=width, height=height, bg=surface_bg,
            highlightthickness=0, bd=0, cursor="hand2",
        )
        font = (FONT_FAMILY, font_size, "bold") if bold else (FONT_FAMILY, font_size)
        self._rect_id = _draw_rounded_rect(
            self.canvas, 1, 1, width - 2, height - 2, radius,
            fill=bg, outline=self._border, width=1,
        )
        self._gloss_id = None
        if gloss_color:
            self._gloss_id = self.canvas.create_line(
                max(8, radius), 2, max(10, width - max(8, radius)), 2,
                fill=gloss_color, width=1,
            )
        self._text_id = self.canvas.create_text(
            width // 2, height // 2, text=text, fill=fg, font=font,
        )
        items = [self._rect_id, self._text_id] + ([self._gloss_id] if self._gloss_id else [])
        for tag in items:
            self.canvas.tag_bind(tag, "<Enter>", lambda _e: self._set_hover(True))
            self.canvas.tag_bind(tag, "<Leave>", lambda _e: self._set_hover(False))
            self.canvas.tag_bind(tag, "<Button-1>", self._on_click)

    def _set_hover(self, entering: bool):
        self._hovering = entering
        if not self._disabled:
            self.canvas.itemconfigure(self._rect_id, fill=self._hover_bg if entering else self._bg)

    def _on_click(self, _event=None):
        if not self._disabled and self._command:
            self._command()

    def configure(self, *, text: Optional[str] = None, disabled: Optional[bool] = None,
                  bg: Optional[str] = None, hover_bg: Optional[str] = None, fg: Optional[str] = None):
        if text is not None:
            self.canvas.itemconfigure(self._text_id, text=text)
        if bg is not None:
            self._bg = bg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        if fg is not None:
            self._fg = fg
            self.canvas.itemconfigure(self._text_id, fill=fg)
        if disabled is not None:
            self._disabled = disabled
            self.canvas.configure(cursor="" if disabled else "hand2")
            fill = "#e2e8f0" if disabled else (self._hover_bg if self._hovering else self._bg)
            text_fg = "#94a3b8" if disabled else self._fg
            outline = "#cbd5e1" if disabled else (self._border if not bg else bg)
            self.canvas.itemconfigure(self._rect_id, fill=fill, outline=outline)
            self.canvas.itemconfigure(self._text_id, fill=text_fg)
        elif bg is not None:
            self.canvas.itemconfigure(self._rect_id, fill=self._hover_bg if self._hovering else self._bg)


def _enable_dpi_awareness() -> None:
    """Bật Per-Monitor DPI Awareness để chữ và đường nét sắc nét trên màn hình scale > 100%."""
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


def _top_level_hwnd(root) -> int:
    """Lấy HWND cửa sổ cấp cao nhất thực sự (GA_ROOT=2) thay vì khung con nội bộ của Tk."""
    hwnd = int(root.winfo_id())
    try:
        root_hwnd = ctypes.windll.user32.GetAncestor(ctypes.c_void_p(hwnd), 2)
        if root_hwnd:
            return int(root_hwnd)
    except Exception:
        pass
    return hwnd


def _window_scale(root) -> float:
    """Tính hệ số scale DPI thực tế của cửa sổ (ví dụ 1.25 ở 125% / 120 DPI)."""
    try:
        hwnd = _top_level_hwnd(root)
        dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd))
        if dpi and dpi >= 96:
            return float(dpi) / 96.0
    except Exception:
        pass
    return 1.0


def _apply_dwm_corner_hint(hwnd: int) -> bool:
    """Bật bo góc phần cứng Windows 11 DWM kèm viền kính mảnh trên cửa sổ cấp cao nhất."""
    try:
        dwmapi = ctypes.windll.dwmapi
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
        DWMWCP_ROUND = ctypes.c_int(2)
        hr = dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(DWMWCP_ROUND),
            ctypes.sizeof(DWMWCP_ROUND),
        )
        if hr == 0:
            # DWMWA_BORDER_COLOR = 34; BGR của #c5dce9 -> 0x00e9dcc5
            DWMWA_BORDER_COLOR = 34
            border_bgr = ctypes.c_uint(0x00E9DCC5)
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(DWMWA_BORDER_COLOR),
                ctypes.byref(border_bgr),
                ctypes.sizeof(border_bgr),
            )
            return True
    except Exception:
        pass
    return False


def _apply_round_region(hwnd: int, width: int, height: int, radius: int) -> None:
    """Fallback cho Windows 10: cắt vùng bo góc trực tiếp trên top-level HWND."""
    try:
        gdi32 = ctypes.windll.gdi32
        user32 = ctypes.windll.user32
        rgn = gdi32.CreateRoundRectRgn(0, 0, int(width) + 1, int(height) + 1, int(radius) * 2, int(radius) * 2)
        if rgn:
            user32.SetWindowRgn(ctypes.c_void_p(hwnd), ctypes.c_void_p(rgn), True)
    except Exception:
        pass


class ChildHudWidget:
    """Widget nổi góc trên bên phải màn hình, thiết kế Apple Liquid Glass + chat 2 chiều."""

    def __init__(self, on_request_time: Callable[[], None], on_open_portal: Callable[[], None],
                 on_send_chat: Optional[Callable[[dict], None]] = None):
        self.on_request_time = on_request_time
        self.on_open_portal = on_open_portal
        self.on_send_chat = on_send_chat
        self._queue: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._root = None
        self._status: dict = {}
        self._collapsed = False
        self._notice_text = ""
        self._notice_alert = False
        self._notice_until = 0.0
        self._cooldown_until = 0.0
        self._drag_offset = (0, 0)
        self._custom_pos: Optional[tuple[int, int]] = None
        self._scale: float = 1.0
        self._dwm_rounded: bool = False

        self._chat_messages: deque[dict] = deque(maxlen=CHAT_HISTORY_LIMIT)
        self._seen_chat_ids: deque[str] = deque(maxlen=200)
        self._unread_chat = 0
        self._chat_placeholder = "Nhắn trực tiếp cho Ba Mẹ..."
        self._placeholder_active = True

    # ---------- API điều khiển từ luồng Pipe/Service ----------
    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="OGKHud", daemon=True)
            self._thread.start()
        return self

    def update_status(self, status: dict) -> None:
        self._status = dict(status or {})
        if self._status.get("quota_grace_left"):
            self._collapsed = False
            self._unread_chat = 0
        self._queue.put(("status", self._status))

    def push_notice(self, text: str, *, alert: bool = False, duration_sec: float = 10.0) -> None:
        self._notice_text = str(text or "")
        self._notice_alert = bool(alert)
        self._notice_until = time.monotonic() + duration_sec
        if alert:
            self._collapsed = False
        self._queue.put(("notice", None))

    def push_chat_message(self, *, sender: str, text: str, timestamp: str = "", message_id: str = "") -> bool:
        """Nhận tin nhắn hai chiều để hiển thị ngay trên khung chat của HUD."""
        clean_text = str(text or "").strip()[:1000]
        if not clean_text:
            return False
        msg_id = str(message_id or "").strip()[:64]
        if msg_id:
            if msg_id in self._seen_chat_ids:
                return False
            self._seen_chat_ids.append(msg_id)
        item = {
            "message_id": msg_id or uuid4().hex[:16],
            "sender": "parent" if sender == "parent" else "child",
            "text": clean_text,
            "timestamp": str(timestamp or time.strftime("%H:%M")),
        }
        self._chat_messages.append(item)
        if item["sender"] == "parent" and self._collapsed:
            self._unread_chat += 1
        self._queue.put(("chat", item))
        return True

    def toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        if not self._collapsed:
            self._unread_chat = 0
        self._queue.put(("toggle", self._collapsed))

    def _handle_request_click(self) -> None:
        now = time.monotonic()
        if now < self._cooldown_until:
            return
        self._cooldown_until = now + REQUEST_COOLDOWN_SEC
        try:
            self.on_request_time()
            self.push_notice("✓ Đã gửi yêu cầu xin thêm 15 phút tới Ba Mẹ.", alert=False, duration_sec=6.0)
        except Exception:
            self._cooldown_until = 0.0
        self._queue.put(("refresh", None))

    def _submit_chat_text(self, text: str) -> Optional[dict]:
        """Tạo payload chat chuẩn và đẩy ra callback về server/service."""
        clean = str(text or "").strip()[:1000]
        if not clean:
            return None
        msg_id = f"hud-{int(time.time() * 1000)}-{uuid4().hex[:8]}"
        ts_full = time.strftime("%H:%M:%S %d/%m/%Y")
        item = {
            "message_id": msg_id,
            "sender": "child",
            "text": clean,
            "timestamp": ts_full,
        }
        self.push_chat_message(
            sender="child",
            text=clean,
            timestamp=time.strftime("%H:%M"),
            message_id=msg_id,
        )
        if self.on_send_chat:
            try:
                self.on_send_chat(item)
            except Exception:
                self.push_notice("⚠ Chưa gửi được tin nhắn, thử lại sau ít giây.", alert=False, duration_sec=5.0)
        return item

    def _px(self, value: float) -> int:
        return max(1, int(round(value * self._scale)))

    # ---------- Vòng đời Tkinter ----------
    def _run(self) -> None:
        _enable_dpi_awareness()
        try:
            import tkinter as tk
        except Exception:
            return

        self._tk = tk
        root = tk.Tk()
        self._root = root
        root.title("OGK")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=GLASS_CARD_BG)
        self._scale = _window_scale(root)
        try:
            root.attributes("-alpha", GLASS_WINDOW_ALPHA)
        except tk.TclError:
            pass

        self._build_ui(root)
        root.update_idletasks()
        self._dwm_rounded = _apply_dwm_corner_hint(_top_level_hwnd(root))
        self._refresh_ui()
        root.after(150, self._poll)
        try:
            root.mainloop()
        except Exception:
            pass

    def _build_ui(self, root) -> None:
        tk = self._tk
        s = self._px
        full_w = s(FULL_WIDTH)
        full_h = s(474)
        mini_w = s(MINI_WIDTH)
        mini_h = s(50)

        # ===== CHẾ ĐỘ MỞ RỘNG (LIQUID GLASS PANEL + CHAT 2 CHIỀU) =====
        self._full_canvas = tk.Canvas(
            root, width=full_w, height=full_h, bg=GLASS_CARD_BG, highlightthickness=0, bd=0,
        )
        # Nền tràn mép đồng màu với cửa sổ để bo góc phần cứng DWM không bao giờ lộ viền vuông
        self._full_bg_id = self._full_canvas.create_rectangle(
            0, 0, full_w, full_h, fill=GLASS_CARD_BG, outline="",
        )
        self._full_rim_id = self._full_canvas.create_line(
            s(12), s(1), full_w - s(12), s(1), fill="#ffffff", width=1,
        )
        # Dải đầu Liquid Glass xanh ngọc ánh sáng
        self._full_header_bg = _draw_rounded_rect(
            self._full_canvas, s(9), s(9), full_w - s(10), s(56), s(15),
            fill=GLASS_HEADER_BG, outline="#ffffff", width=1,
        )

        self._full_inner = tk.Frame(self._full_canvas, bg=GLASS_CARD_BG, bd=0, highlightthickness=0)
        self._full_win_id = self._full_canvas.create_window(
            s(14), s(12), anchor="nw", width=full_w - s(28), window=self._full_inner,
        )

        # --- Header ---
        header = tk.Frame(self._full_inner, bg=GLASS_HEADER_BG, cursor="fleur")
        header.pack(fill="x", pady=(s(2), s(10)))
        header.bind("<Button-1>", self._start_drag)
        header.bind("<B1-Motion>", self._on_drag)

        title_col = tk.Frame(header, bg=GLASS_HEADER_BG)
        title_col.pack(side="left", fill="x", expand=True, padx=(s(8), s(4)), pady=s(4))
        title_col.bind("<Button-1>", self._start_drag)
        title_col.bind("<B1-Motion>", self._on_drag)

        title_line = tk.Frame(title_col, bg=GLASS_HEADER_BG)
        title_line.pack(fill="x")
        dot_sz = s(10)
        self._conn_dot = tk.Canvas(title_line, width=dot_sz, height=dot_sz, bg=GLASS_HEADER_BG, highlightthickness=0)
        self._conn_dot_oval = self._conn_dot.create_oval(1, 1, dot_sz - 1, dot_sz - 1, fill="#10b981", outline="")
        self._conn_dot.pack(side="left", padx=(0, s(6)))

        self._title_lbl = tk.Label(
            title_line, text="OGK Đồng Hành", bg=GLASS_HEADER_BG, fg="#0b1526",
            font=(FONT_FAMILY, 10, "bold"), anchor="w",
        )
        self._title_lbl.pack(side="left")
        self._title_lbl.bind("<Button-1>", self._start_drag)
        self._title_lbl.bind("<B1-Motion>", self._on_drag)

        self._conn_lbl = tk.Label(
            title_col, text="Ngoại tuyến", bg=GLASS_HEADER_BG, fg="#64748b",
            font=(FONT_FAMILY, 8), anchor="w",
        )
        self._conn_lbl.pack(fill="x", padx=(s(16), 0))

        self._badge_lbl = tk.Label(
            header, text="Hoạt động", bg="#d1fae5", fg="#047857",
            font=(FONT_FAMILY, 8, "bold"), padx=s(9), pady=s(3),
        )
        self._badge_lbl.pack(side="left", padx=(0, s(6)), pady=s(4))

        self._collapse_btn = _RoundedPillButton(
            header, s(30), s(26), "—", self.toggle_collapse,
            bg="#ffffff", hover_bg="#dbeafe", fg="#0f172a",
            border="#cde1f0", gloss_color="#ffffff", radius=s(13), font_size=9, surface_bg=GLASS_HEADER_BG,
        )
        self._collapse_btn.canvas.pack(side="right", padx=(0, s(6)), pady=s(4))

        # --- Hero Timer Card (Kính ngọc trong + viền sáng) ---
        hero_w = full_w - s(28)
        hero_h = s(104)
        self._hero_canvas = tk.Canvas(
            self._full_inner, width=hero_w, height=hero_h, bg=GLASS_CARD_BG, highlightthickness=0, bd=0,
        )
        self._hero_canvas.pack(fill="x", pady=(0, s(8)))
        self._hero_rect = _draw_rounded_rect(
            self._hero_canvas, 1, 1, hero_w - 2, hero_h - 2, s(18),
            fill="#e7f8f2", outline="#ffffff", width=1,
        )
        self._hero_gloss_line = self._hero_canvas.create_line(
            s(18), s(2), hero_w - s(18), s(2), fill="#ffffff", width=1,
        )
        self._hero_caption_id = self._hero_canvas.create_text(
            s(14), s(17), anchor="w", text="THỜI GIAN CÒN LẠI", fill="#475569",
            font=(FONT_FAMILY, 8, "bold"),
        )
        self._hero_sched_id = self._hero_canvas.create_text(
            hero_w - s(14), s(17), anchor="e", text="", fill="#047857",
            font=(FONT_FAMILY, 8, "bold"),
        )
        self._hero_timer_id = self._hero_canvas.create_text(
            s(14), s(49), anchor="w", text="--:--", fill="#065f46",
            font=(FONT_FAMILY, 21, "bold"),
        )
        self._hero_sub_id = self._hero_canvas.create_text(
            hero_w - s(14), s(52), anchor="e", text="", fill="#475569",
            font=(FONT_FAMILY, 8),
        )
        self._bar_x1, self._bar_x2, self._bar_y1, self._bar_y2 = s(14), hero_w - s(14), s(80), s(88)
        _draw_rounded_rect(
            self._hero_canvas, self._bar_x1, self._bar_y1, self._bar_x2, self._bar_y2, s(4),
            fill="#d4eee3", outline="#ffffff", width=1,
        )
        self._hero_bar_fill = _draw_rounded_rect(
            self._hero_canvas, self._bar_x1, self._bar_y1, self._bar_x2, self._bar_y2, s(4),
            fill="#10b981", outline="", width=0,
        )

        # --- Hàng 2 nút hành động Capsule Liquid Glass ---
        btn_row = tk.Frame(self._full_inner, bg=GLASS_CARD_BG)
        btn_row.pack(fill="x", pady=(0, s(8)))
        half_w = (hero_w - s(8)) // 2
        self._req_btn = _RoundedPillButton(
            btn_row, half_w, s(34), "+ Xin thêm 15p", self._handle_request_click,
            bg="#0f9f76", hover_bg="#059669", fg="#ffffff", border="#0d9488",
            gloss_color="#6ee7b7", radius=s(16), font_size=9, surface_bg=GLASS_CARD_BG,
        )
        self._req_btn.canvas.pack(side="left")
        self._portal_btn = _RoundedPillButton(
            btn_row, half_w, s(34), "Cổng học tập", self.on_open_portal,
            bg="#ffffff", hover_bg="#e0f2fe", fg="#0b1526", border="#cde1f0",
            gloss_color="#ffffff", radius=s(16), font_size=9, surface_bg=GLASS_CARD_BG,
        )
        self._portal_btn.canvas.pack(side="right")

        # --- Khung Chat Trực Tiếp Kiểu Phòng Máy (Frosted Glass Box) ---
        chat_box_h = s(224)
        chat_surface = "#edf5fc"
        self._chat_shell = tk.Canvas(
            self._full_inner, width=hero_w, height=chat_box_h, bg=GLASS_CARD_BG, highlightthickness=0, bd=0,
        )
        self._chat_shell.pack(fill="x")
        _draw_rounded_rect(
            self._chat_shell, 1, 1, hero_w - 2, chat_box_h - 2, s(18),
            fill=chat_surface, outline="#ffffff", width=1,
        )

        chat_inner = tk.Frame(self._chat_shell, bg=chat_surface)
        self._chat_shell.create_window(
            s(10), s(8), anchor="nw", width=hero_w - s(20), height=chat_box_h - s(16), window=chat_inner,
        )

        chat_top = tk.Frame(chat_inner, bg=chat_surface)
        chat_top.pack(fill="x", pady=(0, s(4)))
        tk.Label(
            chat_top, text="💬 Nhắn với Ba Mẹ", bg=chat_surface, fg="#0b1526",
            font=(FONT_FAMILY, 9, "bold"),
        ).pack(side="left")
        tk.Label(
            chat_top, text="Enter để gửi", bg=chat_surface, fg="#64748b",
            font=(FONT_FAMILY, 8),
        ).pack(side="right")

        msg_wrap = tk.Frame(chat_inner, bg=chat_surface, height=s(112))
        msg_wrap.pack(fill="x", expand=False)
        msg_wrap.pack_propagate(False)

        self._chat_scroll_canvas = tk.Canvas(msg_wrap, bg=chat_surface, highlightthickness=0, bd=0)
        self._chat_scrollbar = tk.Scrollbar(
            msg_wrap, orient="vertical", command=self._chat_scroll_canvas.yview, width=s(10),
        )
        self._chat_list = tk.Frame(self._chat_scroll_canvas, bg=chat_surface)
        self._chat_list.bind(
            "<Configure>",
            lambda _e: self._chat_scroll_canvas.configure(scrollregion=self._chat_scroll_canvas.bbox("all")),
        )
        self._chat_list_win = self._chat_scroll_canvas.create_window(
            (0, 0), window=self._chat_list, anchor="nw", width=hero_w - s(34),
        )
        self._chat_scroll_canvas.configure(yscrollcommand=self._chat_scrollbar.set)
        self._chat_scroll_canvas.pack(side="left", fill="both", expand=True)
        self._chat_scrollbar.pack(side="right", fill="y")
        self._chat_scroll_canvas.bind(
            "<MouseWheel>",
            lambda e: self._chat_scroll_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"),
        )

        quick_row = tk.Frame(chat_inner, bg=chat_surface)
        quick_row.pack(fill="x", pady=(s(4), s(5)))
        for chip_width, chip_label in ((76, "Dạ vâng ạ"), (116, "Con học xong rồi"), (78, "Ba mẹ ơi")):
            chip_btn = _RoundedPillButton(
                quick_row, s(chip_width), s(22), chip_label,
                lambda txt=chip_label: self._send_quick_chat(txt),
                bg="#ffffff", hover_bg="#dbeafe", fg="#1e293b",
                border="#d3e4f2", gloss_color="#ffffff", radius=s(11), font_size=8, bold=False,
                surface_bg=chat_surface,
            )
            chip_btn.canvas.pack(side="left", padx=(0, s(4)))

        input_row = tk.Frame(chat_inner, bg=chat_surface)
        input_row.pack(fill="x", pady=(s(2), 0))

        entry_w = hero_w - s(86)
        entry_h = s(32)
        self._entry_shell = tk.Canvas(input_row, width=entry_w, height=entry_h, bg=chat_surface, highlightthickness=0, bd=0)
        self._entry_shell.pack(side="left")
        self._entry_rect = _draw_rounded_rect(
            self._entry_shell, 1, 1, entry_w - 2, entry_h - 2, s(15),
            fill="#ffffff", outline="#cbd5e1", width=1,
        )
        self._chat_entry = tk.Entry(
            self._entry_shell, bg="#ffffff", fg="#94a3b8", insertbackground="#0b1526",
            bd=0, highlightthickness=0, font=(FONT_FAMILY, 9),
        )
        self._chat_entry.insert(0, self._chat_placeholder)
        self._entry_shell.create_window(s(12), entry_h // 2, anchor="w", width=entry_w - s(24), window=self._chat_entry)
        self._chat_entry.bind("<Button-1>", self._focus_chat_entry)
        self._chat_entry.bind("<FocusIn>", self._on_entry_focus_in)
        self._chat_entry.bind("<FocusOut>", self._on_entry_focus_out)
        self._chat_entry.bind("<Return>", self._on_enter_send)

        self._send_btn = _RoundedPillButton(
            input_row, s(58), entry_h, "Gửi", self._on_send_clicked,
            bg="#0284c7", hover_bg="#0ea5e9", fg="#ffffff", border="#0369a1",
            gloss_color="#7dd3fc", radius=s(15), font_size=9, surface_bg=chat_surface,
        )
        self._send_btn.canvas.pack(side="right")

        self._notice_lbl = tk.Label(
            self._full_inner, text="", bg="#fef3c7", fg="#92400e",
            font=(FONT_FAMILY, 8, "bold"), anchor="w", justify="left",
            wraplength=hero_w - s(16), padx=s(10), pady=s(6),
        )

        # ===== CHẾ ĐỘ THU GỌN (MINI LIQUID GLASS CAPSULE) =====
        self._mini_canvas = tk.Canvas(
            root, width=mini_w, height=mini_h, bg=GLASS_CARD_BG, highlightthickness=0, bd=0,
        )
        self._mini_rect = self._mini_canvas.create_rectangle(
            0, 0, mini_w, mini_h, fill=GLASS_CARD_BG, outline="",
        )
        self._mini_canvas.create_line(
            s(10), s(1), mini_w - s(10), s(1), fill="#ffffff", width=1,
        )
        self._mini_frame = tk.Frame(self._mini_canvas, bg=GLASS_CARD_BG, cursor="fleur")
        self._mini_canvas.create_window(
            s(12), s(9), anchor="nw", width=mini_w - s(24), height=s(32), window=self._mini_frame,
        )
        self._mini_frame.bind("<Button-1>", self._start_drag)
        self._mini_frame.bind("<B1-Motion>", self._on_drag)

        self._mini_dot = tk.Canvas(self._mini_frame, width=dot_sz, height=dot_sz, bg=GLASS_CARD_BG, highlightthickness=0)
        self._mini_dot_oval = self._mini_dot.create_oval(1, 1, dot_sz - 1, dot_sz - 1, fill="#10b981", outline="")
        self._mini_dot.pack(side="left", padx=(s(2), s(6)))

        self._mini_lbl = tk.Label(
            self._mini_frame, text="OGK · --:--", bg=GLASS_CARD_BG, fg="#0b1526",
            font=(FONT_FAMILY, 9, "bold"), anchor="w",
        )
        self._mini_lbl.pack(side="left", fill="x", expand=True)
        self._mini_lbl.bind("<Button-1>", self._start_drag)
        self._mini_lbl.bind("<B1-Motion>", self._on_drag)

        self._mini_unread_lbl = tk.Label(
            self._mini_frame, text="", bg="#dbeafe", fg="#0369a1",
            font=(FONT_FAMILY, 8, "bold"), padx=s(6), pady=s(2), cursor="hand2",
        )
        self._mini_unread_lbl.bind("<Button-1>", lambda _e: self.toggle_collapse())

        self._expand_btn = _RoundedPillButton(
            self._mini_frame, s(44), s(24), "Mở", self.toggle_collapse,
            bg="#e7f8f2", hover_bg="#d1fae5", fg="#047857", border="#a7f3d0",
            gloss_color="#ffffff", radius=s(12), font_size=8, surface_bg=GLASS_CARD_BG,
        )
        self._expand_btn.canvas.pack(side="right", padx=(s(4), 0))

        self._render_chat_history()

    # ---------- Xử lý kéo thả, focus nhập liệu, chat ----------
    def _start_drag(self, event) -> None:
        if self._root is None:
            return
        self._drag_offset = (event.x_root - self._root.winfo_x(), event.y_root - self._root.winfo_y())

    def _on_drag(self, event) -> None:
        if self._root is None:
            return
        x = max(0, event.x_root - self._drag_offset[0])
        y = max(0, event.y_root - self._drag_offset[1])
        self._custom_pos = (x, y)
        self._root.geometry(f"+{x}+{y}")

    def _focus_chat_entry(self, _event=None) -> None:
        if self._root is not None:
            self._root.focus_force()
            self._chat_entry.focus_set()

    def _on_entry_focus_in(self, _event=None) -> None:
        self._entry_shell.itemconfigure(self._entry_rect, outline="#0ea5e9", width=2)
        if self._placeholder_active:
            self._placeholder_active = False
            self._chat_entry.delete(0, "end")
            self._chat_entry.configure(fg="#0b1526")

    def _on_entry_focus_out(self, _event=None) -> None:
        self._entry_shell.itemconfigure(self._entry_rect, outline="#cbd5e1", width=1)
        if not self._chat_entry.get().strip():
            self._placeholder_active = True
            self._chat_entry.delete(0, "end")
            self._chat_entry.insert(0, self._chat_placeholder)
            self._chat_entry.configure(fg="#94a3b8")

    def _on_enter_send(self, _event=None):
        self._on_send_clicked()
        return "break"

    def _on_send_clicked(self) -> None:
        if self._placeholder_active:
            return
        text = self._chat_entry.get().strip()
        if not text:
            return
        self._chat_entry.delete(0, "end")
        self._submit_chat_text(text)

    def _send_quick_chat(self, text: str) -> None:
        self._submit_chat_text(text)

    def _render_chat_history(self) -> None:
        tk = self._tk
        chat_surface = "#edf5fc"
        for child in self._chat_list.winfo_children():
            child.destroy()

        s = self._px
        if not self._chat_messages:
            tk.Label(
                self._chat_list,
                text="Chưa có tin nhắn. Bé có thể nhắn trực tiếp cho Ba Mẹ tại đây!",
                bg=chat_surface, fg="#64748b", font=(FONT_FAMILY, 8),
                wraplength=s(260), justify="center", pady=s(24),
            ).pack(fill="both", expand=True)
            return

        for msg in self._chat_messages:
            is_child = msg.get("sender") == "child"
            row = tk.Frame(self._chat_list, bg=chat_surface)
            row.pack(fill="x", pady=s(3), padx=s(2))

            bubble_bg = "#0ea5e9" if is_child else "#ffffff"
            text_fg = "#ffffff" if is_child else "#0b1526"
            meta_fg = "#0369a1" if is_child else "#475569"
            who = "Con" if is_child else "Ba Mẹ"
            ts_short = str(msg.get("timestamp") or "")[:5]

            col = tk.Frame(row, bg=chat_surface)
            col.pack(side="right" if is_child else "left", anchor="e" if is_child else "w")

            tk.Label(
                col, text=f"{who} · {ts_short}" if ts_short else who,
                bg=chat_surface, fg=meta_fg, font=(FONT_FAMILY, 8, "bold"),
            ).pack(anchor="e" if is_child else "w", padx=s(4))

            bubble = tk.Label(
                col, text=msg.get("text", ""), bg=bubble_bg, fg=text_fg,
                font=(FONT_FAMILY, 9), wraplength=s(216), justify="left",
                padx=s(10), pady=s(5),
            )
            bubble.pack(anchor="e" if is_child else "w")

        self._chat_scroll_canvas.update_idletasks()
        self._chat_scroll_canvas.yview_moveto(1.0)

    def _poll(self) -> None:
        if self._root is None:
            return
        dirty = False
        chat_dirty = False
        while True:
            try:
                kind, _payload = self._queue.get_nowait()
                dirty = True
                if kind == "chat":
                    chat_dirty = True
            except queue.Empty:
                break
        if self._notice_text and time.monotonic() >= self._notice_until:
            self._notice_text = ""
            dirty = True
        if time.monotonic() < self._cooldown_until:
            dirty = True
        if chat_dirty:
            self._render_chat_history()
        if dirty:
            self._refresh_ui()
        self._root.after(200, self._poll)

    def _refresh_ui(self) -> None:
        if self._root is None:
            return
        vm = hud_view_model(self._status)
        s = self._px
        if self._collapsed:
            self._full_canvas.pack_forget()
            self._mini_canvas.pack()
            self._mini_dot.itemconfigure(
                self._mini_dot_oval, fill="#10b981" if vm["is_online"] else "#94a3b8",
            )
            self._mini_lbl.configure(
                text=f"OGK · {vm['timer_text']}",
                fg=vm["timer_fg"] if vm["urgent_grace"] else "#0b1526",
            )
            if self._unread_chat > 0:
                self._mini_unread_lbl.configure(text=f"💬 {self._unread_chat}")
                self._mini_unread_lbl.pack(side="left", padx=(s(2), s(2)))
            else:
                self._mini_unread_lbl.pack_forget()
            width, height = s(MINI_WIDTH), s(50)
        else:
            self._mini_canvas.pack_forget()
            self._full_canvas.pack()
            self._title_lbl.configure(text=vm["title"])
            self._conn_lbl.configure(text=vm["conn_text"], fg=vm["conn_fg"])
            self._conn_dot.itemconfigure(
                self._conn_dot_oval, fill="#10b981" if vm["is_online"] else "#94a3b8",
            )
            self._badge_lbl.configure(text=vm["badge_text"], bg=vm["badge_bg"], fg=vm["badge_fg"])

            self._hero_canvas.itemconfigure(self._hero_rect, fill=vm["hero_bg"], outline=vm["hero_border"])
            self._hero_canvas.itemconfigure(self._hero_timer_id, text=vm["timer_text"], fill=vm["timer_fg"])
            self._hero_canvas.itemconfigure(self._hero_sub_id, text=vm["subtitle"])
            self._hero_canvas.itemconfigure(self._hero_sched_id, text=vm["schedule_text"])

            ratio = vm["progress_ratio"]
            bar_right = self._bar_x1 + max(float(s(8)), (self._bar_x2 - self._bar_x1) * ratio)
            if ratio <= 0.0:
                bar_right = self._bar_x1 + float(s(4))
            self._hero_canvas.coords(
                self._hero_bar_fill,
                *_rounded_rect_coords(self._bar_x1, self._bar_y1, bar_right, self._bar_y2, s(4)),
            )
            self._hero_canvas.itemconfigure(self._hero_bar_fill, fill=vm["bar_fg"])

            remain_cd = int(max(0.0, self._cooldown_until - time.monotonic()))
            if remain_cd > 0:
                self._req_btn.configure(text=f"Đã gửi ({remain_cd}s)", disabled=True)
            else:
                self._req_btn.configure(text="+ Xin thêm 15p", disabled=False)

            has_notice = bool(self._notice_text and time.monotonic() < self._notice_until)
            if has_notice:
                bg, fg = ("#ffe4e6", "#9f1239") if self._notice_alert else ("#ecfdf5", "#065f46")
                self._notice_lbl.configure(text=self._notice_text, bg=bg, fg=fg)
                self._notice_lbl.pack(fill="x", pady=(s(8), 0))
            else:
                self._notice_lbl.pack_forget()

            self._full_inner.update_idletasks()
            inner_h = self._full_inner.winfo_reqheight()
            width = s(FULL_WIDTH)
            height = max(s(462), inner_h + s(26))
            self._full_canvas.configure(width=width, height=height)
            self._full_canvas.coords(self._full_bg_id, 0, 0, width, height)

        self._position_window(width, height)
        self._root.update_idletasks()
        top_hwnd = _top_level_hwnd(self._root)
        if not self._dwm_rounded:
            self._dwm_rounded = _apply_dwm_corner_hint(top_hwnd)
        if not self._dwm_rounded:
            _apply_round_region(top_hwnd, width, height, s(22 if self._collapsed else 20))

    def _position_window(self, width: int, height: int) -> None:
        if self._root is None:
            return
        margin = self._px(MARGIN)
        if self._custom_pos is not None:
            x, y = self._custom_pos
        else:
            screen_w = self._root.winfo_screenwidth()
            x = max(0, screen_w - width - margin)
            y = margin
        self._root.geometry(f"{width}x{height}+{x}+{y}")
