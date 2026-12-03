"""
OGK-Agent Local Cache — SQLite chế độ WAL tại %ProgramData%\\OGKAgent\\agent_cache.db.

- Định danh thiết bị sau khi ghép đôi (device_id, child_id) và bí mật đã mã hóa AES-GCM (token, khóa ký).
- Bản sao chính sách đã xác thực chữ ký để hoạt động ngoại tuyến.
- Hàng đợi sự kiện 7 trường kèm idempotency_key (UUID) để máy chủ chống đếm trùng khi gửi bù.
- Bộ đếm thời gian sử dụng theo ngày.
"""

import datetime
import json
import os
import sqlite3
import sys
import threading
import uuid
import winreg
from contextlib import closing, contextmanager
from typing import Any, Dict, List, Optional

import activity_clock
import secure_store
from settings import DATA_DIR

for _stream in (sys.stdout, sys.stderr):
    if _stream and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

SECRET_KEYS = {"access_token", "refresh_token", "policy_key"}


def get_machine_guid() -> str:
    """MachineGuid của Windows dùng làm fingerprint thiết bị khi ghép đôi."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            guid, _ = winreg.QueryValueEx(key, "MachineGuid")
            if guid:
                return str(guid).strip()
    except OSError:
        pass
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"OGK-{uuid.getnode()}"))


def get_cache_db_path() -> str:
    return os.path.join(DATA_DIR, "agent_cache.db")


class LocalCache:
    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            os.makedirs(DATA_DIR, exist_ok=True)
        self.db_path = db_path or get_cache_db_path()
        self.fingerprint = get_machine_guid()
        self._lock = threading.Lock()
        self._init_db()

    # ---------- Kết nối & lược đồ ----------
    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.db_path, timeout=10.0)) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            policy_cols = {row[1] for row in conn.execute("PRAGMA table_info(cached_policy)")}
            if policy_cols and "payload" not in policy_cols:
                conn.execute("DROP TABLE cached_policy")  # Lược đồ cũ; bản sao chính sách sẽ được tải lại
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_identity (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS cached_policy (
                    child_id INTEGER PRIMARY KEY, version INTEGER DEFAULT 1, payload TEXT NOT NULL, updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS event_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL, device_id TEXT NOT NULL, child_id INTEGER NOT NULL,
                    type TEXT NOT NULL, subject TEXT NOT NULL, duration_sec INTEGER DEFAULT 0,
                    policy_id INTEGER, retry_count INTEGER DEFAULT 0, idempotency_key TEXT
                );
                CREATE TABLE IF NOT EXISTS daily_usage (
                    usage_date TEXT PRIMARY KEY, used_seconds INTEGER DEFAULT 0, updated_at TEXT
                );
                """
            )
            queue_cols = {row[1] for row in conn.execute("PRAGMA table_info(event_queue)")}
            if "idempotency_key" not in queue_cols:
                conn.execute("ALTER TABLE event_queue ADD COLUMN idempotency_key TEXT")
            conn.execute("UPDATE event_queue SET idempotency_key = lower(hex(randomblob(16))) WHERE idempotency_key IS NULL")
            conn.commit()

    # ---------- Định danh & bí mật ----------
    def get_value(self, key: str) -> Optional[str]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM agent_identity WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_value(self, key: str, value: Optional[str]) -> None:
        with self._lock, self._connect() as conn:
            if value is None:
                conn.execute("DELETE FROM agent_identity WHERE key = ?", (key,))
            else:
                conn.execute("INSERT INTO agent_identity (key, value) VALUES (?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
            conn.commit()

    def get_secret(self, key: str) -> Optional[str]:
        return secure_store.decrypt(self.get_value(key))

    def set_secret(self, key: str, value: Optional[str]) -> None:
        self.set_value(key, secure_store.encrypt(value) if value is not None else None)

    @property
    def device_id(self) -> str:
        return self.get_value("device_id") or self.fingerprint

    @property
    def child_id(self) -> Optional[int]:
        value = self.get_value("child_id")
        return int(value) if value else None

    @property
    def is_enrolled(self) -> bool:
        return bool(self.get_value("device_id") and self.get_secret("access_token"))

    def save_identity(self, device_id: str, child_id: int, access_token: str, refresh_token: str, policy_key: str):
        identity = {"device_id": device_id, "child_id": str(child_id), "access_token": secure_store.encrypt(access_token),
                    "refresh_token": secure_store.encrypt(refresh_token), "policy_key": secure_store.encrypt(policy_key)}
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_identity")
            conn.execute("DELETE FROM cached_policy")
            conn.execute("DELETE FROM event_queue")
            conn.execute("DELETE FROM daily_usage")
            conn.executemany("INSERT INTO agent_identity (key, value) VALUES (?, ?)", identity.items())
            conn.commit()

    def clear_identity(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM agent_identity")
            conn.execute("DELETE FROM cached_policy")
            conn.execute("DELETE FROM event_queue")
            conn.execute("DELETE FROM daily_usage")
            conn.commit()

    # ---------- Chính sách ----------
    def save_policy(self, policy: Dict[str, Any]) -> bool:
        child_id = policy.get("child_id") or self.child_id or 1
        with self._lock, self._connect() as conn:
            generation = policy.get("data_generation", 0)
            current = self._generation(conn)
            if generation < current:
                return False
            if generation > current:
                today = activity_clock.now().date().isoformat()
                row = conn.execute("SELECT used_seconds FROM daily_usage WHERE usage_date = ?", (today,)).fetchone()
                conn.execute("DELETE FROM event_queue")
                conn.execute("DELETE FROM daily_usage WHERE usage_date <> ?", (today,))
                conn.executemany("INSERT OR REPLACE INTO agent_identity (key, value) VALUES (?, ?)", (
                    ("data_generation", str(generation)),
                    ("report_baseline", json.dumps([today, row[0] if row else 0])),
                ))
            conn.execute(
                "INSERT INTO cached_policy (child_id, version, payload, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(child_id) DO UPDATE SET version = excluded.version, payload = excluded.payload, "
                "updated_at = excluded.updated_at",
                (child_id, policy.get("version", 1), json.dumps(policy, ensure_ascii=False),
                 datetime.datetime.utcnow().isoformat()),
            )
            conn.execute(
                "INSERT INTO agent_identity (key, value) VALUES ('last_server_sync_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (activity_clock.utcnow().isoformat(),),
            )
            conn.commit()
        return True

    def touch_server_sync(self) -> None:
        self.set_value("last_server_sync_at", activity_clock.utcnow().isoformat())

    def offline_days(self, now_utc: Optional[datetime.datetime] = None) -> float:
        raw = self.get_value("last_server_sync_at")
        if not raw:
            return 0.0
        try:
            last = datetime.datetime.fromisoformat(raw.rstrip("Z"))
        except ValueError:
            return 0.0
        current = now_utc or activity_clock.utcnow()
        return max(0.0, (current - last).total_seconds() / 86400.0)

    @staticmethod
    def _generation(conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT value FROM agent_identity WHERE key = 'data_generation'").fetchone()
        return int(row[0]) if row else 0

    def activity_generation(self) -> int:
        with self._lock, self._connect() as conn:
            return self._generation(conn)

    def report_usage(self, day: datetime.date) -> tuple[int, int]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT used_seconds FROM daily_usage WHERE usage_date = ?", (day.isoformat(),)).fetchone()
            baseline = conn.execute("SELECT value FROM agent_identity WHERE key = 'report_baseline'").fetchone()
            base_day, base_seconds = json.loads(baseline[0]) if baseline else (None, 0)
            return self._generation(conn), max(0, (row[0] if row else 0) - (base_seconds if base_day == day.isoformat() else 0))

    def get_policy(self, child_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        c_id = child_id or self.child_id
        with self._lock, self._connect() as conn:
            if c_id:
                row = conn.execute("SELECT payload FROM cached_policy WHERE child_id = ?", (c_id,)).fetchone()
            else:
                row = conn.execute("SELECT payload FROM cached_policy ORDER BY updated_at DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None

    # ---------- Hàng đợi sự kiện ----------
    def enqueue_event(self, event_type: str, subject: str, duration_sec: int = 0, policy_id: Optional[int] = None,
                      child_id: Optional[int] = None, ts: Optional[str] = None,
                      *, expected_generation: Optional[int] = None) -> bool:
        with self._lock, self._connect() as conn:
            saved = conn.execute(
                "INSERT INTO event_queue (ts, device_id, child_id, type, subject, duration_sec, policy_id, idempotency_key) "
                "SELECT ?, ?, ?, ?, ?, ?, ?, ? WHERE ? IS NULL OR ? = COALESCE("
                "(SELECT CAST(value AS INTEGER) FROM agent_identity WHERE key = 'data_generation'), 0)",
                (ts or activity_clock.utcnow().isoformat(), self._device_id_unlocked(conn),
                 child_id or self._child_id_unlocked(conn) or 0, event_type, str(subject)[:255],
                 int(duration_sec), policy_id, uuid.uuid4().hex, expected_generation, expected_generation),
            )
            conn.commit()
        return saved.rowcount > 0

    def _device_id_unlocked(self, conn) -> str:
        row = conn.execute("SELECT value FROM agent_identity WHERE key = 'device_id'").fetchone()
        return row[0] if row else self.fingerprint

    @staticmethod
    def _child_id_unlocked(conn) -> Optional[int]:
        row = conn.execute("SELECT value FROM agent_identity WHERE key = 'child_id'").fetchone()
        return int(row[0]) if row else None

    def peek_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM event_queue ORDER BY id ASC LIMIT ?", (limit,))]

    def delete_events(self, event_ids: List[int]) -> bool:
        if not event_ids:
            return True
        with self._lock, self._connect() as conn:
            conn.execute(f"DELETE FROM event_queue WHERE id IN ({','.join('?' for _ in event_ids)})", event_ids)
            conn.commit()
        return True

    def get_pending_event_count(self) -> int:
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM event_queue").fetchone()[0]

    # ---------- Thời gian sử dụng ----------
    def add_daily_usage(self, additional_seconds: int) -> int:
        today = activity_clock.now().date().isoformat()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO daily_usage (usage_date, used_seconds, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(usage_date) DO UPDATE SET used_seconds = used_seconds + excluded.used_seconds, "
                "updated_at = excluded.updated_at",
                (today, additional_seconds, datetime.datetime.utcnow().isoformat()),
            )
            conn.commit()
            row = conn.execute("SELECT used_seconds FROM daily_usage WHERE usage_date = ?", (today,)).fetchone()
        return row[0] if row else 0

    def get_today_usage_seconds(self, day: Optional[datetime.date] = None) -> int:
        key = (day or activity_clock.now().date()).isoformat()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT used_seconds FROM daily_usage WHERE usage_date = ?", (key,)).fetchone()
        return row[0] if row else 0

    def purge_activity(self) -> None:
        """Lệnh xóa dữ liệu từ phụ huynh: xóa hàng đợi sự kiện và lịch sử sử dụng.

        Giữ bộ đếm của hôm nay để hạn mức trong ngày vẫn được thực thi chính xác.
        """
        today = activity_clock.now().date().isoformat()
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM event_queue")
            conn.execute("DELETE FROM daily_usage WHERE usage_date <> ?", (today,))
            conn.commit()
            conn.execute("VACUUM")


local_cache = LocalCache()
