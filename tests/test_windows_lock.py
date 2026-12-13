import datetime
import json
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import settings
from tray_ui import TrayApp, WTS_SESSION_LOCK
from ui_bridge import LocalBridge, PipeBridge


def test_packaged_service_entry_configures_pywin32_dispatcher(monkeypatch):
    import main_service
    import servicemanager

    initialize = Mock()
    prepare = Mock()
    dispatch = Mock()
    monkeypatch.setattr(servicemanager, "Initialize", initialize)
    monkeypatch.setattr(servicemanager, "PrepareToHostSingle", prepare)
    monkeypatch.setattr(servicemanager, "StartServiceCtrlDispatcher", dispatch)
    main_service.main(["agent_service.exe"])
    initialize.assert_called_once_with()
    prepare.assert_called_once_with(main_service.OGKChildAgentService)
    dispatch.assert_called_once_with()


def test_lock_now_waits_for_agent_confirmation(parent, agent):
    _, header, device = agent
    payload = {"child_id": parent.child_id, "action": "lock_now", "device_id": device["device_id"]}

    with parent.client.websocket_connect("/ws/agent", headers=header) as ws, ThreadPoolExecutor() as pool:
        response = pool.submit(parent.client.post, "/commands/send", json=payload)
        command = ws.receive_json()
        if command["cmd"] == "lock_window":
            command = ws.receive_json()
        assert command["cmd"] == "lock_windows_session"
        assert not response.done()
        ws.send_json({"type": "windows_lock_result", "id": "old-command", "status": "applied"})
        ws.send_json({"type": "windows_lock_result", "id": command["id"], "status": "windows_rejected"})
        result = response.result(timeout=6)
        assert result.status_code == 200
        assert result.json()["windows_locks"][0]["status"] == "windows_rejected"

    result = parent.client.post("/commands/send", json=payload)
    assert result.json()["windows_locks"][0]["status"] == "offline"


def test_pipe_delivers_and_accepts_lock_result_from_configured_session(monkeypatch):
    monkeypatch.setattr(settings, "LOCK_WINDOWS_USER", "TestChild")
    bridge = PipeBridge()
    with ThreadPoolExecutor() as pool:
        result = pool.submit(bridge.lock_session, "test-id")
        assert json.loads(bridge.handle_request(b'{"state":{"locked":false}}')) == {}
        assert bridge.state() is None
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            reply = json.loads(bridge.handle_request(b"{}", can_lock=True))
            if "lock" in reply:
                break
            time.sleep(0.01)
        assert reply["lock"]["id"] == "test-id"
        ack = b'{"lock_result":{"id":"test-id","status":"applied"}}'
        bridge.handle_request(ack)
        assert not result.done()
        bridge.handle_request(ack, can_lock=True)
        assert result.result(timeout=1) == "applied"


def test_tray_requires_windows_notification_before_reporting_success(monkeypatch):
    import tray_ui

    tray = TrayApp()
    tray._session_notifications = True
    monkeypatch.setattr(tray, "alive", lambda: True)
    monkeypatch.setattr(tray_ui.win32api, "GetUserNameEx", lambda _: "Child")
    monkeypatch.setattr(tray_ui.win32security, "LookupAccountName", lambda _, name: (name, "", 0))
    monkeypatch.setattr(tray_ui.win32ts, "ProcessIdToSessionId", lambda _: 1)
    monkeypatch.setattr(tray_ui.win32ts, "WTSGetActiveConsoleSessionId", lambda: 1)
    windows_lock = Mock(return_value=True)
    monkeypatch.setattr(tray_ui.win_session.user32, "LockWorkStation", windows_lock)
    assert tray.lock_session("OtherUser", timeout=0) == "tray_unavailable"
    assert tray.lock_session("Child", valid_until=time.monotonic() - 1) == "unconfirmed"
    windows_lock.assert_not_called()
    assert tray.lock_session("Child", timeout=0) == "unconfirmed"

    def lock_and_notify():
        tray._on_session_change(0, 0, WTS_SESSION_LOCK, 1)
        return True

    monkeypatch.setattr(tray_ui.win_session.user32, "LockWorkStation", lock_and_notify)
    assert tray.lock_session("Child", timeout=0) == "applied"


def test_agent_locks_at_end_of_three_minute_quota_grace_and_relocks_after_sign_in(monkeypatch):
    import main_service

    clock = Mock(return_value=1000.0)
    cache = Mock()
    cache.is_enrolled = True
    cache.get_policy.return_value = {"daily_quota_weekday_min": 3, "daily_quota_weekend_min": 3}
    cache.get_today_usage_seconds.return_value = 179
    bridge = Mock()
    bridge.present.return_value = True
    bridge.state.return_value = {"locked": False}
    network = Mock()
    for name, dependency in (("local_cache", cache), ("tracker", Mock()), ("blocker", Mock()), ("ws_client", network)):
        monkeypatch.setattr(main_service, name, dependency)
    monkeypatch.setattr(settings, "LOCK_WINDOWS_USER", "TestChild")
    monkeypatch.setattr(main_service.time, "monotonic", clock)
    engine = main_service.AgentEngine(bridge)
    engine.enforcer.clock = clock

    engine.step()
    cache.get_today_usage_seconds.return_value = 180
    engine.step()
    assert bridge.publish_status.call_args.args[0]["quota_grace_left"] == 60
    clock.return_value += 59
    engine.step()
    assert bridge.publish_status.call_args.args[0]["quota_grace_left"] == 1
    bridge.lock_session.assert_not_called()

    clock.return_value += 1
    engine.step()
    bridge.lock_session.assert_called_once()
    engine.step()  # Trạng thái Windows có thể chưa cập nhật ở lần lấy mẫu kế tiếp.
    bridge.lock_session.assert_called_once()
    bridge.state.return_value = {"locked": True}
    engine.step()
    bridge.lock_session.assert_called_once()

    bridge.state.return_value = {"locked": False}
    engine.step()
    assert bridge.lock_session.call_count == 2

    cache.get_policy.return_value = {"daily_quota_weekday_min": 18, "daily_quota_weekend_min": 18}
    clock.return_value += 4
    engine.step()
    assert bridge.lock_session.call_count == 2
    network.send_message.assert_not_called()  # Thực thi được cả khi không có WebSocket.


def test_tray_shows_grace_warning_once(monkeypatch):
    import tray_ui

    tray = TrayApp()
    tray.hwnd = 1
    notify = Mock()
    monkeypatch.setattr(tray_ui.win32gui, "Shell_NotifyIcon", notify)
    monkeypatch.setattr(tray_ui.win32gui, "PostMessage", Mock())
    tray.set_status({"state": "grace", "quota_grace_left": 60})
    tray.set_status({"state": "grace", "quota_grace_left": 59})
    notifications = [call.args[1] for call in notify.call_args_list if call.args[1][2] == tray_ui.win32gui.NIF_INFO]
    assert len(notifications) == 1
    assert isinstance(notifications[0][5], str)
    assert "60 giây" in notifications[0][6]


def test_tray_countdown_stays_visible_and_clears_when_grace_ends(monkeypatch):
    import tray_ui

    tray = TrayApp()
    create, show, update, destroy = Mock(return_value=5), Mock(), Mock(), Mock()
    for name, stub in (("CreateWindowEx", create), ("ShowWindow", show), ("SetWindowText", update),
                       ("DestroyWindow", destroy)):
        monkeypatch.setattr(tray_ui.win32gui, name, stub)
    monkeypatch.setattr(tray_ui.win32api, "MonitorFromPoint", Mock(return_value=1))
    monkeypatch.setattr(tray_ui.win32api, "GetMonitorInfo", Mock(return_value={"Work": (0, 0, 1280, 760)}))
    tray.status = {"quota_grace_left": 60}
    tray._on_warning_status(1, 0, 0, 0)
    assert "60 giây" in create.call_args.args[2]
    show.assert_called_once_with(5, tray_ui.win32con.SW_SHOWNOACTIVATE)
    tray.status = {"quota_grace_left": 59}
    tray._on_warning_status(1, 0, 0, 0)
    assert "59 giây" in update.call_args.args[1]
    tray.status = {"quota_lock": True}
    tray._on_warning_status(1, 0, 0, 0)
    destroy.assert_called_once_with(5)


def test_agent_relocks_during_scheduled_break_and_stops_after_it(monkeypatch):
    import main_service

    clock = Mock(return_value=1000.0)
    cache = Mock(is_enrolled=True)
    cache.get_policy.return_value = {"schedule_matrix": "1" * 21 + "0" + "1" * 314}
    cache.get_today_usage_seconds.return_value = 0
    bridge = Mock()
    bridge.present.return_value = True
    bridge.state.return_value = {"locked": False}
    for name, dependency in (("local_cache", cache), ("tracker", Mock()), ("blocker", Mock()), ("ws_client", Mock())):
        monkeypatch.setattr(main_service, name, dependency)
    monkeypatch.setattr(settings, "LOCK_WINDOWS_USER", "TestChild")
    monkeypatch.setattr(main_service.time, "monotonic", clock)
    engine = main_service.AgentEngine(bridge)
    wall_time = datetime.datetime(2040, 1, 2, 10, 29, 59)
    evaluate = engine.enforcer.evaluate
    monkeypatch.setattr(engine.enforcer, "evaluate", lambda policy, used, now: evaluate(policy, used, wall_time))

    engine.step()
    bridge.lock_session.assert_not_called()
    wall_time += datetime.timedelta(seconds=1)
    clock.return_value += 1
    engine.step()
    bridge.lock_session.assert_called_once()
    assert bridge.lock_session.call_args.kwargs["valid_until"] == clock.return_value + 1800
    bridge.state.return_value = {"locked": True}
    engine.step()
    bridge.lock_session.assert_called_once()
    bridge.state.return_value = {"locked": False}
    engine.step()
    assert bridge.lock_session.call_count == 2

    wall_time += datetime.timedelta(minutes=30)
    clock.return_value += 1800
    engine.step()
    assert bridge.lock_session.call_count == 2
    assert bridge.publish_status.call_args.args[0]["state"] == "active"


def test_bridges_skip_an_expired_schedule_lock(monkeypatch):
    monkeypatch.setattr(settings, "LOCK_WINDOWS_USER", "TestChild")
    deadline = time.monotonic() - 1
    tray = Mock()
    assert LocalBridge(tray).lock_session("expired", valid_until=deadline) == "unconfirmed"
    tray.lock_session.assert_not_called()
    assert PipeBridge().lock_session("expired", valid_until=deadline) == "unconfirmed"


def test_tray_single_instance_mutex_blocks_duplicate():
    import tray_ui
    import win32api

    mutex_name = f"Local\\OGKTrayTest_{time.monotonic_ns()}"
    first = tray_ui._acquire_single_instance_mutex(mutex_name)
    assert first is not None
    try:
        assert tray_ui._acquire_single_instance_mutex(mutex_name) is None
    finally:
        win32api.CloseHandle(first)
    third = tray_ui._acquire_single_instance_mutex(mutex_name)
    assert third is not None
    win32api.CloseHandle(third)


def test_hud_top_level_hwnd_and_dwm_corner(monkeypatch):
    import hud_widget

    fake_root = Mock()
    fake_root.winfo_id.return_value = 100
    monkeypatch.setattr(hud_widget.ctypes.windll.user32, "GetAncestor", lambda hwnd, flags: 999)
    assert hud_widget._top_level_hwnd(fake_root) == 999
    monkeypatch.setattr(hud_widget.ctypes.windll.dwmapi, "DwmSetWindowAttribute", lambda *args: 0)
    assert hud_widget._apply_dwm_corner_hint(999) is True
    monkeypatch.setattr(hud_widget.ctypes.windll.dwmapi, "DwmSetWindowAttribute", lambda *args: 0x80070006)
    assert hud_widget._apply_dwm_corner_hint(100) is False


def test_tray_retries_icon_registration_and_handles_taskbar_created(monkeypatch):
    import pywintypes
    import tray_ui

    tray = TrayApp()
    tray.hwnd = 10
    tray._icon = 20
    attempts = {"count": 0}

    def fake_notify(cmd, data):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise pywintypes.error(1460, "Shell_NotifyIcon", "Explorer not ready")
        return True

    monkeypatch.setattr(tray_ui.win32gui, "Shell_NotifyIcon", fake_notify)
    assert tray._ensure_tray_icon() is False
    assert tray._tray_added is False
    tray._on_taskbar_created(10, tray_ui.WM_TASKBARCREATED, 0, 0)
    assert tray._tray_added is True


def test_tray_skips_non_child_session_when_config_unreadable(monkeypatch, tmp_path):
    import tray_ui

    monkeypatch.setattr(tray_ui.settings, "LOCK_WINDOWS_USER", "")
    monkeypatch.setattr(tray_ui.settings, "DATA_DIR", str(tmp_path))
    assert tray_ui._is_target_child_session() is False

    monkeypatch.setattr(tray_ui.settings, "DATA_DIR", str(tmp_path / "missing"))
    assert tray_ui._is_target_child_session() is True
