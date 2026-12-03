"""Kiểm thử các chức năng bắt buộc mới nâng cấp: allowlist ứng dụng, thông báo Tray khi chặn app,
nút xin thêm giờ từ Tray/Agent, chính sách hết hạn ngoại tuyến sau N ngày và PipeBridge."""

import datetime
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import psutil

from blocker import ProcessBlocker
from enforcer import TimeEnforcer
from local_cache import LocalCache
from tray_ui import tooltip_text
from ui_bridge import PipeBridge


def test_app_allowlist_overrides_blocklist_and_fires_tray_callback(tmp_path, monkeypatch):
    alerts = []
    blocker = ProcessBlocker(on_block=lambda name, reason: alerts.append((name, reason)))
    cache = LocalCache(db_path=str(tmp_path / "agent_cache.db"))
    monkeypatch.setattr("blocker.local_cache", cache)

    source_exe = Path(os.environ["SystemRoot"]) / "System32" / "ping.exe"
    dummy_exe = tmp_path / "allowed_tool.exe"
    shutil.copy2(source_exe, dummy_exe)
    with dummy_exe.open("ab") as handle:
        handle.write(uuid4().bytes)
    sha256 = hashlib.sha256(dummy_exe.read_bytes()).hexdigest().lower()

    proc = subprocess.Popen(
        [str(dummy_exe), "-t", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    try:
        candidate = psutil.Process(proc.pid)
        candidate.info = candidate.as_dict(attrs=["pid", "name"])
        monkeypatch.setattr(psutil, "process_iter", lambda attrs: iter([candidate]))

        # 1. Nằm trong cả blocked_apps và allowed_apps -> allowlist thắng, không kill
        assert blocker.check_and_enforce({
            "id": 1,
            "blocked_apps": json.dumps([{"name": "allowed_tool.exe", "hash": sha256}]),
            "allowed_apps": json.dumps([{"name": "allowed_tool.exe", "hash": sha256}]),
        }) == 0
        assert proc.poll() is None
        assert alerts == []

        # 2. Gỡ khỏi allowed_apps -> kill ngay và bắn callback thông báo lên Tray UI
        assert blocker.check_and_enforce({
            "id": 1,
            "blocked_apps": json.dumps([{"name": "allowed_tool.exe", "hash": sha256}]),
            "allowed_apps": "[]",
        }) == 1
        proc.wait(timeout=2.0)
        assert proc.poll() is not None
        assert len(alerts) == 1 and alerts[0][0].lower() == "allowed_tool.exe"
    finally:
        if proc.poll() is None:
            proc.kill()


def test_agent_time_request_endpoint_and_pipe_bridge(parent, agent):
    client, headers, _ = agent
    with parent.client.websocket_connect("/ws/parent") as ws:
        resp = client.post("/requests/agent-submit", headers=headers, json={
            "requested_minutes": 15, "reason": "Bé xin thêm 15 phút từ khay hệ thống",
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["requested_minutes"] == 15
        msg = ws.receive_json()
        assert msg["cmd"] == "new_time_request" and msg["child_id"] == parent.child_id

    reqs = parent.client.get(f"/requests/{parent.child_id}").json()
    assert any(r["requested_minutes"] == 15 and "khay hệ thống" in r["reason"] for r in reqs)

    # Kiểm tra PipeBridge nhận time_request và đẩy notify_blocked_app
    received = []
    bridge = PipeBridge()
    bridge.on_time_request = lambda mins, reason: received.append((mins, reason))
    bridge.notify_blocked_app("game.exe", "Bị cấm")
    raw_req = json.dumps({"time_request": {"requested_minutes": 15, "reason": "Xin thêm"}}).encode("utf-8")
    reply = json.loads(bridge.handle_request(raw_req).decode("utf-8"))
    assert reply["notifications"] == [{"app": "game.exe", "reason": "Bị cấm"}]
    import time
    deadline = time.monotonic() + 1.0
    while not received and time.monotonic() < deadline:
        time.sleep(0.02)
    assert received == [(15, "Xin thêm")]


def test_offline_policy_expiry_modes_and_tooltip(tmp_path, monkeypatch):
    import settings

    cache = LocalCache(db_path=str(tmp_path / "agent_cache.db"))
    cache.save_policy({"child_id": 1, "version": 1, "daily_quota_weekday_min": 60,
                       "daily_quota_weekend_min": 60, "schedule_matrix": "1" * 336})
    assert cache.offline_days() < 0.01
    future = datetime.datetime.utcnow() + datetime.timedelta(days=8)
    assert cache.offline_days(now_utc=future) >= 7.9

    now = datetime.datetime(2040, 1, 2, 10, 0, 0)
    policy = {"id": 1, "daily_quota_weekday_min": 60, "daily_quota_weekend_min": 60, "schedule_matrix": "1" * 336}

    # 1. Mặc định fail_closed: giữ nguyên thực thi chính sách + gắn cờ offline_expired
    monkeypatch.setattr(settings, "OFFLINE_POLICY_MAX_DAYS", 7)
    monkeypatch.setattr(settings, "OFFLINE_EXPIRY_MODE", "fail_closed")
    enforcer = TimeEnforcer(MagicMock(), lambda *a: None)
    st = enforcer.evaluate(policy, 600, now, offline_days=8.0)
    assert st["state"] == "active" and st["offline_expired"] is True and st["offline_days"] == 8
    assert "Mất kết nối máy chủ" in tooltip_text(st)

    # 2. fail_closed_lock: khóa máy sau N ngày mất đồng bộ
    monkeypatch.setattr(settings, "OFFLINE_EXPIRY_MODE", "fail_closed_lock")
    st_lock = TimeEnforcer(MagicMock(), lambda *a: None).evaluate(policy, 600, now, offline_days=8.0)
    assert st_lock["state"] == "locked" and st_lock["offline_expired"] is True

    # 3. fail_open: tạm ngưng hạn mức sau N ngày
    monkeypatch.setattr(settings, "OFFLINE_EXPIRY_MODE", "fail_open")
    st_open = TimeEnforcer(MagicMock(), lambda *a: None).evaluate(policy, 600, now, offline_days=8.0)
    assert st_open["state"] == "offline_fail_open" and st_open["offline_expired"] is True
