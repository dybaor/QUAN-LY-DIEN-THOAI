"""
OGK-Agent Time Enforcer (F1-1, F1-2, F1-4, KT-4)
- Hạn mức ngày thường / cuối tuần + điều chỉnh trong ngày; lịch tuần 7 x 48 khung 30 phút.
- Cảnh báo trước 10, 5, 1 phút: ghi sự kiện `quota_warning` (Cổng học tập tự hiện cảnh báo cho trẻ).
- Ân hạn 60 giây để trẻ lưu bài. Khi hết quota, báo cho Agent khóa phiên Windows qua tiến trình khay.
- Khi bắt đầu khung giờ nghỉ theo lịch tuần, báo cho Agent khóa phiên Windows ngay.
- Chế độ tạm nghỉ của phụ huynh tạm ngưng mọi giới hạn.
"""

import datetime
import math
import time
from typing import Callable, Optional

import activity_clock
import settings

SLOTS_PER_DAY = 48
SLOT_SECONDS = 1800
UNLIMITED = 10 ** 9


def schedule_slot(now: datetime.datetime) -> int:
    return now.weekday() * SLOTS_PER_DAY + now.hour * 2 + now.minute // 30


def expand_schedule(matrix: str) -> str:
    matrix = (matrix or "").strip()
    if len(matrix) == 168:
        return "".join(slot * 2 for slot in matrix)
    return matrix if len(matrix) == 7 * SLOTS_PER_DAY else "1" * (7 * SLOTS_PER_DAY)


def seconds_until_blocked(matrix: str, now: datetime.datetime) -> int:
    """Số giây còn lại đến khi lịch tuần chuyển sang giờ nghỉ (0 nếu hiện đang là giờ nghỉ)."""
    matrix = expand_schedule(matrix)
    slot = schedule_slot(now)
    if matrix[slot] != "1":
        return 0
    into_slot = (now.minute % 30) * 60 + now.second
    total = SLOT_SECONDS - into_slot
    for step in range(1, SLOTS_PER_DAY + 1):
        if matrix[(slot + step) % len(matrix)] != "1":
            return total
        total += SLOT_SECONDS
    return UNLIMITED


def next_schedule_label(matrix: str, now: datetime.datetime) -> str:
    """Mô tả ngắn mốc thay đổi khung giờ tiếp theo trong lịch tuần 7x48."""
    expanded = expand_schedule(matrix)
    slot = schedule_slot(now)
    current = expanded[slot]
    for step in range(1, SLOTS_PER_DAY + 1):
        if expanded[(slot + step) % len(expanded)] != current:
            base_slot_start = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0)
            change_at = base_slot_start + datetime.timedelta(minutes=30 * step)
            hhmm = change_at.strftime("%H:%M")
            return f"Được dùng đến {hhmm}" if current == "1" else f"Giờ nghỉ đến {hhmm}"
    return "Cả ngày đang mở" if current == "1" else "Đang nghỉ cả ngày"


def is_paused(policy: dict, now_utc: Optional[datetime.datetime] = None) -> bool:
    value = (policy or {}).get("paused_until")
    if not value:
        return False
    try:
        until = datetime.datetime.fromisoformat(value.rstrip("Z"))
    except ValueError:
        return False
    return until > (now_utc or activity_clock.utcnow())


def quota_seconds(policy: dict, now: datetime.datetime) -> int:
    weekend = now.weekday() >= 5
    minutes = policy.get("daily_quota_weekend_min" if weekend else "daily_quota_weekday_min", 180 if weekend else 120)
    if policy.get("adjustment_date") == now.date().isoformat():
        minutes += policy.get("adjustment_minutes") or 0
    return max(0, int(minutes)) * 60


class TimeEnforcer:
    def __init__(self, blocker, enqueue: Callable, clock: Callable[[], float] = time.monotonic):
        self.blocker = blocker
        self.enqueue = enqueue
        self.clock = clock
        self.warned = set()
        self.quota_grace_deadline: Optional[float] = None
        self.locked_reason: Optional[str] = None
        self.had_quota = False
        self.day = None
        self.manual_lock: Optional[str] = None
        self.offline_days: float = 0.0

    def reset(self):
        self.warned.clear()
        self.locked_reason = None

    def _lock(self, reason: str, record: bool = True):
        """Ghi nhận trạng thái khóa một lần cho mỗi lý do (không thao tác lên Windows)."""
        if self.locked_reason != reason:
            self.blocker.enforce_lock(reason, record=record)
            self.locked_reason = reason

    def _quota_status(self, remaining: int) -> dict:
        if remaining > 0:
            self.had_quota = True
            self.quota_grace_deadline = None
            return {}
        if not self.had_quota:
            return {"quota_lock": True}
        now = self.clock()
        if self.quota_grace_deadline is None:
            self.quota_grace_deadline = now + settings.GRACE_PERIOD_SEC
        if now >= self.quota_grace_deadline:
            return {"quota_lock": True}
        return {"quota_grace_left": math.ceil(self.quota_grace_deadline - now)}

    def evaluate(
        self,
        policy: Optional[dict],
        used_seconds: int,
        now: Optional[datetime.datetime] = None,
        offline_days: Optional[float] = None,
    ) -> dict:
        """Gọi mỗi giây. Trả về trạng thái để hiển thị trên khay hệ thống."""
        now = now or activity_clock.now()
        if self.day != now.date():
            self.day = now.date()
            self.reset()
            self.had_quota = False
            self.quota_grace_deadline = None
        if not policy:
            return {"state": "no_policy"}

        effective_offline = self.offline_days if offline_days is None else offline_days
        effective_offline = float(effective_offline) if isinstance(effective_offline, (int, float)) else 0.0
        offline_expired = effective_offline >= settings.OFFLINE_POLICY_MAX_DAYS
        expiry_extra = {"offline_expired": True, "offline_days": int(effective_offline)} if offline_expired else {}
        if offline_expired:
            if settings.OFFLINE_EXPIRY_MODE == "fail_open":
                self.reset()
                return {"state": "offline_fail_open", **expiry_extra}
            if settings.OFFLINE_EXPIRY_MODE == "fail_closed_lock":
                reason = f"Thiết bị chưa đồng bộ máy chủ quá {settings.OFFLINE_POLICY_MAX_DAYS} ngày"
                self._lock(reason, record=False)
                return {"state": "locked", "reason": reason, **expiry_extra}

        quota_sec = quota_seconds(policy, now)
        remaining_quota = quota_sec - used_seconds
        base_info = {
            "child_name": policy.get("child_name") or "",
            "quota_min": quota_sec // 60,
            "used_min": int(used_seconds) // 60,
            "used_sec": max(0, int(used_seconds)),
            "remaining_min": max(0, remaining_quota) // 60,
            "remaining_sec": max(0, int(remaining_quota)),
            "next_schedule_text": next_schedule_label(policy.get("schedule_matrix", ""), now),
        }

        if is_paused(policy):
            self.reset()
            return {**base_info, "state": "paused", "paused": True, **expiry_extra}

        until_block = seconds_until_blocked(policy.get("schedule_matrix", ""), now)
        status = {
            **base_info,
            "schedule_lock": until_block == 0,
            **expiry_extra,
            **self._quota_status(remaining_quota),
        }
        if status["schedule_lock"]:
            status["schedule_slot_left"] = SLOT_SECONDS - (
                (now.minute % 30) * 60 + now.second + now.microsecond / 1_000_000
            )
        manual = self.manual_lock or policy.get("lock_reason")
        if manual:
            self._lock(f"Ba mẹ đã khóa máy: {manual}", record=False)  # Máy chủ đã ghi sự kiện khi phụ huynh bấm khóa
            return {**status, "state": "locked", "reason": manual}

        if status["schedule_lock"]:
            reason = "Đã đến giờ nghỉ theo lịch của ba mẹ"
            self._lock(reason)
            return {**status, "state": "locked", "reason": reason}
        if status.get("quota_lock"):
            reason = "Đã hết thời gian sử dụng trong ngày"
            self._lock(reason)
            return {**status, "state": "locked", "reason": reason}
        if grace_left := status.get("quota_grace_left"):
            return {**status, "state": "grace", "grace_left": grace_left}

        time_left = min(remaining_quota, until_block)
        if self.locked_reason:
            self.reset()
        self.warned = {m for m in self.warned if time_left <= m * 60 + 60}  # Được cộng giờ → cảnh báo lại
        for threshold in sorted(settings.WARNING_MINUTES):
            if time_left <= threshold * 60 and threshold not in self.warned:
                self.warned.update(m for m in settings.WARNING_MINUTES if m >= threshold)
                left = -(-time_left // 60)
                message = (f"Còn {left} phút nữa là {'hết giờ' if remaining_quota <= until_block else 'đến giờ nghỉ'}."
                           " Em nhớ lưu bài nhé!")
                self.enqueue("quota_warning", message, time_left, policy.get("id"))
                break
        return {**status, "state": "active"}
