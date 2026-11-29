"""Giờ dùng để tính lịch và quota, tiến theo monotonic giữa các heartbeat."""

import threading
import time
from datetime import datetime, timezone

_lock = threading.Lock()
_epoch = time.time()
_monotonic = time.monotonic()
_server_sample = False


def sync(server_epoch: float, received_at: float, elapsed: float) -> None:
    global _epoch, _monotonic, _server_sample
    with _lock:
        if _server_sample and received_at < _monotonic:
            return
        sample = server_epoch + elapsed / 2
        _epoch = max(sample, _epoch + received_at - _monotonic) if _server_sample else sample
        _monotonic = received_at
        _server_sample = True


def epoch() -> float:
    with _lock:
        return _epoch + time.monotonic() - _monotonic


def now() -> datetime:
    return datetime.fromtimestamp(epoch())


def utcnow() -> datetime:
    return datetime.fromtimestamp(epoch(), timezone.utc).replace(tzinfo=None)
