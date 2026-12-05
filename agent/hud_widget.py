"""
Cửa sổ nổi "Bảng giờ OGK" ở góc trên bên phải màn hình máy trẻ (kiểu bảng giờ quán net, nền sáng).

- Chỉ hiển thị minh bạch thời gian còn lại, tiến độ, lịch tuần, trạng thái kết nối, lý do chặn gần nhất
  và 2 nút thao tác nhanh ("Xin thêm 15p", "Cổng học tập").
- Có nút thu gọn thành thanh mini pill để không che góc phải cửa sổ khác; tự mở lại khi vào ân hạn 60 giây.
- Không có nút tắt hoàn toàn (tuân thủ nguyên tắc minh bạch chống phần mềm ẩn F5-6).
"""

import threading
import time
from typing import Callable, Optional


def format_countdown(seconds: Optional[int]) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def hud_view_model(status: Optional[dict]) -> dict:
    """Chuyển dict trạng thái từ AgentEngine thành dữ liệu hiển thị nhất quán (dễ kiểm thử đơn vị)."""
    st = status or {}
    if not st:
        return {
            "title": "Bảng giờ OGK",
            "badge_text": "Chờ kết nối",
            "badge_bg": "#f1f5f2",
            "badge_fg": "#596c67",
            "timer_label": "TRẠNG THÁI DỊCH VỤ",
            "timer_text": "--:--",
            "timer_fg": "#596c67",
            "hero_bg": "#f4f7f5",
            "hero_border": "#dce6df",
            "progress_ratio": 0.0,
            "bar_fg": "#0f766e",
            "used_text": "Đã dùng: --",
            "quota_text": "Hạn mức: --",
            "schedule_text": "Đang chờ đồng bộ từ Agent Service...",
            "conn_text": "○ Chưa kết nối Agent Service",
            "conn_fg": "#64748b",
            "urgent_grace": False,
        }

    child_name = (st.get("child_name") or "").strip()
    title = f"{child_name} · OGK" if child_name else "Bảng giờ OGK"
    quota_min = int(st.get("quota_min") or 0)
    used_min = int(st.get("used_min") or 0)
    remaining_min = int(st.get("remaining_min") or 0)
    remaining_sec = st.get("remaining_sec")
    if remaining_sec is None and "remaining_min" in st:
        remaining_sec = remaining_min * 60

    quota_sec = max(0, quota_min * 60)
    progress_ratio = min(1.0, max(0.0, float(remaining_sec or 0) / quota_sec)) if quota_sec > 0 else 0.0

    grace_left = st.get("quota_grace_left")
    paused = bool(st.get("paused"))
    schedule_lock = bool(st.get("schedule_lock"))
    quota_lock = bool(st.get("quota_lock"))
    state = st.get("state")

    urgent_grace = False
    if grace_left and not schedule_lock:
        urgent_grace = True
        badge_text = f"Lưu bài {int(grace_left)}s"
        badge_bg, badge_fg = "#fee2e2", "#b91c1c"
        timer_label = "HẾT GIỜ · LƯU BÀI NGAY"
        timer_text = f"00:{int(grace_left):02d}"
        timer_fg, bar_fg = "#b91c1c", "#dc2626"
        hero_bg, hero_border = "#fff1f2", "#fecdd3"
    elif paused:
        badge_text = "Tạm nghỉ"
        badge_bg, badge_fg = "#e0f2fe", "#0369a1"
        timer_label = "BA MẸ ĐANG CHO TẠM NGHỈ"
        timer_text = format_countdown(remaining_sec)
        timer_fg, bar_fg = "#0369a1", "#0284c7"
        hero_bg, hero_border = "#f0f9ff", "#bae6fd"
    elif schedule_lock or quota_lock or state == "locked":
        badge_text = "Giờ nghỉ" if schedule_lock else "Đã hết giờ"
        badge_bg, badge_fg = "#fee2e2", "#b91c1c"
        timer_label = "TRẠNG THÁI KHÓA"
        timer_text = "00:00"
        timer_fg, bar_fg = "#b91c1c", "#dc2626"
        hero_bg, hero_border = "#fff1f2", "#fecdd3"
    elif state == "offline_fail_open":
        badge_text = "Mở tạm"
        badge_bg, badge_fg = "#fef3c7", "#92400e"
        timer_label = "NGOẠI TUYẾN QUÁ HẠN"
        timer_text = format_countdown(remaining_sec)
        timer_fg, bar_fg = "#b45309", "#d97706"
        hero_bg, hero_border = "#fffbeb", "#fde68a"
    else:
        timer_text = format_countdown(remaining_sec)
        timer_label = "THỜI GIAN CÒN LẠI HÔM NAY"
        if remaining_min <= 5:
            badge_text, badge_bg, badge_fg = "Sắp hết giờ", "#fee2e2", "#b91c1c"
            timer_fg, bar_fg = "#b91c1c", "#dc2626"
            hero_bg, hero_border = "#fff1f2", "#fecdd3"
        elif remaining_min <= 10:
            badge_text, badge_bg, badge_fg = "Còn ít giờ", "#fef3c7", "#b45309"
            timer_fg, bar_fg = "#b45309", "#d97706"
            hero_bg, hero_border = "#fffbeb", "#fde68a"
        else:
            badge_text, badge_bg, badge_fg = "Hoạt động", "#e6f4ec", "#0f766e"
            timer_fg, bar_fg = "#0f766e", "#0d9488"
            hero_bg, hero_border = "#eef7f1", "#cde4d4"

    if st.get("offline_expired"):
        conn_text = f"● Mất kết nối {st.get('offline_days', '')} ngày · giữ chính sách"
        conn_fg = "#b45309"
    elif st.get("server_online"):
        conn_text = "● Đã kết nối máy chủ phụ huynh"
        conn_fg = "#15803d"
    else:
        conn_text = "● Ngoại tuyến (đang áp dụng cache)"
        conn_fg = "#b45309"

    schedule_raw = st.get("next_schedule_text") or (
        "Đang trong giờ nghỉ theo lịch" if schedule_lock else "Đang áp dụng lịch tuần của ba mẹ"
    )
    return {
        "title": title,
        "badge_text": badge_text,
        "badge_bg": badge_bg,
        "badge_fg": badge_fg,
        "timer_label": timer_label,
        "timer_text": timer_text,
        "timer_fg": timer_fg,
        "hero_bg": hero_bg,
        "hero_border": hero_border,
        "progress_ratio": progress_ratio,
        "bar_fg": bar_fg,
        "used_text": f"Đã dùng: {used_min} phút",
        "quota_text": f"Hạn mức: {quota_min} phút",
        "schedule_text": f"Lịch: {schedule_raw}",
        "conn_text": conn_text,
        "conn_fg": conn_fg,
        "urgent_grace": urgent_grace,
    }


def _work_area():
    try:
        import win32api
        monitor = win32api.MonitorFromPoint((0, 0))
        return win32api.GetMonitorInfo(monitor)["Work"]
    except Exception:
        return None


class ChildHudWidget:
    """Widget nền sáng kiểu bảng giờ quán net, neo ở góc trên bên phải."""

    FULL_WIDTH = 294
    MINI_WIDTH = 216
    MARGIN = 16

    def __init__(self, on_request_time: Callable[[], None], on_open_portal: Callable[[], None]):
        self.on_request_time = on_request_time
        self.on_open_portal = on_open_portal
        self._lock = threading.Lock()
        self._status: dict = {}
        self._notice: str = "🛡️ Máy đang bật bảo vệ minh bạch OGK."
        self._notice_is_alert: bool = False
        self._notice_until: float = 0.0
        self._dirty = True
        self._collapsed = False
        self._request_cooldown_until = 0.0
        self._was_in_cooldown = False
        self._user_moved = False
        self._drag_origin = (0, 0)
        self._root = None
        self._ready = threading.Event()
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._run, name="OGKHud", daemon=True).start()
        self._ready.wait(3)
        return self

    def stop(self):
        self._stop.set()

    def update_status(self, status: dict):
        with self._lock:
            self._status = dict(status or {})
            if status and status.get("quota_grace_left") and not status.get("schedule_lock"):
                self._collapsed = False
            self._dirty = True

    def push_notice(self, text: str, alert: bool = True, duration_sec: float = 18.0):
        with self._lock:
            self._notice = (text or "").strip() or self._notice
            self._notice_is_alert = bool(alert)
            self._notice_until = time.monotonic() + duration_sec if alert else 0.0
            self._dirty = True

    def toggle_collapse(self):
        with self._lock:
            self._collapsed = not self._collapsed
            self._user_moved = False
            self._dirty = True

    def _handle_request_click(self):
        now = time.monotonic()
        if now < self._request_cooldown_until:
            return
        self._request_cooldown_until = now + 30.0
        self.push_notice("✓ Đã gửi yêu cầu xin thêm 15 phút tới ba mẹ.", alert=False)
        try:
            self.on_request_time()
        except Exception:
            pass
        with self._lock:
            self._dirty = True

    def _run(self):
        try:
            import tkinter as tk
        except Exception:
            self._ready.set()
            return

        root = tk.Tk()
        self._root = root
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg="#cfe0d5")

        self._build_ui(tk, root)
        self._position_window(self.FULL_WIDTH)
        self._ready.set()

        def poll():
            if self._stop.is_set():
                try:
                    root.destroy()
                except Exception:
                    pass
                return
            self._sync_ui()
            root.after(250, poll)

        root.after(100, poll)
        try:
            root.mainloop()
        except Exception:
            pass

    def _position_window(self, width: int):
        root = self._root
        if not root:
            return
        root.update_idletasks()
        height = max(root.winfo_reqheight(), 36)
        work = _work_area()
        if work:
            left, top, right, _ = work
        else:
            left, top, right = 0, 0, root.winfo_screenwidth()
        x = max(left + self.MARGIN, right - width - self.MARGIN)
        y = top + self.MARGIN
        root.geometry(f"{width}x{height}+{x}+{y}")

    def _start_drag(self, event):
        self._drag_origin = (event.x_root - self._root.winfo_x(), event.y_root - self._root.winfo_y())

    def _on_drag(self, event):
        self._user_moved = True
        x = event.x_root - self._drag_origin[0]
        y = event.y_root - self._drag_origin[1]
        self._root.geometry(f"+{x}+{y}")

    def _bind_drag(self, widget):
        widget.bind("<ButtonPress-1>", self._start_drag)
        widget.bind("<B1-Motion>", self._on_drag)

    def _build_ui(self, tk, root):
        # Container chính 1px viền sáng
        self._shell = tk.Frame(root, bg="#ffffff", bd=0, highlightthickness=0)
        self._shell.pack(fill="both", expand=True, padx=1, pady=1)

        # ----- CHẾ ĐỘ ĐẦY ĐỦ -----
        self._full_frame = tk.Frame(self._shell, bg="#ffffff")
        self._full_frame.pack(fill="both", expand=True)

        header = tk.Frame(self._full_frame, bg="#f4f9f6", padx=10, pady=8)
        header.pack(fill="x")
        self._bind_drag(header)

        logo = tk.Label(header, text="OGK", bg="#0f766e", fg="#ffffff",
                        font=("Segoe UI", 8, "bold"), padx=6, pady=2)
        logo.pack(side="left")
        self._bind_drag(logo)

        self._title_lbl = tk.Label(header, text="Bảng giờ OGK", bg="#f4f9f6", fg="#18332f",
                                   font=("Segoe UI", 10, "bold"), anchor="w", padx=7)
        self._title_lbl.pack(side="left", fill="x", expand=True)
        self._bind_drag(self._title_lbl)

        self._badge_lbl = tk.Label(header, text="Hoạt động", bg="#e6f4ec", fg="#0f766e",
                                   font=("Segoe UI", 8, "bold"), padx=7, pady=2)
        self._badge_lbl.pack(side="left", padx=(0, 6))

        btn_min = tk.Button(header, text="—", command=self.toggle_collapse,
                            bg="#e8f1eb", fg="#253b2d", activebackground="#d6e7dc",
                            relief="flat", bd=0, font=("Segoe UI", 9, "bold"), width=3, cursor="hand2")
        btn_min.pack(side="right")

        tk.Frame(self._full_frame, bg="#e4ece6", height=1).pack(fill="x")

        body = tk.Frame(self._full_frame, bg="#ffffff", padx=11, pady=10)
        body.pack(fill="both", expand=True)

        # Khối đồng hồ
        self._hero = tk.Frame(body, bg="#eef7f1", padx=10, pady=9,
                              highlightbackground="#cde4d4", highlightthickness=1)
        self._hero.pack(fill="x")

        self._timer_title_lbl = tk.Label(self._hero, text="THỜI GIAN CÒN LẠI HÔM NAY",
                                         bg="#eef7f1", fg="#596c67", font=("Segoe UI", 8, "bold"))
        self._timer_title_lbl.pack(anchor="w")

        self._timer_lbl = tk.Label(self._hero, text="--:--", bg="#eef7f1", fg="#0f766e",
                                   font=("Consolas", 21, "bold"))
        self._timer_lbl.pack(anchor="w", pady=(1, 4))

        self._bar_canvas = tk.Canvas(self._hero, height=7, bg="#d7e8dc", bd=0, highlightthickness=0)
        self._bar_canvas.pack(fill="x")
        self._bar_rect = self._bar_canvas.create_rectangle(0, 0, 0, 7, fill="#0d9488", width=0)

        stat_row = tk.Frame(self._hero, bg="#eef7f1")
        stat_row.pack(fill="x", pady=(6, 0))
        self._used_lbl = tk.Label(stat_row, text="Đã dùng: --", bg="#eef7f1", fg="#3a5449",
                                  font=("Segoe UI", 8, "bold"))
        self._used_lbl.pack(side="left")
        self._quota_lbl = tk.Label(stat_row, text="Hạn mức: --", bg="#eef7f1", fg="#3a5449",
                                   font=("Segoe UI", 8, "bold"))
        self._quota_lbl.pack(side="right")

        # Lịch + kết nối
        info_frame = tk.Frame(body, bg="#ffffff", pady=7)
        info_frame.pack(fill="x")
        self._schedule_lbl = tk.Label(info_frame, text="Lịch: Đang đồng bộ...", bg="#ffffff", fg="#334e45",
                                      font=("Segoe UI", 8.5), anchor="w", justify="left")
        self._schedule_lbl.pack(fill="x")
        self._conn_lbl = tk.Label(info_frame, text="○ Chưa kết nối", bg="#ffffff", fg="#64748b",
                                  font=("Segoe UI", 8.5, "bold"), anchor="w")
        self._conn_lbl.pack(fill="x", pady=(2, 0))

        # Thông báo gần nhất
        self._notice_box = tk.Frame(body, bg="#f6faf7", padx=8, pady=6,
                                    highlightbackground="#e1ebe4", highlightthickness=1)
        self._notice_box.pack(fill="x", pady=(0, 8))
        self._notice_lbl = tk.Label(self._notice_box, text=self._notice, bg="#f6faf7", fg="#253b2d",
                                    font=("Segoe UI", 8.5), anchor="w", justify="left", wraplength=250)
        self._notice_lbl.pack(fill="x")

        # Nút thao tác nhanh
        btn_row = tk.Frame(body, bg="#ffffff")
        btn_row.pack(fill="x")
        btn_row.columnconfigure(0, weight=1)
        btn_row.columnconfigure(1, weight=1)

        self._btn_req = tk.Button(btn_row, text="+ Xin thêm 15p", command=self._handle_request_click,
                                  bg="#0f766e", fg="#ffffff", activebackground="#0d5c56",
                                  activeforeground="#ffffff", relief="flat", bd=0,
                                  font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2")
        self._btn_req.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self._btn_portal = tk.Button(btn_row, text="Cổng học tập", command=self.on_open_portal,
                                     bg="#eef5f0", fg="#18332f", activebackground="#dcebe1",
                                     activeforeground="#18332f", relief="flat", bd=0,
                                     font=("Segoe UI", 9, "bold"), pady=6, cursor="hand2")
        self._btn_portal.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # ----- CHẾ ĐỘ THU GỌN (MINI PILL) -----
        self._mini_frame = tk.Frame(self._shell, bg="#ffffff", padx=8, pady=6)
        self._bind_drag(self._mini_frame)

        mini_logo = tk.Label(self._mini_frame, text="OGK", bg="#0f766e", fg="#ffffff",
                             font=("Segoe UI", 8, "bold"), padx=5, pady=1)
        mini_logo.pack(side="left")
        self._bind_drag(mini_logo)

        self._mini_timer_lbl = tk.Label(self._mini_frame, text="--:--", bg="#ffffff", fg="#0f766e",
                                        font=("Consolas", 11, "bold"), padx=8)
        self._mini_timer_lbl.pack(side="left")
        self._bind_drag(self._mini_timer_lbl)

        self._mini_req_btn = tk.Button(self._mini_frame, text="+15p", command=self._handle_request_click,
                                       bg="#e6f4ec", fg="#0f766e", activebackground="#cfe8d9",
                                       relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=6, pady=2, cursor="hand2")
        self._mini_req_btn.pack(side="left", padx=(2, 4))

        btn_exp = tk.Button(self._mini_frame, text="⤢", command=self.toggle_collapse,
                            bg="#f1f5f2", fg="#18332f", activebackground="#e1ebe4",
                            relief="flat", bd=0, font=("Segoe UI", 9, "bold"), width=3, cursor="hand2")
        btn_exp.pack(side="right")

    def _sync_ui(self):
        now = time.monotonic()
        with self._lock:
            cooldown_left = max(0, int(self._request_cooldown_until - now))
            cooldown_active = cooldown_left > 0
            if self._notice_is_alert and self._notice_until and now > self._notice_until:
                self._notice_is_alert = False
                self._dirty = True
            if not self._dirty and not cooldown_active and not self._was_in_cooldown:
                return
            self._was_in_cooldown = cooldown_active
            status = dict(self._status)
            collapsed = self._collapsed
            notice = self._notice
            notice_alert = self._notice_is_alert
            user_moved = self._user_moved
            self._dirty = False

        vm = hud_view_model(status)
        if collapsed:
            if self._full_frame.winfo_manager():
                self._full_frame.pack_forget()
            if not self._mini_frame.winfo_manager():
                self._mini_frame.pack(fill="both", expand=True)
            self._mini_timer_lbl.configure(text=vm["timer_text"], fg=vm["timer_fg"])
            if cooldown_left > 0:
                self._mini_req_btn.configure(text=f"{cooldown_left}s", state="disabled")
            else:
                self._mini_req_btn.configure(text="+15p", state="normal")
            if not user_moved:
                self._position_window(self.MINI_WIDTH)
            return

        if self._mini_frame.winfo_manager():
            self._mini_frame.pack_forget()
        if not self._full_frame.winfo_manager():
            self._full_frame.pack(fill="both", expand=True)

        self._title_lbl.configure(text=vm["title"])
        self._badge_lbl.configure(text=vm["badge_text"], bg=vm["badge_bg"], fg=vm["badge_fg"])
        self._hero.configure(bg=vm["hero_bg"], highlightbackground=vm["hero_border"])
        for w in (self._timer_title_lbl, self._timer_lbl, self._used_lbl, self._quota_lbl):
            w.configure(bg=vm["hero_bg"])
        self._used_lbl.master.configure(bg=vm["hero_bg"])

        self._timer_title_lbl.configure(text=vm["timer_label"])
        self._timer_lbl.configure(text=vm["timer_text"], fg=vm["timer_fg"])
        self._used_lbl.configure(text=vm["used_text"])
        self._quota_lbl.configure(text=vm["quota_text"])

        self._bar_canvas.update_idletasks()
        bar_w = max(self._bar_canvas.winfo_width(), 248)
        fill_w = int(round(bar_w * vm["progress_ratio"]))
        self._bar_canvas.coords(self._bar_rect, 0, 0, fill_w, 7)
        self._bar_canvas.itemconfigure(self._bar_rect, fill=vm["bar_fg"])

        self._schedule_lbl.configure(text=vm["schedule_text"])
        self._conn_lbl.configure(text=vm["conn_text"], fg=vm["conn_fg"])

        nb_bg = "#fff1f2" if notice_alert else "#f6faf7"
        nb_border = "#fecdd3" if notice_alert else "#e1ebe4"
        nb_fg = "#9f1239" if notice_alert else "#253b2d"
        self._notice_box.configure(bg=nb_bg, highlightbackground=nb_border)
        self._notice_lbl.configure(text=notice, bg=nb_bg, fg=nb_fg)

        if cooldown_left > 0:
            self._btn_req.configure(text=f"✓ Đã gửi ({cooldown_left}s)", state="disabled", bg="#64748b")
        else:
            self._btn_req.configure(text="+ Xin thêm 15p", state="normal", bg="#0f766e")

        if not user_moved:
            self._position_window(self.FULL_WIDTH)
